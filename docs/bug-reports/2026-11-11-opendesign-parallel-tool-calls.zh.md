# OpenDesign 网关并行工具调用复用 index，客户端解析必然失败

- 日期：2026-11-11
- 报告对象：OpenDesign 模型网关 `https://amr-link.open-design.ai/v1`
- 客户端：DeepSeek Harness 桌面版，OpenAI 兼容适配器（`openai-completions`）
- 模型：`deepseek-v4.1-flash`
- 影响：agent 回合强制终止，无自动恢复

## Abstract (English)

When the model issues two tool calls in one turn, the gateway streams both calls' argument deltas under `index: 0`. OpenAI-compatible clients merge deltas by index, so the two argument strings concatenate into one invalid JSON payload, and the turn aborts with a parse error. We observed this four times across three sessions on `deepseek-v4.1-flash`. Per-call `index` values must stay unique and stable (0, 1, ...) for the whole message.

## 一句话

一个回合里模型请求两个工具调用时，网关把两个调用的流式增量都放在 `index=0` 下发送。客户端按 `index` 归并，两个 `arguments` 拼成一个字符串，JSON 解析在第二个对象开头失败，整个回合中止。

## 环境

| 项 | 值 |
|---|---|
| 端点 | `https://amr-link.open-design.ai/v1` |
| 协议 | OpenAI Chat Completions，`stream: true` |
| 鉴权 | Bearer，密钥通过 `OPENDESIGN_API_KEY` 注入，本报告不含密钥 |
| 模型 | `deepseek-v4.1-flash`，`reasoningEffort: medium`，`maxTokens: 131072` |
| 并发设置 | 未显式设置 `parallel_tool_calls`，即走 OpenAI 默认允许并行 |
| 观测时间 | 2026-11-10 22:31 至 2026-11-11 09:57，Asia/Shanghai |

## 现象

客户端报错原文：

```
Tool call "read": Unexpected non-whitespace character after JSON at position 116 (line 1 column 117)

Received arguments:
{"file_path": "D:\\project\\quant_1\\.superpowers\\sdd\\2026-11-10-etf-rotation-data-source-providers\\progress.md"}{"file_path": "D:\\project\\quant_1\\.superpowers\\sdd\\2026-11-10-etf-rotation-data-source-providers\\task-2-brief.md"}
```

两个对象各自都是合法 JSON。报错位置正好是第一个对象的结尾。客户端把拼接后的字符串交给 `JSON.parse`，在第二个 `{` 处失败。

四次记录：

| # | 时间 | 会话 | 步 | 两个调用的目标 | 失败位置 |
|---|---|---|---|---|---|
| 1 | 11-10 22:35:28 | session-826525c6 | 回合 1 第 20 步 | read `paths.py` + read `curate.py` | 72 |
| 2 | 11-10 22:44:10 | session-826525c6 | 回合 3 第 13 步 | pwsh 跑测试并记账 + pwsh 生成 brief | 498 |
| 3 | 11-11 09:22:43 | session-3009c505 | 回合 1 第 3 步 | pwsh 查会话文件 + pwsh 列目录 | 274 |
| 4 | 11-11 09:57:29 | session-3dfbc555 | 回合 1 第 27 步 | read `progress.md` + read `task-2-brief.md` | 116 |

每个"失败位置"都等于第一个 JSON 对象的长度，说明第二个对象从来不是第一个参数的一部分。

## 原始流证据

客户端保存的 chunk 记录（第 4 次，字段已截断）：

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

三个关键点：

1. 整条流只有一个 `block-start`，只有一个 `index`。
2. `args` 里有两个完整 JSON 对象，中间夹两个空片段。
3. 空片段对应第二个调用的 `id` 和 `name` 头部增量。一个调用只有一组头部增量，两组头部说明上游确实发起了两个调用。

同型记录在另外三次里完全一致，`args` 都是"头部、头部、对象一、头部、头部、对象二"的形状。

## 期望与实际

OpenAI 规范里，`tool_calls[].index` 是消息内的调用序号。两个并行调用应该分别是 `0` 和 `1`，并在该调用的所有后续增量里保持不变。

实际观测到的是两个调用共用 `index=0`。客户端按 `index` 找目标块，第二个调用就落进了第一个块，参数被追加。

客户端的归并逻辑（Pi AI 的 `openai-completions` 实现，伪代码）：

```js
const streamIndex = typeof toolCall.index === "number" ? toolCall.index : undefined;
let block = streamIndex !== undefined ? toolCallBlocksByIndex.get(streamIndex) : undefined;
if (!block && toolCall.id) block = toolCallBlocksById.get(toolCall.id);
...
block.partialArgs = (block.partialArgs ?? "") + toolCall.function.arguments;
```

只要 `index` 不重复，这段代码不会合并。客户端不改写参数，也不该改写。

## 偶发特征

- 同期成功的并行调用很多。例如第 4 次所在会话里，第 1、8、9、12、13、25 步各发了两个调用，全部正常。
- 失败出现在第 3 步到第 27 步之间，与上下文长度无关。
- 观测到的并行调用步骤约 20 到 24 个，失败 4 次，约六分之一。样本小，但足以说明不是必现。

这说明问题与 SSE 分块和时序有关，不是固定输入必错。

## 复现步骤

1. 用任意 OpenAI 兼容客户端连 `https://amr-link.open-design.ai/v1/chat/completions`，开启 `stream`。
2. 只提供一个工具，提示模型在一回合里调用两次。
3. 逐行解析 SSE，记录每个 `choices[0].delta.tool_calls[*]` 的 `index`、`id`、`name`、`function.arguments`。
4. 检查是否出现同一个 `index` 下两组不同 `id` 的增量，以及拼接后的参数是否是两个 JSON 首尾相接。

参考脚本（Python 3，仅标准库）：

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
print("index -> ids:", {k: len(v) for k, v in by_index.items()})
```

判定标准：同一个 `index` 出现两个以上不同 `id` 即为复现。拼接后的 `arguments` 用 `json.loads` 解析会在第二个对象处失败，错误信息是 `Extra data`。

建议连跑 20 次以上，因为问题是间歇的。

## 为什么判断在网关

1. `index` 是服务端生成的字段，模型不产生它。
2. 两次调用各带自己的头部增量，说明模型侧确实请求了两个调用。
3. 客户端只按 `index` 归并，不改写参数。
4. 同期同客户端、同模型的其他并行调用正常，排除了客户端固定逻辑错误的可能。

## 建议修复

1. 网关为每个工具调用分配稳定的 `index`，从 0 递增，跨 SSE 分块保持不变。
2. 如果同一 `index` 下出现新的 `id`，应当视为新调用，另开一个 `index`。
3. 增加回归测试：把两个工具调用的增量交错按块发送，断言客户端能解出两个独立调用。
4. 在网关日志里记录每个 response 内 `(index, id)` 的对应关系，便于定位。

## 验证方法

修复后重复上面的脚本 20 次以上。要求每个 `index` 只对应一个 `id`，每个调用拼接后的 `arguments` 是单个合法 JSON。

## 附：同一通道的其他错误

同一通道在 11-07 到 11-10 期间还返回过：

- `503 {"code":"workspace_billing_scope_unavailable", ...}`，内层错误指向 `http://amr-api.nexu.svc.cluster.local`。
- `500 {"code":"internal_error","message":"failed to evaluate membership entitlement"}`。

这两类属于账号和计费侧，与本报告的流式格式问题不同，一并提供作参考。

## 附：证据位置

原始会话文件（客户端本地，`session.v4.jsonl.zstd`，已脱敏，不含密钥）：

| 会话 | 记录 |
|---|---|
| `session-826525c6-27ca-4554-b81c-e31c08f63cb7` | 回合 1 第 20 步、回合 3 第 13 步的 attempt 记录 |
| `session-3009c505-3604-4d9d-b10f-964b3fb31c33` | 回合 1 第 3 步的 attempt 记录 |
| `session-3dfbc555-5026-49d8-8a98-d09e87b8ab5f` | 回合 1 第 27 步的 attempt 记录（本文主例） |

行号以解压后的记录为准，客户端版本为 DeepSeek Harness 桌面版（nightly 渠道）。需要原始 chunk 全文或完整会话可另行提供。
