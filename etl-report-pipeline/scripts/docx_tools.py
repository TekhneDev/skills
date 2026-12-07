"""Post-processing helpers for rendered .docx files (run before PDF conversion).

Dependencies: python-docx (only for the table helpers).

A .docx is a ZIP: word/document.xml (body), word/media/* (images),
word/header*.xml, word/footer*.xml. Two editing levels:

* ZIP level  — replace an image byte-for-byte, string-fix XML that docxtpl
               mangled. Fast, keeps everything else intact.
* python-docx — walk tables/cells to shade or flag rows.

    list_media("relatorio.docx")                       # find which imageN is the chart
    replace_media("relatorio.docx", "word/media/image17.png", png_bytes)
    shade_cells("relatorio.docx",
                table_match=lambda t: "SISTEMA" in t.rows[0].cells[0].text.upper(),
                predicate=lambda r, c, text, hdr: hdr.get(c) == "Cloro" and exceeds(text),
                color="FFFF00", header_rows=1)
    repeat_header_rows("relatorio.docx", table_match=..., n_rows=2)
"""
from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

DOCUMENT_XML = "word/document.xml"


# ---------------------------------------------------------------------------
# ZIP-level
# ---------------------------------------------------------------------------

def _rewrite_zip(docx: Path, replace: dict[str, bytes | Callable[[bytes], bytes]]) -> None:
    """Rewrite selected ZIP members atomically (temp file + os.replace)."""
    docx = Path(docx)
    missing = [k for k in replace if k not in _names(docx)]
    if missing:
        # Failing loudly matters: a silent miss ships the template's placeholder.
        raise KeyError(f"{docx.name}: membros não encontrados: {missing}")
    fd, tmp = tempfile.mkstemp(suffix=".docx", dir=docx.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(docx) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename in replace:
                    new = replace[item.filename]
                    data = new(data) if callable(new) else new
                zout.writestr(item, data)
        os.replace(tmp, docx)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _names(docx: Path) -> set[str]:
    with zipfile.ZipFile(docx) as z:
        return set(z.namelist())


def list_media(docx) -> list[tuple[str, int]]:
    """[(member, size)] of embedded media — open each to identify the chart."""
    with zipfile.ZipFile(docx) as z:
        return [(i.filename, i.file_size) for i in z.infolist() if i.filename.startswith("word/media/")]


def extract_media(docx, out_dir) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(docx) as z:
        for n in z.namelist():
            if n.startswith("word/media/"):
                (out / Path(n).name).write_bytes(z.read(n))


def replace_media(docx, member: str, data: bytes) -> None:
    """Swap an embedded image (keep same format/aspect ratio as the placeholder).

    Alternative when the image must vary in count/size: put a docxtpl
    InlineImage in the context instead (see references/docx-templating.md).
    """
    _rewrite_zip(Path(docx), {member: data})


def rewrite_document_xml(docx, transform: Callable[[str], str], member: str = DOCUMENT_XML) -> None:
    """Apply a str->str transform to document.xml (e.g. fix '>' lost in a run)."""
    _rewrite_zip(Path(docx), {member: lambda b: transform(b.decode("utf-8")).encode("utf-8")})


# ---------------------------------------------------------------------------
# python-docx level
# ---------------------------------------------------------------------------

def set_cell_background(cell, color_hex: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tcPr = cell._tc.get_or_add_tcPr()
    shd = tcPr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tcPr.append(shd)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color_hex)


def _find_tables(doc, table_match):
    tables = [t for t in doc.tables if table_match(t)]
    if not tables:
        raise LookupError("Nenhuma tabela corresponde ao critério (template mudou?).")
    return tables


def shade_cells(docx, table_match, predicate, color="FFFF00", header_rows=1) -> int:
    """Shade body cells where predicate(row_idx, col_idx, text, header_by_col) is True.

    header_by_col maps col index -> header text of the last header row, so
    rules can be written by column name instead of position.
    Returns number of shaded cells.
    """
    from docx import Document

    doc = Document(str(docx))
    n = 0
    for table in _find_tables(doc, table_match):
        hdr = {i: c.text.strip() for i, c in enumerate(table.rows[header_rows - 1].cells)} if header_rows else {}
        for r, row in enumerate(table.rows[header_rows:], start=header_rows):
            for c, cell in enumerate(row.cells):
                if predicate(r, c, cell.text.strip(), hdr):
                    set_cell_background(cell, color)
                    n += 1
    doc.save(str(docx))
    return n


def repeat_header_rows(docx, table_match, n_rows=1) -> None:
    """Mark the first n_rows as header (w:tblHeader) so they repeat on each page."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document(str(docx))
    for table in _find_tables(doc, table_match):
        for row in table.rows[:n_rows]:
            trPr = row._tr.get_or_add_trPr()
            if trPr.find(qn("w:tblHeader")) is None:
                el = OxmlElement("w:tblHeader")
                el.set(qn("w:val"), "true")
                trPr.append(el)
    doc.save(str(docx))


def table_texts(docx) -> list[list[list[str]]]:
    """Dump every table as text — handy for asserting rendered output in tests."""
    from docx import Document

    return [[[c.text for c in row.cells] for row in t.rows] for t in Document(str(docx)).tables]


def chart_png(plot: Callable, width_in=7.0, height_in=3.5, dpi=200) -> bytes:
    """Render a matplotlib chart to PNG bytes: chart_png(lambda ax: ax.plot(x, y)).

    Uses the Agg backend (no display needed on servers).
    """
    import io

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(width_in, height_in))
    try:
        plot(ax)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
        return buf.getvalue()
    finally:
        plt.close(fig)


def copy_for_debug(docx, suffix="_debug") -> Path:
    p = Path(docx)
    dst = p.with_name(p.stem + suffix + p.suffix)
    shutil.copy2(p, dst)
    return dst
