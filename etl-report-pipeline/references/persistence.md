# Persistência por período

## Modelo

Uma tabela por "tab" do relatório (`distrib_tab3_sintese`, `rural_tab5_indices`),
sempre com: `id`, `ano_referencia`, `mes_referencia`, `data_insercao` + colunas
de dados. Índice em `(ano_referencia, mes_referencia)`.

Por que guardar as **tabelas já transformadas** (e não só o bruto)?
- Emissão rápida e determinística: lê e formata, não recalcula.
- Reemitir um mês antigo não depende das planilhas originais.
- Dashboards leem as mesmas tabelas.

Guarde também o bruto (arquivo original em pasta `uploads/AAAA_MM/` ou tabela
`raw_*`) para auditoria e recálculo quando uma regra mudar.

## Esquema dinâmico × explícito

| | Dinâmico (cria tabela a partir do DataFrame) | Explícito (models/migrations) |
|---|---|---|
| Quando | protótipo, tabelas largas cujo conjunto de colunas varia (pivot de parâmetros) | tabelas de app (usuários, histórico, jobs), dados com chave estável |
| Risco | colunas novas entram por `ALTER TABLE ADD`, tipos inferidos do 1º lote; nomes sanitizados colidem (`Parâmetro (%)` → `parmetro` se removerem acentos em vez de transliterar) | precisa migration |

`scripts/period_store.py` faz o dinâmico com cuidado: translitera acentos,
detecta colisão, valida identificadores, só adiciona colunas.
Alternativa robusta para pivots: formato **longo** (`ano, mes, linha, coluna,
valor`) no banco e pivot na leitura — sem ALTER TABLE nunca.

## Idempotência

`replace_period` = `DELETE WHERE ano/mes` + `INSERT` na **mesma transação**.
- Reenvio do mesmo mês substitui; não duplica.
- Lote vazio apaga o período (não deixa dado velho).
- Count-then-delete fora da transação tem corrida: dois envios simultâneos
  inserem em dobro.

Vários writes que devem ficar consistentes (todas as tabs do lote, ou snapshots
propagados) → um `with engine.begin() as conn:` só, passando `conn`.

## Acumulados anuais (snapshot por mês)

Índices mensais que o relatório mostra como série do ano (jan..mês atual):
- Cada mês grava a **linha inteira do ano até ali** sob `mes_referencia = mês`.
- Relatório do mês M lê `mes_referencia = M` exato (não `MAX`, senão o de março
  mostra abril se abril já foi lançado).
- Corrigir mês antigo → `save_month_and_propagate`: reescreve o mês e aplica o
  valor em todos os snapshots posteriores, atomicamente.
- Ler snapshot anterior que falha por erro ≠ "não existe" → **propague o erro**.
  Tratar como vazio grava um acumulado só com o mês corrente (perde o ano).

## Produtor × consumidor

Quando a mesma tabela pode vir de dois fluxos (cálculo automático e upload
manual legado):
- Defina quem é **produtor**. O consumidor lê e **não regrava** o que leu (eco).
- Na pipeline, cada tabela gerada carrega `persistir: bool`; o loop de gravação
  respeita.
- Se o upload manual é permitido, ele é produtor explícito (vence, é gravado e
  também deve propagar para snapshots posteriores).

## Histórico de emissão

Tabela explícita `report_history`: tipo, ano, mês, usuário, status
(`Gerado` / `Gerado com avisos` / `Erro: …`), caminhos relativos, hash do
contexto (opcional, mostra se dois PDFs foram gerados dos mesmos dados).
Se o gerador apaga versões antigas do disco, marque as linhas antigas como
`substituido` — senão o download do histórico dá 404/500.

## SQLite em produção

Ok para 1 servidor, poucos usuários, escrita esporádica. Ative:
```python
@event.listens_for(engine, "connect")
def _pragmas(dbapi_conn, _):
    dbapi_conn.execute("PRAGMA journal_mode=WAL")
    dbapi_conn.execute("PRAGMA busy_timeout=5000")
    dbapi_conn.execute("PRAGMA foreign_keys=ON")
```
Backup = cópia com `sqlite3 db ".backup file"` (não `cp` com app escrevendo).
Banco **nunca** no git. Use uma só camada de acesso (SQLAlchemy) — misturar
`sqlite3.connect(path)` direto com o ORM faz testes com banco em memória lerem
o banco real.
