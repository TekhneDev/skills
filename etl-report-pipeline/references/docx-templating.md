# Templates Word com docxtpl

## Por que docxtpl

O cliente já tem o relatório oficial em Word e quer editar texto fixo sem
programador. docxtpl = Jinja2 dentro do .docx; o layout continua no Word.
(Alternativas: HTML→PDF com WeasyPrint quando não há Word de referência e o
layout é seu; ReportLab para layout 100% programático.)

## Converter o relatório oficial em template

1. Copie o .docx oficial → `templates/<tipo>_template.docx` (mantenha o original
   intocado em `templates/reference/`).
2. Troque cada dado variável por `{{ chave }}`. **Digite a tag inteira de uma
   vez**; o Word quebra texto colado/editado em vários runs XML e a tag deixa de
   ser reconhecida. Se quebrar: apague a tag toda e redigite, ou desligue a
   revisão ortográfica no trecho.
3. Tabelas com linhas variáveis: uma linha modelo com
   `{%tr for r in tabela %}` na primeira célula, `{{ r.campo }}` nas células,
   `{%tr endfor %}` em linha própria (essas linhas de controle somem no render).
4. Colunas variáveis: `{%tc for c in colunas %}` … `{%tc endfor %}`.
5. Parágrafos condicionais: `{%p if cond %}` … `{%p endif %}` (parágrafos
   próprios).
6. Rodar `scripts/validate_template.py template.docx schema.py` após **cada**
   edição.

## Schema de contexto

Arquivo `context_schema_<tipo>.py` com `dummy_context()` retornando **todas** as
chaves com valores realistas (incluindo listas com 2–3 linhas). Serve para:
validar o template, documentar o contrato template↔código, e testar
`montar_contexto` (mesmo conjunto de chaves).

```python
def dummy_context():
    return {
        "mes_extenso": "março", "ano": 2026,
        "pct_conformidade": "98,7%",
        "sistemas": [{"nome": "Sistema A", "amostras": "120", "ifq": "99,1"}],
        "figura1": None,  # imagem trocada no pós-processamento
    }
```

Teste: `set(montar_contexto(3, 2026)) == set(dummy_context())`.

## montar_contexto

- Lê do banco **só** o período pedido (e o ano, para séries).
- Uma função `_montar_<secao>(df) -> dict|list` por seção; teste cada uma com
  DataFrame pequeno.
- Entrega strings formatadas pt-BR (`f"{v:.1f}".replace(".", ",")`), `"-"` para
  vazio, `"<1"` preservado. Nada de formatação no template.
- Tabela ausente no banco → seção vazia + aviso registrado no resultado (não
  só log), para a tela mostrar "seção X sem dados".
- Textos dinâmicos (comentários que mudam com os números): gere no Python com
  regras explícitas e testadas (`"A, B e C"`, plural, número por extenso).

## Imagens e gráficos

Duas técnicas:
1. **InlineImage no contexto** — quando o número/tamanho de imagens varia:
   ```python
   from docxtpl import InlineImage; from docx.shared import Mm
   ctx["fig1"] = InlineImage(tpl, io.BytesIO(png), width=Mm(160))
   ```
   (precisa do objeto `tpl`; monte o contexto com ele ou use hook.)
2. **Trocar a mídia no ZIP** — quando o template já tem a figura posicionada
   e formatada (legenda, âncora, borda): gere PNG com mesma proporção e
   `replace_media(docx, "word/media/image17.png", png)`. Descubra o nome com
   `list_media`/`extract_media`. Se o template for re-salvo no Word, o número
   da imagem pode mudar → `replace_media` falha alto (bom) e você atualiza.

Gráficos: matplotlib backend `Agg`, `dpi=200`, `bbox_inches="tight"`, fontes e
cores do relatório oficial, eixos em pt-BR (`,` decimal via `FuncFormatter`).

## Pós-processadores (antes do PDF)

Coisas que Jinja não faz bem, aplicadas no .docx renderizado:
- Pintar célula por regra (acima do limite → amarelo): `shade_cells` com
  predicado por **nome de coluna** (header), não por índice.
- Repetir cabeçalho de tabela em cada página: `repeat_header_rows`.
- Corrigir caractere que o render perdeu (`>` virou nada no run): string replace
  em `document.xml` via `rewrite_document_xml` — documente o porquê.
- Centralizar/orientação de seção, etc.

Regras:
- Cada pós-processador é função pura `(path) -> None` testada com um .docx
  pequeno.
- Localize tabela por texto do cabeçalho, nunca por `doc.tables[7]`.
- Falha = erro de emissão (ou status com aviso). Nunca engolir.

## Depurar

- `unzip -p out.docx word/document.xml | xmllint --format - | less`
- `table_texts(out.docx)` para asserts em teste.
- Tag aparecendo literal no PDF → run quebrado (validate_template acusa).
- Tabela com linha extra vazia → `{%tr %}` não está sozinho na linha.
