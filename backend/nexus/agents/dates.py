"""Date ed eventi: quale evento accade in quale giorno, secondo le fonti e secondo le affermazioni del rapporto.

- Ogni evento di una frase (uscita, riallineamento) si abbina alla data più vicina nella stessa frase, a meno che in
  mezzo ci sia uno spostamento di tempo («pochi giorni dopo», «successivamente») o che l'evento sia negato.
- Dalle fonti si ricava la stessa cosa: «il 13 settembre» → {riallineamento}. Le fonti autorevoli sono le primarie;
  se il progetto non ne ha di classificate, valgono tutti i passaggi.
- Un'affermazione che lega un evento a un giorno che le fonti autorevoli legano solo ad altri eventi è smentita.

Il modulo non riscrive date: segnala. L'unica sostituzione è quella dei riferimenti relativi («venerdì scorso»)
quando la data del documento citato li rende univoci, con una nota che lo dice."""

from __future__ import annotations

import re
from datetime import date, timedelta

MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
          "novembre", "dicembre"]
DAY_DATE = re.compile(r"\b([0-3]?\d)\s+(" + "|".join(MONTHS) + r")(?:\s+(1[6-9]\d\d|20\d\d))?", re.I)
EVENTS = {"uscita": re.compile(r"sospe[snz]|uscit|uscì|uscirono|esclus|abbandon|fluttua|lasciò|lascia(?:re|to) (?:lo|gli)", re.I),
          "riallineamento": re.compile(r"riallinea|realign|svalut|nuov[ae] parit", re.I)}
EVENT_IT = {"uscita": "uscita dagli Accordi di cambio", "riallineamento": "riallineamento o svalutazione"}

_SENT_END = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý«\"(])|\n+")
_SHIFT = re.compile(r"\b(?:(?:pochi|alcuni|qualche|due|tre|quattro|cinque|sei|sette)\s+giorni\s+(?:dopo|più tardi|prima)|"
                    r"(?:il\s+)?giorno\s+(?:dopo|seguente|successivo|prima|precedente)|successivamente|in seguito|più tardi|"
                    r"nei giorni (?:successivi|seguenti)|la settimana (?:dopo|successiva)|poi|infine|days later)\b", re.I)
_NEGATION = re.compile(r"\bnon\s+(?:\w+\s+){0,2}$", re.I)


def sentence_bounds(text: str, pos: int) -> tuple[int, int]:
    start, end = 0, len(text)
    for m in _SENT_END.finditer(text):
        if m.end() <= pos:
            start = m.end()
        elif m.start() >= pos:
            end = m.start()
            break
    return start, end


def _sentences(text: str):
    start = 0
    for m in _SENT_END.finditer(text):
        yield start, text[start:m.start()]
        start = m.end()
    yield start, text[start:]


def month_label(m: str | None) -> str:
    """«1993-04» → «aprile 1993»; «04» → «aprile»."""
    if not m:
        return "?"
    name = MONTHS[int(m[-2:]) - 1]
    return f"{name} {m[:4]}" if len(m) == 7 else name


def event_pairs(text: str) -> list[tuple[int, str, str]]:
    """(giorno, mese, evento) per ogni evento della frase abbinato alla sua data."""
    out = []
    for _, sent in _sentences(text or ""):
        dates = list(DAY_DATE.finditer(sent))
        if not dates:
            continue
        for kind, rx in EVENTS.items():
            for ev in rx.finditer(sent):
                if _NEGATION.search(sent[max(0, ev.start() - 30):ev.start()]):
                    continue  # «non uscì il 13 settembre» non lega l'uscita al 13
                d = min(dates, key=lambda d: min(abs(d.start() - ev.end()), abs(ev.start() - d.end())))
                lo, hi = sorted((d.end(), ev.start())) if d.end() <= ev.start() else sorted((ev.end(), d.start()))
                after = re.split(r"[,;.:]", sent[ev.end():ev.end() + 70])[0] if ev.start() > d.end() else ""
                if _SHIFT.search(sent[lo:hi]) or _SHIFT.search(after):
                    continue  # «il 13 settembre … e tre giorni dopo uscì»: l'uscita non è del 13
                out.append((int(d.group(1)), d.group(2).lower(), kind))
    return list(dict.fromkeys(out))


class Timeline:
    def __init__(self):
        self.at: dict[tuple[int, str], dict[str, set[str]]] = {}
        self.dated: dict[str, set[str]] = {"auth": set(), "other": set()}
        self.paired: dict[str, set[tuple[int, str]]] = {}  # evento → giorni a cui una fonte lo lega esplicitamente


def source_timeline(evidence: list[dict]) -> Timeline:
    """Dalle fonti: quali eventi ciascun giorno, separando le fonti autorevoli (primarie) dalle altre."""
    passages = [e for e in evidence if e.get("kind") == "passage"]
    has_primary = any(e.get("source_class") == "primary" for e in passages)
    tl = Timeline()
    for e in passages:
        auth = "auth" if (e.get("source_class") == "primary" or not has_primary) else "other"
        t = e.get("text", "")
        for day, month, kind in event_pairs(t):
            tl.at.setdefault((day, month), {"auth": set(), "other": set()})[auth].add(kind)
            tl.paired.setdefault(kind, set()).add((day, month))
        if DAY_DATE.search(t):
            tl.dated[auth] |= {k for k, rx in EVENTS.items() if rx.search(t)}
    return tl


def contradicted(text: str, tl: Timeline) -> tuple[bool, str] | None:
    """(smentita da fonte autorevole?, motivo) se un evento della frase è legato a un giorno che le fonti legano solo
    ad altri eventi, e le fonti datano quell'evento altrove."""
    weak = None
    dated_any = tl.dated["auth"] | tl.dated["other"]
    for day, month, kind in event_pairs(text):
        src = tl.at.get((day, month))
        if not src or kind not in dated_any:
            continue
        if src["auth"] and kind not in src["auth"]:
            return True, (f"nelle fonti primarie il {day} {month} è legato a «{', '.join(EVENT_IT[k] for k in sorted(src['auth']))}», "
                          f"non a «{EVENT_IT[kind]}»")
        both = src["auth"] | src["other"]
        if both and kind not in both and weak is None and tl.paired.get(kind, set()) - {(day, month)}:
            # solo fonti secondarie: serve che una fonte leghi l'evento esplicitamente a un altro giorno
            weak = (False, f"nelle fonti il {day} {month} è legato a «{', '.join(EVENT_IT[k] for k in sorted(both))}», "
                           f"non a «{EVENT_IT[kind]}»")
    return weak


# --- Riferimenti relativi -------------------------------------------------------------------------------------------
_WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
_REL_DAY = re.compile(r"\b(lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica)\s+scors[oa]\b|\bieri\b", re.I)
_REL_ANY = re.compile(r"\b(?:(?:lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica|settimana|mese|anno)\s+scors[oa]|ieri|"
                      r"nei giorni scorsi|in questi giorni)\b", re.I)


def doc_date(e: dict) -> date | None:
    """La data del documento da cui viene il passaggio, dal titolo o dalla citazione («…, 31 maggio 1993, p. 15»)."""
    m = DAY_DATE.search(f"{e.get('label', '')} {e.get('source', '')}")
    if not m or not m.group(3):
        return None
    try:
        return date(int(m.group(3)), MONTHS.index(m.group(2).lower()) + 1, int(m.group(1)))
    except ValueError:
        return None


def _fmt(d: date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def resolve_relative_dates(claims: list[dict], evidence: list[dict]) -> int:
    """«Venerdì scorso il cambio era di 922 lire» copiato in un rapporto non dice a chi legge quando. Se la fonte citata
    usa la stessa espressione e ha una data univoca, si scrive la data («venerdì 28 maggio 1993») con una nota; se non
    si può (fonti con date diverse, «il mese scorso»), si lascia il testo e la nota avverte. Le cifre non si toccano."""
    ev = {e["id"]: e for e in evidence}
    changed = 0
    for c in claims:
        text = c.get("text", "")
        rel = _REL_ANY.search(text)
        if not rel:
            continue
        cited = [ev[i] for i in c.get("evidence", []) if i in ev and _REL_ANY.search(ev[i].get("text", ""))]
        dates = {d for d in (doc_date(e) for e in cited) if d}
        if len(dates) != 1:
            if cited:
                c["note"] = (f"«{rel.group(0)}» è relativo alla data della fonte, che non si ricava con certezza. "
                             + str(c.get("note", ""))).strip()
            continue
        ref = dates.pop()

        def sub(m: re.Match) -> str:
            word = m.group(0)
            if m.group(1):
                wd = _WEEKDAYS.index(m.group(1).lower())
                back = (ref.weekday() - wd) % 7 or 7
                return f"{m.group(1)} {_fmt(ref - timedelta(days=back))}"
            return f"il {_fmt(ref - timedelta(days=1))}" if word.lower() == "ieri" else word
        new = _REL_DAY.sub(sub, text)
        if new != text:
            c["text"] = new
            changed += 1
            c["note"] = (f"Data ricavata dalla data del documento citato ({_fmt(ref)}): nella fonte «{rel.group(0)}». "
                         + str(c.get("note", ""))).strip()
        else:
            c["note"] = (f"«{rel.group(0)}» va letto rispetto alla data del documento citato ({_fmt(ref)}). "
                         + str(c.get("note", ""))).strip()
    return changed
