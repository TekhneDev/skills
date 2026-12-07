---
name: etl-report-pipeline
description: >-
  Arquitetura e técnicas para construir (ou refazer) aplicações que ingerem dados
  tabulares — planilhas Excel/CSV ou um banco SQL — transformam com pandas,
  persistem por período (ano/mês) e geram relatórios oficiais DOCX + PDF a partir
  de templates Word (docxtpl + LibreOffice headless), com gráficos, tabelas
  dinâmicas, destaque condicional de células, índices acumulados e histórico de
  emissão, servidos por um app web (Flask) com upload, autenticação e Docker.
  Use esta skill sempre que a pessoa quiser automatizar relatório mensal/periódico
  a partir de planilhas ou banco, gerar PDF/Word a partir de dados, montar
  pipeline ETL → documento, preencher template .docx com tabelas, substituir
  gráfico dentro de um Word, converter DOCX em PDF no servidor, ou criar um
  "sistema de relatórios" — mesmo que não diga "pipeline" nem "ETL"
  (ex.: "transformar essas planilhas em relatório PDF todo mês",
  "spreadsheet to PDF report", "report generation app", "automatizar boletim").
---

# ETL → Relatório (DOCX/PDF)

Receita destilada de um sistema em produção (relatórios mensais de qualidade da
água): Excel bruto do laboratório → tabelas pandas → SQLite por período →
template Word → PDF oficial. Serve para qualquer domínio com o mesmo formato:
**dados periódicos → documento padronizado**.

## Arquitetura de referência

```
[Fontes]  Excel/CSV upload │ banco SQL │ API
    │  1. INGESTÃO      ler, achar cabeçalho, normalizar nomes, validar colunas,
    │                   detectar período, de-para de renomeações
    ▼
[Transformação]  filtros de domínio → tabelas (pivot, agregados, índices)
    │  2. PERSISTÊNCIA  tabela por "tab", chave (ano, mes); substitui o período
    ▼                   inteiro numa transação (idempotente)
[Banco]  SQLite/Postgres  ←── acumulados anuais (snapshot por mês)
    │  3. CONTEXTO      SQL → dicts/listas já FORMATADOS (strings pt-BR)
    ▼
[Template .docx]  docxtpl: {{ var }}, {% tr for row in tabela %}
    │  4. RENDER → pós-processadores (trocar imagem, pintar célula, cabeçalho repetido)
    ▼  5. PDF   LibreOffice headless, perfil isolado, timeout
[Saída]  pasta tipo/período + registro em ReportHistory (status, arquivos, usuário)
```

Três fluxos independentes, cada um com seu endpoint:
1. **Ingestão** (upload do lote do mês → tabelas no banco).
2. **Preparação de acumulados** (índices calculados mês a mês, guardados como
   snapshot do ano).
3. **Emissão** (lê só do banco → DOCX+PDF). Emitir nunca depende de reenviar
   planilha: o banco é a fonte da verdade.

Separar ingestão de emissão é a decisão mais importante: permite reemitir,
corrigir um mês sem refazer os outros, e testar cada metade isolada.

## Fluxo de trabalho para construir

1. **Inventário dos insumos.** Para cada arquivo de entrada: nome padrão
   (`AAAA_M_nome.xlsx`), linha de cabeçalho, colunas obrigatórias, coluna de data,
   formato de números (vírgula decimal, `<5`, `*`, `Ausente`). Peça 2–3 meses
   reais — os meses diferem entre si (cabeçalho muda de linha, nomes mudam).
2. **Inventário do documento.** Pegue o relatório oficial já existente (Word/PDF)
   e liste cada seção: texto fixo, variável escalar, tabela, gráfico, regra de
   destaque. Isso vira o **schema de contexto** (lista de chaves + exemplo dummy).
3. **Transformações puras** (sem Flask, sem banco): `ler_x(path, ano, mes) -> df`,
   `gerar_tabN(df) -> df`. Testáveis com DataFrames pequenos.
4. **Regressão numérica.** Se existe cálculo manual/notebook de referência,
   transcreva e trave com teste: "meu código reproduz a linha Média do relatório
   de março". Sem isso ninguém confia no PDF.
5. **Persistência por período** (ver `references/persistence.md`).
6. **Template + contexto**: converter o Word oficial em template docxtpl, escrever
   `montar_contexto(mes, ano)` e validar com contexto dummy
   (`scripts/validate_template.py`) a cada edição do Word.
7. **Pós-processamento + PDF** (`scripts/docx_tools.py`, `scripts/render_report.py`).
8. **App web**: upload, emissão, histórico, download (ver `references/web-app.md`).
9. **Docker** com LibreOffice + fontes + volumes de dados.

## Regras que evitam os bugs reais

Cada regra abaixo veio de um bug que chegou a produção.

- **Renomeação na fonte → normalizar na leitura, com JSON de-para.** O
  laboratório trocou `PPAR - X` por `PPAD - X` e tudo quebrou. Não adicione as
  chaves novas ao cadastro mestre (duplicaria linhas das tabelas que fazem
  `reindex(cadastro)`); reescreva o nome novo para o conhecido no loader.
  Idem para sinônimos de parâmetro (`pH de Campo` → `pH`, valor de laboratório vence).
- **Coluna de pivot pode não existir no mês.** Pivot cria colunas só com os
  valores presentes. Use `df.reindex(columns=[...])`, nunca `df[[...]]`.
- **Cabeçalho do Excel muda de linha.** Detecte por colunas-âncora conhecidas,
  não por `skiprows` fixo (`scripts/excel_io.py::find_header_row`).
- **Período: informado × detectado.** Detecte (ano, mês) dominante pela coluna
  de data; se diverge do que o usuário declarou ou do nome do arquivo, **bloqueie
  e mostre evidência** — nunca corrija silenciosamente. Grave sob o período
  detectado.
- **Reenvio é substituição, não acréscimo.** `DELETE WHERE ano=? AND mes=?` +
  `INSERT` na mesma transação. Lote vazio também apaga o período.
- **Produtor × consumidor de acumulado.** Se um fluxo calcula o acumulado e outro
  só o lê, o consumidor **não regrava** (gravar o eco sobrescreve com dado
  incompleto). Marque cada tabela com `persistir: bool`.
- **Acumulado anual = snapshot por mês.** Cada mês salva a linha inteira do ano
  até ali; o relatório de março lê `mes_referencia = 3` (não `MAX`, ou março
  mostra abril). Corrigir um mês antigo exige propagar para os snapshots
  posteriores — na **mesma transação**.
- **Não engula exceções em leitura que alimenta escrita.** Um `except: return
  None` virou "não havia meses anteriores" e apagou o acumulado. Só trate como
  vazio quando a tabela comprovadamente não existe.
- **Pós-processador que falha = relatório errado.** Se a troca do gráfico falhar,
  o PDF sai com a figura do template e status "Gerado". Falhe a emissão ou
  registre status "Gerado com avisos" — nunca só `logger.warning`.
- **Valores censurados** (`<5`, `>100`, `Ausente`, `*`): parse explícito em
  função única; decida e documente como entram em média/limite.
- **Datas** `dd/mm/aaaa`: `pd.to_datetime(format='%d/%m/%Y', errors='coerce')` e
  conte os NaT — data inválida não pode sumir em silêncio.

## Formatação: no contexto, não no template

`montar_contexto` entrega **strings prontas** (`"98,7%"`, `"<1"`, `"-"`, `"março
de 2026"`, `"A, B e C"`, número por extenso). O template só posiciona. Lógica no
Jinja dentro do Word é impossível de testar e quebra ao editar no Word.
Mantenha helpers `fmt_pct`, `fmt_dec`, `fmt_medida`, `listar_para_texto`,
`numero_por_extenso` num módulo e teste cada um.

## Arquivos desta skill

| Arquivo | Quando ler/usar |
|---|---|
| `references/ingestion.md` | Ler Excel/CSV/banco, cabeçalho, normalização, período, validação |
| `references/persistence.md` | Schema por período, tabelas dinâmicas × explícitas, acumulados, transações |
| `references/docx-templating.md` | docxtpl, preparar o Word, schema de contexto, runs quebrados, gráficos, pós-processadores |
| `references/pdf-and-jobs.md` | LibreOffice headless, Docker, fila/job assíncrono, histórico |
| `references/web-app.md` | Flask factory, blueprints, auth, upload seguro, path traversal, deploy Nginx |
| `references/testing.md` | Banco em memória com tripwire, regressão numérica, validação de template |
| `scripts/excel_io.py` | `find_header_row`, `read_excel_smart`, `normalize_columns`, `detect_period`, `apply_rename_map`, `parse_censored` |
| `scripts/period_store.py` | `replace_period(engine, table, df, ano, mes)` transacional + `read_period` / `read_snapshot` |
| `scripts/docx_tools.py` | `replace_media`, `list_media`, `shade_cells`, `repeat_header_rows`, `rewrite_document_xml` |
| `scripts/render_report.py` | `render_docx` + `docx_to_pdf` + `generate_report` (hooks que falham propagam) |
| `scripts/validate_template.py` | CLI: variáveis do template × schema dummy; renderiza e acusa o que quebrou |

Copie os scripts para o projeto (ex.: `app/reporting/`) e adapte — são
dependentes só de pandas, SQLAlchemy, docxtpl, python-docx, openpyxl.

## Stack padrão (troque se houver motivo)

Python 3.11 · pandas + openpyxl (+ xlrd para `.xls`) · SQLAlchemy · SQLite
(Postgres se houver concorrência real) · docxtpl/python-docx · matplotlib (Agg)
· LibreOffice headless · Flask + Gunicorn · Docker + Nginx. Tecnologia chata é
vantagem: o cliente edita o template no próprio Word.

## Checklist de entrega

- [ ] Cada insumo com loader + validação de colunas + mensagem clara ao usuário
- [ ] Período validado (nome × conteúdo × informado) e bloqueio com evidência
- [ ] Reenvio idempotente; acumulados com propagação transacional
- [ ] Teste de regressão numérica contra relatório de referência
- [ ] Template validado com contexto dummy; schema versionado junto
- [ ] Pós-processadores com falha visível; PDF verificado (páginas, figura trocada)
- [ ] Histórico de emissão consistente com arquivos em disco
- [ ] Caminhos de arquivo do usuário confinados ao diretório (sem `../`)
- [ ] Segredos por variável de ambiente; sem admin padrão em produção
- [ ] Dados reais e banco fora do git
