"""Run the real OpenAI streaming helper through an in-memory HTTP transport."""

import argparse
import hashlib
import json
import random
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import httpx2
from openai import OpenAI

from deltaspool import InvalidStream, decode

SHA256 = "5db9f90f8c5d1a8595b52f43a435c7d7a7a3cd0f5f5643e60faca3d839b91883"


def wire(chunks, done=True):
    body = b""
    for delta, reason in chunks:
        payload = {
            "id": "capture",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "fixture",
            "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
        }
        body += (
            b"data: "
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
            + b"\n\n"
        )
    return body + (b"data: [DONE]\n\n" if done else b"")


def frames(calls):
    # Separate headers from arguments. Interleave the two halves in slot order.
    first = [
        {
            "index": i,
            "id": c["id"],
            "type": "function",
            "function": {"name": c["function"]["name"], "arguments": ""},
        }
        for i, c in enumerate(calls)
    ]
    events = [({"role": "assistant", "tool_calls": first}, None)]
    for half in (0, 1):
        for i, c in enumerate(calls):
            args = c["function"]["arguments"]
            mid = len(args) // 2
            events.append(
                (
                    {
                        "tool_calls": [
                            {
                                "index": i,
                                "function": {
                                    "arguments": args[:mid] if half == 0 else args[mid:]
                                },
                            }
                        ]
                    },
                    None,
                )
            )
    events.append(({}, "tool_calls"))
    return events


def fragment(body, seed):
    rng = random.Random(seed)
    cursor = 0
    while cursor < len(body):
        length = rng.randint(1, 73)
        yield body[cursor : cursor + length]
        cursor += length


def run(sample):
    rows = sample.read_bytes()
    if hashlib.sha256(rows).hexdigest() != SHA256:
        raise ValueError("sample digest mismatch")
    stats = Counter()
    bodies = []

    def handler(request):
        return httpx2.Response(
            200, headers={"Content-Type": "text/event-stream"}, content=bodies.pop()
        )

    with OpenAI(
        api_key="offline",
        base_url="https://fixture.invalid/v1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
        max_retries=0,
    ) as client:
        for n, line in enumerate(rows.split(b"\n")[:-1]):
            row = json.loads(line)
            calls = next(
                (
                    m["tool_calls"]
                    for m in row["messages"]
                    if len(m.get("tool_calls") or []) > 1
                ),
                None,
            )
            if not calls:
                continue
            events = frames(calls)
            invalid = events[:-1] + [
                ({"tool_calls": [{"index": 0, "function": {"arguments": "!"}}]}, None),
                events[-1],
            ]
            conflict = events[:-1] + [
                (
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "new-id",
                                "type": "function",
                                "function": {"name": "other", "arguments": "{}"},
                            }
                        ]
                    },
                    None,
                ),
                events[-1],
            ]
            for case, body in [
                ("complete", wire(events)),
                ("early_eof", wire(events[:-1], False)),
                ("no_done", wire(events, False)),
                ("slot_conflict", wire(conflict)),
                ("bad_argument", wire(invalid)),
            ]:
                stats[case + "_cases"] += 1
                bodies.append(body)
                try:
                    with client.chat.completions.stream(
                        model="fixture", messages=[{"role": "user", "content": "fixture"}]
                    ) as stream:
                        output = stream.get_final_completion()
                    c = output.choices[0]
                    actual = [
                        (x.id, x.function.name, x.function.arguments)
                        for x in c.message.tool_calls or []
                    ]
                    expected = [
                        (x["id"], x["function"]["name"], x["function"]["arguments"])
                        for x in calls
                    ]
                    stats[case + "_sdk_returned"] += 1
                    if c.finish_reason == "tool_calls" and actual == expected:
                        stats[case + "_sdk_exact_finished"] += 1
                except Exception as exc:
                    stats[case + "_sdk_exception_" + type(exc).__name__] += 1
                if bodies:
                    raise RuntimeError("mock transport was not consumed")
                try:
                    out = decode(fragment(body, n))
                    stats[case + "_spool_returned"] += 1
                    if out["choices"][0]["message"]["tool_calls"] == calls:
                        stats[case + "_spool_exact_finished"] += 1
                except InvalidStream as exc:
                    stats[case + "_spool_rejected_" + exc.code] += 1
                    if case == "bad_argument":
                        stats["correctly_located_bad_events"] += int(
                            b"!" in body[exc.span.start : exc.span.end]
                            and exc.span.event == len(events) - 1
                        )
    return {
        "versions": {p: version(p) for p in ("openai", "httpx2")},
        "metrics": dict(sorted(stats.items())),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sample", type=Path)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    result = run(args.sample)
    print(json.dumps(result, sort_keys=True, indent=2))
    if args.verify and result != json.loads(
        Path(__file__).with_name("results.json").read_text()
    ):
        raise SystemExit("Unexpected versions or counts")
