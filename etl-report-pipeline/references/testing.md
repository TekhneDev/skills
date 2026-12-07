# Testes

## Pirâmide para este tipo de app

1. **Funções puras** (maioria): loaders com DataFrame/arquivo pequeno,
   transformações, formatadores pt-BR, `_montar_<secao>`.
2. **Regressão numérica**: o cálculo reproduz o relatório de referência
   (planilha/notebook validado pelo cliente). Fixture com dados reais mínimos e
   valores esperados copiados do relatório oficial.
3. **Contrato template**: `validate_template.py` em CI; `set(contexto) ==
   set(dummy_context())`.
4. **Rotas** com cliente de teste e banco em memória.
5. **Fim a fim** (opcional, marcado `@pytest.mark.slow`): gera DOCX+PDF de um
   mês de fixture e confere tabelas com `table_texts`.

## Banco de teste isolado — com tripwire

O engine do SQLAlchemy liga na URI no momento do `create_app()`. Mudar
`app.config` depois **não** reconecta — o teste roda contra o banco real e
`drop_all()` apaga produção. Faça:

```python
@pytest.fixture(scope="session")
def app():
    os.environ["DATABASE_URL"] = "sqlite:///:memory:"   # antes do create_app (config lê env)
    app = create_app()
    with app.app_context():
        url = str(db.engine.url)
        if ":memory:" not in url:
            pytest.exit(f"TRIPWIRE: testes apontando para {url}", returncode=2)
        db.create_all()
        yield app
        db.drop_all()
```
Código que abre `sqlite3.connect(caminho_fixo)` por fora do ORM escapa disso —
passe sempre o engine/conn.

## Casos que valem teste (todos vieram de bugs reais)

- Mês sem um parâmetro no pivot → tabela gera coluna vazia, não KeyError.
- Fonte renomeou valor → de-para aplicado, número de linhas não muda.
- Cabeçalho em linha 2 vs 5 → mesmo DataFrame.
- Período informado ≠ detectado → nada gravado.
- Reenvio do mesmo mês → contagem de linhas igual.
- Corrigir fevereiro com março/abril salvos → snapshots de março/abril
  atualizados.
- Erro de leitura do snapshot anterior → exceção, acumulado intacto.
- Pós-processador sem a imagem alvo → emissão falha/avisa.
- Valor censurado fora do índice quando a regra manda.
- Rotas de arquivo com `../` → 404.

## Fixtures

Pasta `tests/fixtures/` com planilhas **anonimizadas e reduzidas** (10–50
linhas). Nunca dados reais completos no repositório.
