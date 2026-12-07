#!/usr/bin/env python3
"""Validate a docxtpl template against a context schema.

Run after EVERY edit of the template in Word: Word silently splits
`{{ variavel }}` into several XML runs, and tags break.

Usage:
    python validate_template.py template.docx [schema.py | context.json] [--out rendered.docx]

    schema.py  : module exposing dummy_context() -> dict (or gerar_contexto_dummy())
    context.json: a saved real/dummy context

Reports:
  1. Variables the template uses but the schema lacks   (render would fail)
  2. Keys the schema has but the template never uses    (dead data / typo)
  3. Render result with StrictUndefined (shows the exact failing name)
  4. Leftover '{{' / '{%' in the rendered XML            (split runs)
Exit code 0 = OK, 1 = problems.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path


def load_context(path: str | None) -> dict | None:
    if not path:
        return None
    p = Path(path)
    if p.suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    spec = importlib.util.spec_from_file_location(p.stem, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for fn in ("dummy_context", "gerar_contexto_dummy", "build_dummy_context"):
        if hasattr(mod, fn):
            return getattr(mod, fn)()
    raise SystemExit(f"{p.name} não expõe dummy_context()")


def leftover_tags(docx: Path) -> list[str]:
    hits = []
    with zipfile.ZipFile(docx) as z:
        for n in z.namelist():
            if n.startswith("word/") and n.endswith(".xml"):
                xml = z.read(n).decode("utf-8", "ignore")
                text = re.sub(r"<[^>]+>", "", xml)
                for m in re.finditer(r"(\{\{|\{%|%\}|\}\})", text):
                    hits.append(f"{n}: ...{text[max(0, m.start()-30):m.end()+30]}...")
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("template")
    ap.add_argument("schema", nargs="?")
    ap.add_argument("--out")
    a = ap.parse_args()

    from docxtpl import DocxTemplate
    import jinja2

    ok = True
    tpl = DocxTemplate(a.template)
    try:
        used = set(tpl.get_undeclared_template_variables())
    except Exception as exc:
        print(f"✗ Template com sintaxe Jinja inválida: {exc}")
        print("  Dica: no Word, apague e redigite a tag inteira de uma vez (runs quebrados).")
        return 1
    print(f"Variáveis usadas pelo template ({len(used)}): {', '.join(sorted(used))}")

    ctx = load_context(a.schema)
    if ctx is None:
        print("(sem schema: só listei as variáveis)")
        return 0

    missing = sorted(used - set(ctx))
    unused = sorted(set(ctx) - used)
    if missing:
        ok = False
        print(f"✗ Faltam no contexto: {', '.join(missing)}")
    if unused:
        print(f"! Chaves do contexto não usadas no template: {', '.join(unused)}")

    out = Path(a.out) if a.out else Path(tempfile.gettempdir()) / (Path(a.template).stem + "_renderizado.docx")
    try:
        tpl = DocxTemplate(a.template)
        tpl.render(ctx, jinja_env=jinja2.Environment(undefined=jinja2.StrictUndefined), autoescape=True)
        tpl.save(str(out))
        print(f"✓ Renderizou: {out}")
    except Exception as exc:
        print(f"✗ Falha ao renderizar: {type(exc).__name__}: {exc}")
        return 1

    left = leftover_tags(out)
    if left:
        ok = False
        print(f"✗ {len(left)} marcação(ões) Jinja sobraram no documento (runs quebrados?):")
        for h in left[:10]:
            print("   ", h)
    print("OK" if ok else "PROBLEMAS ENCONTRADOS")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
