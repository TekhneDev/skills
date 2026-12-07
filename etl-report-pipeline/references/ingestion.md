# Ingestão: planilhas, CSV e bancos

## Contrato de entrada

Defina **por escrito** (README ou `metadata/inputs.json`), para cada fonte:

| Campo | Exemplo |
|---|---|
| nome padrão | `AAAA_M_base_bd.xlsx` (período no prefixo) |
| obrigatório? | sim / opcional (ex.: tabela acumulada que pode vir do banco) |
| colunas-âncora | `{"Data Coleta", "Amostra"}` — para achar o cabeçalho |
| colunas obrigatórias | lista; validar e citar as que faltam |
| coluna de data + formato | `Data Coleta`, `%d/%m/%Y` |
| valores especiais | `<5`, `Ausente`, `*`, vírgula decimal |

Valide o lote **antes** de processar: nomes, período igual em todos, obrigatórios
presentes, duplicados. Se a validação vier depois, um `KeyError` de coluna
interna aparece como "arquivo não enviado" — mensagem errada para a usuária.

## Loader padrão (uma função por fonte)

```python
from excel_io import read_excel_smart, require_columns, apply_rename_map, parse_dates, filter_period

def ler_amostras(path, ano, mes) -> pd.DataFrame:
    df = read_excel_smart(path, anchors={"Data Coleta", "Amostra"})
    require_columns(df, REQUIRED_AMOSTRAS, source=path)
    df = apply_rename_map(df, "Sistema", load_rename_map("metadata/sistemas_rename.json"))
    df = merge_equivalent_values(df, ["Amostra"], "Análise", load_rename_map("metadata/analises_equivalentes.json"))
    df = parse_dates(df, "Data Coleta")
    return filter_period(df, "Data Coleta", ano, mes)
```

Toda normalização acontece **no loader**, uma vez; todas as tabelas e índices a
jusante veem um único vocabulário.

## Configuração em JSON, não em código

`metadata/` guarda: cadastro mestre (sistemas → região), lista de parâmetros e
limites, de-para de renomeações, colunas obrigatórias. Mudança de vocabulário
da fonte = uma linha no JSON, sem deploy de código. O cadastro mestre define as
**linhas** das tabelas (`reindex(cadastro)`) — por isso aliases vão no de-para,
nunca no cadastro.

## Período

Três fontes de verdade podem divergir: nome do arquivo, dados (coluna de data) e
o que a usuária digitou. Regra:
1. Detecte o mês dominante (`detect_period`, exige ≥50% das linhas).
2. Compare com nome/informado. Divergiu → **bloqueie**, mostre painel de evidência
   ("informado 03/2026, arquivo contém 04/2026"), não grave nada.
3. Grave sob o período detectado (alinha com como as tabelas mensais filtram).

Não invente lógica de "mês anterior" (ex.: "upload em abril = dados de março"):
gerou deslocamento de um mês em produção.

## Excel: armadilhas

- `.xls` legado precisa de `xlrd`; exports "xls" às vezes são HTML — tente
  `pd.read_html` se `xlrd` falhar.
- Células mescladas → `NaN` nas linhas seguintes: `ffill()` só nas colunas de
  agrupamento.
- Números como texto com vírgula: `to_float`. Não use `astype(float)` direto.
- Datas que o Excel já converteu chegam como `datetime`; texto chega como str —
  `parse_dates` trata os dois.
- Linha de total no final da planilha: remova explicitamente (procure "Total").
- `pivot_table(aggfunc='first')` esconde duplicatas — conte duplicados antes e
  avise.
- Colunas criadas por pivot dependem do mês → `ensure_columns`/`reindex`.

## Banco como fonte

```python
from sqlalchemy import create_engine, text
src = create_engine(os.environ["SOURCE_DB_URL"])   # read-only user
df = pd.read_sql_query(text("SELECT ... WHERE data >= :ini AND data < :fim"), src,
                       params={"ini": ini, "fim": fim})
```
- Sempre parametrize; intervalos meio-abertos `[ini, fim)` para datas.
- Usuário somente leitura na fonte. Copie o recorte do período para o banco do
  app (mesmo `replace_period`) — o relatório fica reprodutível mesmo se a fonte
  mudar depois.
- Volumes grandes: `chunksize=` e agregue no SQL quando possível.

## Valores censurados e qualitativos

`parse_censored` devolve `(número, qualificador)`. Decida e documente:
- `<LQ` em média: usar LQ/2, LQ, ou excluir? (Escolha uma, teste, cite no rodapé.)
- `<LQ` em verificação de limite máximo: nunca excede.
- Qualitativos (`Ausente/Presente`) vão para contagens, não médias.
- Resultado censurado de um parâmetro **não deve entrar no índice** se a regra
  do órgão regulador assim disser — caso real: flúor censurado distorcia o IFQ.
