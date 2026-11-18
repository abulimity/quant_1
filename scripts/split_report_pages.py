"""按页切分研报 PDF 正文，为 extract 的出处列提供可核的页码依据。

纪律：
- raw/{id}.txt 是全文，看不出某个数字在第几页。凭猜填 p1 会让出处列失效。
- 每页写一个文件，`out_dir/{id}/p{n}.txt`，n 从 1 起，与 PDF 物理页号一致。
- 抽不出文字的页仍写空文件。跳过它会让后续页号整体前移，数字就指错页了。
- 重切先删旧的 `pN.txt`。页数变少时不清理，旧的尾页会留下来变成可引用的假页。
- 「已完成」的判据是页文件数等于该 PDF 的实际页数。只写了一半的目录不能被当成完成。
- 只处理 `.pdf` 结尾的文件。目录里的其他杂项不进结果。
- 解析失败的篇目记进 `SplitResult.failed`，CLI 据此返回 1。跳过不算失败。

用法：
    .venv\\Scripts\\python.exe scripts/split_report_pages.py --force
    .venv\\Scripts\\python.exe scripts/split_report_pages.py --only 8866383
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

PAGE_FILE_RE = re.compile(r"^p(\d+)\.txt$")


@dataclass
class SplitResult:
    """一次批量切分的结果。

    `pages` 记实际切出的页数，跳过或失败都是 0。
    `failed` 记解析失败的 id，用来区分「跳过」与「失败」，CLI 只对后者返回 1。
    """

    pages: dict[str, int] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)


def _open_pdf(path: str | Path) -> object:
    """打开 PDF。单独成函数，测试里 monkeypatch 掉，避免依赖真 PDF。"""
    import pymupdf  # 延迟导入，测试不需要这个依赖

    return pymupdf.open(str(path))


def _page_texts(doc: object) -> list[str]:
    """逐页取文本。空页返回空串，不补占位文字。"""
    return [page.get_text() for page in doc]


def _page_files(out_dir: Path) -> list[Path]:
    """输出目录里的页文件，按页号升序。其他文件不参与判断。"""
    if not out_dir.is_dir():
        return []
    found = [p for p in out_dir.iterdir() if p.is_file() and PAGE_FILE_RE.match(p.name)]
    return sorted(found, key=lambda p: int(PAGE_FILE_RE.match(p.name).group(1)))


def _is_done(out_dir: Path, expected_pages: int) -> bool:
    """页文件数等于 PDF 实际页数才算切完。

    只写了一半的目录必须重切，否则缺的页会被当成「本来就没有」。
    """
    if expected_pages <= 0:
        return False
    return len(_page_files(out_dir)) == expected_pages


def _clear_page_files(out_dir: Path) -> None:
    """删掉旧的页文件。页数变少时不删，旧尾页会留下来变成假页。"""
    for path in _page_files(out_dir):
        path.unlink()


def split_one(pdf_path: Path, out_dir: Path, force: bool = False) -> int:
    """切分单个 PDF。返回页数。已完成时跳过并返回 0。"""
    pdf_path = Path(pdf_path)
    out_dir = Path(out_dir)

    doc = _open_pdf(pdf_path)
    try:
        texts = _page_texts(doc)
    finally:
        close = getattr(doc, "close", None)
        if callable(close):
            close()

    total = len(texts)
    if not force and _is_done(out_dir, total):
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_page_files(out_dir)
    for index, text in enumerate(texts, start=1):
        path = out_dir / f"p{index}.txt"
        path.write_text(text or "", encoding="utf-8")
    return total


def split_all(
    pdf_dir: Path,
    out_dir: Path,
    only: list[str] | None = None,
    force: bool = False,
) -> SplitResult:
    """切分目录下全部 PDF。跳过与失败的页数都记 0，失败另记进 `failed`。

    `only=None` 表示全切。`only=[]` 表示什么都不切，避免空列表被误当成全切。
    """
    pdf_dir = Path(pdf_dir)
    out_dir = Path(out_dir)
    wanted = set(only) if only is not None else None

    result = SplitResult()
    for pdf_path in sorted(pdf_dir.glob("*.pdf")):
        if not pdf_path.is_file() or pdf_path.suffix.lower() != ".pdf":
            continue
        rid = pdf_path.stem
        if wanted is not None and rid not in wanted:
            continue
        try:
            result.pages[rid] = split_one(pdf_path, out_dir / rid, force=force)
        except Exception:  # 单篇解析失败不拖垮整批，但要记下来让 CLI 返 1
            result.pages[rid] = 0
            result.failed.append(rid)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按页切分研报 PDF 正文")
    parser.add_argument("--pdf-dir", default="docs/reports/pdf", help="PDF 目录")
    parser.add_argument("--out-dir", default="docs/reports/raw/pages", help="页文本输出目录")
    parser.add_argument("--only", nargs="+", metavar="ID", help="只切指定 id")
    parser.add_argument("--force", action="store_true", help="覆盖已切分的篇目")
    args = parser.parse_args(argv)

    result = split_all(
        Path(args.pdf_dir),
        Path(args.out_dir),
        only=args.only,
        force=args.force,
    )
    done = [rid for rid, pages in result.pages.items() if pages]
    skipped = [rid for rid, pages in result.pages.items() if not pages and rid not in result.failed]
    print(f"切分 {len(done)} 篇，跳过 {len(skipped)} 篇，失败 {len(result.failed)} 篇")
    for rid in done:
        print(f"  {rid}: {result.pages[rid]} 页")
    for rid in skipped:
        print(f"  {rid}: 跳过（已切完）")
    for rid in result.failed:
        print(f"  {rid}: 失败（PDF 解析不了）")

    if result.failed:
        return 1
    return 0 if (done or skipped) else 1


if __name__ == "__main__":
    sys.exit(main())
