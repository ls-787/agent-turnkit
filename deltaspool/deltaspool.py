"""Reassemble captured Chat Completions SSE. Release no calls until the stream passes all checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Optional


@dataclass(frozen=True)
class Span:
    """Half-open byte offsets in the captured (decompressed) SSE body."""

    event: int
    start: int
    end: int

    def info(self) -> dict[str, int]:
        return {"event": self.event, "start": self.start, "end": self.end}


class InvalidStream(ValueError):
    """A structural diagnostic. Its public representation excludes model payloads."""

    def __init__(self, code: str, span: Span, **details: int):
        self.code = code
        self.span = span
        self.details = details
        super().__init__(f"{code} in event {span.event}, bytes [{span.start}, {span.end})")

    def report(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, **self.span.info(), **self.details}


def _loads(data: str) -> Any:
    def collect(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError("duplicate field")
            out[k] = v
        return out

    def finite(s: str) -> float:
        x = float(s)
        if not math.isfinite(x):
            raise ValueError("nonfinite")
        return x

    value = json.loads(
        data, object_pairs_hook=collect, parse_float=finite, parse_constant=finite
    )
    # Reject unpaired surrogates, including those hidden in escaped property names.
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def _valid_index(x: Any, limit: int) -> bool:
    return type(x) is int and 0 <= x < limit


@dataclass
class _Call:
    first: Span
    ident: str = ""
    name: str = ""
    chunks: list[str] = field(default_factory=list)
    spans: list[tuple[int, int, Span]] = field(default_factory=list)
    chars: int = 0

    def add(self, item: dict[str, Any], where: Span, choice: int, slot: int) -> None:
        if item.get("type") not in (None, "function") or not isinstance(
            item.get("function", {}), dict
        ):
            raise InvalidStream("unsupported_call", where, choice=choice, slot=slot)
        fn = item.get("function", {})
        for key, value in (("ident", item.get("id")), ("name", fn.get("name"))):
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise InvalidStream("invalid_identity", where, choice=choice, slot=slot)
            if getattr(self, key) and value != getattr(self, key):
                raise InvalidStream(
                    "slot_reassigned",
                    where,
                    choice=choice,
                    slot=slot,
                    first_event=self.first.event,
                )
            setattr(self, key, value)
        arg = fn.get("arguments")
        if arg is not None:
            if not isinstance(arg, str):
                raise InvalidStream("argument_not_text", where, choice=choice, slot=slot)
            if arg:
                self.chunks.append(arg)
                self.spans.append((self.chars, self.chars + len(arg), where))
                self.chars += len(arg)

    def finish(self, choice: int, slot: int) -> dict[str, Any]:
        if not self.ident or not self.name:
            raise InvalidStream("missing_identity", self.first, choice=choice, slot=slot)
        text = "".join(self.chunks)
        try:
            obj = _loads(text)
        except json.JSONDecodeError as exc:
            loc = next(
                (s for a, b, s in self.spans if a <= exc.pos < b),
                self.spans[-1][2] if self.spans else self.first,
            )
            raise InvalidStream(
                "invalid_argument_json", loc, choice=choice, slot=slot, char=exc.pos
            ) from None
        except (ValueError, RecursionError):
            raise InvalidStream(
                "ambiguous_argument_json", self.first, choice=choice, slot=slot
            ) from None
        if not isinstance(obj, dict):
            raise InvalidStream(
                "arguments_not_object", self.first, choice=choice, slot=slot
            )
        return {
            "id": self.ident,
            "type": "function",
            "function": {"name": self.name, "arguments": text},
        }


@dataclass
class _Choice:
    calls: dict[int, _Call] = field(default_factory=dict)
    text: list[str] = field(default_factory=list)
    finish: str = ""
    last: Span = Span(0, 0, 0)


class Decoder:
    """Single-use byte decoder. An error poisons this instance even if a caller catches it."""

    def __init__(
        self,
        *,
        choices: int = 1,
        max_bytes: int = 64 * 1024**2,
        max_event: int = 4 * 1024**2,
        max_events: int = 100000,
        max_calls: int = 256,
    ):
        for n in (choices, max_bytes, max_event, max_events, max_calls):
            if type(n) is not int or n <= 0:
                raise ValueError("limits and choices must be positive integers")
        self.expected = choices
        self.max_bytes, self.max_event, self.max_events, self.max_calls = (
            max_bytes,
            max_event,
            max_events,
            max_calls,
        )
        self._choices: dict[int, _Choice] = {}
        self._id: Optional[str] = None
        self._usage: Optional[dict[str, Any]] = None
        self._hash = hashlib.sha256()
        self._line = bytearray()
        self._data: list[bytes] = []
        self._offset = 0
        self._start = 0
        self._events = 0
        self._cr = False
        self._done = False
        self._closed = False

    def _location(self) -> Span:
        return Span(self._events, self._start, self._offset)

    def feed(self, chunk: bytes) -> None:
        if self._closed:
            raise RuntimeError("decoder is closed")
        if not isinstance(chunk, bytes):
            raise TypeError("feed expects bytes")
        try:
            if self._offset + len(chunk) > self.max_bytes:
                raise InvalidStream(
                    "body_limit", Span(self._events, self._start, self.max_bytes)
                )
            self._hash.update(chunk)
            # Split on LF, CR, or CRLF, even when the pair straddles two chunks.
            for byte in chunk:
                if self._cr:
                    self._cr = False
                    if byte == 10:
                        self._offset += 1
                        if self._offset - self._start > self.max_event:
                            raise InvalidStream("event_limit", self._location())
                        self._end_line()
                        continue
                    self._end_line()
                self._offset += 1
                if self._offset - self._start > self.max_event:
                    raise InvalidStream("event_limit", self._location())
                if byte == 13:
                    self._cr = True
                elif byte == 10:
                    self._end_line()
                else:
                    self._line.append(byte)
        except Exception:
            self._closed = True
            raise

    def _end_line(self) -> None:
        line = bytes(self._line)
        self._line.clear()
        if self._start == 0 and not self._data and self._offset <= len(line) + 2:
            line = line.removeprefix(b"\xef\xbb\xbf")
        if line:
            field_name, _, value = line.partition(b":")
            if field_name == b"data":
                self._data.append(value.removeprefix(b" "))
            return
        if self._data:
            span = self._location()
            if self._events >= self.max_events:
                raise InvalidStream("event_count_limit", span)
            raw = b"\n".join(self._data)
            self._data.clear()
            self._events += 1
            if self._done:
                raise InvalidStream("data_after_done", span)
            if raw == b"[DONE]":
                self._done = True
            else:
                self._event(raw, span)
        self._start = self._offset

    def _event(self, raw: bytes, span: Span) -> None:
        try:
            event = _loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise InvalidStream("invalid_event_json", span) from None
        if not isinstance(event, dict):
            raise InvalidStream("event_not_object", span)
        if "error" in event:
            raise InvalidStream("provider_error", span)
        ident = event.get("id")
        if ident is not None:
            if not isinstance(ident, str) or not ident or self._id not in (None, ident):
                raise InvalidStream("mixed_streams", span)
            self._id = ident
        if not isinstance(event.get("choices"), list):
            raise InvalidStream("choices_not_list", span)
        if event.get("usage") is not None:
            if not isinstance(event["usage"], dict):
                raise InvalidStream("bad_usage", span)
            self._usage = event["usage"]
        seen = set()
        for part in event["choices"]:
            if not isinstance(part, dict) or not _valid_index(
                part.get("index"), self.expected
            ):
                raise InvalidStream("bad_choice_index", span)
            idx = part["index"]
            if idx in seen:
                raise InvalidStream("repeated_choice", span, choice=idx)
            seen.add(idx)
            choice = self._choices.setdefault(idx, _Choice())
            if choice.finish:
                raise InvalidStream("delta_after_finish", span, choice=idx)
            choice.last = span
            delta = part.get("delta")
            if not isinstance(delta, dict) or delta.get("role") not in (None, "assistant"):
                raise InvalidStream("bad_delta", span, choice=idx)
            if delta.get("function_call") is not None or delta.get("refusal") is not None:
                raise InvalidStream("unsupported_delta", span, choice=idx)
            content = delta.get("content")
            if content is not None:
                if not isinstance(content, str):
                    raise InvalidStream("bad_content", span, choice=idx)
                choice.text.append(content)
            tools = delta.get("tool_calls")
            if tools is not None:
                if not isinstance(tools, list):
                    raise InvalidStream("bad_calls", span, choice=idx)
                for call in tools:
                    if not isinstance(call, dict) or not _valid_index(
                        call.get("index"), self.max_calls
                    ):
                        raise InvalidStream("bad_slot", span, choice=idx)
                    slot = call["index"]
                    choice.calls.setdefault(slot, _Call(span)).add(call, span, idx, slot)
            reason = part.get("finish_reason")
            if reason is not None:
                if reason not in ("tool_calls", "stop"):
                    raise InvalidStream("incomplete_finish", span, choice=idx)
                if bool(choice.calls) != (reason == "tool_calls"):
                    raise InvalidStream("finish_mismatch", span, choice=idx)
                choice.finish = reason

    def finish(self, *, audit: bool = False) -> dict[str, Any]:
        if self._closed:
            raise RuntimeError("decoder is closed")
        self._closed = True
        if self._cr:
            self._end_line()
        if self._line or self._data:
            raise InvalidStream("partial_event", self._location())
        if not self._done:
            raise InvalidStream("missing_done", self._location())
        if len(self._choices) != self.expected:
            raise InvalidStream(
                "missing_choice",
                self._location(),
                expected=self.expected,
                received=len(self._choices),
            )
        outputs = []
        for i, c in sorted(self._choices.items()):
            if not c.finish:
                raise InvalidStream("unfinished_choice", c.last, choice=i)
            if sorted(c.calls) != list(range(len(c.calls))):
                raise InvalidStream("slot_gap", c.last, choice=i)
            assembled = []
            ids = set()
            provenance = []
            for slot, call in sorted(c.calls.items()):
                ready = call.finish(i, slot)
                if call.ident in ids:
                    raise InvalidStream(
                        "duplicate_call_id", call.first, choice=i, slot=slot
                    )
                ids.add(call.ident)
                assembled.append(ready)
                provenance.append(
                    {
                        "slot": slot,
                        "first_event": call.first.event,
                        "fragments": [
                            {"chars": [a, b], **span.info()} for a, b, span in call.spans
                        ],
                    }
                )
            item: dict[str, Any] = {
                "index": i,
                "finish_reason": c.finish,
                "provenance": provenance,
            }
            if not audit:
                message: dict[str, Any] = {
                    "role": "assistant",
                    "content": "".join(c.text) if c.text else None,
                }
                if assembled:
                    message["tool_calls"] = assembled
                item["message"] = message
            outputs.append(item)
        out = {
            "ok": True,
            "events": self._events,
            "bytes": self._offset,
            "sha256": self._hash.hexdigest(),
            "choices": outputs,
        }
        if not audit:
            out.update({"id": self._id, "usage": self._usage})
        return out


def decode(
    chunks: Iterable[bytes], *, audit: bool = False, **limits: int
) -> dict[str, Any]:
    decoder = Decoder(**limits)
    for chunk in chunks:
        decoder.feed(chunk)
    return decoder.finish(audit=audit)


def _read(fp: BinaryIO) -> Iterable[bytes]:
    while data := fp.read(65536):
        yield data


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("body", help="SSE body, or - for binary stdin")
    parser.add_argument(
        "--choices", type=int, default=1, help="requested number of completions"
    )
    parser.add_argument(
        "--audit",
        action="store_true",
        help="withhold content, tool arguments and provider IDs",
    )
    parser.add_argument("--max-bytes", type=int, default=64 * 1024**2)
    parser.add_argument("--max-event", type=int, default=4 * 1024**2)
    parser.add_argument("--max-events", type=int, default=100000)
    parser.add_argument(
        "--max-calls", type=int, default=256, help="maximum call slots per choice"
    )
    args = vars(parser.parse_args(argv))
    name = args.pop("body")
    try:
        if name == "-":
            result = decode(_read(sys.stdin.buffer), **args)
        else:
            with Path(name).open("rb") as fp:
                result = decode(_read(fp), **args)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except InvalidStream as e:
        print(json.dumps(e.report()), file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        parser.error(str(e))
    return 2


def _entry() -> int:
    """Run the sample from source or from the installed wheel, independent of cwd."""
    import sys
    from pathlib import Path

    if sys.argv[1:] != ["--demo"]:
        if sys.argv[1:] in (["--help"], ["-h"]):
            print("Run the bundled example with deltaspool --demo.")
        return main()
    samples = Path(__file__).resolve().parent
    if (
        not (samples / "example.sse").is_file()
        or not (samples / "pyproject.toml").is_file()
    ):
        from importlib.metadata import distribution

        dist = distribution("ls787-deltaspool")
        suffix = "share/ls787/deltaspool/example.sse"
        match = next((f for f in dist.files or [] if f.as_posix().endswith(suffix)), None)
        if match is None:
            raise SystemExit(
                "Demo data unavailable. Install a wheel or use the source directory."
            )
        samples = Path(str(dist.locate_file(match))).parent
    return main([str(samples / "example.sse"), "--audit"])


if __name__ == "__main__":
    raise SystemExit(_entry())
