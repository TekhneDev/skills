"""Render a docxtpl template, run post-processors, convert to PDF.

Dependencies: docxtpl; LibreOffice (`soffice`/`libreoffice`) on PATH.

    from render_report import generate_report

    result = generate_report(
        template="templates/mensal.docx",
        context=montar_contexto(mes=3, ano=2026),
        out_dir="data/gerados/mensal/2026_03",
        basename="relatorio_mensal_2026_03",
        hooks=[
            lambda p: replace_media(p, "word/media/image17.png", fig_bytes),
            lambda p: repeat_header_rows(p, is_annex1, 2),
        ],
    )
    # {"docx": ..., "pdf": ..., "warnings": []}

Hook failures raise by default (strict=True). A report whose chart was not
swapped must not be recorded as successfully generated. With strict=False the
failures are returned in "warnings" so the caller can store a
"Gerado com avisos" status.

CLI (quick check):  python render_report.py template.docx context.json out_dir
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

log = logging.getLogger(__name__)


class ReportError(RuntimeError):
    pass


def render_docx(template, context: dict, output, strict_undefined=True) -> Path:
    """Render template -> output. StrictUndefined makes missing keys fail fast."""
    from docxtpl import DocxTemplate
    import jinja2

    tpl = DocxTemplate(str(template))
    env = jinja2.Environment(undefined=jinja2.StrictUndefined) if strict_undefined else None
    try:
        tpl.render(context, jinja_env=env, autoescape=True)
    except Exception as exc:
        raise ReportError(f"Falha ao renderizar {Path(template).name}: {exc}") from exc
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(str(output))
    return output


def find_soffice() -> str:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise ReportError("LibreOffice não encontrado no PATH (instale libreoffice-writer).")
    return exe


def docx_to_pdf(docx, out_dir=None, timeout=240) -> Path:
    """Convert with LibreOffice headless using an isolated, throwaway profile.

    The isolated profile avoids 'another instance is running' and lets
    conversions run in parallel processes.
    """
    docx = Path(docx).resolve()
    out_dir = Path(out_dir or docx.parent).resolve()
    profile = Path(tempfile.mkdtemp(prefix="lo_profile_"))
    cmd = [
        find_soffice(),
        f"-env:UserInstallation={profile.as_uri()}",
        "--headless", "--norestore",
        "--convert-to", "pdf",
        "--outdir", str(out_dir),
        str(docx),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ReportError(f"Conversão PDF excedeu {timeout}s: {docx.name}") from exc
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    pdf = out_dir / (docx.stem + ".pdf")
    if proc.returncode != 0 or not pdf.is_file():
        raise ReportError(
            f"LibreOffice falhou ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
        )
    return pdf


def generate_report(
    template,
    context: dict,
    out_dir,
    basename: str | None = None,
    hooks: Iterable[Callable[[Path], object]] = (),
    strict: bool = True,
    keep_previous: bool = False,
    pdf: bool = True,
) -> dict:
    """Full pipeline. Writes to a temp name and renames at the end, so a failed
    run never replaces the previous good report."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    basename = basename or f"relatorio_{datetime.now():%Y%m%d_%H%M%S}"
    work = Path(tempfile.mkdtemp(prefix="render_", dir=out_dir))
    warnings: list[str] = []
    try:
        docx = render_docx(template, context, work / f"{basename}.docx")
        for hook in hooks:
            name = getattr(hook, "__name__", repr(hook))
            try:
                hook(docx)
            except Exception as exc:
                if strict:
                    raise ReportError(f"Pós-processador {name} falhou: {exc}") from exc
                log.warning("Pós-processador %s falhou: %s", name, exc)
                warnings.append(f"{name}: {exc}")
        pdf_path = docx_to_pdf(docx, work) if pdf else None

        if not keep_previous:
            for old in list(out_dir.glob("*.docx")) + list(out_dir.glob("*.pdf")):
                old.unlink()
        final_docx = out_dir / docx.name
        os.replace(docx, final_docx)
        final_pdf = None
        if pdf_path:
            final_pdf = out_dir / pdf_path.name
            os.replace(pdf_path, final_pdf)
        return {"docx": str(final_docx), "pdf": str(final_pdf) if final_pdf else None,
                "warnings": warnings}
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(2)
    tpl, ctx, out = sys.argv[1:]
    res = generate_report(tpl, json.loads(Path(ctx).read_text(encoding="utf-8")), out)
    print(json.dumps(res, indent=2, ensure_ascii=False))
