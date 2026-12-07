"""Period-keyed table storage (ano, mes) with idempotent, transactional replace.

Dependencies: pandas, SQLAlchemy >= 1.4.

Every table gets fixed columns: id, ano_referencia, mes_referencia, data_insercao.
Re-sending a period replaces it entirely (DELETE + INSERT in one transaction),
so uploads are idempotent and an empty result clears stale data.

    engine = create_engine("sqlite:///app/data/app.sqlite3")
    replace_period(engine, "distrib_tab3_sintese", df, ano=2026, mes=3)
    df = read_period(engine, "distrib_tab3_sintese", ano=2026, mes=3)

    # several tables (or several snapshots) atomically:
    with engine.begin() as conn:
        replace_period(conn, "acumulado", df_mar, 2026, 3)
        replace_period(conn, "acumulado", df_abr, 2026, 4)

Table/column names come from code, never from user input; they are still
validated against a strict pattern because they are interpolated into SQL.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import (
    Column, DateTime, Float, Integer, MetaData, Table, Text, Boolean, inspect, text,
)
from sqlalchemy.engine import Connection, Engine

FIXED = ("id", "ano_referencia", "mes_referencia", "data_insercao")
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def sanitize_name(name) -> str:
    """'Parâmetro (%)' -> 'parametro'. Accents are transliterated, not dropped."""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^0-9a-zA-Z_]+", "_", s.lower()).strip("_")
    s = re.sub(r"_+", "_", s)
    if not s or s[0].isdigit():
        s = f"c_{s}" if s else "col"
    if s in FIXED:
        s = f"dados_{s}"
    return s


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"Identificador SQL inválido: {name!r}")
    return name


def _sa_type(dtype):
    if pd.api.types.is_bool_dtype(dtype):
        return Boolean()
    if pd.api.types.is_integer_dtype(dtype):
        return Integer()
    if pd.api.types.is_float_dtype(dtype):
        return Float()
    if pd.api.types.is_datetime64_any_dtype(dtype):
        return DateTime()
    return Text()


def _validate_period(ano, mes):
    ano, mes = int(ano), int(mes)
    if ano < 1900 or not 1 <= mes <= 12:
        raise ValueError(f"Período inválido: {mes}/{ano}")
    return ano, mes


def _ensure_table(conn: Connection, table: str, df: pd.DataFrame, colmap: dict) -> None:
    insp = inspect(conn)
    if not insp.has_table(table):
        md = MetaData()
        cols = [
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("ano_referencia", Integer, nullable=False, index=True),
            Column("mes_referencia", Integer, nullable=False, index=True),
            Column("data_insercao", DateTime),
        ]
        cols += [Column(colmap[c], _sa_type(df[c].dtype)) for c in df.columns]
        Table(table, md, *cols).create(conn)
        return
    existing = {c["name"] for c in insp.get_columns(table)}
    for c in df.columns:
        name = colmap[c]
        if name not in existing:  # additive schema evolution only
            typ = _sa_type(df[c].dtype).compile(dialect=conn.dialect)
            conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{_ident(name)}" {typ}'))


def replace_period(bind, table: str, df: pd.DataFrame, ano: int, mes: int) -> int:
    """Replace all rows of (ano, mes) in `table` with `df`. Returns rows inserted.

    `bind` may be an Engine (own transaction) or a Connection (caller's
    transaction — use this to make several writes atomic).
    """
    ano, mes = _validate_period(ano, mes)
    table = _ident(sanitize_name(table))
    if isinstance(bind, Engine):
        with bind.begin() as conn:
            return replace_period(conn, table, df, ano, mes)

    conn: Connection = bind
    if df is None or df.empty:
        if inspect(conn).has_table(table):
            conn.execute(
                text(f'DELETE FROM "{table}" WHERE ano_referencia=:a AND mes_referencia=:m'),
                {"a": ano, "m": mes},
            )
        return 0

    colmap = {c: _ident(sanitize_name(c)) for c in df.columns}
    if len(set(colmap.values())) != len(colmap):
        raise ValueError(f"Colunas colidem após sanitizar: {colmap}")
    _ensure_table(conn, table, df, colmap)

    conn.execute(
        text(f'DELETE FROM "{table}" WHERE ano_referencia=:a AND mes_referencia=:m'),
        {"a": ano, "m": mes},
    )
    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    records = [
        {**{colmap[k]: _py(v) for k, v in row.items()},
         "ano_referencia": ano, "mes_referencia": mes, "data_insercao": agora}
        for row in df.to_dict(orient="records")
    ]
    cols = list(records[0])
    conn.execute(
        text(
            f'INSERT INTO "{table}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
            f'VALUES ({", ".join(":" + c for c in cols)})'
        ),
        records,
    )
    return len(records)


def _py(v):
    """pandas/numpy scalar -> plain Python value the DB driver accepts."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    return v.item() if hasattr(v, "item") else v


def table_exists(bind, table: str) -> bool:
    return inspect(bind).has_table(_ident(sanitize_name(table)))


def read_period(bind, table: str, ano: int, mes: int, drop_fixed=True) -> pd.DataFrame:
    """Rows of one period. Missing table -> empty DataFrame; other errors RAISE.

    Never turn a read error into "no data" when the result feeds a write:
    that is how accumulated tables get silently wiped.
    """
    table = _ident(sanitize_name(table))
    if not table_exists(bind, table):
        return pd.DataFrame()
    q = text(
        f'SELECT * FROM "{table}" WHERE ano_referencia=:a AND mes_referencia=:m ORDER BY id'
    )
    with _conn(bind) as conn:
        df = pd.read_sql_query(q, conn, params={"a": int(ano), "m": int(mes)})
    return df.drop(columns=[c for c in FIXED if c in df.columns]) if drop_fixed else df


def months_saved(bind, table: str, ano: int) -> list[int]:
    table = _ident(sanitize_name(table))
    if not table_exists(bind, table):
        return []
    with _conn(bind) as conn:
        rows = conn.execute(
            text(f'SELECT DISTINCT mes_referencia FROM "{table}" WHERE ano_referencia=:a ORDER BY 1'),
            {"a": int(ano)},
        )
        return [int(r[0]) for r in rows]


def read_snapshot(bind, table: str, ano: int, up_to_month: int, drop_fixed=True) -> pd.DataFrame:
    """Latest snapshot of the year with mes_referencia <= up_to_month."""
    meses = [m for m in months_saved(bind, table, ano) if m <= up_to_month]
    if not meses:
        return pd.DataFrame()
    return read_period(bind, table, ano, max(meses), drop_fixed=drop_fixed)


class _conn:
    """Context manager accepting Engine or Connection."""

    def __init__(self, bind):
        self.bind, self.own = bind, isinstance(bind, Engine)

    def __enter__(self):
        self.c = self.bind.connect() if self.own else self.bind
        return self.c

    def __exit__(self, *exc):
        if self.own:
            self.c.close()


# ---------------------------------------------------------------------------
# Accumulated yearly tables (one column per month, snapshot per month)
# ---------------------------------------------------------------------------

MESES_ABREV = {1: "jan", 2: "fev", 3: "mar", 4: "abr", 5: "mai", 6: "jun",
               7: "jul", 8: "ago", 9: "set", 10: "out", 11: "nov", 12: "dez"}


def order_month_columns(df: pd.DataFrame, key_col="parametro") -> pd.DataFrame:
    """Months added later via ALTER TABLE come back at the end; restore jan..dez."""
    if df.empty:
        return df
    meses = [c for c in MESES_ABREV.values() if c in df.columns]
    others = [c for c in df.columns if c not in meses and c != key_col]
    return df[[key_col] + meses + others]


def read_wide(bind, table: str, ano: int, mes: int, key_col="parametro") -> pd.DataFrame:
    """Accumulated snapshot exactly for (ano, mes) — what the month's report shows."""
    return order_month_columns(read_period(bind, table, ano, mes), key_col)


def build_wide(values: dict, mes: int, params: list[str], previous: pd.DataFrame | None,
               key_col="parametro") -> pd.DataFrame:
    """Add/overwrite month `mes` on a wide table (key_col x jan..dez)."""
    col = MESES_ABREV[mes]
    if previous is not None and not previous.empty:
        df = previous[[key_col] + [c for c in MESES_ABREV.values() if c in previous]].copy()
    else:
        df = pd.DataFrame({key_col: params})
    df = df.set_index(key_col).reindex(params).reset_index()
    df[col] = df[key_col].map(values)
    ordered = [key_col] + [c for c in MESES_ABREV.values() if c in df.columns]
    return df[ordered]


def save_month_and_propagate(engine: Engine, table: str, ano: int, mes: int,
                             values: dict, params: list[str], key_col="parametro") -> pd.DataFrame:
    """Write month snapshot and patch every later snapshot — atomically."""
    with engine.begin() as conn:
        later = [m for m in months_saved(conn, table, ano) if m > mes]
        base = read_snapshot(conn, table, ano, mes)
        df_mes = build_wide(values, mes, params, base, key_col)
        replace_period(conn, table, df_mes, ano, mes)
        for m in later:
            snap = read_period(conn, table, ano, m)
            replace_period(conn, table, build_wide(values, mes, params, snap, key_col), ano, m)
    return df_mes
