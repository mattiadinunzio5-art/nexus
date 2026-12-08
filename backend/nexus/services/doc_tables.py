"""Tabelle di dati nei documenti → serie storiche, senza ricopiarle a mano.

Si riconoscono le righe «data + numeri» (es. «1992-09 806,9 15,00», «settembre 1992 806,9»): almeno 4 righe con date
crescenti e lo stesso numero di colonne formano una tabella. La serie creata cita documento e pagina come fonte; i
valori vanno comunque confrontati con l'originale (l'estrazione da PDF può sbagliare un numero)."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.errors import ValidationFailedError
from ..models import DocumentChunk, Source, User

_MONTHS = {"gen": 1, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "may": 5, "giu": 6, "jun": 6, "lug": 7, "jul": 7,
           "ago": 8, "aug": 8, "set": 9, "sep": 9, "ott": 10, "oct": 10, "nov": 11, "dic": 12, "dec": 12}
_NUM = r"[-–]?\d{1,3}(?:[.,]\d{3})*(?:[.,]\d+)?%?|[-–]?\d+(?:[.,]\d+)?%?"
_ROW = re.compile(
    r"(?<![\w.,])(?:(?P<mon>(?:gen|feb|mar|apr|mag|may|giu|jun|lug|jul|ago|aug|set|sep|ott|oct|nov|dic|dec)[a-z]*\.?)\s+)?"
    r"(?P<year>1[6-9]\d\d|20\d\d)(?:[-/](?P<mm>0?[1-9]|1[0-2])(?!\d))?(?P<vals>(?:\s+(?:" + _NUM + r")(?![\w-])){1,8})", re.I)
MIN_ROWS = 4
MAX_TABLES = 30


def parse_number(tok: str) -> float | None:
    t = tok.replace("–", "-").rstrip("%")
    if "," in t and "." in t:  # l'ultimo separatore è quello dei decimali
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif t.count(",") == 1 and not re.search(r",\d{3}$", t):
        t = t.replace(",", ".")
    elif t.count(".") == 1 and re.search(r"^-?\d{1,3}\.\d{3}$", t):
        t = t.replace(".", "")  # «1.239» = milleduecentotrentanove (formato italiano)
    else:
        t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def _date(m) -> str:
    y = m.group("year")
    if m.group("mm"):
        return f"{y}-{int(m.group('mm')):02d}"
    if m.group("mon"):
        return f"{y}-{_MONTHS[m.group('mon')[:3].lower()]:02d}"
    return y


def tables_in_text(text: str) -> list[list[tuple[str, list[float]]]]:
    rows = []
    for m in _ROW.finditer(text or ""):
        vals = [parse_number(t) for t in m.group("vals").split()]
        if any(v is None for v in vals):
            continue
        rows.append((_date(m), vals, m.start()))
    tables, cur = [], []
    for r in rows:
        if cur and (len(r[1]) != len(cur[-1][1]) or r[0] <= cur[-1][0] or len(r[0]) != len(cur[-1][0])):
            if len(cur) >= MIN_ROWS:
                tables.append(cur)
            cur = []
        cur.append(r)
    if len(cur) >= MIN_ROWS:
        tables.append(cur)
    # Una «tabella» fatta solo di anni (es. un elenco di date) non è un dato.
    return [[(d, v) for d, v, _ in t] for t in tables if not all(all(1600 <= x <= 2100 and x == int(x) for x in v) for _, v, _ in t)]


def find_tables(db: Session, user: User, document_id: int) -> list[dict]:
    from .documents import get_document

    doc = get_document(db, user, document_id)
    out = []
    for c in db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == doc.id).order_by(DocumentChunk.ordinal)):
        for t in tables_in_text(c.text):
            out.append({"index": len(out), "chunk_id": c.id, "page": c.page, "locator": c.locator, "columns": len(t[0][1]),
                        "rows": [[d, v] for d, v in t], "first": t[0][0], "last": t[-1][0]})
            if len(out) >= MAX_TABLES:
                return out
    return out


def create_series(db: Session, user: User, document_id: int, index: int, column: int, name: str, unit: str, category: str):
    from . import finance
    from .documents import get_document

    doc = get_document(db, user, document_id)
    tables = find_tables(db, user, document_id)
    if not 0 <= index < len(tables) or not 0 <= column < tables[index]["columns"]:
        raise ValidationFailedError("Tabella o colonna non trovata nel documento: ricarica l'elenco delle tabelle.")
    t = tables[index]
    where = f"p. {t['page']}" if t["page"] else (t["locator"] or f"tabella {index + 1}")
    src = db.get(Source, doc.source_id) if doc.source_id else None
    csv = "date,value\n" + "\n".join(f"{d},{v[column]}" for d, v in t["rows"])
    s, warnings = finance.import_csv(
        db, user, name=name.strip(), text=csv, unit=unit.strip(), category=category, date_col="date", value_col="value",
        source_label=f"{doc.title}, {where}, colonna {column + 1} (tabella letta da NEXUS: confrontala con l'originale)"[:500],
        source_url=(src.url if src is not None and src.url else doc.origin_url or "")[:1000])
    return s, warnings + ["Valori letti dal testo del documento: controllali sull'originale prima di usarli."]
