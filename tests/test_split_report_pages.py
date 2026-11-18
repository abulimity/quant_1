"""split_report_pages 的按页切分测试。

纪律：
- 全程离线。`_open_pdf` 用 monkeypatch 顶替，不碰真 PDF。
- 页号从 1 起，与 PDF 物理页号一致。空页也写文件，否则后续页号前移。
- 重切必须清掉旧页文件。页数变少时留着旧尾页，等于留下可引用的假页。
- 「已完成」的判据是页文件数等于实际页数。半成品目录必须重切。
- 解析失败要能被 CLI 识别，退出码 1。纯跳过不是失败，退出码 0。
- id 匹配是精确匹配，"11" 不能命中 "111"。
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
        self.opened.append(Path(path))
        return FakeDoc(self.mapping[Path(path).stem])


def _install(monkeypatch, mapping):
    lib = FakeLib(mapping)
    monkeypatch.setattr(split_report_pages, "_open_pdf", lib.open)
    return lib


def _make_pdfs(pdf_dir, ids):
    pdf_dir.mkdir(parents=True, exist_ok=True)
    for rid in ids:
        (pdf_dir / f"{rid}.pdf").write_bytes(b"%PDF-1.7 fake")


def _names(directory):
    return sorted(p.name for p in directory.iterdir())


def test_split_all_writes_one_file_per_page(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["111"])
    _install(monkeypatch, {"111": ["第一页", "第二页", "第三页"]})

    result = split_report_pages.split_all(pdf_dir, out_dir)

    assert result.pages == {"111": 3}
    assert result.failed == []
    assert _names(out_dir / "111") == ["p1.txt", "p2.txt", "p3.txt"]
    assert (out_dir / "111" / "p2.txt").read_text(encoding="utf-8") == "第二页"


def test_empty_page_still_written(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["222"])
    _install(monkeypatch, {"222": ["有字", "", "又有字"]})

    result = split_report_pages.split_all(pdf_dir, out_dir)

    assert result.pages == {"222": 3}
    empty = out_dir / "222" / "p2.txt"
    assert empty.is_file()
    assert empty.read_text(encoding="utf-8") == ""
    assert (out_dir / "222" / "p3.txt").read_text(encoding="utf-8") == "又有字"


def test_only_processes_named_id(tmp_path, monkeypatch):
    """id 精确匹配。"11" 不能命中 "111"，否则 --only 会牵连别的篇目。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["11", "111"])
    lib = _install(monkeypatch, {"11": ["a"], "111": ["b"]})

    result = split_report_pages.split_all(pdf_dir, out_dir, only=["11"])

    assert result.pages == {"11": 1}
    assert lib.opened == [pdf_dir / "11.pdf"]
    assert (out_dir / "11" / "p1.txt").is_file()
    assert not (out_dir / "111").exists()


def test_only_empty_list_processes_nothing(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["111"])
    lib = _install(monkeypatch, {"111": ["a"]})

    result = split_report_pages.split_all(pdf_dir, out_dir, only=[])

    assert result.pages == {}
    assert result.failed == []
    assert lib.opened == []


def test_empty_existing_dir_is_not_done(tmp_path, monkeypatch):
    """目录存在但是空的，必须重切。只建了目录不等于切完了。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["333"])
    (out_dir / "333").mkdir(parents=True)

    _install(monkeypatch, {"333": ["a", "b"]})
    result = split_report_pages.split_all(pdf_dir, out_dir)

    assert result.pages == {"333": 2}
    assert _names(out_dir / "333") == ["p1.txt", "p2.txt"]


def test_finished_dir_skipped_unless_force(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["333"])
    _install(monkeypatch, {"333": ["旧", "旧"]})
    split_report_pages.split_all(pdf_dir, out_dir)

    _install(monkeypatch, {"333": ["新", "新"]})
    skipped = split_report_pages.split_all(pdf_dir, out_dir)
    assert skipped.pages == {"333": 0}
    assert skipped.failed == []
    assert (out_dir / "333" / "p2.txt").read_text(encoding="utf-8") == "旧"

    forced = split_report_pages.split_all(pdf_dir, out_dir, force=True)
    assert forced.pages == {"333": 2}
    assert (out_dir / "333" / "p2.txt").read_text(encoding="utf-8") == "新"


def test_partial_dir_is_redone(tmp_path, monkeypatch):
    """只写了 p1 就崩的目录，下次必须补全，不能静默跳过。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["444"])
    (out_dir / "444").mkdir(parents=True)
    (out_dir / "444" / "p1.txt").write_text("半截", encoding="utf-8")

    _install(monkeypatch, {"444": ["a", "b", "c", "d"]})
    result = split_report_pages.split_all(pdf_dir, out_dir)

    assert result.pages == {"444": 4}
    assert _names(out_dir / "444") == ["p1.txt", "p2.txt", "p3.txt", "p4.txt"]


def test_is_done_needs_exact_page_count(tmp_path):
    """页文件数必须等于 PDF 实际页数，少了不算完成。"""
    out_dir = tmp_path / "pages"
    out_dir.mkdir()
    (out_dir / "p1.txt").write_text("x", encoding="utf-8")

    assert split_report_pages._is_done(out_dir, 4) is False
    assert split_report_pages._is_done(out_dir, 1) is True


def test_force_removes_stale_pages_when_page_count_drops(tmp_path, monkeypatch):
    """7 页切成 7 个文件后换成 4 页，p5..p7 必须消失。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["555"])
    _install(monkeypatch, {"555": ["a"] * 7})
    split_report_pages.split_all(pdf_dir, out_dir)
    assert _names(out_dir / "555") == [f"p{i}.txt" for i in range(1, 8)]

    _install(monkeypatch, {"555": ["b"] * 4})
    result = split_report_pages.split_all(pdf_dir, out_dir, force=True)

    assert result.pages == {"555": 4}
    assert _names(out_dir / "555") == [f"p{i}.txt" for i in range(1, 5)]
    assert not (out_dir / "555" / "p5.txt").exists()


def test_force_keeps_non_page_files(tmp_path, monkeypatch):
    """清理只针对 pN.txt，别人的文件不能顺手删掉。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["556"])
    _install(monkeypatch, {"556": ["a", "b"]})
    split_report_pages.split_all(pdf_dir, out_dir)
    note = out_dir / "556" / "notes.md"
    note.write_text("手写备注", encoding="utf-8")

    _install(monkeypatch, {"556": ["c"]})
    split_report_pages.split_all(pdf_dir, out_dir, force=True)

    assert note.is_file()
    assert _names(out_dir / "556") == ["notes.md", "p1.txt"]


def test_ignores_non_pdf_entries(tmp_path, monkeypatch):
    """只认 .pdf 文件。同名目录与其他后缀都不进结果。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["666"])
    (pdf_dir / "notes.txt").write_text("x", encoding="utf-8")
    (pdf_dir / "manifest.json").write_text("{}", encoding="utf-8")
    (pdf_dir / "decoy.pdf").mkdir()
    lib = _install(monkeypatch, {"666": ["a"]})

    result = split_report_pages.split_all(pdf_dir, out_dir)

    assert result.pages == {"666": 1}
    assert lib.opened == [pdf_dir / "666.pdf"]


def test_broken_pdf_recorded_as_failed(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["777", "888"])

    def boom(path):
        if Path(path).stem == "777":
            raise RuntimeError("坏文件")
        return FakeDoc(["ok"])

    monkeypatch.setattr(split_report_pages, "_open_pdf", boom)
    result = split_report_pages.split_all(pdf_dir, out_dir)

    assert result.pages == {"777": 0, "888": 1}
    assert result.failed == ["777"]
    assert (out_dir / "888" / "p1.txt").read_text(encoding="utf-8") == "ok"
    assert not (out_dir / "777").exists()


def test_cli_returns_one_when_all_fail(tmp_path, monkeypatch):
    """全部解析失败必须返 1，否则重跑失败会静默过去。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["999"])

    def boom(path):
        raise RuntimeError("坏文件")

    monkeypatch.setattr(split_report_pages, "_open_pdf", boom)
    code = split_report_pages.main(
        ["--pdf-dir", str(pdf_dir), "--out-dir", str(out_dir)]
    )

    assert code == 1


def test_cli_returns_zero_when_all_skipped(tmp_path, monkeypatch, capsys):
    """已切完、没有 --force 时全部跳过，退出码保持 0。"""
    pdf_dir = tmp_path / "pdf"
    out_dir = tmp_path / "pages"
    _make_pdfs(pdf_dir, ["aaa"])
    _install(monkeypatch, {"aaa": ["a", "b"]})
    argv = ["--pdf-dir", str(pdf_dir), "--out-dir", str(out_dir)]
    assert split_report_pages.main(argv) == 0
    capsys.readouterr()

    assert split_report_pages.main(argv) == 0
    assert "跳过 1 篇" in capsys.readouterr().out
