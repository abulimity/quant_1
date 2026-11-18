"""抓取研报 PDF、抽取正文文本、回写 manifest 状态。

纪律：
- 状态三态。`ok` 表示下载成功且 `chars >= MIN_CHARS_OK`。`scanned` 表示下载成功但
  非空白字符太少，PDF 大概是纯图片。`error` 表示下载、校验或解析失败。
- 重试只覆盖网络异常与 HTTP 5xx。4xx 不重试，404 不会自愈。
- `sha256` 是下载到的 PDF 原始字节的 hex 摘要。
- 响应体必须以 `%PDF` 开头，或 Content-Type 含 `application/pdf`。拦截页不允许当正文。
- 写 PDF 与 raw 文本前先建父目录。真实 clone 里 `docs/reports/pdf/` 不存在。
- PDF 先落 `.part`，解析成功后才 `replace` 到正式路径。解析失败不动上一份好文件。
- manifest 落盘格式固定 `json.dump(..., ensure_ascii=False, indent=1)` 并补一个结尾换行。
  这样 Task 3 回写只改 status 字段，不会 547 行全量 churn，也不会转义中文标题。

用法：
    .venv\\Scripts\\python.exe scripts\\fetch_report_pdfs.py --only 8866383 --retries 2
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

MIN_CHARS_OK = 1000  # Task 3 的调节点：真跑后若正常报告被误判 scanned，改这里
RETRY_SLEEP_SECONDS = 2.0
DEFAULT_TIMEOUT = 120
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

# 每次抓取前必须清空的字段。否则上一轮的成功值会残留成 "已知" 值。
VOLATILE_FIELDS = ("http_status", "bytes", "pages", "chars", "sha256", "error", "extract_note")


def _extract_text(path: str | Path) -> tuple[str, int]:
    """返回 `(正文, 页数)`。PDF 解析失败时抛异常，由调用方归到 error。"""
    import pymupdf  # 延迟导入，测试里 monkeypatch 掉

    doc = pymupdf.open(str(path))
    try:
        chunks = [page.get_text() for page in doc]
        return "\n".join(chunks), doc.page_count
    finally:
        doc.close()


def _count_nonws(text: str | None) -> int:
    """统计非空白字符数。扫描件抽出来是 0 附近，不会被页间换行凑出假字数。"""
    return sum(1 for ch in (text or "") if not ch.isspace())


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _resolve(root: Path, value: str | Path) -> Path:
    """manifest 里存仓库相对路径，测试里存绝对路径，两种都接。"""
    path = Path(value)
    return path if path.is_absolute() else Path(root) / path


def _part_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.part-{os.getpid()}-{uuid.uuid4().hex[:8]}")


def _stage_bytes(path: Path, content: bytes) -> Path:
    """把内容写进同目录临时文件并返回它的路径。调用方负责 replace 或清理。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _part_path(path)
    tmp.write_bytes(content)
    return tmp


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _part_path(path)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _write_manifest(root: Path, manifest: dict) -> Path:
    """固定 manifest 落盘格式，并原子替换，避免中途崩掉毁掉整批状态。"""
    path = Path(root) / "docs" / "reports" / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _part_path(path)
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def _is_pdf_response(resp: Any, content: bytes) -> bool:
    """magic 优先，Content-Type 兜底。200 的拦截页两个都不满足。"""
    if content[:4] == b"%PDF":
        return True
    headers = getattr(resp, "headers", None) or {}
    try:
        ctype = str(headers.get("Content-Type", "") or "").lower()
    except Exception:
        ctype = ""
    return "application/pdf" in ctype


def _should_retry(status: int | None) -> bool:
    return status is None or 500 <= status < 600


def fetch_one(
    report: dict,
    session: Any,
    root: Path,
    retries: int = 2,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """下载单篇 PDF，抽正文，返回更新后的 report 字典。不修改入参。"""
    out = dict(report)
    for field in VOLATILE_FIELDS:
        out[field] = None

    url = out.get("url")
    if not url:
        out["fetch_status"] = "error"
        out["error"] = "manifest 缺 url"
        return out

    resp = None
    status: int | None = None
    last_error: str = ""
    for attempt in range(retries + 1):
        try:
            resp = session.get(url, timeout=timeout)
            status = int(resp.status_code)
        except Exception as exc:  # 网络异常：可重试
            last_error = f"{type(exc).__name__}: {exc}"
            resp, status = None, None
        else:
            if status < 400:
                last_error = ""
                break
            last_error = f"HTTP {status}"
            if not _should_retry(status):
                break
        if attempt < retries and _should_retry(status):
            time.sleep(RETRY_SLEEP_SECONDS)

    out["http_status"] = status
    if resp is None or status is None or status >= 400:
        out["fetch_status"] = "error"
        out["error"] = last_error or "下载失败"
        return out

    content = resp.content or b""
    out["bytes"] = len(content)
    if not _is_pdf_response(resp, content):
        out["fetch_status"] = "error"
        head = content[:8]
        out["error"] = f"非 PDF 响应 (首 8 字节={head!r}, 共 {len(content)} 字节)"
        return out
    out["sha256"] = _sha256(content)

    pdf_path = _resolve(root, out["pdf_path"])
    raw_path = _resolve(root, out["raw_path"])
    try:
        staged = _stage_bytes(pdf_path, content)
    except OSError as exc:
        out["fetch_status"] = "error"
        out["error"] = f"写 PDF 失败: {exc}"
        return out

    try:
        text, pages = _extract_text(staged)
    except Exception as exc:  # 解析失败也算 error，上一份好文件原样保留
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            pass
        out["fetch_status"] = "error"
        out["error"] = f"解析失败: {type(exc).__name__}: {exc}"
        return out

    chars = _count_nonws(text)
    out["pages"] = pages
    out["chars"] = chars
    if pages > 0 and chars == 0:
        out["extract_note"] = "empty_text"

    try:
        os.replace(staged, pdf_path)
        _write_text_atomic(raw_path, text or "")
    except OSError as exc:
        out["fetch_status"] = "error"
        out["error"] = f"落盘失败: {exc}"
        return out

    if chars >= MIN_CHARS_OK:
        out["fetch_status"] = "ok"
        out["error"] = None
    else:
        out["fetch_status"] = "scanned"
        note = "，解析器返回空白" if out["extract_note"] else ""
        out["error"] = f"正文仅 {chars} 个非空白字符（{pages} 页），疑似扫描版{note}"
    return out


def fetch_all(
    root: Path,
    manifest: dict | None = None,
    session: Any = None,
    only: list[str] | None = None,
    skip_existing: bool = False,
    retries: int = 2,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """按 manifest 批量抓取，回写 manifest 并落盘。

    `only=None` 表示全抓。`only=[]` 表示什么都不抓，避免空列表被误当成全抓。
    """
    root = Path(root)
    if manifest is None:
        manifest = json.loads(
            (root / "docs" / "reports" / "manifest.json").read_text(encoding="utf-8")
        )
    if session is None:
        session = _make_session()

    wanted = set(only) if only is not None else None
    reports: list[dict] = []
    for report in manifest.get("reports", []):
        rid = report.get("id")
        if wanted is not None and rid not in wanted:
            reports.append(report)
            continue
        if skip_existing and report.get("fetch_status") == "ok":
            reports.append(report)
            continue
        reports.append(fetch_one(report, session, root, retries=retries, timeout=timeout))

    out = dict(manifest)
    out["reports"] = reports
    _write_manifest(root, out)
    return out


def _make_session() -> Any:
    import requests

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓取研报 PDF 并抽取正文")
    parser.add_argument("--only", nargs="+", metavar="ID", help="只抓指定 id")
    parser.add_argument("--retries", type=int, default=2, help="额外重试次数（默认 2）")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单次超时秒数")
    parser.add_argument("--skip-existing", action="store_true", help="跳过 fetch_status=ok 的篇目")
    parser.add_argument("--root", default=".", help="仓库根目录（默认当前目录）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    manifest = fetch_all(
        root,
        only=args.only,
        skip_existing=args.skip_existing,
        retries=args.retries,
        timeout=args.timeout,
    )
    counts: dict[str, int] = {}
    for report in manifest.get("reports", []):
        key = str(report.get("fetch_status"))
        counts[key] = counts.get(key, 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(f"manifest: {root / 'docs' / 'reports' / 'manifest.json'}")
    print(f"status: {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
