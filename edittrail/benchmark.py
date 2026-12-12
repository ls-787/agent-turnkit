"""Measure current-context visibility versus linked operation provenance on synthetic sessions."""

import argparse
import hashlib
import json
import os
import tempfile
import uuid
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from claude_agent_sdk import get_session_messages

from edittrail import trace


def fixture(seed):
    sid = str(uuid.UUID(int=seed + 1))
    rows = []
    snapshots = {}

    def add(kind, blocks=None, **other):
        ident = str(uuid.UUID(int=len(rows) + 1))
        item = {
            "type": kind,
            "uuid": ident,
            "sessionId": sid,
            "cwd": "/demo",
            "timestamp": f"2026-01-01T10:00:{len(rows):02d}.000Z",
            "parentUuid": rows[-1]["uuid"] if rows else None,
            "isSidechain": False,
            **other,
        }
        if blocks is not None:
            item["message"] = {"role": kind, "content": blocks}
        rows.append(item)

    def pair(index, tool, data, failed):
        call_id = f"call-{index}"
        add("assistant", [{"type": "tool_use", "name": tool, "id": call_id, "input": data}])
        add(
            "user",
            [
                {
                    "type": "tool_result",
                    "tool_use_id": call_id,
                    "is_error": failed,
                    "content": "operation failed" if failed else "ok",
                }
            ],
        )

    add("user", "Update notes")
    for i in range(4):
        if i and i <= seed % 4:
            add(
                "system",
                subtype="compact_boundary",
                parentUuid=None,
                logicalParentUuid=rows[-1]["uuid"],
            )
            add("user", "Continue from the pending item", isCompactSummary=True)
        name = f"note-{i}.txt"
        text = f"draft number {seed}-{i}\n"
        pair(3 * i, "Write", dict(file_path=f"/demo/{name}", content=text), False)
        pair(
            3 * i + 1,
            "Edit",
            dict(file_path=name, old_string="draft", new_string="final"),
            False,
        )
        pair(3 * i + 2, "Write", dict(file_path=name, content="ignored"), True)
        observed = text.replace("draft", "final") if i != seed % 4 else text + "external"
        snapshots[name] = hashlib.sha256(observed.encode()).hexdigest()
    add("assistant", "All done")
    return rows, snapshots


def run():
    results = {}
    with (
        tempfile.TemporaryDirectory() as td,
        patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": td}),
    ):
        folder = Path(td) / "projects" / "fixture"
        folder.mkdir(parents=True)
        for seed in range(100):
            rows, hashes = fixture(seed)
            section = results.setdefault(
                str(seed % 4),
                dict(
                    sessions=0,
                    expected_acks=0,
                    sdk_visible_acks=0,
                    edittrail_acks=0,
                    failed_calls=0,
                    expected_drift=0,
                    located_drift=0,
                    matching_files=0,
                ),
            )
            sid = rows[0]["sessionId"]
            path = folder / (sid + ".jsonl")
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            messages = get_session_messages(sid)
            if not messages:
                raise RuntimeError("SDK could not open synthetic transcript")
            visible = 0
            for msg in messages:
                blocks = msg.message.get("content")
                if isinstance(blocks, list):
                    visible += sum(
                        block.get("type") == "tool_result"
                        and block.get("is_error") is False
                        for block in blocks
                    )
            report = trace(rows, root="/demo", hashes=hashes)
            section["sessions"] += 1
            section["expected_acks"] += 8
            section["expected_drift"] += 1
            section["sdk_visible_acks"] += visible
            section["edittrail_acks"] += report["counts"]["acknowledged"]
            section["failed_calls"] += report["counts"]["failed"]
            section["located_drift"] += int(
                [f["path"] for f in report["files"] if f["snapshot"] == "differs"]
                == [f"note-{seed % 4}.txt"]
            )
            section["matching_files"] += sum(
                f["snapshot"] == "matches" for f in report["files"]
            )
    return {"claude-agent-sdk": version("claude-agent-sdk"), "boundaries": results}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    res = run()
    print(json.dumps(res, sort_keys=True, indent=2))
    if args.verify and res != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("versions or metrics changed")
