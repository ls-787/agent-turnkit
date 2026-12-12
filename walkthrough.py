"""From a split SSE capture to a verified context cut, entirely offline."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for tool in ("deltaspool", "resultpocket", "turnbraid"):
    sys.path.insert(0, str(ROOT / tool))

import argparse

from deltaspool import InvalidStream, decode
from resultpocket import Pocket, wire
from turnbraid import inspect, plan, reconcile, record, recover, replay


def scenario():
    # No tool is invoked. Each reply comes from an explicit synthetic fixture.
    raw = (ROOT / "deltaspool" / "example.sse").read_bytes()
    result = decode(raw[i : i + 17] for i in range(0, len(raw), 17))
    assistant = result["choices"][0]["message"]
    forecast, price = assistant["tool_calls"]
    scope = "demo/run/1"

    with Pocket(":memory:") as pocket:
        payload = ("Tokyo | clear | 12 C\n" * 500).encode()
        pocket.put(scope, forecast["id"], [payload])
        preview = pocket.page(scope, forecast["id"], budget=300, quoted=True)
        forecast_reply = {
            "role": "tool",
            "tool_call_id": forecast["id"],
            "content": wire(preview).decode(),
        }
        assert len(wire(forecast_reply["content"])) <= 300
        assert pocket.verify(scope, forecast["id"])["bytes"] == len(payload)
        price_reply = {
            "role": "tool",
            "tool_call_id": price["id"],
            "content": "125 JPY",
        }
        journal = [
            record(scope, forecast, forecast_reply),
            record(scope, price, price_reply),
        ]
        interrupted = [
            {"role": "system", "content": "Cite the tool output."},
            {"role": "user", "content": "Hello."},
            {"role": "assistant", "content": "Hello."},
            {"role": "user", "content": "Give me weather and price."},
            assistant,
            price_reply,
        ]
        fault = inspect(interrupted).faults[0]
        assert fault.code == "pending_at_end" and fault.ids == (forecast["id"],)
        stopped = {}
        altered = interrupted[:-1] + [dict(price_reply, content="different price")]
        for case, rows, proof in [
            ("missing", interrupted, journal[1:]),
            ("unrecorded", interrupted, journal[:1]),
            ("conflict", altered, journal),
        ]:
            statuses = reconcile(rows, proof, scope=scope)
            if not any(r["state"] == case for r in statuses):
                raise RuntimeError("incorrect preflight")
            try:
                recover(rows, proof, scope=scope, require_match=True)
            except ValueError as exc:
                if case not in str(exc):
                    raise
                stopped[case] = statuses
            else:
                raise RuntimeError("continued without sufficient evidence")
        complete = recover(interrupted, journal, scope=scope, require_match=True)
        cut = plan(complete, max_messages=5, max_bytes=1000)
        assert cut.indices == [0, 3, 4, 5, 6]
        assert replay(complete, cut.receipt) == cut.messages
        assert not inspect(cut.messages).faults

    try:
        decode([(ROOT / "deltaspool" / "example-broken.sse").read_bytes()])
    except InvalidStream as exc:
        assert exc.code == "invalid_argument_json"
        failure = exc.report()
    else:
        raise AssertionError("damaged stream was accepted")

    return {
        "reconciliation": reconcile(interrupted, journal, scope=scope),
        "stopped": stopped,
        "calls": len(assistant["tool_calls"]),
        "raw_result_bytes": len(payload),
        "preview_content_bytes": len(wire(forecast_reply["content"])),
        "recovered": len(complete) - len(interrupted),
        "window_messages": len(cut.messages),
        "window_bytes": cut.receipt["bytes"],
        "bad_event": failure["event"],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    r = scenario()
    if args.json:
        print(json.dumps(r, indent=2))
        return
    print(
        f"{r['calls']} calls reconstructed, {r['recovered']} reply restored, {r['window_messages']} messages kept"
    )
    print(
        f"{r['raw_result_bytes']:,} original bytes, {r['preview_content_bytes']} bytes in the quoted preview"
    )
    print("Recovery blocked on " + ", ".join(r["stopped"]))


if __name__ == "__main__":
    main()
