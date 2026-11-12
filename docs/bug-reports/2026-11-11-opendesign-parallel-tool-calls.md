# OpenDesign gateway reuses the tool_call index for parallel calls

- Date: 2026-11-11
- Report target: the OpenDesign model gateway at `https://amr-link.open-design.ai/v1`
- Client: DeepSeek Harness desktop app with the OpenAI-compatible adapter (`openai-completions`)
- Model: `deepseek-v4.1-flash`
- Impact: the agent run stops in the middle of a task

## Summary

The model sometimes sends two tool calls in one turn. The gateway then sends the stream fragments of both calls under `index: 0`. OpenAI-compatible clients group fragments by index. The two argument strings join into one string with two JSON objects. The JSON parser fails at the start of the second object, and the client stops the run. We saw this four times across three sessions on `deepseek-v4.1-flash`.

## Environment

| Item | Value |
|---|---|
| Endpoint | `https://amr-link.open-design.ai/v1` |
| Protocol | OpenAI Chat Completions with `stream: true` |
| Authentication | Bearer token from `OPENDESIGN_API_KEY`. This report contains no key. |
| Model | `deepseek-v4.1-flash`, `reasoningEffort: medium`, `maxTokens: 131072` |
| Parallel calls | The client does not set `parallel_tool_calls`, so the server default applies. |
| Observation window | 2026-11-10 22:31 to 2026-11-11 09:57, Asia/Shanghai |

## Symptom

The client reports this error:

```
Tool call "read": Unexpected non-whitespace character after JSON at position 116 (line 1 column 117)

Received arguments:
{"file_path": "D:\\project\\quant_1\\.superpowers\\sdd\\2026-11-10-etf-rotation-data-source-providers\\progress.md"}{"file_path": "D:\\project\\quant_1\\.superpowers\\sdd\\2026-11-10-etf-rotation-data-source-providers\\task-2-brief.md"}
```

Both objects are valid JSON. The error position is the end of the first object. The second object starts at that position and never belongs to the first argument.

We recorded four events:

| # | Time | Session | Step | The two calls | Error position |
|---|---|---|---|---|---|
| 1 | 11-10 22:35:28 | session-826525c6 | turn 1, step 20 | read `paths.py` and read `curate.py` | 72 |
| 2 | 11-10 22:44:10 | session-826525c6 | turn 3, step 13 | pwsh ledger update and pwsh brief generation | 498 |
| 3 | 11-11 09:22:43 | session-3009c505 | turn 1, step 3 | pwsh session search and pwsh directory list | 274 |
| 4 | 11-11 09:57:29 | session-3dfbc555 | turn 1, step 27 | read `progress.md` and read `task-2-brief.md` | 116 |

In all four events, the error position equals the length of the first JSON object.

## Raw stream evidence

The client saved this chunk record for event 4. The fields are shortened here.

```
block-start        index=0  blockType=tool-call
tool-call-chunks   index=0  id=call_00_oix50ab3oakpefnsiy6swqsi  name=read
  args:
    ""
    ""
    "{\"file_path\": \"...progress.md\"}"
    ""
    ""
    "{\"file_path\": \"...task-2-brief.md\"}"
finish             reason=error
```

Three points:

1. The stream has one `block-start` and one `index`.
2. The arguments hold two complete JSON objects with two empty fragments between them.
3. The empty fragments are the `id` and `name` header of the second call. One call sends one header. Two headers mean the model asked for two calls.

The other three events show the same shape. The arguments always read as header, header, object one, header, header, object two.

## Expected behavior

The OpenAI specification defines `tool_calls[].index` as the position of the call in the message. Two parallel calls must use `0` and `1`. The index must stay the same in every fragment of that call.

We saw both calls on `index: 0`.

## Client merge logic

The client uses the Pi AI `openai-completions` adapter. This pseudocode shows the merge:

```js
const streamIndex = typeof toolCall.index === "number" ? toolCall.index : undefined;
let block = streamIndex !== undefined ? toolCallBlocksByIndex.get(streamIndex) : undefined;
if (!block && toolCall.id) block = toolCallBlocksById.get(toolCall.id);
block.partialArgs = (block.partialArgs ?? "") + toolCall.function.arguments;
```

This code merges two calls only when they share an index. The client does not change the arguments.

## Frequency

- Many parallel steps work. In the session of event 4, steps 1, 8, 9, 12, 13 and 25 each sent two calls and all succeeded.
- The four failures happened between step 3 and step 27, so the context length is not the cause.
- We saw about 20 to 24 parallel steps and 4 failures, about one in six. The sample is small.

The fault depends on the stream timing, not on a fixed input.

## Reproduction steps

1. Connect an OpenAI-compatible client to `https://amr-link.open-design.ai/v1/chat/completions` and set `stream: true`.
2. Offer one tool and ask the model to call it twice in one turn.
3. Read the SSE lines and record `index`, `id`, `name` and `function.arguments` from each `choices[0].delta.tool_calls[*]` entry.
4. Make sure that no index carries two different ids. Make sure that the joined arguments parse as one JSON object.

This Python 3 script uses only the standard library:

```python
import json, os, urllib.request

url = "https://amr-link.open-design.ai/v1/chat/completions"
body = {
    "model": "deepseek-v4.1-flash",
    "stream": True,
    "messages": [{
        "role": "user",
        "content": "Read a.txt and b.txt. Use two tool calls in this single turn.",
    }],
    "tools": [{
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read one file",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    }],
}
req = urllib.request.Request(
    url,
    data=json.dumps(body).encode(),
    headers={
        "Authorization": "Bearer " + os.environ["OPENDESIGN_API_KEY"],
        "Content-Type": "application/json",
    },
)

seen = []
with urllib.request.urlopen(req) as resp:
    for raw in resp:
        line = raw.decode("utf-8").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        chunk = json.loads(data)
        for tc in chunk.get("choices", [{}])[0].get("delta", {}).get("tool_calls") or []:
            args = (tc.get("function") or {}).get("arguments", "")
            seen.append((tc.get("index"), tc.get("id"), args))
            print(seen[-1])

by_index = {}
for index, tid, _ in seen:
    if tid:
        by_index.setdefault(index, set()).add(tid)
print("index to ids:", {k: len(v) for k, v in by_index.items()})
```

One index with two different ids is a reproduction. A joined argument string fails `json.loads` with `Extra data`.

Run the script 20 times or more. The fault is intermittent.

## Why the gateway is the cause

1. The server generates the `index` field. The model does not send it.
2. Each call sends its own header fragments, so the model asked for two calls.
3. The client groups fragments by index and does not change the arguments.
4. Other parallel calls on the same client and the same model work, so a fixed client bug is not the cause.

## Suggested fix

1. Give each tool call a stable index, starting at 0 and increasing by one.
2. Keep that index in every fragment of the call, across all SSE chunks.
3. If a new `id` arrives on a used index, open a new call and a new index.
4. Add a regression test. Send two interleaved tool calls in chunks and make sure that the client reads two separate calls.

## Verification

Run the script 20 times or more after the fix. Make sure that each index maps to one id. Make sure that each argument string parses as one JSON object.

## Related errors

The same endpoint returned these errors between 11-07 and 11-10:

- `503 {"code":"workspace_billing_scope_unavailable", ...}`. The inner message points to `http://amr-api.nexu.svc.cluster.local`.
- `500 {"code":"internal_error","message":"failed to evaluate membership entitlement"}`.

These errors belong to the account and billing system. They are separate from the stream format problem in this report.

## Evidence files

The session files are local to the client. Each file is `session.v4.jsonl.zstd`. The files contain no key.

| Session | Record |
|---|---|
| `session-826525c6-27ca-4554-b81c-e31c08f63cb7` | attempt records for turn 1 step 20 and turn 3 step 13 |
| `session-3009c505-3604-4d9d-b10f-964b3fb31c33` | attempt record for turn 1 step 3 |
| `session-3dfbc555-5026-49d8-8a98-d09e87b8ab5f` | attempt record for turn 1 step 27, the main example |

Line numbers in this report refer to the uncompressed records. The client is DeepSeek Harness for desktop, nightly channel. We can send the full chunk records or the full session files on request.
