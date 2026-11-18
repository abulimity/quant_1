"""fetch_report_pdfs 的抓取与状态归档测试（Task 2）。

纪律：
- 测试全程离线。FakeSession 顶替网络，`_extract_text` 用 monkeypatch 顶替 PDF 解析。
- 状态三态。`ok` 是 chars >= 1000，`scanned` 是 chars < 1000，`error` 是下载或解析失败。
- 4xx 不重试。5xx 与网络异常按 retries 重试。
- 真实 clone 里 `docs/reports/pdf/` 不存在，fetch 必须自己建父目录。
- manifest 落盘固定 1 空格缩进、ensure_ascii=False、结尾有换行。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fetch_report_pdfs  # noqa: E402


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
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("中文正文" * 300, 3))
    rep = _report(tmp_path, "111", "http://x/1.pdf", content)
    out = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/1.pdf": FakeResp(200, content)}), tmp_path
    )
    assert out["fetch_status"] == "ok"
    assert out["bytes"] == len(content)
    assert out["pages"] == 3
    assert out["chars"] == 1200
    assert out["sha256"]
    assert out["extract_note"] is None
    assert Path(out["pdf_path"]).exists()


def test_fetch_one_marks_http_error(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("", 0))
    rep = _report(tmp_path, "222", "http://x/2.pdf", b"")
    out = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/2.pdf": FakeResp(404, b"")}), tmp_path
    )
    assert out["fetch_status"] == "error"
    assert "404" in out["error"]


def test_fetch_one_marks_scanned_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("", 30))
    rep = _report(tmp_path, "333", "http://x/3.pdf", b"%PDF-1.7")
    out = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/3.pdf": FakeResp(200, b"%PDF-1.7")}), tmp_path
    )
    assert out["fetch_status"] == "scanned"
    assert out["pages"] == 30
    assert out["chars"] == 0


def test_fetch_all_respects_only_and_skip_existing(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("x" * 1200, 1))
    a = _report(tmp_path, "aaa", "http://x/a.pdf", b"%PDF-1.7")
    b = _report(tmp_path, "bbb", "http://x/b.pdf", b"%PDF-1.7")
    b["fetch_status"] = "ok"
    manifest = {"version": 1, "reports": [a, b]}
    sess = FakeSession({"http://x/a.pdf": FakeResp(200, b"%PDF-1.7"),
                        "http://x/b.pdf": FakeResp(200, b"%PDF-1.7")})
    out = fetch_report_pdfs.fetch_all(
        tmp_path, manifest=manifest, session=sess, only=["aaa"], skip_existing=True
    )
    assert [r["id"] for r in out["reports"]] == ["aaa", "bbb"]
    assert out["reports"][0]["fetch_status"] == "ok"
    assert out["reports"][1]["fetch_status"] == "ok"
    assert sess.calls == ["http://x/a.pdf"]


def test_fetch_one_creates_missing_parent_dirs(tmp_path, monkeypatch):
    """真实 clone 里 pdf/raw 目录不存在，fetch_one 必须自己建父目录。"""
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("正文" * 600, 2))
    content = b"%PDF-1.7 fake"
    pdf = tmp_path / "fresh" / "pdf" / "444.pdf"
    raw = tmp_path / "fresh" / "raw" / "444.txt"
    assert not pdf.parent.exists()
    assert not raw.parent.exists()
    rep = {
        "id": "444", "code": "T", "title": "t", "org": "o", "date": "2026-01-01",
        "family": "f", "url": "http://x/4.pdf",
        "pdf_path": str(pdf), "raw_path": str(raw), "extract_path": str(tmp_path / "e.md"),
        "fetch_status": "pending", "http_status": None, "bytes": None,
        "pages": None, "chars": None, "sha256": None, "error": None,
    }
    out = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/4.pdf": FakeResp(200, content)}), tmp_path
    )
    assert out["fetch_status"] == "ok"
    assert pdf.exists()
    assert raw.exists()
    assert pdf.read_bytes() == content


def test_fetch_all_writes_manifest_with_pinned_format(tmp_path, monkeypatch):
    """落盘格式固定：1 空格缩进、不转义中文、结尾一个换行。"""
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("正文" * 400, 2))
    rep = _report(tmp_path, "ccc", "http://x/c.pdf", b"%PDF-1.7")
    rep["title"] = "大类资产趋势配置策略"
    manifest = {"version": 1, "generated": "2026-11-18", "reports": [rep]}
    sess = FakeSession({"http://x/c.pdf": FakeResp(200, b"%PDF-1.7")})
    out = fetch_report_pdfs.fetch_all(tmp_path, manifest=manifest, session=sess)
    path = tmp_path / "docs" / "reports" / "manifest.json"
    text = path.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert not text.endswith("\n\n")
    assert "大类资产趋势配置策略" in text
    assert "\\u" not in text
    assert "\n  \"reports\"" not in text
    assert text == json.dumps(out, ensure_ascii=False, indent=1) + "\n"


def test_fetch_one_rejects_non_pdf_body(tmp_path, monkeypatch):
    """200 但正文是 HTML 拦截页，不能当 PDF 收下，也不能写进 raw。"""
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("x" * 9623, 10))
    html = b"<!DOCTYPE html><html><body>forbidden</body></html>"
    rep = _report(tmp_path, "555", "http://x/5.pdf", html)
    out = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/5.pdf": FakeResp(200, html)}), tmp_path
    )
    assert out["fetch_status"] == "error"
    assert "非 PDF" in out["error"]
    assert out["pages"] is None
    assert out["chars"] is None
    assert not Path(out["pdf_path"]).exists()
    assert not Path(out["raw_path"]).exists()


def test_fetch_one_clears_stale_fields(tmp_path, monkeypatch):
    """同一 report 先成功再 404，上一轮的值不能残留成「已知」。"""
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("x" * 2000, 4))
    content = b"%PDF-1.7 fake"
    rep = _report(tmp_path, "666", "http://x/6.pdf", content)
    ok = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/6.pdf": FakeResp(200, content)}), tmp_path
    )
    assert ok["fetch_status"] == "ok"
    assert ok["bytes"] and ok["pages"] and ok["chars"] and ok["sha256"]

    stale = dict(ok, url="http://x/6b.pdf")
    out = fetch_report_pdfs.fetch_one(
        stale, FakeSession({"http://x/6b.pdf": FakeResp(404, b"")}), tmp_path, retries=0
    )
    assert out["fetch_status"] == "error"
    assert out["bytes"] is None
    assert out["pages"] is None
    assert out["chars"] is None
    assert out["sha256"] is None


def test_fetch_all_with_empty_only_does_nothing(tmp_path, monkeypatch):
    """only=[] 表示什么都不抓，不能退化成全抓。"""
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("x" * 1200, 1))
    a = _report(tmp_path, "ddd", "http://x/d.pdf", b"%PDF-1.7")
    manifest = {"version": 1, "reports": [a]}
    sess = FakeSession({"http://x/d.pdf": FakeResp(200, b"%PDF-1.7")})
    out = fetch_report_pdfs.fetch_all(tmp_path, manifest=manifest, session=sess, only=[])
    assert sess.calls == []
    assert out["reports"][0]["fetch_status"] == "pending"


def test_fetch_one_keeps_previous_pdf_when_parse_fails(tmp_path, monkeypatch):
    """解析失败不能毁掉上一份好 PDF。"""
    content = b"%PDF-1.7 fake"
    rep = _report(tmp_path, "777", "http://x/7.pdf", content)
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("x" * 2000, 4))
    ok = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/7.pdf": FakeResp(200, content)}), tmp_path
    )
    assert ok["fetch_status"] == "ok"
    pdf = Path(ok["pdf_path"])
    before = pdf.read_bytes()

    def boom(path):
        raise ValueError("broken xref")

    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", boom)
    broken = b"%PDF-1.7 truncated"
    again = fetch_report_pdfs.fetch_one(
        dict(rep), FakeSession({"http://x/7.pdf": FakeResp(200, broken)}), tmp_path
    )
    assert again["fetch_status"] == "error"
    assert "解析失败" in again["error"]
    assert pdf.read_bytes() == before
    leftovers = [p.name for p in pdf.parent.iterdir() if ".part-" in p.name]
    assert leftovers == []


def test_fetch_one_counts_nonws_chars_for_scanned(tmp_path, monkeypatch):
    """页间换行不进 chars。真扫描件落在 0，并给 extract_note。"""
    monkeypatch.setattr(fetch_report_pdfs, "_extract_text", lambda path: ("\n\n\n", 3))
    rep = _report(tmp_path, "888", "http://x/8.pdf", b"%PDF-1.7")
    out = fetch_report_pdfs.fetch_one(
        rep, FakeSession({"http://x/8.pdf": FakeResp(200, b"%PDF-1.7")}), tmp_path
    )
    assert out["fetch_status"] == "scanned"
    assert out["chars"] == 0
    assert out["extract_note"] == "empty_text"

