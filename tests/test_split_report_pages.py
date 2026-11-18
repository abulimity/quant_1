"""split_report_pages 的按页切分测试。

纪律：
- 全程离线。`_open_pdf` 用 monkeypatch 顶替，不碰真 PDF。
- 页号从 1 起，与 PDF 物理页号一致。空页也写文件，否则后续页号前移。
- 只处理 `.pdf`。目录里的 txt、json 不进结果。
- 已存在且非空的输出目录默认跳过，`--force` 才覆盖。
- `--only` 只处理指定 id，其余篇目连目录都不建。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import split_report_pages  # noqa: E402


class FakePage:
    def __init__(self, text):
        self._text = text

    def get_text(self):
        return self._text


class FakeDoc:
    def __init__(self, texts):
        self._pages = [FakePage(t) for t in texts]
        self.closed = False

    def __iter__(self):
        return iter(self._pages)

    def close(self):
        self.closed = True


class FakeLib:
    """顶替 pymupdf，按路径返回预置的页文本。"""

    def __init__(self, mapping):
        self.mapping = mapping
        self.opened = []

    def open(self, path):
        self.opened.append(path)
        return FakeDoc(self.mapping[Path(path).stem])


def _install(monkeypatch, mapping):
    lib = FakeLib(mapping)
    monkeypatch.setattr(split_report_pages, "_open_pdf", lib.open)
    return lib


def _make_pdfs(pdf_dir, ids):
    pdf_dir.mkdir(parents=True, exist_ok=True)
    for rid in ids:
        (pdf_dir / f"{rid}.pdf").write_bytes(b"%PDF-1.7 fake")


def test_split_all_writes_one_file_per_page(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["111"])
    _install(monkeypatch, {"111": ["第一页", "第二页", "第三页"]})

    results = split_report_pages.split_all(pdf_dir, out_dir)

    assert results == {"111": 3}
    produced = sorted(p.name for p in (out_dir / "111").iterdir())
    assert produced == ["p1.txt", "p2.txt", "p3.txt"]
    assert (out_dir / "111" / "p2.txt").read_text(encoding="utf-8") == "第二页"


def test_empty_page_still_written(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["222"])
    _install(monkeypatch, {"222": ["有字", "", "又有字"]})

    results = split_report_pages.split_all(pdf_dir, out_dir)

    assert results == {"222": 3}
    empty = out_dir / "222" / "p2.txt"
    assert empty.is_file()
    assert empty.read_text(encoding="utf-8") == ""
    assert (out_dir / "222" / "p3.txt").read_text(encoding="utf-8") == "又有字"


def test_only_processes_named_id(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["111", "222"])
    lib = _install(monkeypatch, {"111": ["a"], "222": ["b"]})

    results = split_report_pages.split_all(pdf_dir, out_dir, only=["222"])

    assert results == {"222": 1}
    assert lib.opened == [pdf_dir / "222.pdf"]
    assert (out_dir / "222" / "p1.txt").is_file()
    assert not (out_dir / "111").exists()


def test_only_empty_list_processes_nothing(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["111"])
    lib = _install(monkeypatch, {"111": ["a"]})

    results = split_report_pages.split_all(pdf_dir, out_dir, only=[])

    assert results == {}
    assert lib.opened == []


def test_skips_existing_dir_unless_force(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["333"])
    _install(monkeypatch, {"333": ["旧", "旧"]})
    split_report_pages.split_all(pdf_dir, out_dir)

    lib = _install(monkeypatch, {"333": ["新", "新", "新"]})
    skipped = split_report_pages.split_all(pdf_dir, out_dir)
    assert skipped == {"333": 0}
    assert lib.opened == []
    assert (out_dir / "333" / "p2.txt").read_text(encoding="utf-8") == "旧"

    forced = split_report_pages.split_all(pdf_dir, out_dir, force=True)
    assert forced == {"333": 3}
    assert (out_dir / "333" / "p2.txt").read_text(encoding="utf-8") == "新"


def test_ignores_non_pdf_files(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["444"])
    (pdf_dir / "notes.txt").write_text("x", encoding="utf-8")
    (pdf_dir / "manifest.json").write_text("{}", encoding="utf-8")
    _install(monkeypatch, {"444": ["a"]})

    results = split_report_pages.split_all(pdf_dir, out_dir)

    assert results == {"444": 1}


def test_broken_pdf_reports_zero(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["555", "666"])

    def boom(path):
        if Path(path).stem == "555":
            raise RuntimeError("坏文件")
        return FakeDoc(["ok"])

    monkeypatch.setattr(split_report_pages, "_open_pdf", boom)
    results = split_report_pages.split_all(pdf_dir, out_dir)

    assert results == {"555": 0, "666": 1}
    assert (out_dir / "666" / "p1.txt").read_text(encoding="utf-8") == "ok"
    assert not (out_dir / "555").exists()
