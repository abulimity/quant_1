# 研报全文提取与清单化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把清单里的 27 篇券商研报抓成本地原文，按统一字段提炼成每篇一份 md，再汇总一份横向对照表和一份索引。

**Architecture:** 用 HTTP 直下 PDF（不经过 MCP，避免 25 次全文塞进对话上下文），用已装的 PyMuPDF 抽文字落 `docs/reports/raw/`。提炼交给子 agent，每个子 agent 只读 2 到 3 个 raw txt，写自己那几篇 extract。根 agent 只读 extract，最后生成索引与对照表。整条链路的中间产物都有校验脚本兜底。

**Tech Stack:** Python 3.10、PyMuPDF（`import pymupdf`，venv 已装 1.28.2）、requests、pytest、PowerShell 7。

**Spec:** 无独立 spec。需求来源是本轮对话的澄清结论，加上 `docs/研报筛选清单_v1_20261114.md` 的附录 A、附录 B。

## Global Constraints

- 环境：`.venv\Scripts\python.exe`。跑任何 Python 前 `$env:PYTHONIOENCODING="utf-8"`。
- 中文文档按 `.opencode/skills/zh-plain`：先结论、一句一事、主动语态、不用破折号和分号。
- 不改 `src/`、`tests/` 下任何既有文件。本计划只新增 `scripts/` 脚本与 `docs/reports/` 产物。
- 不回写 `reports/**`。本计划不产生回测 run，基线数字不动。
- `.env` 的 token 不得打印、提交、写日志。
- 抓取只用清单里登记的直链。不联网搜索，不用模型记忆补数字。
- 原文没写的字段写「原文未披露」。读不出的写「原文为图，未能提取」。两者不得混用。
- 每个数值必须带口径标记，形如 `<归属>-<度量>`，用**半角连字符**连接。归属只有 `组合` 和 `超额` 两个值。度量只有这十一个：`年化`、`累计`、`年内`、`最大回撤`、`年化波动`、`夏普`、`卡玛`、`信息比率`、`跟踪误差`、`换手率`、`胜率`。写 `波动率` 不写 `年化波动`、写 `卡玛比率` 不写 `卡玛`、用全角连字符、加空格，都会被校验器拦下。
- 一个 Task 一个 commit。Task 1 结束跑一次全量测试记录基线，Task 8 再跑一次比对。
- 测试必须离线。任何触网用例 monkeypatch `requests.Session.get`。

## Review Focus

提交流程里最容易出错的五类输入。每条都要有对应测试或校验步骤兜住。

1. **图表里的数字。** 净值曲线上的最大回撤、分组柱状图的数值，抽文字抽不到。必须落成「原文为图，未能提取」，不能猜。
2. **组合回撤与超额回撤混淆。** 本轮已经踩过两次。财通 9141008 的 37.77% 是组合回撤，中金 9236938 的 11.08% 是超额回撤。每篇回撤字段必须带口径。
3. **年化、累计、年内三种口径混用。** 华源那篇 44.95% 是年内超额，不是年化。每篇收益字段必须带口径与样本长度。
4. **「原文没写」与「我们没读到」混为一谈。** 前者要写「原文未披露」，后者要写「提取失败，需复核」。这是两种不同的事实。
5. **表格串行。** PDF 表格抽成纯文本会丢分隔，多列表格的数字可能错位。extract 里出现的每个数字都要能指回页码。

## 设计决策

以下八条本轮已定。实现时不要重新讨论，要改先改本文件。

1. **不走 MCP。** 25 篇全文走 MCP 会占掉约 50 万 token 上下文。改成 HTTP 直下 PDF 加本地抽字。两条 PDF 直链已在 2026-11-15 验证可无鉴权下载。
2. **不读图片。** 本轮不做页面渲染与 OCR。图表数字统一标「原文为图，未能提取」，留给后续单独立项。
3. **29 篇去重成 27 篇。** 用户清单里的重复项去掉 6 处，`附录b.2 的 21` 按用户确认归到 9141008，另加 A08。清单见下节。
4. **两篇已提取的重新抓一遍。** A06 与 9141008 已有 `_全文.txt.md`，但格式与 raw txt 不一致。为统一，27 篇全部重抓进 `raw/`，旧文件保留不动。
5. **raw 与 pdf 不入库。** 二者是第三方原文，不提交。`.gitignore` 加两条忽略规则。extract 与索引入库，因为那是我们自己的笔记。
6. **提炼字段固定六层加两节。** 六层是识别、假设、信号、设置、绩效、可移植性。两节是复现判断与提取完整性。模板见 `docs/reports/extracts/_TEMPLATE.md`。
7. **对照表不超过 12 列。** 细节留在各篇 extract 里，表只放横向比得动的字段。
8. **子 agent 每批 2 到 3 篇。** 一篇 raw 约 6 万字符，一个子 agent 一次读 3 篇是 18 万字符，接近单次上下文上限。超过 3 篇会漏字段。

## 清单（27 篇）

`抓` 列标记本轮是否需要新抓。两篇已有全文 md，但按决策 4 仍重抓。

| # | code | ID | 标题（简） | 机构 | 日期 | 策略族 | 抓 |
|---|---|---|---|---|---|---|---|
| 1 | A01 | 8866383 | 大类资产趋势配置：风险平价、信号增强 | 中信证券 | 2025-11-27 | 波动率目标/风险平价 | 是 |
| 2 | A02 | 9235827 | 稳态全天候 FOF | 江海证券 | 2026-11-11 | 波动率目标/风险平价 | 是 |
| 3 | A03 | 9102130 | 时序 CTA 方法论综述 | 华泰证券 | 2026-06-11 | 趋势 | 是 |
| 4 | A05 | 9191435 | 双轮配置行业 ETF 策略 | 招商证券 | 2026-09-16 | 趋势+均值回归 | 是 |
| 5 | A06 | 9236938 | 行业轮动 3.0 三象限分域 | 中金公司 | 2026-11-12 | 轮动 | 是 |
| 6 | A07 | 9228081 | 多维因子驱动的 ETF 轮动 | 方正证券 | 2026-11-04 | 轮动 | 是 |
| 7 | A08 | 9099106 | 基于 60 日均线的极简趋势策略 | 浙商证券 | 2026-04-19 | 趋势 | 是 |
| 8 | A09 | 9198646 | 多风格组合的进阶之道：均线系统 | 国泰海通 | 2026-09-24 | 趋势 | 是 |
| 9 | A11 | 9114068 | 宏观冲击的风险平价模型 | 中金公司 | 2026-06-26 | 波动率目标/风险平价 | 是 |
| 10 | A12 | 8996966 | ETF 资金流反转与持有人结构指数轮动 | 中泰证券 | 2026-03-16 | 轮动 | 是 |
| 11 | A13 | 9182959 | 二维风格择时与跨频率指数轮动 | 东吴证券 | 2026-09-09 | 估值/动量 | 是 |
| 12 | A15 | 9201916 | 均值-方差框架下 ETF 多头组合协方差降噪 | 金融街证券 | 2026-09-29 | 波动率目标/风险平价 | 是 |
| 13 | B03 | 9093517 | 价值与成长：三维市场状态风格轮动 | 华西证券 | 2026-06-03 | 宏观周期/状态 | 是 |
| 14 | B04 | 9151530 | 可转债策略如何穿越周期 | 华福证券 | 2026-08-05 | 宏观周期/状态 | 是 |
| 15 | B05 | 9234115 | 高维宏观周期驱动风格、行业月报 | 华福证券 | 2026-11-09 | 宏观周期/状态 | 是 |
| 16 | B12 | 9050030 | 高维环境下的最优因子择时 | 东方证券 | 2026-04-21 | 工具/方法论 | 是 |
| 17 | B14 | 8924339 | 融入趋势跟踪的风险平价策略 | 华安证券 | 2026-01-22 | 趋势+风险平价 | 是 |
| 18 | B17 | 9235026 | 红利六因子打分与季度缓冲调仓 | 浙商证券 | 2026-10-19 | 估值/动量 | 是 |
| 19 | B18 | 9237280 | TR 技术信号择时的分层检验 | 东吴证券 | 2026-11-13 | 趋势 | 是 |
| 20 | B19 | 9182485 | 基于市场形态的行业轮动策略 | 国泰海通 | 2026-09-08 | 轮动 | 是 |
| 21 | — | 9233334 | AI 行业轮动（量化投资周报） | 华泰证券 | 2026-11-07 | 轮动 | 是 |
| 22 | — | 8964124 | 基于卷积神经网络的指数轮动策略 | 广发证券 | 2026-02-25 | 轮动 | 是 |
| 23 | — | 9141008 | 热点驱动的细分赛道轮动与量化选股 | 财通证券 | 2026-07-23 | 轮动 | 是 |
| 24 | — | 9217229 | 基于强化学习 PPO 的周频风格轮动 | 中金公司 | 2026-10-16 | 估值/动量 | 是 |
| 25 | — | 9098394 | 神经网络 ETF 绝对收益策略月报（2026-05） | 广发证券 | 2026-06-08 | 量化/ETF | 是 |
| 26 | — | 8891587 | 鑫选 ETF 策略 | 华鑫证券 | 2025-12-23 | 量化/ETF | 是 |
| 27 | — | 9198645 | 中证 500 指增模型的状态过滤改进 | 渤海证券 | 2026-09-22 | 量化/指增 | 是 |

## 目录与产物

```
docs/reports/
  manifest.json              27 篇元数据 + 抓取状态，入库
  pdf/{id}.pdf               下载的原始 PDF，忽略
  raw/{id}.txt               PyMuPDF 抽出的纯文本，忽略
  extracts/_TEMPLATE.md      字段模板，入库
  extracts/{id}.md           每篇一份，入库
  extracts/INDEX.md          索引，入库
  strategy-comparison.md     横向对照表，入库
scripts/
  fetch_report_pdfs.py       下载 + 抽字 + 更新 manifest
  check_report_extracts.py   校验 extract 完整性
tests/
  test_fetch_report_pdfs.py
  test_check_report_extracts.py
```

extract 文件名统一用 `{id}.md`。清单第 21 到 27 条没有 code，若按 code 命名会分叉。code 只作索引里的标签。

## extract 字段模板

八节固定顺序。缺一节校验脚本就报错。

```markdown
# {code} {标题}

## 0 识别
| 项 | 值 |
|---|---|
| 机构 | |
| 分析师 | |
| 发布日期 | |
| 页数 | |
| 报告ID | |
| 策略族 | |
| 原始PDF | docs/reports/pdf/{id}.pdf |

## 1 投资假设
一句话。它赌的是什么。

## 2 信号构造
| 信号 | 定义 | 窗口 | 数据来源 | 需未来数据 | 备注 |
|---|---|---|---|---|---|

因子总数：待补。其中计入风控层的：待补。

## 3 回测设置
| 项 | 值 |
|---|---|
| 样本期 | |
| 样本内外划分 | |
| 调仓频率 | |
| 持仓数量 | |
| 权重方式 | |
| 成本假设 | |
| 基准 | |
| 其他约定 | |

## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|

口径取值形如 `<归属>-<度量>`，半角连字符。归属只填 `组合` 或 `超额`。度量只填这十一个：`年化`、`累计`、`年内`、`最大回撤`、`年化波动`、`夏普`、`卡玛`、`信息比率`、`跟踪误差`、`换手率`、`胜率`。
出处写页码或表号。图表数字写「原文为图，未能提取」。

## 5 可移植性与风险
- A 股 ETF 可映射性：
- 数据可得性：
- 原文自认风险：
- 审计补充风险：
- 置信度：高 / 中 / 低

## 6 复现判断
能否在 bt 框架复现：能 / 改造成能 / 不能。
理由一句。

## 7 提取完整性
- 来自正文：
- 来自图表（未提取）：
- 原文未披露：
```

---

### Task 1: 清单落盘与抓取探针

**Files:**
- Create: `docs/reports/manifest.json`
- Modify: `.gitignore`
- Create: `docs/reports/raw/.gitkeep`

**Interfaces:**
- Produces: `manifest.json`，结构见下。Task 2 的脚本读它，Task 3 回写状态。

- [ ] **Step 1: 记录测试基线**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest tests -q`
Expected: 记下末尾的 passed 数，后续任务不得低于它。

- [ ] **Step 2: 写 manifest.json**

27 条，字段如下。`url` 用本轮已登记的直链，`fetch_status` 初值 `pending`。

```json
{
  "version": 1,
  "generated": "2026-11-18",
  "source_doc": "docs/研报筛选清单_v1_20261114.md",
  "reports": [
    {
      "id": "8866383",
      "code": "A01",
      "title": "大类资产趋势配置策略：风险平价、信号增强",
      "org": "中信证券",
      "date": "2025-11-27",
      "family": "波动率目标/风险平价",
      "url": "https://www.huijuzx.com/weixinpt/uploads/info/2/23bb23dd-d24b-41e4-4952-984be171589b/2025/11/27/资产配置大类资产趋势配置策略风险平价信号增强251127.pdf",
      "pdf_path": "docs/reports/pdf/8866383.pdf",
      "raw_path": "docs/reports/raw/8866383.txt",
      "extract_path": "docs/reports/extracts/8866383.md",
      "fetch_status": "pending",
      "http_status": null,
      "bytes": null,
      "pages": null,
      "chars": null,
      "sha256": null,
      "error": null
    }
  ]
}
```

- [ ] **Step 3: 加忽略规则**

在 `.gitignore` 的「Heavy / derived data」段后追加三行。注意 `docs/reports/` 不在既有 `reports/` 规则覆盖范围内。

```
# 研报原文与抽取文本（第三方内容，不入库）
/docs/reports/pdf/
/docs/reports/raw/
/docs/reports/*.pdf
```

- [ ] **Step 4: 建空目录占位**

```powershell
New-Item -ItemType Directory -Force -Path "docs/reports/pdf","docs/reports/raw","docs/reports/extracts" | Out-Null
New-Item -ItemType File -Force -Path "docs/reports/raw/.gitkeep" | Out-Null
```

- [ ] **Step 5: 探针下载一篇未抓过的**

用清单里的 A08（9099106，6 页，体积小）验证直链可无鉴权下载，并验证 PyMuPDF 能抽出中文。

```powershell
$env:PYTHONIOENCODING="utf-8"
.venv\Scripts\python.exe -c "
import requests, pymupdf, json, hashlib
m = json.load(open('docs/reports/manifest.json', encoding='utf-8'))
r = [x for x in m['reports'] if x['id']=='9099106'][0]
resp = requests.get(r['url'], timeout=120)
print('http', resp.status_code, 'bytes', len(resp.content))
open(r['pdf_path'],'wb').write(resp.content)
doc = pymupdf.open(r['pdf_path'])
text = '\n'.join(p.get_text() for p in doc)
open(r['raw_path'],'w',encoding='utf-8').write(text)
print('pages', doc.page_count, 'chars', len(text))
print('head', text[:200].replace(chr(10),' '))
"
```

Expected: `http 200`，`pages 6` 左右，`chars` 大于 5000，head 里能看到中文标题。
若 `chars` 小于 1000，说明是扫描版，停下汇报，不要继续批处理。

- [ ] **Step 6: 提交**

```powershell
git add .gitignore docs/reports/manifest.json docs/reports/raw/.gitkeep
git commit -m "docs(reports): add extract manifest and ignore rules for third-party sources"
```

---

### Task 2: 抓取脚本

**Files:**
- Create: `scripts/fetch_report_pdfs.py`
- Test: `tests/test_fetch_report_pdfs.py`

**Interfaces:**
- Consumes: `manifest.json` 的 `reports[].url`、`pdf_path`、`raw_path`。
- Produces:
  - `fetch_one(report: dict, session, root: Path) -> dict`，返回更新后的 report 字典，写 `fetch_status`、`http_status`、`bytes`、`pages`、`chars`、`sha256`、`error`。
  - `fetch_all(root: Path, manifest: dict | None = None, session=None, only: list[str] | None = None, skip_existing: bool = False, retries: int = 2) -> dict`，返回更新后的 manifest。不传 `manifest` 时从 `root/docs/reports/manifest.json` 读。
  - `_extract_text(path: str | Path) -> tuple[str, int]`，返回 `(正文, 页数)`，测试里 monkeypatch。
  - CLI：`--only ID [ID ...]`、`--retries N`、`--timeout 120`、`--skip-existing`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_fetch_report_pdfs.py
import json
from pathlib import Path
import pytest
from scripts.fetch_report_pdfs import fetch_one, fetch_all


class FakeResp:
    def __init__(self, status, content):
        self.status_code = status
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        return self.mapping[url]


def _report(tmp_path, rid, url, content):
    pdf = tmp_path / "pdf" / f"{rid}.pdf"
    raw = tmp_path / "raw" / f"{rid}.txt"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    raw.parent.mkdir(parents=True, exist_ok=True)
    return {
        "id": rid, "code": "T", "title": "t", "org": "o", "date": "2026-01-01",
        "family": "f", "url": url,
        "pdf_path": str(pdf), "raw_path": str(raw), "extract_path": str(tmp_path / "e.md"),
        "fetch_status": "pending", "http_status": None, "bytes": None,
        "pages": None, "chars": None, "sha256": None, "error": None,
    }


def test_fetch_one_marks_ok_and_writes_files(tmp_path, monkeypatch):
    content = b"%PDF-1.7 fake"
    monkeypatch.setattr("scripts.fetch_report_pdfs._extract_text",
                        lambda path: ("中文正文" * 200, 3))
    rep = _report(tmp_path, "111", "http://x/1.pdf", content)
    out = fetch_one(rep, FakeSession({"http://x/1.pdf": FakeResp(200, content)}), tmp_path)
    assert out["fetch_status"] == "ok"
    assert out["bytes"] == len(content)
    assert out["pages"] == 3
    assert out["chars"] == 800
    assert out["sha256"]
    assert Path(out["pdf_path"]).exists()


def test_fetch_one_marks_http_error(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.fetch_report_pdfs._extract_text", lambda path: ("", 0))
    rep = _report(tmp_path, "222", "http://x/2.pdf", b"")
    out = fetch_one(rep, FakeSession({"http://x/2.pdf": FakeResp(404, b"")}), tmp_path)
    assert out["fetch_status"] == "error"
    assert "404" in out["error"]


def test_fetch_one_marks_scanned_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.fetch_report_pdfs._extract_text", lambda path: ("", 30))
    rep = _report(tmp_path, "333", "http://x/3.pdf", b"%PDF-1.7")
    out = fetch_one(rep, FakeSession({"http://x/3.pdf": FakeResp(200, b"%PDF-1.7")}), tmp_path)
    assert out["fetch_status"] == "scanned"
    assert out["pages"] == 30
    assert out["chars"] == 0


def test_fetch_all_respects_only_and_skip_existing(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.fetch_report_pdfs._extract_text", lambda path: ("x" * 100, 1))
    a = _report(tmp_path, "aaa", "http://x/a.pdf", b"%PDF-1.7")
    b = _report(tmp_path, "bbb", "http://x/b.pdf", b"%PDF-1.7")
    b["fetch_status"] = "ok"
    manifest = {"version": 1, "reports": [a, b]}
    sess = FakeSession({"http://x/a.pdf": FakeResp(200, b"%PDF-1.7"),
                        "http://x/b.pdf": FakeResp(200, b"%PDF-1.7")})
    out = fetch_all(tmp_path, manifest=manifest, session=sess, only=["aaa"], skip_existing=True)
    assert [r["id"] for r in out["reports"]] == ["aaa", "bbb"]
    assert out["reports"][0]["fetch_status"] == "ok"
    assert out["reports"][1]["fetch_status"] == "ok"
    assert sess.calls == ["http://x/a.pdf"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest tests/test_fetch_report_pdfs.py -q`
Expected: `ModuleNotFoundError: No module named 'scripts.fetch_report_pdfs'`

- [ ] **Step 3: 实现脚本**

关键行为：状态三态 `ok` / `scanned` / `error`，`chars < 1000` 判 `scanned`。重试只覆盖网络异常与 5xx，4xx 直接失败不重试。已存在且 `fetch_status == "ok"` 的篇目在 `skip_existing` 下跳过。

- [ ] **Step 4: 跑测试确认通过**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest tests/test_fetch_report_pdfs.py -q`
Expected: `4 passed`

- [ ] **Step 5: 提交**

```powershell
git add scripts/fetch_report_pdfs.py tests/test_fetch_report_pdfs.py
git commit -m "feat(reports): add PDF fetch and text extraction script"
```

---

### Task 3: 执行抓取 27 篇

**Files:**
- Modify: `docs/reports/manifest.json`（脚本回写状态）
- Create: `docs/reports/pdf/*.pdf`、`docs/reports/raw/*.txt`（忽略）

- [ ] **Step 1: 全量抓取**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe scripts\fetch_report_pdfs.py --skip-existing`
Expected: 末尾打印 `ok=N scanned=M error=K`，N 加 M 加 K 等于 27。

- [ ] **Step 2: 检查状态分布**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -c "
import json, collections
m = json.load(open('docs/reports/manifest.json', encoding='utf-8'))
c = collections.Counter(r['fetch_status'] for r in m['reports'])
print(dict(c))
for r in m['reports']:
    if r['fetch_status'] != 'ok':
        print(r['id'], r['fetch_status'], r['pages'], r['chars'], r['error'])
"`
Expected: `{'ok': 27}`。若有 `scanned` 或 `error`，逐条汇报，不要静默跳过。

- [ ] **Step 3: 抽检三篇 chars 是否合理**

Run: 对 9099106（6 页）、9236938（29 页）、9141008（32 页）打印 `chars/pages` 比值。
Expected: 每页 800 到 3000 字符。低于 300 说明该篇大部分是图，需在 extract 的「提取完整性」里注明。

- [ ] **Step 4: 提交 manifest 状态**

```powershell
git add docs/reports/manifest.json
git commit -m "chore(reports): record fetch status for 27 source reports"
```

---

### Task 4: extract 校验脚本

**Files:**
- Create: `scripts/check_report_extracts.py`
- Test: `tests/test_check_report_extracts.py`

**Interfaces:**
- Consumes: `manifest.json` 的 `reports[].extract_path`。
- Produces:
  - `check_file(path: Path) -> list[str]`，返回问题列表，空列表表示通过。
  - `check_all(root: Path) -> dict[str, list[str]]`，键是 id。
  - CLI：`--strict`（任何问题都以退出码 1 结束）。

校验规则，全部要测：
1. 八个二级标题 `## 0 识别` 到 `## 7 提取完整性` 齐全且顺序正确。
2. 「## 4 绩效」表里每行的口径列必须符合 `<归属>-<度量>` 两段式，归属与度量都在闭集内。合法值如 `组合-年化`、`超额-最大回撤`、`组合-换手率`。
3. 「## 6 复现判断」必须是「能」「改造成能」「不能」三者之一。
4. 「## 5 可移植性与风险」的置信度必须是「高」「中」「低」之一。
5. 全文不得出现 `TODO`、`TBD`、`待补`。
6. 全文不得出现裸的「未披露」而不带「原文」二字（防混淆，见 Review Focus 第 4 条）。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_check_report_extracts.py
from pathlib import Path
from scripts.check_report_extracts import check_file

GOOD = """# A01 标题

## 0 识别
| 项 | 值 |
|---|---|
| 机构 | 中信证券 |

## 1 投资假设
一句话。

## 2 信号构造
| 信号 | 定义 | 窗口 | 数据来源 | 需未来数据 | 备注 |
|---|---|---|---|---|---|
| t | d | 120d | Wind | 否 | - |

## 3 回测设置
| 项 | 值 |
|---|---|
| 样本期 | 2012-2025 |

## 4 绩效
| 指标 | 数值 | 口径 | 出处 |
|---|---|---|---|
| 年化 | 8.97% | 组合-年化 | p3 |

## 5 可移植性与风险
- A 股 ETF 可映射性：可
- 数据可得性：Wind
- 原文自认风险：无
- 审计补充风险：无
- 置信度：中

## 6 复现判断
能否在 bt 框架复现：改造成能。
理由：需补指数数据。

## 7 提取完整性
- 来自正文：全部
- 来自图表（未提取）：无
- 原文未披露：换手率
"""


def _write(tmp_path, text):
    p = tmp_path / "x.md"
    p.write_text(text, encoding="utf-8")
    return p


def test_good_file_passes(tmp_path):
    assert check_file(_write(tmp_path, GOOD)) == []


def test_missing_section_reported(tmp_path):
    bad = GOOD.replace("## 6 复现判断", "## 6 别的")
    problems = check_file(_write(tmp_path, bad))
    assert any("6 复现判断" in p for p in problems)


def test_bad_caliber_reported(tmp_path):
    bad = GOOD.replace("| 8.97% | 组合-年化 |", "| 8.97% | 年化 |")
    assert any("口径" in p for p in check_file(_write(tmp_path, bad)))


def test_todo_reported(tmp_path):
    bad = GOOD.replace("一句话。", "TODO")
    assert any("TODO" in p for p in check_file(_write(tmp_path, bad)))


def test_bare_weipilu_reported(tmp_path):
    bad = GOOD.replace("原文未披露：换手率", "未披露：换手率")
    assert any("原文" in p for p in check_file(_write(tmp_path, bad)))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest tests/test_check_report_extracts.py -q`
Expected: `ModuleNotFoundError`

- [ ] **Step 3: 实现校验脚本**

解析用逐行扫描，不引 markdown 库。标题顺序用固定列表比对索引。

- [ ] **Step 4: 跑测试确认通过**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest tests/test_check_report_extracts.py -q`
Expected: `5 passed`

- [ ] **Step 5: 提交**

```powershell
git add scripts/check_report_extracts.py tests/test_check_report_extracts.py
git commit -m "feat(reports): add extract completeness checker"
```

---

### Task 5: 模板与样板篇

**Files:**
- Create: `docs/reports/extracts/_TEMPLATE.md`
- Create: `docs/reports/extracts/8866383.md`（A01）

- [ ] **Step 1: 落模板**

把「extract 字段模板」一节的内容写成 `_TEMPLATE.md`，占位符留空。

- [ ] **Step 2: 读 raw 并写 A01**

读 `docs/reports/raw/8866383.txt`（约 2 万字符）。按模板填满八节。
已知的真值用于自检：年化 8.97%、年化波动 4.85%、最大回撤 -8.26%、夏普 1.85、卡玛 1.09、2012-01 至 2025-10、目标波动 5%。

- [ ] **Step 3: 校验样板**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe scripts\check_report_extracts.py --strict`
Expected: 无输出，退出码 0。

- [ ] **Step 4: 人工比对三处**

打开 raw，核对年化、最大回撤、样本期三个数字与 extract 一致。不一致就改 extract。

- [ ] **Step 5: 提交**

```powershell
git add docs/reports/extracts/_TEMPLATE.md docs/reports/extracts/8866383.md
git commit -m "docs(reports): add extract template and A01 sample"
```

---

### Task 6: 批量提炼剩余 26 篇

**Files:**
- Create: `docs/reports/extracts/{id}.md` × 26

**Interfaces:**
- Consumes: `docs/reports/raw/{id}.txt`、`docs/reports/extracts/_TEMPLATE.md`、`docs/reports/extracts/8866383.md`（作为格式范例）。
- Produces: 26 个 extract 文件。

分 9 批，每批 3 篇。顺序按清单，先小页数后大页数，方便早发现问题。

| 批 | 篇目 |
|---|---|
| 1 | 9099106, 8891587, 9182485 |
| 2 | 9093517, 9050030, 8996966 |
| 3 | 8924339, 9228081, 9198646 |
| 4 | 9191435, 8964124, 9233334 |
| 5 | 9182959, 9201916, 9098394 |
| 6 | 9114068, 9198645, 9102130 |
| 7 | 9151530, 9235026, 9237280 |
| 8 | 9217229, 9234115, 9235827 |
| 9 | 9236938, 9141008 |

- [ ] **Step 1: 派第 1 批**

一个子 agent 一条指令，内容固定四段：
1. 读 `docs/reports/extracts/_TEMPLATE.md` 与 `docs/reports/extracts/8866383.md` 学格式。
2. 读指定的 3 个 `docs/reports/raw/{id}.txt`。
3. 每个 raw 写对应的 `docs/reports/extracts/{id}.md`，八节填满。
4. 只回一行：`done id1 id2 id3`，不要回正文。

指令里必须重申四条硬规则：原文没写写「原文未披露」。图表数字写「原文为图，未能提取」。每个数值带口径，形如 `组合-年化`，半角连字符，归属与度量都照模板的字面值，不做同义改写。原文为 2 页摘要版这类缺内容的篇目，第七节必须写明「原文为摘要版」。

- [ ] **Step 2: 每批结束后跑校验**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe scripts\check_report_extracts.py`
Expected: 打印该批三个 id 全部通过。有问题的派回同一个子 agent 修，不要新起。

- [ ] **Step 3: 重复 8 次**

每批完成校验后立刻进入下一批。不要等所有批一起校验。

- [ ] **Step 4: 全量校验**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe scripts\check_report_extracts.py --strict`
Expected: 27 篇全部通过。

- [ ] **Step 5: 分批提交**

每两批一个 commit，避免单次提交过大。

```powershell
git add docs/reports/extracts/*.md
git commit -m "docs(reports): add extracts for batch 1-2"
```

---

### Task 7: 索引与横向对照表

**Files:**
- Create: `docs/reports/extracts/INDEX.md`
- Create: `docs/reports/strategy-comparison.md`

**Interfaces:**
- Consumes: 27 个 extract 的第 0 节、第 4 节、第 6 节。
- Produces: 两份汇总文档。

- [ ] **Step 1: 写 INDEX.md**

27 行。列固定 8 个：ID、code、标题、机构、日期、策略族、提取状态、链接。
按清单顺序排，不按机构也不按收益。

- [ ] **Step 2: 写横向对照表**

列固定 11 个，不超过 12。只放横向比得动的字段。

| ID | 机构 | 策略族 | 样本期 | 频率 | 标的 | 因子数 | 年化 | 最大回撤 | 成本口径 | 复现性 |

规则三条：
1. 年化与回撤必须带口径后缀，写法与 extract 第四节一致，例如 `20.62%（超额-年化）`、`37.77%（组合-最大回撤）`。不要用 `<归属>-<度量>` 之外的形式。
2. 成本口径只填「计入」「未计入」「未明示」三值。
3. 复现性只填「能」「改造成能」「不能」三值。

- [ ] **Step 3: 交叉核对**

抽 3 篇（8866383、9236938、9141008），把对照表的年化、回撤与对应 extract 第 4 节比对。不一致就改。

- [ ] **Step 4: 提交**

```powershell
git add docs/reports/extracts/INDEX.md docs/reports/strategy-comparison.md
git commit -m "docs(reports): add index and cross-report comparison table"
```

---

### Task 8: 终检

- [ ] **Step 1: 全量校验**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe scripts\check_report_extracts.py --strict`
Expected: 退出码 0。

- [ ] **Step 2: 跑全量测试**

Run: `$env:PYTHONIOENCODING="utf-8"; .venv\Scripts\python.exe -m pytest tests -q`
Expected: passed 数不低于 Task 1 Step 1 记下的基线加 9。

- [ ] **Step 3: 检查忽略规则生效**

Run: `git -c core.quotepath=false status --short`
Expected: 不出现在 `docs/reports/pdf/`、`docs/reports/raw/`。若出现，改 `.gitignore`。

- [ ] **Step 4: 数字抽检**

随机抽 3 篇，各挑 1 个数字，回到 raw 里 grep 一次。三处全部对得上才继续。

- [ ] **Step 5: 记录已知缺口**

在 `docs/reports/strategy-comparison.md` 末尾加一节「已知提取缺口」，列出：
- 哪些篇的最大回撤只在图里（未能提取）
- 哪些篇的换手率原文未披露
- 哪些篇的成本口径未明示

- [ ] **Step 6: 提交**

```powershell
git add docs/reports/strategy-comparison.md
git commit -m "docs(reports): record known extraction gaps"
```

---

## 验收条件

1. `docs/reports/manifest.json` 里 27 条全部 `fetch_status == "ok"`，或有明确记录的 `scanned` 与理由。
2. `docs/reports/extracts/` 下有 27 个 `{id}.md`，加一个 `_TEMPLATE.md`，加一个 `INDEX.md`。
3. `scripts/check_report_extracts.py --strict` 退出码 0。
4. `pytest tests -q` 全绿，通过数至少为基线加 9。
5. `docs/reports/strategy-comparison.md` 存在，列数不超过 12，含「已知提取缺口」一节。
6. `git status` 里看不到 pdf 与 raw。

## 刻意不做的事

- 不读图表里的数字。本轮只做文字提取。
- 不重算任何回测。extract 只记录原文的数字，不做二次计算。
- 不评价策略好坏。可移植性与风险一栏只写事实，不写推荐。
- 不改 `src/` 与既有测试。
- 不把 raw 与 pdf 提交入库。

## 已知风险

1. **直链可能失效。** 27 条 URL 来自 2026-11-14 到 11-15 的检索结果，距今三天。若 4xx，回 MCP 用 `search_research_reports` 按标题重查拿新链，不改 manifest 之外的东西。
2. **表格串行。** PyMuPDF 对无框线表格会输出成连续文本，多列数字可能错位。Task 5 与 Task 8 的人工比对就是为这个设的。
3. **子 agent 上下文。** 单篇 raw 约 6 万字符，3 篇接近 18 万。若发现 extract 漏字段，降到每批 2 篇。
4. **口径混淆复发。** 校验脚本只查枚举值，查不出「把超额写成组合」。最后的防线是 Task 7 Step 3 与 Task 8 Step 4 的人工抽检。
