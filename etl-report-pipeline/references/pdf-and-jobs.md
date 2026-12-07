# PDF, jobs e implantação

## LibreOffice headless

```
soffice -env:UserInstallation=file:///tmp/lo_<uuid> --headless --norestore \
        --convert-to pdf --outdir <dir> arquivo.docx
```
- Perfil isolado por conversão: evita "another instance is running" e permite
  conversões em paralelo (processos separados).
- Timeout explícito; confira que o `.pdf` existe (retorno 0 nem sempre basta).
- Fidelidade depende das **fontes**: instale as do template
  (`fonts-liberation`, `fonts-dejavu`, ou copie as `.ttf` corporativas para
  `/usr/share/fonts/` + `fc-cache -f`). Fonte faltando = quebra de página
  diferente do Word.
- Primeira conversão é lenta (~5–15 s, inicialização). Aceitável por relatório;
  para lotes, um worker dedicado.

Alternativas: `docx2pdf` (só Windows/Mac com Word), Gotenberg (container HTTP
com LibreOffice — bom para isolar), WeasyPrint (se o template for HTML).

## Não converter dentro da requisição

Render + conversão leva de segundos a minutos. Dentro da request com Gunicorn de
1 worker, o app inteiro trava, e o timeout do Gunicorn mata a conversão.

Mínimo viável sem infraestrutura extra:
1. `POST /relatorios/gerar` cria linha `report_job(status='pendente')` e retorna
   o id (HTTP 202).
2. Um worker (thread/processo único lendo a tabela, ou RQ/Celery se já houver
   Redis) processa em fila: `executando` → `gerado`/`erro`.
3. Front faz polling `GET /relatorios/job/<id>`.
Thread solta sem registro no banco perde o erro e some no restart — sempre
persista o estado do job.

## Saída em disco

`<OUTPUT>/<tipo>/<AAAA_MM>/relatorio_<tipo>_<AAAA_MM>_<timestamp>.{docx,pdf}`.
Gere num diretório temporário e mova ao final (`os.replace`): falha no meio não
apaga o último relatório bom. Guarde caminhos **relativos** no histórico.

## Docker

```dockerfile
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=America/Sao_Paulo
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui fonts-liberation fonts-dejavu tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml poetry.lock ./
RUN pip install poetry && poetry config virtualenvs.create false \
    && poetry install --only main --no-root
COPY . .
RUN useradd -m app && chown -R app /app
USER app
CMD ["gunicorn", "-b", "0.0.0.0:5000", "--workers=2", "--timeout=120", "wsgi:app"]
```
- Volumes: banco, uploads, relatórios gerados. Código não fica em volume em
  produção.
- Segredos via env com `${VAR:?obrigatória}` no compose de produção.
- TZ do container = TZ do negócio; armazene UTC e converta na exibição, ou
  tudo local — escolha uma e não misture.
- Caminhos: derive de uma raiz configurável (`DATA_DIR` env), nunca
  `/application/...` fixo no código (quebra fora do Docker).

## Nginx na frente

`client_max_body_size` para planilhas grandes; `proxy_read_timeout` maior que o
pior caso síncrono; prefixo de rota via `X-Forwarded-Prefix` + `ProxyFix`.
