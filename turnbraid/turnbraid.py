"""Audit tool exchanges, recover recorded replies and plan reproducible context cuts."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

Record = dict[str, Any]
History = list[Record]
Counter = Callable[[History], int]
DIALECTS = ("chat", "messages", "responses")


def encode(value: Any) -> bytes:
    """Compact, insertion-ordered JSON. The byte budget includes the array brackets."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _digest(value: Any) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


@dataclass(frozen=True)
class Fault:
    index: int
    code: str
    ids: tuple[str, ...] = ()


@dataclass
class Audit:
    faults: list[Fault]
    prefix: int
    turns: list[int]

    def require_valid(self) -> None:
        if self.faults:
            f = self.faults[0]
            raise ValueError(f"{f.code} at index {f.index} ({len(self.faults)} findings)")


@dataclass
class _Frame:
    role: str
    calls: list[tuple[str, Record]]
    results: list[str]


def _id(x: Any, kind: str) -> str:
    if not isinstance(x, str) or not x.strip():
        raise ValueError(f"bad_{kind}_id")
    return x


def _frame(m: Record, dialect: str) -> _Frame:
    """Convert protocol syntax to pairing events without rewriting messages."""
    if not isinstance(m, dict):
        raise ValueError("bad_message")
    role = m.get("role")
    kind = m.get("type", "message")
    if dialect == "responses":
        if kind == "function_call":
            return _Frame("call", [(_id(m.get("call_id"), "call"), m)], [])
        if kind == "function_call_output":
            return _Frame("result", [], [_id(m.get("call_id"), "result")])
        if kind == "reasoning":
            return _Frame("reasoning", [], [])
        if kind != "message":
            raise ValueError("unsupported_item")
    if role not in ("assistant", "user", "system", "developer", "tool"):
        raise ValueError("bad_role")
    blocks = m.get("content")
    calls: list[tuple[str, Record]] = []
    results: list[str] = []
    if dialect == "messages":
        if role not in ("assistant", "user") or "tool_calls" in m:
            raise ValueError("wrong_dialect")
        if isinstance(blocks, str):
            return _Frame(role, [], [])
        if not isinstance(blocks, list) or not blocks:
            raise ValueError("bad_content")
        other = False
        for b in blocks:
            if not isinstance(b, dict) or not isinstance(b.get("type"), str):
                raise ValueError("bad_block")
            if b["type"] == "tool_result":
                if role != "user" or other:
                    raise ValueError("misplaced_result")
                results.append(_id(b.get("tool_use_id"), "result"))
            else:
                other = True
                if b["type"] == "tool_use":
                    if role != "assistant":
                        raise ValueError("misplaced_call")
                    calls.append((_id(b.get("id"), "call"), b))
                elif b["type"] == "server_tool_use" or b["type"].endswith("_tool_result"):
                    raise ValueError("unsupported_server_tool")
    else:
        if isinstance(blocks, list) and any(
            isinstance(b, dict) and b.get("type") in ("tool_use", "tool_result")
            for b in blocks
        ):
            raise ValueError("wrong_dialect")
        if dialect == "responses" and ("tool_calls" in m or role == "tool"):
            raise ValueError("wrong_dialect")
        if m.get("function_call") is not None or kind in (
            "function_call",
            "function_call_output",
        ):
            raise ValueError("unsupported_call")
        tools = m.get("tool_calls")
        if tools is not None:
            if not isinstance(tools, list) or role != "assistant":
                raise ValueError("bad_tool_calls")
            for tool in tools:
                if not isinstance(tool, dict):
                    raise ValueError("bad_call")
                calls.append((_id(tool.get("id"), "call"), tool))
        if role == "tool":
            results.append(_id(m.get("tool_call_id"), "result"))
    return _Frame("result" if results else role, calls, results)


def inspect(messages: History, dialect: str = "chat") -> Audit:
    """Report broken exchanges across the *entire* export and locate safe starts."""
    if dialect not in DIALECTS or not isinstance(messages, list):
        raise ValueError("expected a JSON array and a supported dialect")
    faults: list[Fault] = []
    starts: list[int] = []
    pending: dict[str, int] = {}
    seen: set[str] = set()
    done: set[str] = set()
    prefix = 0
    for i, m in enumerate(messages):
        try:
            event = _frame(m, dialect)
        except ValueError as exc:
            faults.append(Fault(i, str(exc)))
            continue
        if event.role in ("system", "developer"):
            if i == prefix:
                prefix += 1
            else:
                faults.append(Fault(i, "misplaced_instruction"))
            continue
        # A Responses assistant output can contain several adjacent function calls.
        extends = dialect == "responses" and event.role in ("call", "reasoning")
        if pending and not extends and event.role != "result":
            faults.append(Fault(i, "interrupted_exchange", tuple(pending)))
            pending.clear()
        if event.role == "user" or (
            i == prefix and event.role in ("assistant", "call", "reasoning")
        ):
            starts.append(i)
        for ident, _ in event.calls:
            if ident in seen:
                faults.append(Fault(i, "reused_id", (ident,)))
            else:
                seen.add(ident)
                pending[ident] = i
        for ident in event.results:
            if ident not in pending:
                faults.append(
                    Fault(
                        i,
                        "duplicate_result" if ident in done else "orphan_result",
                        (ident,),
                    )
                )
            else:
                del pending[ident]
                done.add(ident)
        if dialect == "messages" and event.results and pending:
            faults.append(Fault(i, "incomplete_block", tuple(pending)))
            pending.clear()
    if pending:
        faults.append(Fault(len(messages), "pending_at_end", tuple(pending)))
    return Audit(faults, prefix, starts)


def _check_result(item: Record, dialect: str, ident: str) -> None:
    if not isinstance(item, dict):
        raise ValueError("expected a recorded result object")
    if dialect == "messages":
        valid = (
            item.get("type") == "tool_result"
            and item.get("tool_use_id") == ident
            and ("content" in item or item.get("is_error") is True)
        )
    elif dialect == "responses":
        valid = (
            item.get("type") == "function_call_output"
            and item.get("call_id") == ident
            and "output" in item
        )
    else:
        valid = (
            item.get("role") == "tool"
            and item.get("tool_call_id") == ident
            and "content" in item
        )
    if not valid:
        raise ValueError("result does not match the call or dialect")


def record(scope: str, call: Record, result: Record, *, dialect: str = "chat") -> Record:
    """Create a journal entry when a tool completes. Scope must identify one run/branch."""
    if (
        not isinstance(scope, str)
        or not scope.strip()
        or dialect not in DIALECTS
        or not isinstance(call, dict)
    ):
        raise ValueError("expected a nonempty run scope, a call object and a dialect")
    ident = _id(call.get("call_id" if dialect == "responses" else "id"), "call")
    _check_result(result, dialect, ident)
    key = _digest(["turnbraid:1", scope, dialect, call])
    return {"key": key, "result": result, "checksum": _digest([key, result])}


def _evidence(
    messages: History, journal: Iterable[Record], scope: str, dialect: str
) -> tuple[Audit, dict[str, Record], dict[str, Record]]:
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("recovery requires a run scope")
    audit = inspect(messages, dialect)
    allowed = {"interrupted_exchange", "pending_at_end", "incomplete_block"}
    if any(f.code not in allowed for f in audit.faults):
        raise ValueError("recovery accepts missing results only")
    ledger: dict[str, Record] = {}
    for row in journal:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("key"), str)
            or "result" not in row
        ):
            raise ValueError("invalid journal record")
        key = row["key"]
        if row.get("checksum") != _digest([key, row["result"]]):
            raise ValueError("journal checksum failed")
        if key in ledger and ledger[key] != row:
            raise ValueError("conflicting records for the same call")
        ledger[key] = row
    calls = {ident: call for m in messages for ident, call in _frame(m, dialect).calls}
    return audit, ledger, calls


def _compare(
    messages: History,
    ledger: dict[str, Record],
    calls: dict[str, Record],
    scope: str,
    dialect: str,
) -> list[dict[str, str]]:
    observed: dict[str, Record] = {}
    for message in messages:
        event = _frame(message, dialect)
        for index, ident in enumerate(event.results):
            observed[ident] = (
                message["content"][index] if dialect == "messages" else message
            )
    evidence = []
    for ident, call in calls.items():
        key = _digest(["turnbraid:1", scope, dialect, call])
        if key not in ledger:
            state = "unrecorded" if ident in observed else "missing"
        else:
            reply = ledger[key]["result"]
            _check_result(reply, dialect, ident)
            if ident not in observed:
                state = "restorable"
            elif json.dumps(reply, sort_keys=True, allow_nan=False) == json.dumps(
                observed[ident], sort_keys=True, allow_nan=False
            ):
                state = "match"
            else:
                state = "conflict"
        evidence.append(dict(id=ident, state=state))
    return evidence


def reconcile(
    messages: History, journal: Iterable[Record], *, scope: str, dialect: str = "chat"
) -> list[dict[str, str]]:
    """Compare all existing replies to a trusted journal without returning any payloads."""
    _, ledger, calls = _evidence(messages, journal, scope, dialect)
    return _compare(messages, ledger, calls, scope, dialect)


def recover(
    messages: History,
    journal: Iterable[Record],
    *,
    scope: str,
    dialect: str = "chat",
    require_match: bool = False,
) -> History:
    """Restore missing replies. Optionally require trusted matches for existing replies too."""
    audit, ledger, calls = _evidence(messages, journal, scope, dialect)
    if require_match:
        for status in _compare(messages, ledger, calls, scope, dialect):
            if status["state"] not in ("restorable", "match"):
                raise ValueError("journal reconciliation stopped: " + status["state"])
    output: History = []
    offset = 0
    for fault in audit.faults:
        output.extend(messages[offset : fault.index])
        offset = fault.index
        results = []
        for ident in fault.ids:
            call = calls[ident]
            key = _digest(["turnbraid:1", scope, dialect, call])
            if key not in ledger:
                raise ValueError(f"missing evidence before index {fault.index}")
            reply = ledger[key]["result"]
            _check_result(reply, dialect, ident)
            results.append(reply)
        if dialect == "messages":
            if fault.code == "incomplete_block":
                old = messages[offset]
                output.append({**old, "content": results + old["content"]})
                offset += 1
            elif offset < len(messages) and messages[offset].get("role") == "user":
                old = messages[offset]
                blocks = old["content"]
                if isinstance(blocks, str):
                    blocks = [{"type": "text", "text": blocks}]
                output.append({**old, "content": results + blocks})
                offset += 1
            else:
                output.append({"role": "user", "content": results})
        else:
            output.extend(results)
    output.extend(messages[offset:])
    inspect(output, dialect).require_valid()
    return output


@dataclass
class Plan:
    messages: History
    indices: list[int]
    receipt: Record


def _natural(n: Any) -> bool:
    return type(n) is int and n >= 0


def plan(
    messages: History,
    *,
    dialect: str = "chat",
    max_bytes: Optional[int] = None,
    max_messages: Optional[int] = None,
    last: Optional[int] = None,
    pin: Iterable[int] = (),
    counter: Optional[Counter] = None,
    max_units: Optional[int] = None,
) -> Plan:
    """Keep a complete suffix plus pinned turns. The custom counter must be monotonic."""
    audit = inspect(messages, dialect)
    audit.require_valid()
    if last is not None and (not _natural(last) or last < 1):
        raise ValueError("last must be positive")
    if (counter is None) != (max_units is None):
        raise ValueError("provide counter and max_units together")
    for b in (max_bytes, max_messages, max_units):
        if b is not None and not _natural(b):
            raise ValueError("budget must be a nonnegative integer")
    turns = audit.turns
    user_pins = list(pin)
    if any(not _natural(i) for i in user_pins) or not set(user_pins).issubset(turns):
        raise ValueError("pins must be zero-based turn starts")
    fixed = set(user_pins)
    if turns:
        fixed.add(turns[-1])
    limits = {
        "max_bytes": max_bytes,
        "max_messages": max_messages,
        "last": last,
        "max_units": max_units,
    }
    boundaries = {
        t: turns[k + 1] if k + 1 < len(turns) else len(messages)
        for k, t in enumerate(turns)
    }
    lengths = [len(encode(m)) + 1 for m in messages]
    selected = set(fixed)
    size = sum(lengths[: audit.prefix])
    count = audit.prefix
    for start in fixed:
        end = boundaries[start]
        count += end - start
        size += sum(lengths[start:end])

    def indices() -> list[int]:
        return list(range(audit.prefix)) + [
            i
            for start in turns
            if start in selected
            for i in range(start, boundaries[start])
        ]

    def fits() -> tuple[bool, Optional[int]]:
        if (max_messages is not None and count > max_messages) or (
            max_bytes is not None and max(2, size + 1) > max_bytes
        ):
            return False, None
        if counter is not None and max_units is not None:
            units = counter([messages[i] for i in indices()])
            if not _natural(units):
                raise ValueError("counter must return a nonnegative integer")
            return units <= max_units, units
        return True, None

    ok, usage = fits()
    if not ok:
        raise ValueError("instructions, pins and newest turn exceed budget")
    # Only the number of extra recent turns varies. Sum each turn once, then
    # search the monotone frontier, including for expensive external tokenizers.
    choices = [t for t in reversed(turns[-last:] if last else turns) if t not in fixed]
    sizes = [size]
    counts = [count]
    for start in choices:
        end = boundaries[start]
        counts.append(counts[-1] + end - start)
        sizes.append(sizes[-1] + sum(lengths[start:end]))
    lo, hi = 0, len(choices) + 1
    while lo + 1 < hi:
        n = (lo + hi) // 2
        size, count = sizes[n], counts[n]
        if counter is not None:
            selected = fixed.union(choices[:n])
        ok, new_usage = fits()
        if ok:
            lo, usage = n, new_usage
        else:
            hi = n
    selected = fixed.union(choices[:lo])
    kept = indices()
    output = [messages[i] for i in kept]
    receipt = {
        "version": 1,
        "dialect": dialect,
        "limits": limits,
        "pins": sorted(set(user_pins)),
        "source_sha256": _digest(messages),
        "window_sha256": _digest(output),
        "kept_turns": sorted(selected),
        "dropped_turns": [t for t in turns if t not in selected],
        "kept_messages": len(kept),
        "bytes": len(encode(output)),
        "units": usage,
    }
    return Plan(output, kept, receipt)


def replay(
    messages: History, receipt: Record, *, counter: Optional[Counter] = None
) -> History:
    """Recompute the cut over the original JSON and reject any receipt drift."""
    if (
        not isinstance(receipt, dict)
        or receipt.get("version") != 1
        or _digest(messages) != receipt.get("source_sha256")
    ):
        raise ValueError("source or receipt version mismatch")
    try:
        opts = receipt["limits"]
        result = plan(
            messages,
            dialect=receipt["dialect"],
            pin=receipt["pins"],
            counter=counter,
            max_bytes=opts["max_bytes"],
            max_messages=opts["max_messages"],
            last=opts["last"],
            max_units=opts["max_units"],
        )
    except (KeyError, TypeError) as exc:
        raise ValueError("malformed cut receipt") from exc
    if json.dumps(receipt, sort_keys=True) != json.dumps(result.receipt, sort_keys=True):
        raise ValueError("receipt no longer matches recomputed plan")
    return result.messages


def window(messages: History, **options: Any) -> History:
    return plan(messages, **options).messages


def langchain_window(
    messages: list[Any],
    *,
    max_tokens: int,
    token_counter: Callable[[list[Any]], int],
    pin: Iterable[int] = (),
    last: Optional[int] = None,
) -> list[Any]:
    """Select original LangChain BaseMessage objects, keeping metadata and model tokens."""
    projected = []
    for i, msg in enumerate(messages):
        record_type = getattr(msg, "type", None)
        roles = {"human": "user", "ai": "assistant", "tool": "tool", "system": "system"}
        if record_type not in roles or getattr(msg, "invalid_tool_calls", None):
            raise ValueError(f"unsupported or malformed LangChain message at {i}")
        row: Record = {"role": roles[record_type], "index": i}
        if record_type == "ai":
            row["tool_calls"] = [{"id": c.get("id")} for c in msg.tool_calls]
            if not row["tool_calls"] and (
                getattr(msg, "additional_kwargs", {}).get("tool_calls")
                or (
                    isinstance(msg.content, list)
                    and any(
                        isinstance(b, dict) and b.get("type") in ("tool_use", "tool_call")
                        for b in msg.content
                    )
                )
            ):
                raise ValueError(f"unparsed tool calls at {i}")
        elif record_type == "tool":
            row["tool_call_id"] = msg.tool_call_id
        projected.append(row)

    def counter(selected: History) -> int:
        return token_counter([messages[m["index"]] for m in selected])

    result = plan(projected, pin=pin, last=last, counter=counter, max_units=max_tokens)
    return [messages[i] for i in result.indices]


def _read(path: str) -> Any:
    def no_duplicates(items: list[tuple[str, Any]]) -> Record:
        obj = {}
        for k, v in items:
            if k in obj:
                raise ValueError("duplicate JSON property")
            obj[k] = v
        return obj

    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf8")
    data = json.loads(text, object_pairs_hook=no_duplicates)
    encode(data)
    return data


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="JSON message array or - for stdin")
    parser.add_argument("--dialect", choices=DIALECTS, default="chat")
    parser.add_argument("--last", type=int, help="tail turns in addition to pinned turns")
    parser.add_argument(
        "--pin",
        type=int,
        action="append",
        default=[],
        help="preserve turn at this start index (repeatable)",
    )
    parser.add_argument("--max-bytes", type=int, help="compact UTF-8 JSON budget")
    parser.add_argument(
        "--max-messages", type=int, help="cap messages including the prefix"
    )
    parser.add_argument(
        "--check", action="store_true", help="audit only, print structured findings"
    )
    parser.add_argument(
        "--journal", help="JSON array of trusted tool receipts for recovery"
    )
    parser.add_argument("--scope", help="unique run and branch ID used for the journal")
    parser.add_argument(
        "--require-match",
        action="store_true",
        help="require trusted records for all calls and compare existing replies",
    )
    io = parser.add_mutually_exclusive_group()
    io.add_argument("--receipt", help="create a new cut receipt at this path")
    io.add_argument("--replay", help="reapply and verify a cut receipt")
    a = parser.parse_args(argv)
    if sum(p == "-" for p in (a.file, a.journal, a.replay)) > 1:
        parser.error("stdin can only serve one file")
    if a.require_match and not a.journal:
        parser.error("--require-match needs --journal and --scope")
    if bool(a.journal) != bool(a.scope):
        parser.error("use --scope and --journal together")
    trim = bool(a.pin) or any(x is not None for x in (a.last, a.max_bytes, a.max_messages))
    if (a.check and (trim or a.receipt or a.replay)) or (a.replay and trim):
        parser.error("check, replay and planning are distinct operations")
    try:
        comparison = None
        history = _read(a.file)
        if a.journal:
            entries = _read(a.journal)
            if not isinstance(entries, list):
                raise ValueError("expected an array of journal entries")
            if a.require_match and a.check:
                comparison = reconcile(history, entries, scope=a.scope, dialect=a.dialect)
                if any(row["state"] not in ("match", "restorable") for row in comparison):
                    preflight = inspect(history, a.dialect)
                    print(
                        json.dumps(
                            dict(
                                reconciliation=comparison,
                                recovered=False,
                                faults=[asdict(f) for f in preflight.faults],
                            )
                        )
                    )
                    return 1
            history = recover(
                history,
                entries,
                scope=a.scope,
                dialect=a.dialect,
                require_match=a.require_match,
            )
        if a.replay:
            receipt = _read(a.replay)
            if a.journal and (
                not isinstance(receipt, dict) or receipt.get("dialect") != a.dialect
            ):
                raise ValueError("recovery and receipt dialects differ")
            result = replay(history, receipt)
        else:
            audit = inspect(history, a.dialect)
            if a.check or audit.faults:
                report: Record = {
                    "prefix": audit.prefix,
                    "turn_starts": audit.turns,
                    "faults": [asdict(f) for f in audit.faults],
                }
                if comparison is not None:
                    report.update(
                        reconciliation=comparison,
                        recovered=any(x["state"] == "restorable" for x in comparison),
                    )
                print(json.dumps(report), file=sys.stdout if a.check else sys.stderr)
                return int(bool(audit.faults))
            cut = plan(
                history,
                dialect=a.dialect,
                pin=a.pin,
                last=a.last,
                max_bytes=a.max_bytes,
                max_messages=a.max_messages,
            )
            if a.receipt:
                with open(a.receipt, "x", encoding="utf8") as fp:
                    print(json.dumps(cut.receipt, ensure_ascii=False, indent=2), file=fp)
            result = cut.messages
        sys.stdout.buffer.write(encode(result))
        return 0
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with turnbraid --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.json").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-turnbraid")
        suffix = "share/ls787/turnbraid/example.json"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main([str(samples / "example.json"), "--check"])


if __name__ == "__main__":
    raise SystemExit(_entry())
