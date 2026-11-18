"""抓取研报 PDF、抽取正文文本、回写 manifest 状态。

纪律：
- 状态三态：`ok`（下载成功且 `chars >= 1000`）、`scanned`（下载成功但 `chars < 1000`，
  说明 PDF 是纯图片）、`error`（下载或解析失败）；
- 重试只覆盖网络异常与 HTTP 5xx，4xx 不重试（404 不会自愈）；
- `sha256` 是下载到的 PDF 原始字节的 hex 摘要；
- 写 PDF 与 raw 文本前先建父目录：真实 clone 里 `docs/reports/pdf/` 不存在；
- manifest 落盘格式固定 `json.dump(..., ensure_ascii=False, indent=1)` 且结尾补一个换行，
  避免 Task 3 回写时 547 行全量 churn 或中文标题被转义。

用法：
    .venv\\Scripts\\python.exe scripts\\fetch_report_pdfs.py --only 8866383 --retries 2
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

MIN_CHARS_OK = 1000  # Task 3 的调节点：真跑后若正常报告被误判 scanned，改这里
RETRY_SLEEP_SECONDS = 2.0
DEFAULT_TIMEOUT = 120
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


def _extract_text(path: str | Path) -> tuple[str, int]:
    """返回 `(正文, 页数)`。PDF 解析失败时抛异常，由调用方归到 error。"""
    import fitz  # PyMuPDF，延迟导入，测试里 monkeypatch 掉

    doc = fitz.open(str(path))
    try:
        chunks = [page.get_text() for page in doc]
        return "\n".join(chunks), doc.page_count
    finally:
        doc.close()


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _resolve(root: Path, value: str | Path) -> Path:
    """manifest 里存仓库相对路径，测试里存绝对路径，两种都接。"""
    path = Path(value)
    return path if path.is_absolute() else Path(root) / path


def _write_text_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(content)
    tmp.replace(path)


def _write_manifest(root: Path, manifest: dict) -> Path:
    """固定 manifest 落盘格式：1 空格缩进、中文不转义、结尾一个换行。"""
    path = Path(root) / "docs" / "reports" / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return path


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
    out["error"] = None
    out["http_status"] = None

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
            last_error = ""
            if status < 400:
                break
            last_error = f"HTTP {status}"
            if not _should_retry(status):
                break
        out["http_status"] = status
        if attempt < retries and _should_retry(status):
            time.sleep(RETRY_SLEEP_SECONDS)
            continue
        break

    out["http_status"] = status
    if resp is None or status is None or status >= 400:
        out["fetch_status"] = "error"
        out["error"] = last_error or "下载失败"
        return out

    content = resp.content or b""
    out["bytes"] = len(content)
    out["sha256"] = _sha256(content)

    pdf_path = _resolve(root, out["pdf_path"])
    raw_path = _resolve(root, out["raw_path"])
    try:
        _write_text_atomic(pdf_path, content)
    except OSError as exc:
        out["fetch_status"] = "error"
        out["error"] = f"写 PDF 失败: {exc}"
        return out

    try:
        text, pages = _extract_text(pdf_path)
    except Exception as exc:  # 解析失败也算 error
        out["fetch_status"] = "error"
        out["error"] = f"解析失败: {type(exc).__name__}: {exc}"
        return out

    chars = len(text or "")
    out["pages"] = pages
    out["chars"] = chars
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(text or "", encoding="utf-8")

    if chars >= MIN_CHARS_OK:
        out["fetch_status"] = "ok"
        out["error"] = None
    else:
        out["fetch_status"] = "scanned"
        out["error"] = f"正文仅 {chars} 字（{pages} 页），疑似扫描版"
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
    """按 manifest 批量抓取，回写 manifest 并落盘。"""
    root = Path(root)
    if manifest is None:
        manifest = json.loads(
            (root / "docs" / "reports" / "manifest.json").read_text(encoding="utf-8")
        )
    if session is None:
        session = _make_session()

    wanted = set(only) if only else None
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
