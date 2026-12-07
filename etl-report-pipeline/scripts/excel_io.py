"""Robust loading of messy Excel/CSV exports.

Dependencies: pandas, openpyxl (xlsx), xlrd (legacy .xls).

Typical loader:

    hdr = find_header_row(path, anchors={"Data Coleta", "Amostra"})
    df = read_excel_smart(path, anchors={"Data Coleta", "Amostra"})
    df = normalize_columns(df)              # optional: strip accents/spaces
    require_columns(df, {"Data Coleta", "Análise", "Resultado"}, source=path)
    df = apply_rename_map(df, "Sistema", rename_map)   # {"novo": "conhecido"}
    ano, mes, share = detect_period(df, "Data Coleta")
    df = filter_period(df, "Data Coleta", ano, mes)
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Iterable

import pandas as pd


class InputFileError(ValueError):
    """Problem with a user-supplied file. Message is safe to show to the user."""


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def find_header_row(path, anchors: Iterable[str], max_rows: int = 30, sheet_name=0) -> int:
    """Return the 0-based index of the first row containing any anchor column name.

    Exports often ship a variable number of preamble rows (title, filters,
    blank lines). Anchors make detection deterministic; never hardcode skiprows.
    """
    preview = _read_raw(path, nrows=max_rows, sheet_name=sheet_name)
    wanted = {_clean(a) for a in anchors}
    for idx, row in preview.iterrows():
        if wanted & {_clean(v) for v in row.tolist()}:
            return int(idx)
    raise InputFileError(
        f"Cabeçalho não encontrado nas {max_rows} primeiras linhas de "
        f"{Path(str(getattr(path, 'filename', path))).name} "
        f"(procurando por {sorted(anchors)})."
    )


def read_excel_smart(path, anchors: Iterable[str], sheet_name=0, **kwargs) -> pd.DataFrame:
    """Read a sheet whose header position varies, using anchor columns."""
    header = find_header_row(path, anchors, sheet_name=sheet_name)
    if hasattr(path, "seek"):
        path.seek(0)
    df = _read(path, header=header, sheet_name=sheet_name, **kwargs)
    df.columns = [str(c).strip() for c in df.columns]
    return df.dropna(how="all")


def _read_raw(path, nrows, sheet_name):
    if hasattr(path, "seek"):
        path.seek(0)
    df = _read(path, header=None, nrows=nrows, sheet_name=sheet_name)
    if hasattr(path, "seek"):
        path.seek(0)
    return df


def _read(path, **kwargs):
    name = str(getattr(path, "filename", path)).lower()
    if name.endswith(".csv"):
        kwargs.pop("sheet_name", None)
        return pd.read_csv(path, sep=None, engine="python", **kwargs)
    return pd.read_excel(path, **kwargs)


def _clean(v) -> str:
    return "" if pd.isna(v) else str(v).strip().casefold()


# ---------------------------------------------------------------------------
# Normalization / validation
# ---------------------------------------------------------------------------

def strip_accents(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def normalize_columns(df: pd.DataFrame, accents: bool = True) -> pd.DataFrame:
    """Trim, collapse spaces and (optionally) strip accents from column names."""
    cols = pd.Index([" ".join(str(c).split()) for c in df.columns])
    if accents:
        cols = pd.Index([strip_accents(c) for c in cols])
    out = df.copy()
    out.columns = cols
    return out


def require_columns(df: pd.DataFrame, required: Iterable[str], source="arquivo") -> None:
    missing = sorted(set(required) - set(df.columns))
    if missing:
        raise InputFileError(
            f"{Path(str(getattr(source, 'filename', source))).name}: colunas obrigatórias "
            f"ausentes: {', '.join(missing)}."
        )


def load_rename_map(path) -> dict:
    """JSON de-para {"nome novo na fonte": "nome conhecido pelo sistema"}."""
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def apply_rename_map(df: pd.DataFrame, column: str, mapping: dict) -> pd.DataFrame:
    """Rewrite renamed source values to the canonical name, at load time.

    Do NOT add the new names to the master registry instead: tables built with
    reindex(registry_keys) would get one extra row per alias.
    """
    if not mapping or column not in df.columns:
        return df
    out = df.copy()
    out[column] = out[column].replace(mapping)
    return out


def merge_equivalent_values(df, key_cols, name_col, mapping, prefer_existing=True):
    """Map synonym names (e.g. 'pH de Campo' -> 'pH') per key.

    When the same key already has a row under the canonical name, the synonym
    row is dropped (canonical/lab value wins) instead of creating a duplicate.
    """
    if not mapping:
        return df
    out = df.copy()
    is_syn = out[name_col].isin(mapping)
    out.loc[is_syn, "_canon"] = out.loc[is_syn, name_col].map(mapping)
    out.loc[~is_syn, "_canon"] = out.loc[~is_syn, name_col]
    if prefer_existing:
        has_canon = (
            out[~is_syn].groupby(key_cols)[name_col].apply(set).rename("_present")
        )
        out = out.join(has_canon, on=key_cols)
        clash = is_syn & out.apply(
            lambda r: isinstance(r["_present"], set) and r["_canon"] in r["_present"], axis=1
        )
        out = out[~clash].drop(columns="_present")
    out[name_col] = out["_canon"]
    return out.drop(columns="_canon")


# ---------------------------------------------------------------------------
# Periods and dates
# ---------------------------------------------------------------------------

def parse_dates(df, col, fmt="%d/%m/%Y", max_invalid_share=0.0):
    """Parse a date column; raise if more than max_invalid_share became NaT."""
    out = df.copy()
    raw = out[col]
    parsed = pd.to_datetime(raw, format=fmt, errors="coerce")
    # values already datetime-like from Excel keep their value
    already = pd.to_datetime(raw.where(raw.map(lambda v: hasattr(v, "year"))), errors="coerce")
    parsed = parsed.fillna(already)
    invalid = parsed.isna() & raw.notna()
    if len(out) and invalid.mean() > max_invalid_share:
        exemplos = raw[invalid].astype(str).head(3).tolist()
        raise InputFileError(
            f"{int(invalid.sum())} data(s) inválida(s) na coluna '{col}' (ex.: {exemplos})."
        )
    out[col] = parsed
    return out


def detect_period(df, date_col, min_share=0.5):
    """Return (ano, mes, share) of the dominant month in date_col.

    Raises if no month holds at least min_share of the rows: mixed files must
    be fixed by a human, not guessed.
    """
    dates = pd.to_datetime(df[date_col], errors="coerce", dayfirst=True).dropna()
    if dates.empty:
        raise InputFileError(f"Nenhuma data válida na coluna '{date_col}'.")
    counts = dates.dt.to_period("M").value_counts()
    top, n = counts.index[0], int(counts.iloc[0])
    share = n / len(dates)
    if share < min_share:
        raise InputFileError(
            f"Arquivo mistura períodos: o mês mais frequente ({top.month:02d}/{top.year}) "
            f"tem só {share:.0%} das amostras."
        )
    return top.year, top.month, share


def filter_period(df, date_col, ano, mes):
    d = pd.to_datetime(df[date_col], errors="coerce", dayfirst=True)
    return df[(d.dt.year == ano) & (d.dt.month == mes)].copy()


def period_from_filename(name: str):
    """'2026_3_base_bd.xlsx' -> (2026, 3) or None."""
    parts = Path(name).name.split("_", 2)
    if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
        ano, mes = int(parts[0]), int(parts[1])
        if ano >= 1900 and 1 <= mes <= 12:
            return ano, mes
    return None


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------

def parse_censored(value):
    """Parse lab-style values. Returns (number | None, qualifier).

    '12,5' -> (12.5, '='); '<5' -> (5.0, '<'); '>100' -> (100.0, '>');
    'Ausente'/'Presente'/'*'/'' -> (None, text). Callers decide how '<' enters
    means and limit checks — keep that decision in ONE place.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None, ""
    if isinstance(value, (int, float)):
        return float(value), "="
    s = str(value).strip().replace(",", ".")
    qual = "="
    if s[:1] in "<>":
        qual, s = s[0], s[1:].strip()
    try:
        return float(s), qual
    except ValueError:
        return None, str(value).strip()


def to_float(value):
    """Number or None, accepting '1.234,5' and '1234.5'."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def ensure_columns(df: pd.DataFrame, columns: list) -> pd.DataFrame:
    """Select columns that may not exist this period (pivot output).

    Use instead of df[columns]: missing parameter -> empty column, not KeyError.
    """
    return df.reindex(columns=columns)
