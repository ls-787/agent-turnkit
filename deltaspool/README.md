# Deltaspool

Reassemble parallel function calls from captured Chat Completions SSE and trace broken arguments back to their original byte ranges.

[中文入口](../README.zh-CN.md) · [Comparison and trade-offs](BENCHMARK.md) · [Compatibility](../CHANGELOG.md)

## Try it

Run the example from this directory with Python 3.9 or later. It uses only the standard library.

```sh
python deltaspool.py example.sse --audit
```

Selected output from the bundled example, using dotted paths and zero-based array indices.

```json
{
  "ok": true,
  "events": 4,
  "bytes": 698
}
```

Install only this tool in a virtual environment. The installed command includes the sample files. [Pinned installation](../INSTALL.md) is available for reproducible runs.

```sh
python -m pip install 'git+https://github.com/ls-787/agent-turnkit.git#subdirectory=deltaspool'
deltaspool --demo
```

The example interleaves a forecast for Tokyo with a currency lookup. Audit mode returns a body digest and fragment positions. Omit `--audit` to include the reconstructed assistant messages and usage.

```sh
python deltaspool.py example-broken.sse --audit
# {"ok":false,"code":"invalid_argument_json","event":2,"start":563,"end":731,"choice":0,"slot":1,"char":18}
```

| Event, zero-based | Raw bytes, end excluded | Synthetic delta | Diagnosis |
| ---: | --- | --- | --- |
| 2 | [563, 731) | `{"index":1,"function":{"arguments":"!"}}` | Slot 1 appends an extra character after a complete object |

The raw span covers the entire event. The `char` field measures a character in the assembled argument string. Keep raw fragments private on real captures. The bundled failure fixture is synthetic.

[Reproduce the SDK comparison](BENCHMARK.md). Deltaspool and the OpenAI Python helper both reconstructed all 290 parallel examples. The fault experiment checks whether a damaged capture can be localized without printing raw arguments.

## Use as a finalization step

```python
from pathlib import Path
from deltaspool import Decoder, InvalidStream, decode

stream = Decoder(choices=1)
with open("example.sse", "rb") as body:
    while chunk := body.read(97):
        stream.feed(chunk)
report = stream.finish()
assert report["choices"][0]["message"]["tool_calls"][1]["id"] == "y"

body = Path("example-broken.sse").read_bytes()
try:
    decode([body])
except InvalidStream as error:
    # Inspect this range locally. It may contain sensitive arguments.
    event = body[error.span.start : error.span.end]
    assert b"!" in event
```

Use the **decompressed HTTP body**. HTTP headers, chunked transport markers and gzip data must already have been removed. `feed` accepts arbitrary byte boundaries including inside a UTF-8 character or CRLF pair. It exposes no early executable call. `finish` closes the decoder even on failure. A failed stream must be retried from a new decoder.

| Field | Meaning |
| --- | --- |
| `event` | Zero-based data event number, excluding keepalive-only blocks |
| `start`, `end` | Half-open offsets into the captured bytes, including the event's blank line |
| `choice`, `slot` | Completion index and parallel tool index within that completion |
| `chars` / `char` | Python Unicode offsets in the assembled argument string, before parsing its JSON |

## Delivery rules

- Each requested choice must finish with `stop` or `tool_calls` as appropriate, then the body must contain a single `[DONE]`. Set `--choices` to the request's `n`. Later data, an unfinished event, conflicting stream IDs, slot gaps or reused call IDs fail validation.
- Function IDs and names are atomic. Argument fragments concatenate in arrival order. Decoded arguments must form a finite JSON object with unique keys. This does not validate a tool schema or grant execution authority.
- For syntax errors, the error position selects the contributing event. End-of-input errors select the last fragment. Ambiguous values such as duplicate keys point to the first call event.
- Exit 0 writes one JSON report. Exit 1 writes only a diagnostic to stderr. Exit 2 means a usage or file error. Audit mode suppresses content, IDs and usage but retains sizes and a digest.
- Defaults cap the body at 64 MiB, a single event at 4 MiB, events at 100,000 and slots at 256 per choice. The decoder buffers the current event plus reconstructed output and fragment metadata. Memory can exceed the raw input size. Use lower limits when appropriate.
- Intended for the [SSE framing](https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation) of client function calls in Chat Completions. Refusal responses, legacy calls, model-specific extensions and the Responses protocol need their own handler. Without sequence numbers a lost fragment that still leaves valid JSON cannot always be detected.

## Background and tests

A provider adapter reused one slot for several tool calls. A separate [early EOF report](https://github.com/openai/openai-python/issues/4063) motivates checking the end of the capture independently. [Read the source context](https://github.com/BerriAI/litellm/issues/33678).

```sh
python -m unittest -v test_deltaspool.py
```

[MIT](LICENSE) · [All tools in this collection](../README.md)
