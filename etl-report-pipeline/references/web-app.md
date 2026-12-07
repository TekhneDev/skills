# App web (Flask)

## Estrutura

```
app/
  __init__.py        create_app(): config, db, auth, blueprints
  config.py          tudo de env (DATA_DIR, DATABASE_URL, SECRET_KEY...)
  routers/           auth, envios (ingestão), preparar (acumulados),
                     relatorios (emissão+histórico), visualizar, dashboard
  pipeline/<tipo>/   loaders.py, tables.py, generate.py   (sem Flask!)
  reporting/         contexto_<tipo>.py, render_report.py, docx_tools.py, graficos.py
  models/            models.py (User, ReportHistory, ReportJob), period_store.py
  metadata/          JSON de cadastros, de-para, limites
  templates/         HTML; templates_docx/ separado
tests/
```
Regra: `pipeline/` e `reporting/` não importam Flask. As rotas só validam
entrada, chamam funções puras e traduzem erros em mensagens.

## Rotas típicas

| Rota | Faz |
|---|---|
| `POST /envios` | recebe lote do mês, valida, roda pipeline, grava tabelas |
| `GET/POST /preparar` | calcula índice acumulado de um mês, confere período, mostra progresso do ano |
| `POST /relatorios/gerar` | cria job de emissão (tipo, ano, mês) |
| `GET /relatorios` | histórico com status e downloads |
| `GET /relatorios/download/<id>/<fmt>` | serve arquivo do histórico |
| `GET /visualizar` | tabelas geradas, filtros por tipo/ano/mês |

## Upload seguro

- Limite de tamanho (`MAX_CONTENT_LENGTH`), extensões permitidas, `secure_filename`.
- Processe a partir de arquivo temporário; apague no `finally`.
- Valide o **lote inteiro** antes de processar; mensagens orientadas à usuária
  leiga ("renomeie o arquivo para `2026_3_base_bd.xlsx`").

## Caminhos vindos do usuário (path traversal)

Qualquer rota que recebe nome de arquivo (download, visualizar, apagar, zip) deve
confinar ao diretório:
```python
def safe_path(base: Path, name: str) -> Path:
    p = (base / name).resolve()
    if not p.is_relative_to(base.resolve()) or not p.is_file():
        abort(404)
    return p
```
Melhor ainda: rotas por **id** do banco (`/download/<int:id>`) e o caminho sai do
registro. Sem isso, `../database/app.sqlite3` em um form de "apagar
selecionados" apaga o banco.

## Autenticação

- Flask-Login (sessão) é o caminho mais simples para app de templates; JWT em
  cookie também serve. Em ambos: `HttpOnly`, `Secure` com HTTPS, `SameSite=Lax`,
  e **CSRF ligado** em formulários POST (Flask-WTF ou token JWT CSRF).
- Senha: `werkzeug.security` (pbkdf2/scrypt). Política mínima.
- Admin inicial por comando CLI (`flask create-admin`) ou env — nunca
  `admin/admin123` criado no boot.
- Decoradores `@login_required` / `@admin_required`; não depender de
  `before_request` com lista de exceções (fácil esquecer rota).
- CORS: desnecessário se front e back são o mesmo domínio. Se precisar, lista de
  origens explícita.

## UX para usuária não técnica

- Painel de progresso do ano: meses preenchidos/faltando, próximo sugerido.
- Bloqueio com evidência em vez de correção automática.
- Mensagem de erro diz **o que fazer**, não só o que quebrou.
- Pré-visualização das tabelas antes de emitir.
- Download da tabela acumulada formatada (`openpyxl`: cabeçalho negrito,
  bordas, larguras, formato `0.##`).

## Observabilidade

`logging` (não `print`), um logger por módulo, request id no log, e erro de
pipeline salvo com o traceback no registro do job. Mostre na tela um código
curto do erro que a equipe consiga achar no log.
