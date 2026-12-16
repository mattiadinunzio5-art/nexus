"""Controlli sulle risposte dei modelli AI.

Regola cardine: l'AI non può trasformare un'ipotesi in un fatto.
- Un'affermazione «documented_fact» deve citare almeno un'evidenza esistente,
  e il suo testo deve avere sovrapposizione sufficiente con le evidenze citate;
  altrimenti viene declassata (a «interpretation» o «hypothesis»), con nota.
- Gli id di evidenza inesistenti vengono rimossi e segnalati.
- Tipi sconosciuti diventano «hypothesis».
"""

from __future__ import annotations

import json
import re

from ..research.answer import coverage

VALID_TYPES = {"documented_fact", "interpretation", "hypothesis", "estimate", "missing"}
MIN_FACT_COVERAGE = 0.35
# Fatto in italiano su una fonte in un'altra lingua (es. il discorso di Marshall in inglese): una parafrasi fedele
# condivide poche parole con la fonte, quindi la soglia lessicale è più bassa e il giudizio resta al verificatore AI.
MIN_FACT_COVERAGE_CROSSLANG = 0.2


class ParseError(ValueError):
    pass


def parse_json(text: str) -> dict:
    """Estrae il primo oggetto JSON dalla risposta (tollerando testo o recinti ``` attorno)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    if start < 0:
        raise ParseError("La risposta del modello non contiene JSON.")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start : i + 1])
                except json.JSONDecodeError as exc:
                    raise ParseError(f"JSON non valido: {exc}") from exc
                if not isinstance(obj, dict):
                    raise ParseError("Il JSON non è un oggetto.")
                return obj
    raise ParseError("JSON incompleto nella risposta del modello.")


def _support(cov: float) -> str:
    return "strong" if cov >= 0.75 else "partial" if cov >= 0.4 else "weak" if cov > 0 else "none"


def validate_claims(raw: object, evidence: dict[str, dict]) -> tuple[list[dict], list[str]]:
    issues: list[str] = []
    if not isinstance(raw, list):
        return [], ["Il modello non ha restituito un elenco di affermazioni."]
    out = []
    for i, c in enumerate(raw[:30], start=1):
        if not isinstance(c, dict) or not str(c.get("text", "")).strip():
            issues.append(f"Affermazione {i} scartata: formato non valido.")
            continue
        text = str(c["text"]).strip()[:2000]
        ctype = c.get("type") if c.get("type") in VALID_TYPES else "hypothesis"
        if c.get("type") not in VALID_TYPES:
            issues.append(f"Affermazione {i}: tipo '{c.get('type')}' sconosciuto, trattata come ipotesi.")
        cited = [str(e) for e in (c.get("evidence") or []) if isinstance(e, (str, int))]
        valid = [e for e in cited if e in evidence]
        if len(valid) < len(cited):
            issues.append(f"Affermazione {i}: rimossi riferimenti inesistenti {sorted(set(cited) - set(valid))}.")
        note = str(c.get("note", ""))[:500]
        cov = max((coverage(text, evidence[e]["text"]) for e in valid), default=0.0)
        crosslang = bool(valid) and _other_language(text, [evidence[e]["text"] for e in valid])
        # Su una fonte in un'altra lingua la copertura lessicale sottostima il sostegno: si riporta alla scala italiana.
        eff = min(1.0, cov * MIN_FACT_COVERAGE / MIN_FACT_COVERAGE_CROSSLANG) if crosslang else cov
        if ctype == "documented_fact":
            if not valid:
                ctype = "hypothesis"
                note = "Declassata: presentata come fatto ma senza evidenze valide. " + note
                issues.append(f"Affermazione {i}: 'fatto' senza evidenze → ipotesi.")
            elif eff < MIN_FACT_COVERAGE and not _series_figures_match(text, [evidence[e] for e in valid]):
                ctype = "interpretation"
                note = "Declassata: il testo non corrisponde abbastanza alle evidenze citate. " + note
                issues.append(f"Affermazione {i}: 'fatto' poco aderente alle evidenze → interpretazione.")
        if ctype == "missing":
            valid = []
        out.append({"type": ctype, "text": text, "evidence": valid, "support": _support(eff) if valid else "none",
                    "coverage": round(cov, 2), "note": note.strip()})
    return out, issues


def _other_language(claim: str, sources: list[str]) -> bool:
    """Affermazione italiana e fonti citate tutte in inglese."""
    from .completeness import is_english

    return bool(sources) and not is_english(claim) and all(is_english(t[:2000]) for t in sources)


def _series_figures_match(claim: str, cited: list[dict]) -> bool:
    """Un fatto sui valori di una serie (es. «il PIL pro capite passò da 4.498 a 6.371») si giudica sulle cifre, non sulle
    parole: l'etichetta della serie è in inglese («GDP per capita») e il testo della serie è fatto di numeri. Se tutte
    le cifre della frase (almeno due, anni esclusi) sono valori delle serie citate, la frase non si declassa."""
    from .workflow import _derived_only, _figures

    series = [e for e in cited if e.get("kind") == "series"]
    if not series:
        return False
    vals = [x for e in series for _, x in ((e.get("stats") or {}).get("window") or {}).get("values") or [] if x is not None]
    vals += [w for e in series for w, _ in _figures(e.get("text", ""))]
    figs = [(v, pos) for v, pos in _figures(claim) if not 1800 <= v <= 2100]
    if len(figs) < 2 or not vals:
        return False
    plain = [v for v, pos in figs if "%" not in claim[pos:pos + 12]]
    if not plain or not all(any(abs(w - v) <= max(abs(v) * 0.001, 0.0001) for w in vals) for v in plain):
        return False
    pct = [(v, pos) for v, pos in figs if "%" in claim[pos:pos + 12]]
    return not pct or _derived_only({"reason": "%"}, {"text": claim, "evidence": ["S"]},
                                    {"S": {"text": " ".join(str(x) for x in vals)}})
