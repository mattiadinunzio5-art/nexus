"""Research War Room: flusso multi-agente supervisionato.

Domanda → Pianificazione → Ricerca → Analisi (Historian, Economist, Quant) →
Controanalisi (Skeptic) → Sintesi (Synthesizer) → Approvazione dell'utente.

Due modalità, sempre dichiarate:
- **ai**: gli agenti sono eseguiti da un modello configurato dall'utente; ogni
  risposta passa dai controlli di ``guard`` (nessuna ipotesi promossa a fatto).
- **local**: senza modello AI. Pianificazione, ricerca, quant (calcoli),
  storico (estrazione dall'archivio), controanalisi (regole) e sintesi
  (dossier) sono eseguiti dal motore locale; l'Economist, che richiede
  ragionamento generativo, è registrato come **non eseguito**.

Gli strumenti (ricerca nei documenti, eventi, serie) sono sempre eseguiti
localmente sui dati reali dell'utente: il modello AI non ha accesso diretto a
database, rete o file.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import completeness as cp
from . import dates as dt
from . import semantics as sem
from ..core.config import Settings
from ..database.base import utcnow
from ..finance import analytics
from ..models import Entity, HistoricalEvent, ResearchRun, Series, Source, User
from ..models.graph import RELATION_TYPES
from ..research.answer import extract_claims
from ..research.safety import wrap_untrusted
from ..research.text import strip_accents, terms
from . import guard, llm, prompts


RELIABILITY_IT = {"established": "consolidata", "probable": "probabile", "disputed": "controversa", "unverified": "non verificata"}


# Termini italiani → categorie delle serie (i nomi delle serie delle fonti sono spesso in inglese).
CATEGORY_TERMS = {
    "inflation": {"inflazione", "prezzi", "inflation", "cpi", "hicp"},
    "public_debt": {"debito", "debt"},
    "gdp": {"pil", "crescita", "gdp", "prodotto"},
    "unemployment": {"disoccupazione", "unemployment", "lavoro"},
    "rates": {"tassi", "tasso", "interesse", "rates", "rendimento"},
    "precious_metals": {"oro", "gold", "argento"},
    "trade_balance": {"commercial", "bilancia", "export", "import", "trade"},
    "fx": {"cambio", "valuta", "valute", "dollaro", "euro", "lira"},
}
COUNTRY_TERMS = {"italia": "italy", "germania": "germany", "francia": "france", "spagna": "spain", "stati": "united states",
                 "regno": "united kingdom", "giappone": "japan", "cina": "china"}


class RateLimited(Exception):
    """Il fornitore AI chiede di aspettare: la ricerca va in pausa nella coda (non conta come tentativo fallito)."""

    def __init__(self, message: str, retry_after: float):
        super().__init__(message)
        self.retry_after = retry_after


MAX_PASSAGES = 24   # evidenze testuali per ricerca
COVERAGE_EXTRA = 8  # posti in più riservati ai documenti del progetto non ancora rappresentati
PER_DOC = 4         # passaggi massimi dallo stesso documento nella prima passata
PASSAGE_CHARS = 1200
COMPACT_CHARS = 450  # evidenze abbreviate per controanalisi e sintesi (le affermazioni sono già state estratte per tappa)
MAX_STAGES = 10
logger = logging.getLogger(__name__)


class _PeakSampler:
    """Filo leggero che legge la memoria del processo ogni 0,5 s e ne tiene il massimo tra due misure di fase."""

    def __init__(self) -> None:
        import threading

        self.peak = 0.0
        self._lock = threading.Lock()
        self._started = False

    def _loop(self) -> None:
        from ..services.research import _rss_mb

        while True:
            v = _rss_mb() or 0.0
            with self._lock:
                self.peak = max(self.peak, v)
            time.sleep(0.5)

    def take(self, current: float) -> float:
        import threading

        if not self._started:
            self._started = True
            threading.Thread(target=self._loop, name="nexus-mem-peak", daemon=True).start()
        with self._lock:
            p, self.peak = max(self.peak, current), current
        return p


_PEAK = _PeakSampler()
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")
_ART = re.compile(r"\b(?:art(?:icol[oi])?|article)\.?\s*(\d{1,3})", re.I)
WINDOW_VALUES = 36  # valori della serie riportati per la finestra della domanda
_SPECIFIC = re.compile(r"\d")
CLASS_IT = {"primary": "fonte primaria", "secondary": "fonte secondaria"}


def question_window(text: str) -> tuple[int, int] | None:
    """Anni nominati dalla domanda (± 1): la finestra in cui leggere le serie, non la loro media su tutto il periodo."""
    ys = [int(y) for y in _YEAR.findall(text or "")]
    return (min(ys) - 1, max(ys) + 1) if ys else None


def window_sample(vals: list, window: tuple[int, int]) -> list:
    """Al massimo WINDOW_VALUES valori: gli anni centrali della finestra (quelli della domanda) restano completi,
    i bordi (± 1 anno) si campionano. Prima si saltava un mese su due anche nell'anno chiesto."""
    if len(vals) <= WINDOW_VALUES:
        return vals
    core = [v for v in vals if window[0] < int(v[0][:4]) < window[1]] or vals
    if len(core) > WINDOW_VALUES:
        step = -(-len(core) // WINDOW_VALUES)
        return core[::step] + ([core[-1]] if (len(core) - 1) % step else [])
    rest = [v for v in vals if v not in core]
    room = WINDOW_VALUES - len(core)
    step = max(1, -(-len(rest) // room)) if room else 0
    keep = set(map(tuple, rest[::step])) if step else set()
    return [v for v in vals if v in core or tuple(v) in keep]


def largest_move(vals: list, max_span: int = 6) -> str:
    """Il movimento più ampio (salita o discesa) negli anni della domanda: è di solito l'episodio chiesto (es. la
    svalutazione di settembre–dicembre 1992), che la variazione sull'intera finestra diluisce."""
    best = None
    for i in range(len(vals)):
        for j in range(i + 1, min(len(vals), i + 1 + max_span) if len(vals[i][0]) >= 7 else len(vals)):
            a, b = vals[i][1], vals[j][1]
            if a:
                ch = (b - a) / abs(a)
                if best is None or abs(ch) > abs(best[0]):
                    best = (ch, i, j)
    if best is None or abs(best[0]) < 0.02:
        return ""
    ch, i, j = best
    span = " in al massimo 6 mesi" if len(vals[i][0]) >= 7 else ""
    return (f"MOVIMENTO PIÙ AMPIO{span} negli anni della domanda (calcoli di NEXUS): da {fmt_num(vals[i][1])} ({vals[i][0]}) "
            f"a {fmt_num(vals[j][1])} ({vals[j][0]}), {ch * 100:+.1f}%")


def fmt_num(x) -> str:
    """Cifre ragionevoli: 4 cifre significative, senza zeri inutili (niente «5,1833%»)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    if v == 0 or abs(v) >= 1000:
        return f"{round(v, 1):g}" if abs(v) < 1e7 else f"{v:.4g}"
    return f"{v:.4g}"


def _words(t: str) -> set[str]:
    return {w for w in terms(t) if len(w) > 3}


def dedupe_claims(claims: list[dict]) -> int:
    """Affermazioni quasi uguali (≥ 70% di parole in comune, stesso tipo): resta la prima, con le evidenze unite."""
    out, removed = [], 0
    for c in claims:
        w = _words(c.get("text", ""))
        twin = next((o for o in out if o.get("type") == c.get("type") and w and (ow := _words(o.get("text", "")))
                     and len(w & ow) / len(w | ow) >= 0.7), None)
        if twin is not None:
            twin["evidence"] = list(dict.fromkeys(list(twin.get("evidence", [])) + list(c.get("evidence", []))))
            removed += 1
            continue
        out.append(c)
    claims[:] = out
    return removed


_ORDER = re.compile(r"\b(?:prima (?:di|che) (?:l['’]|il |la |lo |i |gli |le )?[A-Z]|dopo (?:la |il |l['’])?[A-Z]\w+ e |subito dopo|seconda (?:economia|valuta|tra)|"
                    r"prim[oa] (?:paese|valuta|a (?:uscire|svalutare|lasciare)))")
_RANKING = re.compile(r"\b(?:prim[oa]|second[oa]|terz[oa]|ultim[oa]|unic[oa]|subito dopo|subito prima)\b", re.I)


def prefer_primary(claims: list[dict], evidence: list[dict]) -> int:
    """Le fonti primarie vanno citate per prime; un dato puntuale (cifra o data) che poggia SOLO su fonti secondarie,
    quando il progetto ha fonti primarie, diventa «da verificare» sulla primaria (es. una data presa da un'enciclopedia)."""
    cls = {e["id"]: e.get("source_class", "") for e in evidence}
    has_primary = any(v == "primary" for v in cls.values())
    flagged = 0
    for c in claims:
        ev = list(c.get("evidence", []))
        ev.sort(key=lambda i: {"primary": 0, "": 1, "secondary": 2}.get(cls.get(i, ""), 1))
        c["evidence"] = ev
        passages = [i for i in ev if i in cls and evidence_kind(evidence, i) == "passage"]
        # Una fonte secondaria che l'utente ha verificato sull'originale (scheda «verificata») vale come riscontro: il
        # dato non resta «da verificare» per sempre quando la fonte primaria non è reperibile (es. la tabella del CRS
        # con i dati USAID per paese).
        checked = passages and all(next((e.get("source_verified") for e in evidence if e["id"] == i), False) for i in passages)
        secondary_only = has_primary and passages and all(cls[i] == "secondary" for i in passages) and not checked
        # Fonti senza classificazione ed eventi della cronologia valgono come secondarie: un fatto che poggia solo su di
        # loro non è documentato (le serie sono dati, non contano).
        cited = [i for i in ev if evidence_kind(evidence, i) in ("passage", "event", "series")]
        weak_only = (has_primary and cited and not any(evidence_kind(evidence, i) == "series" for i in cited)
                     and all(cls.get(i, "") != "primary" for i in cited) and not checked)
        if secondary_only and c.get("type") != "missing" and _ORDER.search(c.get("text", "")):
            c["_drop"] = True  # «svalutò prima di Italia e Regno Unito» da un'enciclopedia, contro le fonti primarie: si toglie
            flagged += 1
            continue
        if c.get("type") == "documented_fact" and c.get("support") == "weak":
            c["type"] = "to_verify"
            c["note"] = ("Fatto con supporto debole nelle fonti: da controllare. " + str(c.get("note", ""))).strip()
            flagged += 1
            continue
        if ((secondary_only or (weak_only and c.get("type") == "documented_fact")) and c.get("type") in ("documented_fact", "estimate", "interpretation")
                and (c.get("type") == "documented_fact" or _SPECIFIC.search(c.get("text", "")) or _RANKING.search(c.get("text", "")))):
            c["type"] = "to_verify"
            c["note"] = ("Dato puntuale sostenuto solo da fonti secondarie: va controllato sulle fonti primarie del progetto "
                         "prima di presentarlo come fatto. " + str(c.get("note", ""))).strip()
            flagged += 1
    claims[:] = [c for c in claims if not c.pop("_drop", False)]
    return flagged


_MONTH_IT = {"gen": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "giu": 6, "lug": 7, "ago": 8, "set": 9, "ott": 10, "nov": 11, "dic": 12,
             "jan": 1, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "dec": 12}
# Radici delle valute, con la fine della parola: «franc» non deve prendere «France» o «Francia», né «marc» «March».
_CURR = {"lir(?:a|e)\\b": "lira", "dollar": "dollaro", "marc(?:o|hi)\\b": "marco", "marks?\\b": "marco", "dm\\b": "marco",
         "sterlin": "sterlina", "pounds?\\b": "sterlina", "franc(?:o|hi|s)?\\b": "franco", "ecu\\b": "ecu", "yen\\b": "yen",
         "peset": "peseta", "fiorin": "fiorino", "guilder": "fiorino"}
_FIG = re.compile(r"(?<![\w.,/-])(\d{1,3}(?:(?:[.,]|\s(?=\d{3}\b))\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(?![\w/-])")  # niente pezzi di date
_MON = re.compile(r"\b(gen|feb|mar|apr|mag|giu|lug|ago|set|ott|nov|dic|jan|may|jun|jul|aug|sep|oct|dec)[a-z]*\.?[\s-]*(1[6-9]\d\d|20\d\d)\b"
                  r"|\b(1[6-9]\d\d|20\d\d)-(0[1-9]|1[0-2])\b", re.I)


def _num(tok: str) -> float | None:
    from ..services.doc_tables import parse_number

    return parse_number(re.sub(r"\s", "", tok))


_DAY_BEFORE_MONTH = re.compile(r"\s*(?:°|º)?\s*(?:gen|feb|mar|apr|mag|giu|lug|ago|set|ott|nov|dic|jan|may|jun|jul|aug|sep|oct|dec)", re.I)


def _figures(text: str) -> list[tuple[float, int]]:
    out = []
    for m in _FIG.finditer(text or ""):
        v = _num(m.group(1))
        if v is None or (1600 <= v <= 2100 and v == int(v) and "," not in m.group(1)):
            continue  # gli anni non sono cifre da controllare
        if v == int(v) and 1 <= v <= 31 and _DAY_BEFORE_MONTH.match(text, m.end()):
            continue  # «24 giugno 1988»: il giorno di una data, non una cifra
        out.append((v, m.start()))
    return out


def _currency_at(text: str, pos: int) -> set[str]:
    """La valuta scritta attaccata alla cifra in `pos`: simbolo prima («$», «£») o nome subito dopo l'unità
    («684 million dollars», «150 milioni di franchi»)."""
    m = _FIG.match(text or "", pos)
    if not m:
        return set()
    before = text[max(0, pos - 4):pos]
    if "$" in before:
        return {"dollaro"}
    if "£" in before:
        return {"sterlina"}
    tail = text[m.end():m.end() + 60]
    after = re.match(r"\s*(?:mila|milion[ei]|miliard[io]|million|billion|thousand|mn|bn|mld)?\s*(?:di\s+|of\s+)?([a-zà-ù]+)", tail, re.I)
    if not after or re.match(r"\s+(?:per|a|for|to|al|alla)\s+\w", tail[after.end():], re.I):
        return set()  # un cambio («850 lire per marco») non è un importo: conta anche la seconda valuta
    return _currencies(after.group(1))


def _currencies(text: str) -> set[str]:
    low = (text or "").lower()
    return {name for k, name in _CURR.items() if re.search(rf"\b{k}", low)}


_BARE_MON = re.compile(r"\b(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre|"
                       r"january|february|march|april|may|june|july|august|september|october|november|december)\b", re.I)
_APPROX = re.compile(r"(?:circa|quasi|oltre|più di|meno di|intorno a|about|around|over|nearly|almost)\s*$", re.I)


def _month_near(text: str, pos: int, span: int = 45) -> str | None:
    """Mese vicino alla cifra: «AAAA-MM», oppure «MM» se il testo nomina solo il mese (es. «a novembre»)."""
    best = None
    for m in _MON.finditer(text or ""):
        d = min(abs(m.start() - pos), abs(m.end() - pos))
        if d <= span and (best is None or d < best[0]):
            best = (d, f"{m.group(2)}-{_MONTH_IT[m.group(1)[:3].lower()]:02d}" if m.group(1) else f"{m.group(3)}-{m.group(4)}")
    if best:
        return best[1]
    for m in _BARE_MON.finditer(text or ""):
        d = min(abs(m.start() - pos), abs(m.end() - pos))
        if d <= span and (best is None or d < best[0]):
            best = (d, f"{_MONTH_IT[m.group(1)[:3].lower()]:02d}")
    return best[1] if best else None


def _same_month(a: str, b: str) -> bool:
    return a[-2:] == b[-2:] and (len(a) == 2 or len(b) == 2 or a[:4] == b[:4])


def _match_check(batch: list[dict], chk: dict) -> dict | None:
    """L'affermazione a cui si riferisce il giudizio: il numero «n» se l'inizio ripetuto («start») corrisponde,
    altrimenti quella con più parole in comune con «start». Prima una nota finiva sull'affermazione sbagliata."""
    start = set(terms(str(chk.get("start", ""))))
    def overlap(c: dict) -> float:
        head = set(terms(" ".join(c.get("text", "").split()[:10])))
        return len(start & head) / len(start) if start else 0.0
    try:
        c = batch[int(chk.get("n")) - 1]
    except (TypeError, ValueError, IndexError):
        c = None
    if not start:
        return c
    if c is not None and overlap(c) >= 0.5:
        return c
    best = max(batch, key=overlap, default=None)
    return best if best is not None and overlap(best) >= 0.5 else None


def _excerpt(text: str, claim: str, n: int) -> str:
    """Il pezzo di un'evidenza che serve a giudicare l'affermazione: le finestre attorno alle sue cifre e alle sue parole,
    più la riga «NELLA FINESTRA» delle serie. Prima si mandavano i primi 700 caratteri e le cifre restavano fuori."""
    if len(text) <= n:
        return text
    hits = []
    for v, _ in _figures(claim)[:8]:
        hits += [pos for w, pos in _figures(text) if abs(w - v) <= max(abs(v) * 0.001, 0.0001)][:2]
    low = strip_accents(text.lower())  # anche le parole chiave: «bilancia dei pagamenti» può stare lontano dalle cifre
    words = 0
    for t in sorted(set(terms(claim)), key=len, reverse=True):
        i = low.find(t)
        if i >= 0 and len(t) >= 6:
            hits.append(i)
            words += 1
        if words >= (3 if hits else 6):
            break
    keep = [m.start() for m in re.finditer(r"(?m)^.*NELLA FINESTRA", text)][:1]
    spans: list[list[int]] = []
    w = max(120, n // max(1, len(hits) + len(keep)) // 2)
    for pos in sorted(keep + hits):
        lo, hi = max(0, pos - w), min(len(text), pos + 2 * w)  # dopo la parola chiave: «… analoga decisione per la lira»
        if spans and lo <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], hi)
        else:
            spans.append([lo, hi])
    if not spans:
        return text[:n]
    out = " … ".join(text[lo:hi] for lo, hi in spans)
    return out[:n] if len(out) > n else out


_ABSENT = re.compile(r"non (?:sono |è )?(?:present|contien|riport|indic|specific|menzion|cit)|assent|manca", re.I)


def _absence_disproved(chk: dict, claim: dict, ev: dict) -> bool:
    """Il verificatore dice che la fonte non contiene le cifre, ma ognuna (almeno due) è nel testo delle evidenze citate."""
    if not _ABSENT.search(str(chk.get("reason", ""))):
        return False
    figs = [v for v, _ in _figures(claim.get("text", "")) if not 1800 <= v <= 2100]
    if len(figs) < 2:
        return False
    texts = [ev[i]["text"] for i in claim.get("evidence", []) if i in ev]
    have = [w for t in texts for w, _ in _figures(t)]
    return all(any(abs(w - v) <= max(abs(v) * 0.001, 0.0001) for w in have) for v in figs)


_CALC = re.compile(r"calcol|variazion|percentual|%|differenz|crescita|aumento|riduzion|diminuzion|esplicitament", re.I)


def _derived_only(chk: dict, claim: dict, ev: dict) -> bool:
    """Il verificatore declassa per un calcolo («la fonte non riporta esplicitamente +7,4%»), ma ogni cifra della frase è
    nelle evidenze citate oppure è la variazione percentuale tra due valori che vi compaiono (10.527 → 11.303 = +7,4%):
    un calcolo corretto sui dati della fonte non rende la frase meno documentata."""
    if not _CALC.search(str(chk.get("reason", ""))):
        return False
    have: list[float] = []
    for i in claim.get("evidence", []):
        e = ev.get(i)
        if not e:
            continue
        have += [w for w, _ in _figures(e.get("text", ""))]
        have += [x for _, x in ((e.get("stats") or {}).get("window") or {}).get("values") or [] if x is not None]
    if not have:
        return False
    text = claim.get("text", "")
    figs = [(v, pos) for v, pos in _figures(text) if not 1800 <= v <= 2100]
    if not figs:
        return False
    derived = 0
    for v, pos in figs:
        if any(abs(w - v) <= max(abs(v) * 0.001, 0.0001) for w in have):
            continue
        if "%" in text[pos:pos + 12] and any(a and abs((b - a) / abs(a) * 100 - abs(v)) <= 0.15
                                              for a in have for b in have if a != b):
            derived += 1
            continue
        return False
    # Solo se c'è davvero un calcolo da difendere: altrimenti il verificatore ha visto un altro problema (es. una cifra
    # della riga «pollame» attribuita a tutto il bestiame) e il suo giudizio resta.
    return derived > 0


def _own_month(text: str, pos: int) -> str | None:
    """Il mese della cifra, cercato solo tra la cifra precedente e la successiva: in «10,5% nel maggio 1993 e 8% alla fine
    del 1993» il mese di maggio non appartiene all'8."""
    lo, hi = _own_span(text, pos)
    return _month_near(text[lo:hi], pos - lo, max(45, min(hi - lo, 70)))  # «1.000 lire per marco entro la seconda metà di novembre»


def _own_span(text: str, pos: int) -> tuple[int, int]:
    """La parte di frase che appartiene a una cifra: fino a metà strada dalle cifre vicine, senza superare «;», «:» o
    una proposizione nuova («, contenere …»)."""
    figs = [p for _, p in _figures(text)]
    prev = max((p for p in figs if p < pos), default=0)
    nxt = min((p for p in figs if p > pos), default=len(text))
    lo = (prev + pos) // 2 if prev else 0  # a metà strada: il mese più vicino all'altra cifra è suo
    hi = (pos + nxt) // 2 if nxt < len(text) else len(text)
    cut = [m.end() for m in re.finditer(r"[;:]|,\s+(?=\w+(?:are|ere|ire)\b)", text[lo:pos])]
    if cut:
        lo += cut[-1]
    return lo, hi


def _passage_has(evidence: list[dict], v: float, month: str) -> bool:
    """Un passaggio della ricerca riporta la stessa cifra per lo stesso mese (es. «8% a dicembre» in una relazione)."""
    for e in evidence:
        if e.get("kind") != "passage":
            continue
        for w, pos in _figures(e.get("text", "")):
            if abs(w - v) <= max(abs(v) * 0.001, 0.0001):
                em = _month_near(e["text"], pos, 80)
                if em and _same_month(month, em):
                    return True
    return False


def _claim_months(text: str) -> set[str]:
    out = set()
    for m in _MON.finditer(text or ""):
        out.add(f"{m.group(2)}-{_MONTH_IT[m.group(1)[:3].lower()]:02d}" if m.group(1) else f"{m.group(3)}-{m.group(4)}")
    for m in _BARE_MON.finditer(text or ""):
        out.add(f"{_MONTH_IT[m.group(1)[:3].lower()]:02d}")
    return out


def _is_range(text: str, pos: int) -> bool:
    """Cifra riferita a un periodo («giugno–settembre», «tra maggio e luglio»): il mese singolo non si confronta."""
    near = text[max(0, pos - 60):pos + 60]
    return len(_BARE_MON.findall(near)) + len(_MON.findall(near)) >= 2 and bool(re.search(r"[–-]|\btra\b|\bfra\b|\bda\b.*\ba\b", near))


_RELATIVE = re.compile(r"(?:lunedì|martedì|mercoledì|giovedì|venerdì|sabato|domenica|settimana|mese) scors[oa]|\bieri\b|"
                       r"nei giorni scorsi|in questi giorni|recentemente", re.I)
_IT_MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]


def _doc_month(e: dict) -> str | None:
    """Anno e mese del documento da cui viene il passaggio, letti dal titolo («Considerazioni finali, 31 maggio 1993»)."""
    m = re.search(r"\b(\d{1,2})\s+(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)"
                  r"\s+(1[6-9]\d\d|20\d\d)", f"{e.get('label', '')} {e.get('source', '')}", re.I)
    return f"{m.group(3)}-{_IT_MONTHS.index(m.group(2).lower()) + 1:02d}" if m else None


def missing_from_frequency(claims: list[dict], evidence: list[dict], question: str) -> int:
    """Se la domanda chiede che cosa manca e il rapporto ha meno di due lacune, aggiunge quella che i dati mostrano
    da soli: le serie sono mensili o annuali, quindi i movimenti giorno per giorno non si ricostruiscono."""
    if not re.search(r"manca|mancano|lacun|non (?:si )?sa", question or "", re.I):
        return 0
    years = [int(y) for y in re.findall(r"\b(1[6-9]\d\d|20\d\d)\b", question or "")]
    if (years and max(years) - min(years) >= 2
            and not re.search(r"giorn|settiman|\bmes[ei]\b|mensil|daily|weekly|monthly|crollo|panico|shock", question or "", re.I)):
        # Una domanda su più anni (il PIL pro capite tra il 1947 e il 1952) non chiede movimenti giorno per giorno:
        # la lacuna «mancano dati giornalieri» sarebbe fuori tema (prova Marshall, 26/12).
        return 0
    claims[:] = [c for c in claims if not re.search(r"non (?:si riscontrano|risultano|emergono) (?:dati mancanti|lacune)", c.get("text", ""), re.I)]
    if sum(c.get("type") == "missing" for c in claims) >= 2:
        return 0
    coarse = []
    for e in evidence:
        vals = [d for d, x in (((e.get("stats") or {}).get("window") or {}).get("values") or []) if x is not None]
        if e.get("kind") != "series" or len(vals) < 3:
            continue
        try:
            from datetime import date as _d
            ds = sorted(_d.fromisoformat(str(d)[:10]) for d in vals)
        except ValueError:
            continue
        gaps = sorted((b - a).days for a, b in zip(ds, ds[1:]))
        step = gaps[len(gaps) // 2]
        if step >= 25:
            coarse.append((e.get("label", "serie"), "annuali" if step >= 300 else "trimestrali" if step >= 80 else "mensili"))
    if not coarse:
        return 0
    names = ", ".join(f"{n} ({f})" for n, f in coarse[:3])
    claims.append({"type": "missing", "text": f"Mancano dati giornalieri: le serie del progetto sono a frequenza più bassa ({names}), "
                   "quindi i movimenti giorno per giorno, per esempio nelle settimane più acute della crisi, non si possono ricostruire.",
                   "evidence": [e["id"] for e in evidence if e.get("kind") == "series"][:3], "support": "strong", "coverage": 1.0,
                   "note": "Lacuna ricavata dalla frequenza delle serie raccolte."})
    return 1


def _source_month(text: str, pos: int) -> str | None:
    """Mese di una cifra nella fonte: quello della sua proposizione, anche se lontano («Da allora, fino agli inizi di
    aprile, … il cambio è giunto a sfiorare quota 1.000»); altrimenti il mese più vicino entro 80 caratteri."""
    s0, s1 = dt.sentence_bounds(text, pos)
    sent = text[s0:s1]
    lo, hi = _own_span(sent, pos - s0)
    return _month_near(sent[lo:hi], pos - s0 - lo, max(45, hi - lo)) or _month_near(text, pos, 80)


def check_figures(claims: list[dict], evidence: list[dict], removed: list[str] | None = None) -> int:
    """Confronta le cifre di ogni affermazione con le evidenze citate: valuta sbagliata («per dollaro» dove la fonte dice
    «per marco»), mese sbagliato (il valore della serie in quel mese è diverso) o cifra assente. Le affermazioni
    discordanti diventano «da verificare» con il motivo: l'AI può confondere colonne vicine di una tabella.
    Una cifra che una fonte primaria riferisce a un altro mese, e che nessuna fonte citata riferisce al mese
    dell'affermazione, è una data smentita: l'affermazione si toglie (anche se era già «da verificare») e il motivo
    finisce in «removed»."""
    ev = {e["id"]: e for e in evidence}
    flagged = 0
    for c in claims:
        if c.get("type") not in ("documented_fact", "estimate", "interpretation", "to_verify"):
            continue
        only_dates = c["type"] == "to_verify"  # già da verificare: resta da decidere solo se la fonte primaria la smentisce
        wrong_dates: list[str] = []
        cited = [ev[i] for i in c.get("evidence", []) if i in ev]
        text = c.get("text", "")
        problems = []
        cfigs = _figures(text)
        cpos = [p for _, p in cfigs]
        # Anni nominati dalla frase, esclusa la base dei prezzi («dollari internazionali 2011», «prezzi 1990»).
        claim_years = {m.group(1) for m in re.finditer(r"\b(1[5-9]\d\d|20[0-4]\d)\b", text)
                       if not re.search(r"(?:prezzi|dollar[io]|dollars|\$|base|PPA|PPP|int\.?)\W{0,3}(?:\w+\W{1,3}){0,2}$",
                                        text[max(0, m.start() - 30):m.start()], re.I)}
        semantic = [i for v, pos in cfigs[:6] for i in sem.internal_issues(text, pos, cpos, fmt_num(v))]
        for v, pos in (cfigs[:6] if cited else []):
            near_c = text[max(0, pos - 50):pos + 50]
            month = None if _is_range(text, pos) else _own_month(text, pos)
            months_in_claim = _claim_months(text)
            found = False
            annual_hits: list[tuple[str, list[str]]] = []
            readings: list[list] = []
            month_hits: list[tuple[bool, str, bool]] = []  # (concorda, mese nella fonte, fonte primaria)
            for e in cited:
                if e["kind"] == "series":
                    vals = ((e.get("stats") or {}).get("window") or {}).get("values") or []
                    by_month = {d[:7]: x for d, x in vals if x is not None}
                    if month and len(month) == 7 and month in by_month:
                        x = by_month[month]
                        if abs(x - v) <= max(abs(x) * 0.006, 0.051):
                            found = True
                        elif any(abs(y - v) <= max(abs(y) * 0.006, 0.051) for y in by_month.values()):
                            d_ok = next(d for d, y in by_month.items() if abs(y - v) <= max(abs(y) * 0.006, 0.051))
                            if d_ok in months_in_claim or d_ok[-2:] in months_in_claim or _passage_has(evidence, v, month):
                                found = True  # la frase nomina anche il mese giusto (es. «a dicembre 1994»)
                                continue
                            problems.append(f"{fmt_num(v)} è il valore di {d_ok}, non di {month} (in {month}: {fmt_num(x)})")
                            found = True
                    if any(abs(x - v) <= max(abs(x) * 0.006, 0.051) for _, x in vals if x is not None):
                        found = True
                    years = [str(d)[:4] for d, _ in vals]
                    if claim_years and not (month and len(month) == 7) and years and len(set(years)) == len(years):  # serie annuale
                        # Tolleranza stretta (arrotondamento): 4.498 (Italia 1947) non è 4.517 (Germania 1948).
                        hits = [str(d)[:4] for d, x in vals if x is not None and abs(x - v) <= max(abs(x) * 0.0015, 0.051)]
                        if hits:
                            annual_hits.append((e.get("label", "serie"), hits))
                    for f in re.findall(r"-?\d+(?:\.\d+)?", e.get("text", "")):
                        if abs(float(f) - v) <= max(abs(v) * 0.006, 0.051):
                            found = True
                    continue
                et = e.get("text", "")
                # Se la cifra compare più volte nella fonte, si confronta la valuta con l'occorrenza che concorda (se c'è):
                # prima contava solo la prima («35 billion francs» prima di «$35 million»).
                hits = [(w, epos) for w, epos in _figures(et) if abs(w - v) <= max(abs(v) * 0.001, 0.0001)]
                agree = [(w, epos) for w, epos in hits if (oc := _currency_at(text, pos)) and _currency_at(et, epos) == oc]
                for w, epos in (agree or hits)[:1] or []:
                    found = True
                    near_e = et[max(0, epos - 80):epos + 80]
                    cc, ce = _currencies(near_c), _currencies(near_e)
                    # La valuta attaccata alla cifra («$684 million») decide: «franchi» di una frase accanto nella fonte non
                    # fa diventare franchi i dollari dell'affermazione.
                    own_c, own_e = _currency_at(text, pos), _currency_at(et, epos)
                    same_own = bool(own_c and own_e and own_c == own_e) or bool(own_e and own_e <= cc) or bool(own_c and own_c <= ce and not own_e)
                    if cc and ce and not same_own and (not cc & ce or (cc - ce and ce - cc)):
                        problems.append(f"{fmt_num(v)}: la fonte parla di {', '.join(sorted(ce))}, non di {', '.join(sorted(cc))}")
                    for w2, epos2 in _figures(et):  # ogni punto della fonte con quella cifra: basta che uno concordi
                        if abs(w2 - v) <= max(abs(v) * 0.001, 0.0001):
                            readings.append(sem.compare_figure(text, pos, cpos, et, epos2, [p for _, p in _figures(et)], fmt_num(v),
                                                               e.get("label", ""), same_currency=not (cc and ce) or cc == ce))
                            em = _source_month(et, epos2)
                            if _RELATIVE.search(et[max(0, epos2 - 90):epos2]):
                                em = _doc_month(e) or em  # «venerdì scorso» in un discorso del 31 maggio: il mese è del documento
                            if month and em:
                                month_hits.append((_same_month(month, em), em, e.get("source_class") == "primary"))
                    break
            if annual_hits and not any(set(h) & claim_years for _, h in annual_hits):
                # Es. «11090» nel 1951 quando 11.088 è il valore del 1949: la cifra esiste, ma per un anno che la frase non nomina
                # (in nessuna delle serie citate).
                lab, h = annual_hits[0]
                problems.append(f"{fmt_num(v)} è il valore del {h[0]} in «{lab}», anno non citato nella frase "
                                f"({', '.join(sorted(claim_years))})")
            if readings and all(readings):  # nessun punto della fonte dà alla cifra lo stesso significato
                semantic += min(readings, key=len)
            if month_hits and not any(ok for ok, _, _ in month_hits):
                em = next((m for ok, m, prim in month_hits if prim), month_hits[0][1])
                msg = f"{fmt_num(v)}: nella fonte il valore è riferito a {dt.month_label(em)}, non a {dt.month_label(month)}"
                (wrong_dates if any(prim for _, _, prim in month_hits) else problems).append(msg)
            if not found and month and len(month) == 7 and not _APPROX.search(text[:pos]) and not _passage_has(evidence, v, month):
                problems.append(f"{fmt_num(v)} ({month}) non si trova nelle evidenze citate")
        if wrong_dates:  # data smentita da una fonte primaria: si toglie, non si lascia «da verificare»
            c["_drop"] = True
            if removed is not None:
                removed.append(f"«{text[:160]}{'…' if len(text) > 160 else ''}» — " + "; ".join(dict.fromkeys(wrong_dates)))
            flagged += 1
            continue
        if only_dates:
            continue
        bad = [i.text for i in semantic if i.kind == "contradiction"]
        unsure = [i.text for i in semantic if i.kind == "uncertain"]
        if bad or unsure:  # un significato contraddetto o incerto non resta tra i fatti; cifre e testo non si toccano
            c["type"] = "to_verify"
            c["note"] = (("Significato contraddetto dalla fonte: " + "; ".join(dict.fromkeys(bad)) + ". " if bad else "")
                         + ("Significato incerto: " + "; ".join(dict.fromkeys(unsure)) + ". " if unsure else "")
                         + str(c.get("note", ""))).strip()
        if problems:
            c["type"] = "to_verify"
            c["note"] = ("Cifre da controllare: " + "; ".join(dict.fromkeys(problems)) + ". " + str(c.get("note", ""))).strip()
        flagged += bool(problems or bad or unsure)
    claims[:] = [c for c in claims if not c.pop("_drop", False)]
    return flagged


_NEG = {"non", "nessun", "nessuna", "manca", "mancano", "mancante", "mancanti", "assente", "assenti", "compaiono", "compare",
        "disponibile", "disponibili", "documenti", "evidenze", "dati", "dato", "fonti", "risulta", "risultano", "indicato", "indicati"}


_OFF_TOPIC = re.compile(r"nessun (?:documento|passaggio)|non riguard|non tratt|non (?:si )?occup|non contien|non è pertinente|"
                        r"esula|fuori (?:dal|tema)", re.I)


_GRANULAR = re.compile(r"giornalier|quotidian|settimanal|per giorno|giorno per giorno|erogazion|tranche|rat[ae] del prestito|"
                       r"rimbors|rispetto degli impegni|verifica (?:del|dell)|interventi (?:della|sui)", re.I)


def drop_contradicted_missing(claims: list[dict], evidence: list[dict] | None = None) -> int:
    """Toglie i «dati mancanti» che il rapporto stesso smentisce: un'altra affermazione o una serie raccolta li documenta,
    oppure la tappa dice solo che un documento non riguarda la domanda (non è un dato che manca)."""
    facts = [set(terms(c.get("text", ""))) for c in claims if c.get("type") in ("documented_fact", "estimate", "to_verify", "interpretation")]
    union = set().union(*facts) if facts else set()
    series = [set(terms(e.get("label", ""))) - {"serie"} for e in (evidence or []) if e.get("kind") == "series"]
    # Fonti raccolte (titolo ed ente): «mancano i comunicati della Banca d'Italia» quando un documento della Banca d'Italia è E1.
    sources = [set(terms(f"{e.get('label', '')} {e.get('source', '')}")) for e in (evidence or []) if e.get("kind") == "passage"]
    # Affermazioni con almeno due cifre: «gli impegni del prestito non sono descritti» quando una dà ECU e percentuali.
    rich = [set(terms(c.get("text", ""))) for c in claims if c.get("type") != "missing" and _figures(c.get("text", ""))]
    out, removed = [], 0
    for c in claims:
        if c.get("type") == "missing":
            text = c.get("text", "")
            ct = set(terms(text)) - _NEG
            covered = len(ct & union) / len(ct) if ct else 0.0
            if _GRANULAR.search(text) and not _OFF_TOPIC.search(text):
                out.append(c)  # lacuna precisa (dati giornalieri, erogazione, rimborso): le cifre annuali non la colmano
                continue
            if (_OFF_TOPIC.search(text) and c.get("stage")) or (len(ct) >= 2 and (
                    any(len(ct & f) >= max(2, int(len(ct) * 0.5 + 0.5)) for f in facts)
                    or (covered >= 0.7 and len(ct & union) >= 3)
                    or any(len(st) >= 2 and len(ct & st) >= max(2, len(st) - 1) for st in series)
                    or (re.search(r"\b(?:dati|serie|valori|tass[oi]|cambi[o]?|quotazion)", text, re.I)
                        and any(len(ct & {w for w in st if len(w) > 3}) >= 2 for st in series))
                    or any(len({w[:6] for w in ct if len(w) >= 6} & {w[:6] for w in f if len(w) >= 6}) >= 2 for f in rich)
                    or (re.search(r"fonti? primari|documenti? ufficial|comunicat|verbali|relazion", text, re.I)
                        and any(len(ct & so) >= 2 for so in sources)))):
                removed += 1
                continue
        out.append(c)
    claims[:] = out
    return removed


_WORDS_IT = {"devalorizzazione": "svalutazione", "devalutazione": "svalutazione", "devalutare": "svalutare", "devalutò": "svalutò",
             "devalutata": "svalutata", "devalutato": "svalutato", "realineazione": "riallineamento",
             "realineamento": "riallineamento"}

_DAY_DATE = dt.DAY_DATE
_EVENTS = dt.EVENTS


def check_event_dates(claims: list[dict], evidence: list[dict], removed: list[str] | None = None) -> int:
    """Data giusta, evento sbagliato: «il 13 settembre la lira uscì dallo SME» quando le fonti legano il 13 al
    riallineamento e l'uscita a un altro giorno. Ogni evento della frase si abbina alla sua data (la più vicina, senza
    «pochi giorni dopo» in mezzo), quindi anche le frasi che mescolano due eventi vengono controllate evento per evento.
    Smentita da una fonte primaria → tolta (anche se era «da verificare») con il motivo in «removed»; smentita solo da
    fonti secondarie → «da verificare»."""
    timeline = dt.source_timeline(evidence)
    flagged = 0
    for c in claims:
        if c.get("type") not in ("documented_fact", "estimate", "interpretation", "to_verify"):
            continue
        text = c.get("text", "")
        verdict = dt.contradicted(text, timeline)
        if not verdict:
            continue
        primary, msg = verdict
        flagged += 1
        if primary:
            c["_drop"] = True  # contraddetta da una fonte primaria del progetto: non resta nel rapporto
            c["type"], c["note"] = "to_verify", (f"Data smentita: {msg}. " + str(c.get("note", ""))).strip()
            if removed is not None:
                removed.append(f"«{text[:160]}{'…' if len(text) > 160 else ''}» — {msg}")
        elif c["type"] != "to_verify":
            c["type"] = "to_verify"
            c["note"] = (f"Data da controllare: {msg}. " + str(c.get("note", ""))).strip()
    claims[:] = [c for c in claims if not c.pop("_drop", False)]
    return flagged


_UE = re.compile(r"\b(?:[Uu]nione [Ee]uropea|UE)\b")
_TREATY = re.compile(r"[Tt]rattato (?:sull['’]|dell['’]|istitutivo dell['’])[Uu]nione [Ee]uropea|\bTUE\b|[Tt]rattato di Maastricht")
_EURO_AREA = re.compile(r"zona (?:dell'?)?euro|eurozona|area (?:dell'?)?euro", re.I)


def flag_anachronisms(claims: list[dict]) -> int:
    """«Zona euro» per fatti anteriori al 1999: anacronismo (allora c'erano lo SME e l'ECU)."""
    flagged = 0
    for c in claims:
        text = c.get("text", "")
        years = [int(y) for y in re.findall(r"\b(19\d\d|20[0-3]\d)\b", text)]
        bare = _TREATY.sub("", text)  # «trattato sull'Unione europea» è il nome del trattato di Maastricht (1992), non l'Unione
        if c.get("type") != "missing" and _UE.search(bare) and years and (max(years) < 1993 or (
                max(years) == 1993 and re.search(r"gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre", text, re.I))):
            c["type"] = "to_verify"
            c["note"] = ("Anacronismo: l'Unione europea nasce il 1° novembre 1993; prima si parla di Comunità europea. "
                         + str(c.get("note", ""))).strip()
            flagged += 1
            continue
        if c.get("type") != "missing" and _EURO_AREA.search(text) and years and max(years) < 1999:
            c["type"] = "to_verify"
            c["note"] = ("Anacronismo: la zona euro nasce nel 1999; prima si parla di SME o di Comunità europea. "
                         + str(c.get("note", ""))).strip()
            flagged += 1
    return flagged


_META = re.compile(r"^\s*(?:(?:l['’]enciclopedia\s+)?(?:la tappa|il documento|la fonte|le fonti|la voce|l['’]articolo di|wikipedia|"
                   r"il dibattito|le evidenze|l['’]evidenza(?:\s+(?:secondaria|primaria))?|gli atti|il resoconto|la relazione|il testo)\b[^.]{0,120}?"
                   r"\b(?:tratta|menziona|cita|parla|descrive|riguarda|si concentra|si occupa|discute|accenna|evidenzia|esamina)"
                   r"|viene (?:evidenziato|sottolineato|osservato|riportato|ricordato)\b)", re.I)


def drop_meta_claims(claims: list[dict]) -> int:
    """Toglie le frasi che descrivono le fonti invece dei fatti («La tappa tratta la crisi della sterlina», «Wikipedia
    menziona la lira»): non sono dati né interpretazioni, e da verificare sono solo rumore."""
    keep = [c for c in claims if c.get("type") == "missing" or not _META.search(c.get("text", ""))]
    removed = len(claims) - len(keep)
    claims[:] = keep
    return removed


def fix_italian(claims: list[dict]) -> None:
    """Preposizioni articolate davanti a vocale («nel ottobre» → «nell'ottobre»), «I specifici» → «Gli specifici», calchi."""
    for c in claims:
        # «I» articolo davanti a s+consonante → «Gli»; non il numero romano («Titolo I stabilì», «Parte I», «Atto I»).
        t = re.sub(r"(?<!Titolo )(?<!Title )(?<!Parte )(?<!Capo )(?<!Sezione )(?<!Libro )(?<!Atto )(?<!Allegato )(?<!Art\. )"
                   r"\bI (?=s[^aeiouàèéìòù\s]|z|gn|ps|x|y)", "Gli ", c.get("text", ""))
        t = re.sub(r"\bi (?=s[^aeiouàèéìòù\s]|z|gn|ps|x)", "gli ", t)
        for a, b in _WORDS_IT.items():
            t = re.sub(rf"\b{a}\b", b, t)
        t = re.sub(r"\bEMC\b", "SME", t)  # sigla inesistente per gli Accordi europei di cambio
        t = re.sub(r"[Mm]eccanismo di [Cc]ambio \((?:SME|ERM)\)", "meccanismo di cambio dello SME (AEC)", t)
        t = re.sub(r"\blira[‑-]marca\b", "lira-marco", t)
        t = re.sub(r"\b(per|dello|allo|dallo) sterlina\b", lambda m: {"per": "per la", "dello": "della", "allo": "alla", "dallo": "dalla"}[m.group(1)] + " sterlina", t)
        t = re.sub(r"\blo sterlina\b", "la sterlina", t)
        t = re.sub(r"\briferì a\b", "fece riferimento a", t)
        t = re.sub(r"(?<![\d./])(\d{1,4})\.(\d{1,2})(?![\d./])", r"\1,\2", t)  # decimali all'italiana: 759.7 → 759,7
        t = re.sub(r"\b([Uu])na (?=riallineamento|accordo|prestito|meccanismo|regolamento)", lambda m: m.group(1) + "n ", t)
        c["text"] = t
        c["text"] = re.sub(r"\b([Nn]el|[Dd]el|[Aa]l|[Dd]al|[Ss]ul) (?=[aeiouAEIOU])",
                           lambda m: {"nel": "nell'", "del": "dell'", "al": "all'", "dal": "dall'", "sul": "sull'"}[m.group(1).lower()]
                           .capitalize() if m.group(1)[0].isupper() else
                           {"nel": "nell'", "del": "dell'", "al": "all'", "dal": "dall'", "sul": "sull'"}[m.group(1).lower()], c.get("text", ""))


def evidence_kind(evidence: list[dict], eid: str) -> str:
    return next((e["kind"] for e in evidence if e["id"] == eid), "")


def _title_year(title: str) -> int | None:
    """Anno di un documento dal titolo: prima quello tra parentesi, poi il primo plausibile (non un numero d'atto come 2052/88)."""
    m = re.search(r"\((1[5-9]\d\d|20[0-3]\d)\)", title)
    if m:
        return int(m.group(1))
    years = [int(y) for y in _YEAR.findall(title) if int(y) <= 2035]
    return years[0] if years else None


_RANGE = re.compile(r"\b(1[5-9]\d\d|20[0-3]\d)\s*[–—-]\s*(?:1[5-9]\d\d|20[0-3]\d|\d\d)\b")
_EN_DATE = re.compile(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s*(1[5-9]\d\d|20[0-3]\d)\b"
                      r"|\b\d{1,2}\s+(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre|"
                      r"January|February|March|April|May|June|July|August|September|October|November|December)\s+(1[5-9]\d\d|20[0-3]\d)\b")


def _doc_year(title: str, texts: list[str]) -> int | None:
    """Anno di un documento: dal titolo, ma non dall'arco di anni di una raccolta («FRUS 1952–1954, vol. VI, doc. 292»):
    lì vale la prima data completa del testo («Washington, April 6, 1954»). Prima tutte le tappe FRUS finivano nel 1952."""
    if _RANGE.search(title):
        y = _title_year(_RANGE.sub("", title))
        if y:
            return y
        # Prima la data d'intestazione («Washington, November 13, 1952»), poi la data più antica del testo: un memorandum del
        # 1952 sul programma del FY 1954 è del 1952.
        for t in texts:
            if (m := _EN_DATE.search((t or "")[:200])):
                return int(m.group(1) or m.group(2))
        years = [int(m.group(1) or m.group(2)) for t in texts for m in _EN_DATE.finditer(t or "")]
        if years:
            return min(years)
    return _title_year(title)


def link_article_sources(claims: list[dict], evidence: list[dict]) -> int:
    """Se un'affermazione cita «articolo N», aggiunge l'evidenza che contiene il testo di quell'articolo (es. il Trattato)."""
    defines: dict[str, list[str]] = {}
    for e in evidence:
        if e["kind"] != "passage":
            continue
        for m in re.finditer(r"(?im)^\s*(?:articolo|article|art\.)\s*(\d{1,3})\b", e["text"]):
            defines.setdefault(m.group(1), []).append(e["id"])
    added = 0
    for c in claims:
        ev = list(c.get("evidence") or [])
        for n in dict.fromkeys(_ART.findall(c.get("text", ""))):
            for eid in defines.get(n, [])[:1]:
                if eid not in ev:
                    ev.insert(0, eid)
                    added += 1
        c["evidence"] = ev
    return added


def claim_lines(groups: dict[str, list[dict]], limit: int) -> str:
    """Le affermazioni degli agenti una per riga («[agente] tipo: testo [E1, E2]»), fino a `limit` caratteri: il JSON
    completo (con supporto, copertura e note) occupava il doppio e, tagliato a metà, arrivava al modello spezzato."""
    out, size, total = [], 0, sum(len(v) for v in groups.values() if isinstance(v, list))
    for role, claims in groups.items():
        for c in claims if isinstance(claims, list) else []:
            line = f"- [{role}] {c.get('type', '')}: {str(c.get('text', ''))[:500]} [{', '.join(map(str, (c.get('evidence') or [])[:6]))}]"
            if size + len(line) > limit:
                return "\n".join(out + [f"(altre {total - len(out)} affermazioni non mostrate)"])
            out.append(line)
            size += len(line) + 1
    return "\n".join(out)


class StepLimitExceeded(Exception):
    pass


class Runner:
    def __init__(self, db: Session, run: ResearchRun, user: User, settings: Settings, client: llm.LLMClient | None):
        self.db, self.run, self.user, self.settings, self.client = db, run, user, settings, client
        self.ordinal = 0
        self.stage_steps = 0

    # --- registrazione dei passi ---------------------------------------------------------

    def step(self, agent: str, *, status: str, executor: str, summary: str, output: dict | None = None,
             issues: list[str] | None = None, error: str | None = None, res: llm.LLMResult | None = None, t0: float | None = None):
        from ..models import AgentStep

        self.ordinal += 1
        if (agent == "historian" and (output or {}).get("stage")) or status == "failed":
            # Le tappe sono già limitate da MAX_STAGES e i fallimenti dai tentativi della coda: non consumano il limite,
            # che serve a fermare i cicli (prima una sintesi fallita per 413 faceva sforare una ricerca sana).
            self.stage_steps += 1
        if self.ordinal - self.stage_steps > self.settings.max_agent_steps:
            raise StepLimitExceeded(f"Superato il limite di {self.settings.max_agent_steps} passi automatici.")
        self.run.steps.append(AgentStep(
            ordinal=self.ordinal, agent=agent, status=status, executor=executor, summary=summary[:2000], output=output or {},
            issues=(issues or []) + (res.notes if res else []), error=error,
            provider=res.provider if res else ("nexus-local" if executor == "local" else ""), model=res.model if res else "",
            duration_ms=res.duration_ms if res else int((time.perf_counter() - (t0 or time.perf_counter())) * 1000),
            input_tokens=res.input_tokens if res else None, output_tokens=res.output_tokens if res else None,
        ))
        self.run.heartbeat_at = utcnow()  # il worker è vivo: la ricerca non va considerata interrotta
        self.db.commit()
        self.mem(f"passo {self.ordinal} {agent}")

    def mem(self, phase: str) -> None:
        """Annota la memoria del processo nella fase (salvata subito): se il server cade, si sa dove e con quanta memoria."""
        from ..services.research import _rss_mb

        rss = _rss_mb()
        if rss is None or not hasattr(self.run, "checkpoint"):
            return
        peak = _PEAK.take(rss)
        cp = dict(self.run.checkpoint or {})
        # «attuale/picco dall'ultima misura @ora»: un picco tra due fasi (non solo il valore alla fine) e l'ora per
        # confrontarla con i momenti in cui il server smette di rispondere.
        cp["mem"] = {**(cp.get("mem") or {}), phase: f"{round(rss)}/{round(peak)} MB @{utcnow():%H:%M:%S}"}
        self.run.checkpoint = cp
        self.db.commit()
        logger.info("Ricerca #%s, fase %s: %.0f MB", self.run.id, phase, rss)

    SCALES = (1.0, 0.5, 0.25, 0.125)

    def ai(self, role: str, user_prompt, max_tokens: int = 4000) -> tuple[dict, llm.LLMResult]:
        """`user_prompt` può essere una funzione della scala (1, 0.5, 0.25, 0.125): se il fornitore risponde 413 (testo
        troppo lungo per il piano gratuito), o se la risposta non ci sta nel limite della richiesta, la richiesta si
        ripete con le evidenze abbreviate, invece di far fallire l'agente. Anche la seconda richiesta («solo JSON») usa la
        scala ridotta: prima chiedeva di nuovo tutti i token e tornava il 413."""
        build = user_prompt if callable(user_prompt) else (lambda _k: user_prompt)
        prev = None
        for k in self.SCALES:
            prompt = build(k)
            if prompt == prev:
                continue  # stesso testo della scala precedente: ripeterlo non serve
            prev = prompt
            last = k == self.SCALES[-1] or build(k / 2) == prompt
            # Il fornitore gratuito conta anche i token di risposta richiesti nel limite della richiesta: si riducono con il testo.
            tokens = max(1500, int(max_tokens * k))
            try:
                res = self.client.complete(prompts.ROLES[role], prompt, tokens)  # type: ignore[union-attr]
                try:
                    return guard.parse_json(res.text), res
                except guard.ParseError:
                    res = self.client.complete(prompts.ROLES[role], prompt + "\n\nRispondi SOLO con un oggetto JSON completo e valido.",
                                               tokens)  # type: ignore[union-attr]
                    return guard.parse_json(res.text), res
            except llm.ProviderError as exc:
                if llm.is_too_long(exc) and not last:
                    continue
                self._ai_error(role, exc)
        raise llm.ProviderError(llm.TOO_LONG, too_long=True)

    @staticmethod
    def _ai_error(role: str, exc: "llm.ProviderError"):
        if exc.retry_after is not None and role != "planner":
            # Limite di richieste del fornitore (piani gratuiti): la ricerca va in pausa e riprende da qui, invece di
            # registrare l'agente come fallito. Le fasi già completate restano nel checkpoint.
            raise RateLimited(str(exc), exc.retry_after) from exc
        raise exc

    # --- fasi --------------------------------------------------------------------

    def plan(self) -> dict:
        q = self.run.question
        from ..research.crosslang import expand_terms, variants

        local_terms = terms(q)
        # Anche la domanda nell'altra lingua (glossario italiano ↔ inglese): i documenti possono essere in inglese.
        queries = [q, " ".join(local_terms[:4])] if local_terms else [q]
        local = {"sub_questions": [], "search_queries": list(dict.fromkeys(queries + variants(q)[1:])),
                 "terms": expand_terms(local_terms[:12])[:20], "method": "estrazione dei termini (locale)"}
        if self.client:
            t0 = time.perf_counter()
            try:
                data, res = self.ai("planner", f"Domanda di ricerca:\n{q}")
                queries = [str(x)[:200] for x in data.get("search_queries", []) if str(x).strip()][:6]
                plan = {**local, "sub_questions": [str(x)[:300] for x in data.get("sub_questions", [])][:5],
                        "search_queries": list(dict.fromkeys([q, *queries, *local["search_queries"][1:]]))[:8], "method": "pianificazione AI"}
                self.step("planner", status="executed", executor="ai", summary=f"{len(plan['sub_questions'])} sotto-domande, {len(plan['search_queries'])} query", output=plan, res=res)
                return plan
            except (llm.ProviderError, guard.ParseError) as exc:
                self.step("planner", status="failed", executor="ai", summary="Pianificazione AI non riuscita: uso la pianificazione locale.", error=str(exc), t0=t0)
        self.step("planner", status="executed", executor="local", summary=f"Query: {', '.join(local['search_queries'])}", output=local)
        return local

    def research(self, plan: dict) -> tuple[list[dict], list[str]]:
        from ..services import research

        t0 = time.perf_counter()
        evidence: list[dict] = []
        seen_chunks: set[int] = set()
        scope = self._project_scope()
        doc_ids = self.run.options.get("document_ids") or (sorted(scope["document"]) if scope and scope["document"] else None)
        per_doc: Counter = Counter()
        doc_class: dict[int, str] = {}
        doc_verified: dict[int, bool] = {}
        doc_license: dict[int, dict] = {}

        def source_class(document_id: int) -> str:
            if document_id not in doc_class:
                from ..models import Document
                from ..services.studio import classify_evidence

                d = self.db.get(Document, document_id)
                src = self.db.get(Source, d.source_id) if d is not None and d.source_id else None
                doc_class[document_id] = (src.evidence_class or classify_evidence(src)) if src is not None else ""
                doc_verified[document_id] = bool(src is not None and src.verification_status in ("verified_user", "verified_registry"))
            return doc_class[document_id]

        def document_license(document_id: int) -> dict:
            if document_id not in doc_license:
                from ..core import licenses
                from ..models import Document

                d = self.db.get(Document, document_id)
                license_id = licenses.for_document(d.origin, d.origin_url) if d else None
                status = licenses.license_status(license_id, d.license_note, trusted_origin=d.origin == "gutenberg") if d else "not_declared"
                doc_license[document_id] = {"license_id": license_id, "license_status": status,
                                            "origin": d.origin if d else "", "origin_url": d.origin_url if d else ""}
            return doc_license[document_id]

        def add(p, cap: int, total: int = MAX_PASSAGES) -> None:
            if p.chunk_id in seen_chunks or len(seen_chunks) >= total or per_doc[p.document_id] >= cap:
                return
            seen_chunks.add(p.chunk_id)
            per_doc[p.document_id] += 1
            license_info = document_license(p.document_id)
            license_label = f"licenza {license_info['license_id']} ({license_info['license_status']})" if license_info["license_id"] else f"licenza {license_info['license_status']}"
            evidence.append({"kind": "passage", "label": f"{p.document_title}, {p.locator}".strip(", "), "text": p.text[:PASSAGE_CHARS],
                             "doc_title": p.document_title, "source_class": source_class(p.document_id),
                             "source_verified": doc_verified.get(p.document_id, False),
                             "ref": {"chunk_id": p.chunk_id, "document_id": p.document_id}, "source": f"{p.source_label} — {license_label}",
                             "provenance": license_info,
                             "injection_flag": p.injection_flag})

        self.mem("ricerca: inizio")
        # Prima passata: i passaggi migliori per ogni query, al massimo PER_DOC per documento (evita che un solo testo lungo
        # occupi tutte le evidenze).
        for qq in plan["search_queries"]:
            passages, _ = research.retrieve(self.db, self.user, self.settings, qq, "hybrid", 6, doc_ids)
            for p in passages:
                add(p, PER_DOC)
        self.mem("ricerca: passaggi")
        # Copertura: ogni documento del progetto (o selezionato) non ancora rappresentato porta il suo passaggio più pertinente.
        if doc_ids:
            q_all = " ".join([self.run.question, *plan.get("search_queries", [])[1:3]])
            for did in doc_ids:
                if per_doc[did] or len(seen_chunks) >= MAX_PASSAGES + COVERAGE_EXTRA:
                    continue
                passages, _ = research.retrieve(self.db, self.user, self.settings, q_all, "hybrid", 2, [did])
                for p in (passages or self._best_chunk(did, q_all, plan.get("terms", [])))[:2]:
                    add(p, PER_DOC, MAX_PASSAGES + COVERAGE_EXTRA)
        self.mem("ricerca: copertura documenti")
        # Tabelle: righe con numeri che nominano i concetti della domanda (importi, quote), che la ricerca a parole perde.
        q_rows = " ".join([self.run.question, *plan.get("sub_questions", [])[:3]])
        for p in research.expand_rows(self.db, self.user, q_rows, [], doc_ids or sorted({e["ref"]["document_id"] for e in evidence if e["kind"] == "passage"}), 4)[-4:]:
            add(p, PER_DOC + 2, MAX_PASSAGES + COVERAGE_EXTRA + 4)
        self.mem("ricerca: righe di tabella")
        # Frasi chiave: i passaggi dei documenti del progetto che nominano il tema della domanda (nomi propri, sigle) insieme
        # a importi. Nella prova MSA la frase sui 450 milioni di contratti OSP stava in un documento di 185 passaggi e la
        # ricerca a parole non la prendeva.
        if doc_ids:
            for p in self._key_chunks(doc_ids):
                add(p, PER_DOC + 3, MAX_PASSAGES + COVERAGE_EXTRA + 10)
            self.mem("ricerca: frasi chiave")
        # Eventi: punteggio = numero di termini della domanda presenti in titolo/descrizione.
        tset = set(plan.get("terms", []))
        scored = []
        ev_q = select(HistoricalEvent).where(HistoricalEvent.owner_id == self.user.id)
        if scope is not None:  # ricerca di un progetto: solo gli eventi collegati al progetto
            ev_q = select(HistoricalEvent).where(HistoricalEvent.id.in_(scope["event"] or {-1}))
        for e in self.db.scalars(ev_q):
            hay = set(terms(" ".join([e.title, e.description, e.causes, e.economic_implications, " ".join(e.countries)])))
            s = len(tset & hay)
            if s:
                scored.append((s, e))
        for _, e in sorted(scored, key=lambda x: -x[0])[:8]:
            n_src = len(e.source_links)
            verified = sum(1 for link in e.source_links if (src := self.db.get(Source, link.source_id)) and src.verification_status in ("verified_user", "verified_registry"))
            text = f"{e.title} ({e.start_year}{'–' + str(e.end_year) if e.end_year and e.end_year != e.start_year else ''}). {e.description} Cause: {e.causes} Implicazioni economiche: {e.economic_implications}"
            evidence.append({"kind": "event", "label": f"Evento: {e.title}", "text": text[:1500], "ref": {"event_id": e.id},
                             "source": f"Archivio storico NEXUS — attendibilità {RELIABILITY_IT.get(e.reliability, e.reliability)}, {n_src} fonti ({verified} verificate)",
                             "reliability": e.reliability, "verified_sources": verified, "injection_flag": False})
        self.mem("ricerca: eventi")
        # Serie: selezionate esplicitamente o con nome pertinente; statistiche calcolate localmente.
        ids = self.run.options.get("series_ids") or []
        se_q = select(Series).where(Series.owner_id == self.user.id)
        if scope is not None:
            se_q = select(Series).where(Series.id.in_(scope["series"] or {-1}))
        candidates = list(self.db.scalars(se_q))
        chosen = [s for s in candidates if s.id in ids]
        if not ids and scope is not None and scope["series"]:
            chosen = candidates[:6]  # le serie scelte per il progetto entrano tutte
        elif not ids:
            cats = {c for c, words in CATEGORY_TERMS.items() if tset & words}
            countries = {COUNTRY_TERMS[t] for t in tset if t in COUNTRY_TERMS}

            def relevant(s: Series) -> bool:
                name = s.name.lower() + " " + s.country.lower()
                topical = s.category in cats or bool(tset & set(terms(s.name)))
                return topical and (not countries or any(c in name for c in countries))

            chosen = [s for s in candidates if relevant(s)][:4]
        # La finestra viene dalla domanda; le sotto-domande dell'AI solo se la domanda non nomina anni (altrimenti la allargano
        # e i valori mensili vanno campionati).
        window = question_window(self.run.question) or question_window(" ".join(plan.get("sub_questions", [])))
        for s in chosen:
            evidence.append(self._series_evidence(s, window))
            self.mem(f"ricerca: serie {s.id}")
        # Fonti primarie prima delle secondarie (ordine stabile): E1, E2… sono le prime che gli agenti leggono e citano.
        rank = {"primary": 0, "": 1, "secondary": 2}
        passages = sorted((e for e in evidence if e["kind"] == "passage"), key=lambda e: rank.get(e.get("source_class", ""), 1))
        it = iter(passages)
        evidence = [next(it) if e["kind"] == "passage" else e for e in evidence]
        for i, ev in enumerate(evidence, start=1):
            ev["id"] = f"E{i}"
        counts = Counter(e["kind"] for e in evidence)
        issues = [] if evidence else ["Nessuna evidenza trovata nell'archivio."]
        self.step("researcher", status="executed", executor="local", t0=t0,
                  summary=f"Evidenze raccolte: {counts.get('passage', 0)} passaggi, {counts.get('event', 0)} eventi, {counts.get('series', 0)} serie",
                  output={"counts": dict(counts)}, issues=issues)
        return evidence, issues

    def _key_chunks(self, doc_ids: list[int], limit: int = 8) -> list:
        """I passaggi con più frasi che nominano il tema della domanda e un importo (al massimo 3 per documento)."""
        from ..core import library
        from ..models import Document, DocumentChunk
        from ..research.answer import Passage
        from ..research.citations import format_citation

        visible = library.visible_owner_ids(self.db, self.user)
        docs = {d.id: d for d in (self.db.get(Document, i) for i in doc_ids) if d is not None and d.owner_id in visible}
        if not docs:
            return []
        chunks = list(self.db.scalars(select(DocumentChunk).where(DocumentChunk.document_id.in_(list(docs)))))
        phrases = cp.key_phrases(self.run.question, [{"kind": "passage", "text": c.text} for c in chunks])
        if not phrases:
            return []
        scored = sorted(((n, c) for c in chunks if (n := len(cp.key_sentences(c.text, phrases)))),
                        key=lambda x: (-x[0], x[1].document_id, x[1].ordinal))
        # Prima il passaggio migliore di ogni documento, poi gli altri: nella prova MSA i sei posti andavano tutti ai
        # documenti con molte frasi sull'OSP e la ripartizione dei 500 milioni alla Francia (d507) restava fuori.
        firsts, seen_docs = [], set()
        for n, c in scored:
            if c.document_id not in seen_docs:
                seen_docs.add(c.document_id)
                firsts.append((n, c))
        ordered = firsts + [x for x in scored if x not in firsts]
        by_pos = {(c.document_id, c.ordinal): c for c in chunks}
        out, per = [], Counter()
        for _, c in ordered:
            if per[c.document_id] >= 3:
                continue
            per[c.document_id] += 1
            d = docs[c.document_id]
            s = self.db.get(Source, d.source_id) if d.source_id else None
            label = format_citation(s) if s else f"{d.title} [documento senza scheda bibliografica]"
            text = c.text
            prev = by_pos.get((c.document_id, c.ordinal - 1))
            if prev is not None and re.match(r"\s*\((?:[B-H]|[2-9])\)", c.text):
                # «(D) Remaining $200 million …»: le voci (A)-(C) e il totale stanno nel passaggio prima.
                text = prev.text[-(PASSAGE_CHARS - 220):] + "\n" + c.text[:200]
            out.append(Passage(c.id, d.id, d.title, c.page, c.locator, text, 0.0, c.injection_flag, label))
            if len(out) >= limit:
                break
        return out

    def _best_chunk(self, document_id: int, q: str, extra_terms: list[str]) -> list:
        """Passaggio di un documento con più termini in comune con la domanda (anche zero: il primo), quando la ricerca
        testuale non trova nulla — es. un trattato che non usa le parole della domanda."""
        from ..core import library
        from ..models import Document, DocumentChunk
        from ..research.answer import Passage
        from ..research.citations import format_citation

        d = self.db.get(Document, document_id)
        if d is None or d.owner_id not in library.visible_owner_ids(self.db, self.user):
            return []
        chunks = list(self.db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == d.id).order_by(DocumentChunk.ordinal)))
        if not chunks:
            return []
        qt = set(terms(q)) | set(extra_terms)
        c = max(chunks, key=lambda c: (len(qt & set(terms(c.text))), -c.ordinal))
        s = self.db.get(Source, d.source_id) if d.source_id else None
        label = format_citation(s) if s else f"{d.title} [documento senza scheda bibliografica]"
        return [Passage(c.id, d.id, d.title, c.page, c.locator, c.text, 0.0, c.injection_flag, label)]

    def _project_scope(self) -> dict[str, set[int]] | None:
        """Elementi collegati al progetto della ricerca (anche della Biblioteca); None se la ricerca non ha progetto."""
        if not self.run.project_id:
            return None
        from ..core import library
        from ..models import ProjectItem

        rows = self.db.execute(select(ProjectItem.item_type, ProjectItem.item_id).where(ProjectItem.project_id == self.run.project_id)).all()
        scope = {t: {i for tt, i in rows if tt == t} for t in ("document", "event", "series")}
        owners = set(library.visible_owner_ids(self.db, self.user)) | {self.user.id}
        # Anche i documenti caricati dentro il progetto (Document.project_id), come negli elenchi «solo progetto»: nella
        # prova Marshall del 26/12 la War Room vedeva solo il rapporto CRS collegato dalla Biblioteca e perdeva il discorso
        # di Harvard, la legge del 1948 e il rapporto della commissione, caricati nel progetto.
        from ..models import Document

        scope["document"] |= set(self.db.scalars(select(Document.id).where(Document.project_id == self.run.project_id,
                                                                          Document.owner_id.in_(owners))))
        scope["event"] = set(self.db.scalars(select(HistoricalEvent.id).where(HistoricalEvent.id.in_(scope["event"] or {-1}), HistoricalEvent.owner_id.in_(owners))))
        scope["series"] = set(self.db.scalars(select(Series.id).where(Series.id.in_(scope["series"] or {-1}), Series.owner_id.in_(owners))))
        return scope

    def _series_evidence(self, s: Series, window: tuple[int, int] | None = None) -> dict:
        from ..core import licenses
        from ..models import Observation

        # Tuple leggere invece degli oggetti ORM (una serie giornaliera ne ha decine di migliaia).
        obs = [tuple(r) for r in self.db.execute(select(Observation.date, Observation.value)
                                                 .where(Observation.series_id == s.id).order_by(Observation.date))]
        inp = analytics.SeriesInput(s.id, s.name, s.frequency, s.unit, obs)
        try:
            a = analytics.analyze(inp, [], level_metrics=s.category in {"stocks", "indices", "commodities", "precious_metals", "fx", "crypto", "gdp"})
            sm = a["summary"]
            parts = [f"{s.name} [{s.unit}, freq. {s.frequency}]: periodo {sm['first_date']} → {sm['last_date']}, {sm['valid']} valori, {sm['missing']} mancanti",
                     f"primo valore {fmt_num(sm['first_value'])}, ultimo {fmt_num(sm['last_value'])}, min {fmt_num(sm['min'])}, "
                     f"max {fmt_num(sm['max'])}, media {fmt_num(sm['mean'])}"]
            if "returns" in a:
                r = a["returns"]
                parts.append(f"variazione totale {r['total_change']}, CAGR {r['cagr']}, volatilità annualizzata {r['volatility_annualized']}")
                if a.get("drawdown"):
                    parts.append(f"max drawdown {a['drawdown']['max_drawdown']} ({a['drawdown']['peak_date']} → {a['drawdown']['trough_date']})")
            else:
                parts.append(f"variazione media per periodo {a['changes']['mean']}")
            adf = a["timeseries"].get("adf")
            if adf and "p_value" in adf:
                parts.append(f"test ADF p={round(adf['p_value'], 4)}")
            stats = {"summary": sm, "returns": a.get("returns"), "changes": a.get("changes"), "drawdown": a.get("drawdown")}
            if window:
                vals = [(d, v) for d, v in obs if v is not None and d[:4].lstrip("-").isdigit() and window[0] <= int(d[:4]) <= window[1]]
                if vals:
                    shown = window_sample(vals, window)
                    (d0, v0), (d1, v1) = vals[0], vals[-1]
                    lo, hi = min(vals, key=lambda x: x[1]), max(vals, key=lambda x: x[1])
                    pct = f" ({(v1 - v0) / abs(v0) * 100:+.1f}%)" if v0 else ""
                    parts.insert(1, f"NELLA FINESTRA {window[0]}–{window[1]} (calcoli di NEXUS): da {fmt_num(v0)} ({d0}) a {fmt_num(v1)} ({d1}){pct}; "
                                    f"minimo {fmt_num(lo[1])} ({lo[0]}), massimo {fmt_num(hi[1])} ({hi[0]})")
                    move = largest_move([v for v in vals if window[0] < int(v[0][:4]) < window[1]] or vals)
                    if move:
                        parts.insert(2, move)
                    cut = 7 if s.frequency in ("M", "W", "D", "Q") else 4
                    parts.insert(1, f"VALORI {window[0]}–{window[1]} (finestra della domanda): "
                                    + ", ".join(f"{d[:cut]}: {fmt_num(v)}" for d, v in shown))
                    stats["window"] = {"from": window[0], "to": window[1], "values": [[d, v] for d, v in vals]}
        except analytics.AnalysisError as exc:
            parts, stats = [f"{s.name}: statistiche non calcolabili ({exc})"], {}
        license_id = licenses.for_series(s.source_url, s.source_series_id)
        license_status = licenses.license_status(license_id, s.license_note, trusted_origin=s.connector != "upload")
        provenance = {"connector": s.connector, "source_series_id": s.source_series_id, "source_url": s.source_url,
                      "license_id": license_id, "license_status": license_status, "retrieved_at": s.retrieved_at.isoformat() if s.retrieved_at else None}
        origin_text = f"{s.source_label}; identificativo {s.source_series_id or 'non dichiarato'}"
        if s.source_url:
            origin_text += f"; {s.source_url}"
        origin_text += f"; licenza {license_id or 'non registrata'} ({license_status})"
        if s.source_last_updated:
            origin_text += f" (aggiornamento fonte {s.source_last_updated})"
        return {"kind": "series", "label": f"Serie: {s.name}", "text": "; ".join(parts), "ref": {"series_id": s.id, "source_series_id": s.source_series_id},
                "source": origin_text, "provenance": provenance,
                "stats": stats, "missing": s.missing_count, "injection_flag": False}

    def evidence_block(self, evidence: list[dict], kinds: set[str] | None = None, chars: int | None = None,
                       series_values: bool = True, short: bool = False) -> str:
        def head(e: dict) -> str:
            cls = CLASS_IT.get(e.get("source_class", ""))
            if short:  # controanalisi e sintesi: il titolo basta (titolo, ente e licenza erano 500 caratteri per evidenza)
                return e["label"][:100] + (f" [{cls}]" if cls else "")
            return f"{e['label']} — {e['source']}" + (f" [{cls}]" if cls else "")

        if chars:  # la parte della serie con i valori della finestra non va tagliata
            def body(e: dict) -> str:
                if e["kind"] != "series":
                    return e["text"][:chars]
                return e["text"] if series_values else "; ".join(p for p in e["text"].split("; ") if not p.startswith("VALORI "))
        else:
            def body(e: dict) -> str:
                return e["text"]
        return "\n".join(wrap_untrusted(e["id"], head(e), body(e)) for e in evidence if not kinds or e["kind"] in kinds)

    ANALYST_CHARS = 9000  # testo delle evidenze per richiesta di un analista: ~3.000 token, più la risposta, sotto gli 8.000

    def batches(self, evidence: list[dict], chars: int) -> list[list[dict]]:
        """Le evidenze in parti consecutive che stanno in ANALYST_CHARS (nell'ordine: i passaggi di un documento restano vicini)."""
        out: list[list[dict]] = [[]]
        size = 0
        for e in evidence:
            n = len(self.evidence_block([e], chars=chars)) + 1
            if out[-1] and size + n > self.ANALYST_CHARS:
                out.append([])
                size = 0
            out[-1].append(e)
            size += n
        return [b for b in out if b]

    @staticmethod
    def cited_evidence(evidence: list[dict], claims: list[dict]) -> list[dict]:
        """Le evidenze citate dalle affermazioni (tutte, se nessuna è citata): controanalisi e sintesi giudicano quelle."""
        ids = {i for c in claims for i in c.get("evidence") or []}
        return [e for e in evidence if e["id"] in ids] or evidence

    @staticmethod
    def stages(evidence: list[dict]) -> list[dict]:
        """Tappe della ricerca: i passaggi raggruppati per documento, in ordine cronologico (anno nel titolo)."""
        groups: dict = {}
        for e in evidence:
            if e["kind"] != "passage":
                continue
            title = e.get("doc_title") or e["label"].rsplit(", ", 1)[0]
            g = groups.setdefault(e["ref"].get("document_id"), {"title": title, "ids": []})
            g["ids"].append(e["id"])
        out = []
        text_of = {e["id"]: e.get("text", "") for e in evidence}
        for g in groups.values():
            out.append({"year": _doc_year(g["title"], [text_of[i] for i in g["ids"]]), "title": g["title"], "ids": g["ids"]})
        out.sort(key=lambda g: (g["year"] is None, g["year"] or 0, g["title"]))
        while len(out) > MAX_STAGES:  # troppi documenti: si uniscono quelli dello stesso anno, poi i più vicini
            i = min(range(len(out) - 1), key=lambda k: abs((out[k + 1]["year"] or 9999) - (out[k]["year"] or 9999)))
            a, b = out[i], out.pop(i + 1)
            a["title"], a["ids"] = f"{a['title']}; {b['title']}", a["ids"] + b["ids"]
        for g in out:
            g["label"] = (f"{g['year']} — " if g["year"] else "") + g["title"].split(" (")[0][:120]
        return out

    def _stage_claims(self, q: str, evidence: list[dict], done: list[dict], save) -> list[dict]:
        """Una richiesta per tappa: richieste piccole (adatte ai piani gratuiti) e nessuna tappa trascurata."""
        claims = list(done)
        done_labels = {c.get("stage") for c in claims}
        ev_by_id = {e["id"]: e for e in evidence}
        for st in self.stages(evidence):
            if st["label"] in done_labels:
                continue
            t0 = time.perf_counter()
            sub = [ev_by_id[i] for i in st["ids"]]
            if st["year"]:
                sub += [e for e in evidence if e["kind"] == "event" and str(st["year"]) in e["text"][:80]][:3]
            try:
                data, res = self.ai("stage", lambda k, sub=sub, st=st: f"Domanda: {q}\n\nTappa: {st['label']}\n\nEvidenze della tappa:\n"
                                                                    f"{self.evidence_block(sub, chars=None if k == 1 else int(PASSAGE_CHARS * k))}")
                cl, issues = guard.validate_claims(data.get("claims"), {e["id"]: e for e in sub})
                for c in cl:
                    c["stage"] = st["label"]
                claims += cl
                self.step("historian", status="executed", executor="ai", summary=f"Tappa «{st['label']}»: {len(cl)} affermazioni",
                          output={"stage": st["label"], "claims": cl}, issues=issues, res=res)
            except (llm.ProviderError, guard.ParseError) as exc:
                self.step("historian", status="failed", executor="ai", summary=f"Tappa «{st['label']}» non analizzata.", output={"stage": st["label"]}, error=str(exc), t0=t0)
            save(claims)
        return claims

    def analysis(self, evidence: list[dict], done: dict | None = None, save_partial=None) -> dict[str, list[dict]]:
        ev_by_id = {e["id"]: e for e in evidence}
        results: dict[str, list[dict]] = dict(done or {})
        q = self.run.question
        for role, kinds in (("historian", {"passage", "event"}), ("economist", {"passage", "series", "event"}), ("quant", {"series"})):
            if role in results:
                continue  # già fatto prima di una pausa per i limiti del fornitore
            if save_partial and results:
                save_partial(results)
            t0 = time.perf_counter()
            relevant = [e for e in evidence if e["kind"] in kinds]
            if self.client and role == "historian" and len(self.stages(evidence)) >= 2:
                def keep(cl, _r=results):
                    _r["historian_stages"] = cl
                    if save_partial:
                        save_partial(_r)
                results["historian"] = self._stage_claims(q, evidence, results.pop("historian_stages", []), keep)
                results.pop("historian_stages", None)
                continue
            if self.client:
                if not relevant:
                    self.step(role, status="skipped", executor="none", summary="Nessuna evidenza pertinente per questo agente: non eseguito.")
                    results[role] = []
                    continue
                base = 800 if role == "economist" else PASSAGE_CHARS
                # Le evidenze in parti di dimensione fissa: con molti documenti lunghi (prova MSA, 32 evidenze) una sola
                # richiesta superava il limite del fornitore e l'agente falliva anche con le evidenze abbreviate.
                parts = self.batches(relevant, base)
                claims, issues, notes, errors, res = [], [], [], [], None
                for n, part in enumerate(parts, start=1):
                    label = f" (parte {n} di {len(parts)})" if len(parts) > 1 else ""
                    try:
                        data, res = self.ai(role, lambda k, rel=part, b=base, lab=label:
                                            f"Domanda: {q}\n\nEvidenze{lab}:\n{self.evidence_block(rel, chars=int(b * k), series_values=k == 1)}")
                    except (llm.ProviderError, guard.ParseError) as exc:
                        errors.append(f"parte {n}: {exc}" if label else str(exc))
                        continue
                    got, iss = guard.validate_claims(data.get("claims"), {e["id"]: e for e in part})
                    seen = {c["text"][:150] for c in claims}
                    claims += [c for c in got if c["text"][:150] not in seen]
                    issues += iss
                    if data.get("notes"):
                        notes.append(str(data["notes"]))
                results[role] = claims
                if errors and not claims and len(errors) == len(parts):
                    self.step(role, status="failed", executor="ai", summary="Agente non riuscito.", error=" | ".join(errors)[:2000], t0=t0)
                else:
                    self.step(role, status="executed", executor="ai", res=res,
                              summary=(" ".join(notes)[:1000] or f"{len(claims)} affermazioni") + (f" ({len(parts)} parti)" if len(parts) > 1 else ""),
                              output={"claims": claims}, issues=issues + [f"Parte non riuscita: {e[:200]}" for e in errors])
                continue
            # Modalità locale
            if role == "historian":
                claims = self._local_historian(q, [e for e in relevant])
                self.step(role, status="executed", executor="local", t0=t0, output={"claims": claims},
                          summary=f"Estrazione dall'archivio (senza AI): {len(claims)} affermazioni con evidenza.")
            elif role == "quant":
                claims = self._local_quant(relevant)
                self.step(role, status="executed", executor="local", t0=t0, output={"claims": claims},
                          summary=f"Statistiche calcolate localmente su {len(relevant)} serie." if relevant else "Nessuna serie pertinente: nessun calcolo.")
            else:
                claims = []
                self.step(role, status="skipped", executor="none",
                          summary="Non eseguito: l'analisi economica interpretativa richiede un provider AI configurato.")
            results[role] = claims
        if self.client and "coverage" not in results:
            results["coverage"] = self._cover_missed(q, evidence, results)
        return results

    def _cover_missed(self, q: str, evidence: list[dict], results: dict) -> list[dict]:
        """Frasi delle fonti con importi sul tema della domanda che nessun agente ha riportato (nella prova MSA mancava
        «two-thirds of the total of $450 million "regular" off-shore procurement contracts»): una richiesta in più le
        trasforma in affermazioni, che entrano nel rapporto come quelle delle tappe."""
        missed = cp.missed_key_sentences(evidence, q, [c for cl in results.values() if isinstance(cl, list) for c in cl])
        if not missed:
            return []
        t0 = time.perf_counter()
        ev = {e["id"]: e for e in evidence}
        block = "\n".join(wrap_untrusted(i, ev[i]["label"], sent) for i, sent in missed)
        try:
            data, res = self.ai("stage", lambda k: f"Domanda: {q}\n\nTappa: dati delle fonti sul tema non ancora riportati\n\n"
                                                   f"Evidenze della tappa:\n{block[:max(2000, int(len(block) * k))]}", max_tokens=3000)
        except (llm.ProviderError, guard.ParseError) as exc:
            self.step("historian", status="failed", executor="ai", summary="Dati chiave non riportati: richiesta non riuscita.",
                      error=str(exc)[:500], t0=t0)
            return []
        claims, issues = guard.validate_claims(data.get("claims"), {i: ev[i] for i, _ in missed})
        claims = [{**c, "stage": "Dati chiave delle fonti"} for c in claims if c.get("type") != "missing"]
        self.step("historian", status="executed", executor="ai", res=res, issues=issues,
                  summary=f"Dati chiave delle fonti non ancora riportati: {len(missed)} frasi, {len(claims)} affermazioni.",
                  output={"claims": claims, "stage": "Dati chiave delle fonti"})
        return claims

    def _local_historian(self, q: str, evidence: list[dict]) -> list[dict]:
        from ..research.answer import Passage

        passages = [Passage(e["ref"]["chunk_id"], e["ref"]["document_id"], e["label"], None, "", e["text"], 0, e["injection_flag"], e["source"])
                    for e in evidence if e["kind"] == "passage"]
        claims = []
        id_of_chunk = {e["ref"].get("chunk_id"): e["id"] for e in evidence if e["kind"] == "passage"}
        for c in extract_claims(q, passages, max_claims=5):
            if c["type"] == "missing":
                continue
            c["evidence"] = [id_of_chunk[x] for x in c["evidence"]]
            claims.append(c)
        for e in evidence:
            if e["kind"] != "event":
                continue
            verified = e.get("verified_sources", 0) > 0 and e.get("reliability") in ("established", "probable")
            claims.append({"type": "documented_fact" if verified else "interpretation", "text": e["text"][:400], "evidence": [e["id"]],
                           "support": "partial", "coverage": 0.0,
                           "note": "Scheda d'archivio con fonti verificate." if verified else
                           "Scheda d'archivio senza fonti verificate o con attendibilità bassa: non trattata come fatto documentato."})
        return claims

    def _local_quant(self, evidence: list[dict]) -> list[dict]:
        claims = []
        for e in evidence:
            sm = (e.get("stats") or {}).get("summary")
            if not sm:
                claims.append({"type": "missing", "text": e["text"], "evidence": [], "support": "none", "coverage": 0.0, "note": ""})
                continue
            claims.append({"type": "documented_fact", "text": f"{e['label']}: ultimo valore pubblicato {sm['last_value']} ({sm['last_date']}).",
                           "evidence": [e["id"]], "support": "strong", "coverage": 1.0, "note": f"Fonte: {e['source']}"})
            claims.append({"type": "estimate", "text": e["text"], "evidence": [e["id"]], "support": "strong", "coverage": 1.0,
                           "note": "Valori calcolati deterministicamente da NEXUS sui dati della fonte (nessuna previsione)."})
        return claims

    def skeptic(self, evidence: list[dict], analyses: dict[str, list[dict]]) -> tuple[list[dict], list[str]]:
        t0 = time.perf_counter()
        checks = self._rule_checks(evidence, analyses)
        if self.client and any(analyses.values()):
            try:
                cited = self.cited_evidence(evidence, [c for cl in analyses.values() for c in cl])
                data, res = self.ai("skeptic", lambda k: f"Domanda: {self.run.question}\n\nAffermazioni degli agenti (una per riga: [agente] tipo: testo [evidenze]):\n"
                                                         f"{claim_lines(analyses, int(10000 * k))}\n\n"
                                                         f"Controlli automatici già rilevati: {str(checks)[:int(3000 * k)]}\n\nEvidenze citate (abbreviate):\n"
                                                         f"{self.evidence_block(cited, chars=int(COMPACT_CHARS * k), series_values=k == 1, short=True)}")
                claims, issues = guard.validate_claims(data.get("claims"), {e["id"]: e for e in evidence})
                self.step("skeptic", status="executed", executor="ai", summary=str(data.get("notes", ""))[:1000] or f"{len(claims)} obiezioni",
                          output={"claims": claims, "rule_checks": checks}, issues=issues, res=res)
                return claims, checks
            except (llm.ProviderError, guard.ParseError) as exc:
                self.step("skeptic", status="failed", executor="ai", summary="Controanalisi AI non riuscita; restano i controlli automatici.",
                          output={"rule_checks": checks}, error=str(exc), t0=t0)
                return [], checks
        self.step("skeptic", status="executed", executor="local", t0=t0, output={"rule_checks": checks},
                  summary=f"Controanalisi a regole (senza AI): {len(checks)} rilievi.")
        return [], checks

    def _rule_checks(self, evidence: list[dict], analyses: dict[str, list[dict]]) -> list[str]:
        out = []
        if not evidence:
            out.append("Nessuna evidenza: qualsiasi conclusione sarebbe priva di supporto.")
        docs = {e["ref"].get("document_id") for e in evidence if e["kind"] == "passage"}
        if len(docs) == 1 and sum(1 for e in evidence if e["kind"] == "passage") > 1:
            out.append("Tutti i passaggi provengono da un solo documento: manca un confronto tra fonti indipendenti.")
        if any("senza scheda bibliografica" in e["source"] for e in evidence if e["kind"] == "passage"):
            out.append("Alcuni documenti non hanno una scheda bibliografica: le citazioni non sono pienamente verificabili.")
        flagged = [e["id"] for e in evidence if e.get("injection_flag")]
        if flagged:
            out.append(f"Evidenze {', '.join(flagged)} contengono frasi simili a istruzioni per un'AI: trattate solo come dato.")
        weak_events = [e["label"] for e in evidence if e["kind"] == "event" and (e.get("reliability") in ("disputed", "unverified") or not e.get("verified_sources"))]
        if weak_events:
            out.append(f"{len(weak_events)} eventi con attendibilità bassa o senza fonti verificate.")
        miss = [e["label"] for e in evidence if e["kind"] == "series" and e.get("missing")]
        if miss:
            out.append(f"Serie con dati mancanti: {', '.join(miss)}.")
        if any(e["kind"] == "series" for e in evidence) and any(w in self.run.question.lower() for w in ("caus", "perché", "effetto", "provoc", "why", "cause")):
            out.append("La domanda è causale: andamenti e correlazioni tra serie non dimostrano causalità.")
        types = Counter(c["type"] for cl in analyses.values() for c in cl)
        if types and types.get("documented_fact", 0) == 0:
            out.append("Nessuna affermazione è supportata come fatto documentato.")
        return out

    def synthesize(self, evidence: list[dict], analyses: dict[str, list[dict]], skeptic_claims: list[dict], checks: list[str]) -> dict:
        t0 = time.perf_counter()
        ev_by_id = {e["id"]: e for e in evidence}
        if self.client and (any(analyses.values()) or skeptic_claims):
            entities = [e.name for e in self.db.scalars(select(Entity).where(Entity.owner_id == self.user.id).limit(200))]
            try:
                every = {**analyses, "controanalisi": skeptic_claims}
                lines = claim_lines(every, 10 ** 9)
                # Solo le entità nominate nella domanda o nelle affermazioni: l'elenco intero (200 nomi) pesava sulla richiesta.
                low = (self.run.question + " " + lines).lower()
                ents = json.dumps([n for n in entities if n and n.lower() in low][:40], ensure_ascii=False)
                cited = self.cited_evidence(evidence, [c for cl in every.values() for c in cl])
                data, res = self.ai("synthesizer", lambda k: f"Domanda: {self.run.question}\n\nRisultati (una affermazione per riga: [agente] tipo: testo [evidenze]):\n"
                                                             f"{claim_lines(every, int(14000 * k))}\n\nControlli automatici: {str(checks)[:int(3000 * k)]}\n\n"
                                                             f"Entità del Knowledge Graph: {ents[:int(3000 * k)]}\n\n"
                                                             f"Evidenze citate (abbreviate):\n{self.evidence_block(cited, chars=int(COMPACT_CHARS * k), series_values=k == 1, short=True)}",
                                    max_tokens=8000)
                claims, issues = guard.validate_claims(data.get("claims"), ev_by_id)
                proposals, p_issues = self._validate_proposals(data.get("proposed_relations"), ev_by_id)
                result = {"abstract": str(data.get("notes", ""))[:4000], "claims": claims, "proposed_relations": proposals,
                          "limitations": checks, "method": "Sintesi generata da modello AI e verificata dai controlli NEXUS."}
                self.step("synthesizer", status="executed", executor="ai", summary=f"Sintesi: {len(claims)} affermazioni, {len(proposals)} relazioni proposte",
                          output=result, issues=issues + p_issues, res=res)
                return result
            except (llm.ProviderError, guard.ParseError) as exc:
                self.step("synthesizer", status="failed", executor="ai", summary="Sintesi AI non riuscita: compilo il dossier locale.", error=str(exc), t0=t0)
        seen, claims = set(), []
        for c in [c for cl in analyses.values() for c in cl] + skeptic_claims:
            key = c["text"][:150]
            if key not in seen:
                seen.add(key)
                claims.append(c)
        result = {"abstract": "", "claims": claims, "proposed_relations": [], "limitations": checks,
                  "method": "Dossier compilato localmente (nessun testo generato): affermazioni estratte e calcoli, con i rilievi della controanalisi."}
        self.step("synthesizer", status="executed", executor="local", t0=t0, output=result,
                  summary=f"Dossier locale: {len(claims)} affermazioni, {len(checks)} limiti dichiarati.")
        return result

    def review_result(self, result: dict, evidence: list[dict], analyses: dict | None = None) -> None:
        """Controlli finali del motore: documenti trascurati dalla sintesi, articoli citati dalla loro fonte e «dati mancanti»
        che i documenti invece contengono."""
        claims = result.setdefault("claims", [])
        # Lacune di una singola tappa («questo documento non tratta X») non sono lacune della ricerca: X può stare in un
        # altro documento. Le lacune vengono solo dalla sintesi e passano dal controllo su tutte le evidenze.
        stage_all = [dict(c) for c in (analyses or {}).get("historian", []) + (analyses or {}).get("coverage", []) if c.get("stage")]
        cp.split_absence(stage_all)  # «X, ma non fornisce dati»: X resta, la lacuna del singolo documento no
        stage_claims = [c for c in stage_all if c.get("type") != "missing" and not cp.is_absence(c.get("text", ""))]
        if stage_claims:  # l'analisi per tappe resta intera; la sintesi aggiunge la lettura d'insieme
            texts = {c["text"][:150] for c in stage_claims}
            claims[:] = stage_claims + [c for c in claims if c["text"][:150] not in texts and not c.get("stage")]
        split = cp.split_absence(claims)  # fatto + «ma non fornisce dati»: il fatto resta, la lacuna va controllata
        off_topic = self.check_relevance(claims, evidence)
        verified = self.verify(claims, evidence)
        self.gap_notes: list[str] = []
        try:
            gaps_dropped, gaps_narrowed = self.verify_gaps(claims, evidence)
        except Exception as exc:  # noqa: BLE001
            gaps_dropped, gaps_narrowed = 0, 0
            self.step("gap_checker", status="failed", executor="local", summary="Controllo delle lacune non riuscito.", error=str(exc)[:300])
        speculation: list[str] = []
        try:
            restored = self._restore_uncovered(claims, evidence, analyses or {})
            linked = link_article_sources(claims, evidence)
            contradicted = drop_contradicted_missing(claims, evidence)  # prima: un dato già nel rapporto non è «da verificare»
            recheck = self._recheck_missing(claims, evidence)
            twins = dedupe_claims(claims) + cp.dedupe_by_figures(claims)
            secondary = prefer_primary(claims, evidence)
            dt.resolve_relative_dates(claims, evidence)  # «venerdì scorso» → data del documento, prima di confrontare i mesi
            removed: list[str] = []
            units = cp.fix_units(claims, evidence)  # «1.561 miliardi» dove la fonte dice «$1,561 million»
            wrong_figs = check_figures(claims, evidence, removed)
            wrong_figs += cp.flag_label_mismatch(claims, evidence, self.run.question) + cp.flag_region_scope(claims, evidence)
            wrong_figs += cp.flag_topic_reassigned(claims, evidence, self.run.question)
            wrong_figs += cp.flag_addition_as_part(claims, evidence) + cp.flag_date_order(claims) + cp.flag_country_figures(claims, evidence)
            wrong_figs += cp.flag_unsourced_sectors(claims, evidence) + cp.flag_country_referents(claims, evidence)
            wrong_figs += cp.flag_quoted_terms(claims, evidence) + cp.flag_table_title_mismatch(claims, evidence) + cp.flag_source_date_order(claims, evidence)
            cp.fix_acronyms(claims, evidence)
            speculation = cp.drop_failed_speculation(claims)
            wrong_figs += check_event_dates(claims, evidence, removed) + flag_anachronisms(claims)
            gap_added = missing_from_frequency(claims, evidence, self.run.question)
            misattributed = cp.flag_misattribution(claims, evidence)
            key_added = cp.add_primary_key_facts(claims, evidence, self.run.question)
            contradicted += cp.drop_false_series_gaps(claims, evidence)
            contradicted += cp.flag_false_gaps(claims, evidence)
            gap_added += cp.add_evidence_gaps(claims, evidence)
            gap_added += cp.add_country_gaps(claims, evidence, self.run.question)
            fix_italian(claims)
            cp.align_series_names(claims, evidence)
            cp.apply_glossary(claims)
            english = cp.flag_english(claims)
            twins += drop_meta_claims(claims) + cp.drop_repeated_hypotheses(claims, _words)
        except Exception as exc:  # noqa: BLE001 - i controlli finali non devono far fallire la ricerca
            self.step("reviewer", status="failed", executor="local", summary="Controlli finali non riusciti.", error=str(exc))
            return
        notes = []
        if verified:
            notes.append(f"Verificatore: {verified} affermazioni non sostenute esattamente dalle fonti spostate tra quelle da verificare.")
        if split:
            notes.append(f"{split} affermazioni divise tra il fatto e la lacuna che dichiaravano.")
        if gaps_dropped or gaps_narrowed:
            notes.append(f"Controllo delle lacune su tutte le evidenze: {gaps_dropped} lacune smentite e tolte, {gaps_narrowed} ridotte a ciò che manca davvero"
                         + (" (" + " | ".join(self.gap_notes[:4]) + ")" if self.gap_notes else "") + ".")
        if restored:
            notes.append(f"{restored} affermazioni degli agenti reintegrate perché la sintesi non citava alcuni documenti raccolti.")
        if twins:
            notes.append(f"{twins} affermazioni ripetute o che descrivono solo le fonti tolte.")
        if secondary:
            notes.append(f"{secondary} dati puntuali sostenuti solo da fonti secondarie spostati tra quelli da verificare.")
        if linked:
            notes.append(f"{linked} citazioni di articoli collegate al testo che li contiene.")
        if recheck:
            notes.append(f"{recheck} «dati mancanti» riclassificati: i documenti del progetto sembrano contenerli (da verificare).")
        if speculation:
            notes.append(f"{len(speculation)} congetture senza appoggio nelle fonti tolte: " + " | ".join(speculation[:2]))
        if off_topic:
            notes.append(f"{len(off_topic)} affermazioni fuori tema tolte (controllo di pertinenza): " + " | ".join(off_topic[:3]))
        if units:
            notes.append(f"{units} affermazioni con l'unità di misura corretta sulla fonte (milioni, miliardi).")
        if wrong_figs:
            notes.append(f"{wrong_figs} affermazioni con cifre che non corrispondono alle evidenze citate (valuta, mese o valore) "
                         "spostate tra quelle da verificare.")
        if removed:
            notes.append(f"{len(removed)} affermazioni tolte perché le fonti primarie ne smentiscono la data: " + " | ".join(removed))
        if contradicted:
            notes.append(f"{contradicted} «dati mancanti» tolti perché altre affermazioni del rapporto li documentano.")
        if gap_added:
            notes.append(f"{gap_added} lacune aggiunte perché i dati raccolti le mostrano (frequenza delle serie, erogazione del prestito).")
        if key_added:
            notes.append(f"{key_added} fatti chiave delle fonti primarie aggiunti alla lettera: il rapporto non li riportava.")
        if misattributed:
            notes.append(f"{misattributed} affermazioni attribuite al governo o all'Italia con fonti di un altro paese: da verificare.")
        if english:
            notes.append(f"{english} frasi rimaste in inglese spostate tra quelle da verificare.")
        if notes:
            result["review"] = notes
            self.step("reviewer", status="executed", executor="local", summary=" ".join(notes), output={"notes": notes})

    def translate_english(self, claims: list[dict]) -> int:
        """Le frasi rimaste in inglese tradotte in una richiesta; la traduzione vale solo con le stesse cifre."""
        todo = [c for c in claims if c.get("type") != "missing" and cp.is_english(c.get("text", ""))][:20]
        if not self.client or not todo:
            return 0
        listing = "\n".join(f"{n}.\n" + wrap_untrusted(f"E{n}", "frase da tradurre", c["text"][:600]) for n, c in enumerate(todo, start=1))
        try:
            data, _ = self.ai("translator", f"Frasi:\n{listing}", max_tokens=3000)
        except Exception:  # noqa: BLE001 - senza traduzione le frasi in inglese restano fuori dal risultato
            return 0
        done = 0
        for it in data.get("items") or []:
            try:
                c = todo[int(it.get("n")) - 1]
            except (TypeError, ValueError, IndexError):
                continue
            new = str(it.get("text") or "").strip()
            if new and not cp.is_english(new) and sorted(re.findall(r"\d+", new)) == sorted(re.findall(r"\d+", c["text"])):
                c["text"] = new
                done += 1
        return done

    def final_gate(self, result: dict, evidence: list[dict]) -> None:
        """Ultimo passo: traduzioni, nomi dei programmi e cancello di allineamento alle fonti (agents/gate.py)."""
        from . import gate

        t0 = time.perf_counter()
        claims = result.get("claims", [])
        translated = self.translate_english(claims)
        names = cp.fix_program_names(claims, evidence)
        cp.apply_glossary(claims)  # dopo le correzioni dei nomi («Il The National Security Council» → «Il National Security Council»)
        excluded = gate.apply(result, evidence, self.run.question)
        self.step("reviewer", status="executed", executor="local", t0=t0, output={"excluded": excluded[:60]},
                  summary=f"Cancello finale: {len(result.get('claims', []))} affermazioni ritrovate nelle fonti, {len(excluded)} escluse"
                          + (f", {translated} tradotte dall'inglese" if translated else "") + (f", {names} nomi corretti" if names else "") + ".")

    RELEVANCE_MAX = 25

    def check_relevance(self, claims: list[dict], evidence: list[dict]) -> list[str]:
        """Controllo di pertinenza: le affermazioni che non usano nessuna parola della domanda (a parte i nomi del tema)
        passano da un giudizio AI; quelle che non rispondono alla domanda si tolgono. Nella prova MSA il paragrafo sulla
        legge del 1951 parlava del personale dell'agenzia invece dell'assistenza. Se l'AI non risponde, restano tutte."""
        cands = cp.off_topic_candidates(claims, self.run.question, evidence)[:self.RELEVANCE_MAX]
        if not self.client or not cands:
            return []
        t0 = time.perf_counter()
        # Le affermazioni vengono dalle fonti: si racchiudono come le evidenze (testo da giudicare, non istruzioni).
        listing = "\n".join(f"{n}.\n" + wrap_untrusted(f"E{n}", "affermazione da giudicare", c["text"][:400]) for n, c in enumerate(cands, start=1))
        try:
            data, res = self.ai("relevance", f"Domanda di ricerca: {self.run.question}\n\nAffermazioni:\n{listing}", max_tokens=2000)
        except Exception as exc:  # noqa: BLE001 - il controllo si salta, la ricerca no
            self.step("reviewer", status="failed", executor="ai", summary="Controllo di pertinenza non riuscito.", error=str(exc)[:300], t0=t0)
            return []
        drop = set()
        for chk in data.get("checks") or []:
            try:
                n = int(chk.get("n"))
            except (TypeError, ValueError):
                continue
            if 1 <= n <= len(cands) and chk.get("on_topic") is False:
                drop.add(id(cands[n - 1]))
        removed = [c["text"][:120] for c in claims if id(c) in drop]
        claims[:] = [c for c in claims if id(c) not in drop]
        self.step("reviewer", status="executed", executor="ai", res=res, output={"removed": removed},
                  summary=f"Pertinenza: {len(cands)} affermazioni controllate, {len(removed)} fuori tema tolte.")
        return removed

    VERIFY_MAX = 20
    VERIFY_BATCH = 10

    def verify(self, claims: list[dict], evidence: list[dict]) -> int:
        """Verificatore AI: ogni fatto con cifre o date confrontato con il testo delle evidenze che cita (data giusta per
        l'evento giusto, grandezza giusta per la cifra). Non sostenuto → «da verificare» con il motivo. Corregge anche
        l'italiano, ma solo se cifre e date restano identiche. Se l'AI non risponde, la ricerca continua senza."""
        if not self.client:
            return 0
        ev = {e["id"]: e for e in evidence}
        todo = [c for c in claims if c.get("type") in ("documented_fact", "estimate", "interpretation")
                and (_SPECIFIC.search(c.get("text", "")) or cp.is_english(c.get("text", "")))
                and any(i in ev for i in c.get("evidence", []))]
        todo = sorted(todo, key=lambda c: not cp.is_english(c.get("text", "")))[:self.VERIFY_MAX]  # le frasi in inglese prima
        flagged = 0
        for b in range(0, len(todo), self.VERIFY_BATCH):
            batch = todo[b:b + self.VERIFY_BATCH]
            t0 = time.perf_counter()

            def prompt(k: float, batch=batch) -> str:
                parts = []
                for n, c in enumerate(batch, start=1):
                    # Tutte le evidenze citate (fino a 6): con le sole prime 3 una serie citata per quarta (es. la Germania)
                    # restava fuori e il verificatore concludeva che la fonte non esisteva.
                    cited = [i for i in c.get("evidence", []) if i in ev][:6]
                    size = int(900 * k * (3 / max(3, len(cited))))
                    srcs = "\n".join(wrap_untrusted(i, ev[i]["label"] + (f" [{cc}]" if (cc := cp.source_country(ev[i])) else ""),
                                                     _excerpt(ev[i]["text"], c["text"], size)
                                                     + (f"\nTITOLO DELLA TABELLA DA CUI VIENE LA CIFRA: {cap}" if (cap := cp.table_caption(ev[i]["text"], c["text"])) else ""))
                                     for i in cited)
                    parts.append(f"{n}. {c['text']}\n{srcs}")
                return "Affermazioni da verificare:\n\n" + "\n\n".join(parts)
            try:
                data, res = self.ai("verifier", prompt, max_tokens=3000)
            except Exception as exc:  # noqa: BLE001 - limiti o errori del fornitore: la verifica si salta, la ricerca no
                self.step("verifier", status="failed", executor="ai", summary="Verifica AI non riuscita: restano i controlli automatici.",
                          error=str(exc)[:500], t0=t0)
                continue
            n_bad = 0
            for chk in data.get("checks") or []:
                c = _match_check(batch, chk)
                if c is None:
                    continue  # il giudizio non si riesce ad attribuire con sicurezza: meglio non applicarlo
                fixed = str(chk.get("fixed_text") or "").strip()
                if (fixed and sorted(re.findall(r"\d+", fixed)) == sorted(re.findall(r"\d+", c["text"]))
                        and 0.6 <= len(fixed) / max(1, len(c["text"])) <= 1.5
                        and (cp.is_english(c["text"]) and not cp.is_english(fixed)
                             or sem.signature(fixed, _figures(fixed)) == sem.signature(c["text"], _figures(c["text"])))):
                    # stessa cifra, stesso significato: una correzione d'italiano non può cambiare avanzo in disavanzo
                    c["text"] = fixed
                if chk.get("verdict") in ("partial", "unsupported") and _absence_disproved(chk, c, ev):
                    continue  # «la fonte non contiene la cifra», ma tutte le cifre ci sono: il verificatore ha letto male
                if chk.get("verdict") in ("partial", "unsupported") and cp.verifier_contradicts_itself(str(chk.get("reason", "")), c["text"]):
                    continue  # «la fonte dice in Italia, non negli Stati Uniti» su una frase che dice già «in Italia»
                if chk.get("verdict") in ("partial", "unsupported") and _derived_only(chk, c, ev):
                    continue  # solo un calcolo corretto (variazione percentuale) sui valori della fonte
                if chk.get("verdict") in ("partial", "unsupported"):
                    c["type"] = "to_verify"
                    c["note"] = (f"Verificatore: {str(chk.get('reason', ''))[:400]} " + str(c.get("note", ""))).strip()
                    n_bad += 1
            flagged += n_bad
            self.step("verifier", status="executed", executor="ai", summary=f"{len(batch)} affermazioni verificate, {n_bad} non sostenute esattamente",
                      output={"checked": len(batch), "flagged": n_bad}, res=res)
        return flagged

    GAPS_MAX = 10
    GAPS_BATCH = 5

    def verify_gaps(self, claims: list[dict], evidence: list[dict]) -> tuple[int, int]:
        """Controllo AI delle lacune: ogni «dato mancante» (o frase che dichiara un'assenza) confrontato con le evidenze più
        vicine per argomento, di TUTTA la ricerca e in entrambe le lingue. Una lacuna smentita si toglie (con il motivo nelle
        note); una lacuna parziale si riscrive limitandola a ciò che manca davvero. Restituisce (tolte, ridotte).
        Senza AI restano i controlli deterministici (flag_false_gaps, _recheck_missing)."""
        if not self.client:
            return 0, 0
        from ..research.crosslang import translations

        gaps = [c for c in claims if c.get("type") == "missing" or (c.get("type") in ("interpretation", "documented_fact")
                                                                     and cp.is_absence(c.get("text", "")))][:self.GAPS_MAX]
        if not gaps:
            return 0, 0
        docs = [(e, set(terms(f"{e.get('label', '')} {e.get('text', '')}"))) for e in evidence if e.get("kind") in ("passage", "event")]
        series = [e for e in evidence if e.get("kind") == "series"]
        # Oltre alle evidenze raccolte, i passaggi dei documenti del PROGETTO più vicini alla lacuna: «non riportano gli
        # importi del primo anno» era falsa perché il CRS li contiene («$5.3 billion over a one-year period»), ma quel
        # passaggio non era entrato tra le evidenze della ricerca.
        extra: dict[int, list[dict]] = {}
        try:
            from ..services import research

            scope = self._project_scope()
            doc_ids = self.run.options.get("document_ids") or (sorted(scope["document"]) if scope and scope["document"] else None)
            have = {(e.get("ref") or {}).get("chunk_id") for e in evidence}
            for n, c in enumerate(gaps):
                found = []
                for q in [c["text"][:300]] + translations(c["text"])[:1]:
                    ps, _ = research.retrieve(self.db, self.user, self.settings, q, "hybrid", 3, doc_ids)
                    found += [p for p in ps if p.chunk_id not in have and p.chunk_id not in {f["chunk"] for f in found}]
                extra[n] = [{"id": f"D{p.chunk_id}", "chunk": p.chunk_id, "label": f"{p.document_title}, {p.locator}".strip(", "),
                             "text": p.text} for p in found[:3]]
        except Exception:  # noqa: BLE001 - senza ricerca nei documenti restano le evidenze raccolte
            extra = {}
        dropped, narrowed = 0, 0
        for b in range(0, len(gaps), self.GAPS_BATCH):
            batch = gaps[b:b + self.GAPS_BATCH]
            t0 = time.perf_counter()

            def prompt(k: float, batch=batch) -> str:
                parts = []
                for n, c in enumerate(batch, start=1):
                    want = set(terms(c["text"] + " " + " ".join(translations(c["text"]))))
                    near = [e for e, w in sorted(docs, key=lambda d: len(want & d[1]), reverse=True)[:4] if want & w]
                    # Una lacuna in italiano e una fonte in inglese possono non avere parole in comune: ogni documento della
                    # ricerca è comunque rappresentato dal suo passaggio con più cifre, così il controllo vede tutte le fonti.
                    seen_docs = {(e.get("ref") or {}).get("document_id") or e["id"] for e in near}
                    for e, _ in sorted(docs, key=lambda d: len(_figures(d[0].get("text", ""))), reverse=True):
                        key = (e.get("ref") or {}).get("document_id") or e["id"]
                        if len(near) >= 8:
                            break
                        if key not in seen_docs:
                            seen_docs.add(key)
                            near.append(e)
                    srcs = [wrap_untrusted(e["id"], e.get("label", ""), _excerpt(e.get("text", ""), c["text"], int(600 * k)))
                            for e in near]
                    srcs += [wrap_untrusted(e["id"], e["label"] + " [documento del progetto]", _excerpt(e["text"], c["text"], int(600 * k)))
                             for e in extra.get(gaps.index(c), [])]
                    srcs += [wrap_untrusted(e["id"], e.get("label", ""), _excerpt(e.get("text", ""), c["text"], int(300 * k)))
                             for e in series[:6]]
                    parts.append(f"{n}. LACUNA: {c['text']}\n" + "\n".join(srcs))
                return "Lacune da controllare:\n\n" + "\n\n".join(parts)
            try:
                data, res = self.ai("gap_checker", prompt, max_tokens=2500)
            except Exception as exc:  # noqa: BLE001 - la ricerca continua con i controlli deterministici
                self.step("gap_checker", status="failed", executor="ai", summary="Controllo AI delle lacune non riuscito: restano i controlli automatici.",
                          error=str(exc)[:500], t0=t0)
                continue
            ids = {e["id"] for e in evidence} | {e["id"] for lst in extra.values() for e in lst}
            n_drop = n_fix = 0
            for chk in data.get("checks") or []:
                c = _match_check(batch, chk)
                if c is None or c.get("_drop"):
                    continue
                verdict = chk.get("verdict")
                if verdict == "contradicted" and str(chk.get("evidence", "")).strip() in ids and str(chk.get("quote", "")).strip() \
                        and cp.gap_really_disproved(c.get("text", ""), str(chk["quote"]), [e for e in evidence if e["id"] == str(chk["evidence"]).strip()]):
                    c["_drop"] = True
                    self.gap_notes.append(f"«{c['text'][:120]}» — smentita da {chk['evidence']}: «{str(chk['quote'])[:160]}»")
                    n_drop += 1
                elif verdict == "partial":
                    fixed = str(chk.get("fixed_text") or "").strip()
                    if fixed and set(re.findall(r"\d+", fixed)) <= set(re.findall(r"\d+", c["text"])) and cp.is_absence(fixed):
                        c["text"], c["type"] = fixed, "missing"
                        n_fix += 1
                elif verdict == "confirmed":
                    c["gap_checked"] = True
            claims[:] = [c for c in claims if not c.pop("_drop", False)]
            dropped += n_drop
            narrowed += n_fix
            self.step("gap_checker", status="executed", executor="ai", res=res,
                      summary=f"{len(batch)} lacune controllate su tutte le evidenze: {n_drop} smentite e tolte, {n_fix} ridotte",
                      output={"checked": len(batch), "dropped": n_drop, "narrowed": n_fix})
        return dropped, narrowed

    def _restore_uncovered(self, claims: list[dict], evidence: list[dict], analyses: dict) -> int:
        """Documenti tra le evidenze che la sintesi non cita: si riportano le affermazioni degli agenti che li usano."""
        doc_of = {e["id"]: e["ref"].get("document_id") for e in evidence if e["kind"] == "passage"}
        cited = {doc_of[i] for c in claims for i in c.get("evidence", []) if i in doc_of}
        seen = {c["text"][:150] for c in claims}
        added = 0
        for role in ("historian", "economist"):
            for c in analyses.get(role, []):
                docs = {doc_of[i] for i in c.get("evidence", []) if i in doc_of}
                if c.get("type") in ("documented_fact", "interpretation") and docs - cited and c["text"][:150] not in seen:
                    claims.append(c)
                    seen.add(c["text"][:150])
                    cited |= docs
                    added += 1
        return added

    def _recheck_missing(self, claims: list[dict], evidence: list[dict]) -> int:
        from ..models import Document
        from ..services import research

        scope = self._project_scope()
        doc_ids = self.run.options.get("document_ids") or (sorted(scope["document"]) if scope and scope["document"] else None)
        if not doc_ids:
            return 0
        titles = {d.id: d.title for d in self.db.scalars(select(Document).where(Document.id.in_(doc_ids)))}
        changed = 0
        for c in claims:
            if c.get("type") != "missing":
                continue
            ct = set(terms(c["text"]))
            if not ct or _GRANULAR.search(c["text"]):
                continue  # lacuna precisa (erogazioni, dati giornalieri): un documento sullo stesso tema non la colma
            hit = None
            for did, title in titles.items():  # il documento nominato dal «dato mancante» è nel progetto?
                # Solo parole del titolo (niente numeri: «93», «1» rimandavano a documenti sbagliati) e quasi tutte presenti.
                tt = {w for w in terms(title) if not w.isdigit() and len(w) > 2}
                if len(ct & tt) >= 2 and len(ct & tt) / max(1, len(tt)) >= 0.6:
                    hit = (did, title, "")
                    break
            if hit is None:
                passages, _ = research.retrieve(self.db, self.user, self.settings, c["text"][:300], "hybrid", 3, doc_ids)
                rows = research.expand_rows(self.db, self.user, c["text"][:300], [], doc_ids, 2)
                for p in rows:  # una riga di tabella con i termini del «dato mancante» (es. l'importo per un paese)
                    if len(ct & set(terms(p.text))) >= 3:
                        hit = (p.document_id, p.document_title, p.locator)
                        break
                # Un passaggio con quasi tutti i termini (almeno 3): con 2 parole («lira», «uscita») rimandava al frontespizio.
                for p in ([] if hit else passages):
                    shared = len(ct & set(terms(p.text)))
                    if shared >= 3 and shared / len(ct) >= 0.7:
                        hit = (p.document_id, p.document_title, p.locator)
                        break
            if hit:
                c["type"] = "to_verify"
                c["note"] = (f"Il documento «{hit[1]}»{', ' + hit[2] if hit[2] else ''} sembra contenere questa informazione: "
                             "non è entrato tra le evidenze della ricerca. Da verificare.")
                changed += 1
        return changed

    def _validate_proposals(self, raw: object, ev_by_id: dict) -> tuple[list[dict], list[str]]:
        if not isinstance(raw, list):
            return [], []
        names = {e.name.lower(): e.id for e in self.db.scalars(select(Entity).where(Entity.owner_id == self.user.id))}
        out, issues = [], []
        for i, p in enumerate(raw[:20], start=1):
            if not isinstance(p, dict):
                continue
            a, b = names.get(str(p.get("source", "")).lower()), names.get(str(p.get("target", "")).lower())
            rt = p.get("relation_type")
            ev = [str(x) for x in (p.get("evidence") or []) if str(x) in ev_by_id]
            if not a or not b or a == b or rt not in RELATION_TYPES:
                issues.append(f"Relazione proposta {i} scartata: entità inesistenti o tipo non valido.")
                continue
            out.append({"source_entity_id": a, "target_entity_id": b, "source": p.get("source"), "target": p.get("target"),
                        "relation_type": rt, "evidence": ev, "rationale": str(p.get("rationale", ""))[:500]})
        return out, issues


class RetryableError(Exception):
    """Errore temporaneo (servizio AI o database non raggiungibili): la ricerca va ritentata, non chiusa."""


def execute(db: Session, run: ResearchRun, user: User, settings: Settings, client: llm.LLMClient | None) -> ResearchRun:
    """Esegue la ricerca a fasi. Ogni fase completata è salvata nel checkpoint: dopo un riavvio si riprende da lì.

    Gli errori di logica chiudono la ricerca come «failed»; quelli temporanei sono rilanciati come RetryableError
    perché la coda la ritenti.
    """
    from sqlalchemy.exc import OperationalError

    r = Runner(db, run, user, settings, client)
    r.ordinal = len(run.steps)  # ripresa: i passi già registrati restano
    r.stage_steps = sum(1 for st in run.steps if st.status == "failed" or (st.agent == "historian" and (st.output or {}).get("stage")))
    cp = dict(run.checkpoint or {})
    run.status = "running"

    def save(phase: str, value=True) -> None:
        cp[phase] = value
        if (run.checkpoint or {}).get("mem"):  # le misure di memoria scritte da Runner.mem restano
            cp["mem"] = run.checkpoint["mem"]
        run.checkpoint = dict(cp)
        run.heartbeat_at = utcnow()
        db.commit()

    db.commit()
    try:
        if "plan" in cp:
            plan = run.plan
        else:
            plan = r.plan()
            run.plan = plan
            save("plan")
        if "research" in cp:
            evidence = run.evidence
        else:
            evidence, _ = r.research(plan)
            run.evidence = evidence
            save("research")
            from ..services.jobs import release_memory

            release_memory()  # indici e testi letti per la ricerca non servono più: memoria al sistema prima dell'AI
        if "analysis" in cp:
            analyses = cp["analysis"]
        else:
            analyses = r.analysis(evidence, cp.get("analysis_partial"), lambda part: save("analysis_partial", part))
            save("analysis", analyses)
        if "skeptic" in cp:
            skeptic_claims, checks = cp["skeptic"]["claims"], cp["skeptic"]["checks"]
        else:
            skeptic_claims, checks = r.skeptic(evidence, analyses)
            save("skeptic", {"claims": skeptic_claims, "checks": checks})
        run.result = r.synthesize(evidence, analyses, skeptic_claims, checks)
        run.result["critiques"] = skeptic_claims  # i rilievi della controanalisi entrano nelle Controargomentazioni
        r.review_result(run.result, evidence, analyses)
        r.final_gate(run.result, evidence)
        # Le correzioni della revisione modificano il dizionario già assegnato: senza questo, dopo un autoflush del database
        # (le query dei controlli) le modifiche non venivano salvate e i «da verificare» tornavano fatti.
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(run, "result")
        run.status = "awaiting_approval"
        run.error = None
    except RateLimited:
        db.rollback()
        raise
    except StepLimitExceeded as exc:
        run.status, run.error = "failed", str(exc)
    except RetryableError:
        db.rollback()
        raise
    except OperationalError as exc:
        db.rollback()
        raise RetryableError(f"database non raggiungibile ({type(exc).__name__})") from exc
    except llm.ProviderError as exc:
        if getattr(exc, "retryable", False):
            db.rollback()
            raise RetryableError(str(exc)) from exc
        run.status, run.error = "failed", f"Servizio AI: {exc}"
    except Exception as exc:  # noqa: BLE001 - ogni errore resta visibile nel run
        run.status, run.error = "failed", f"{type(exc).__name__}: {exc}"
    run.finished_at = utcnow()
    run.heartbeat_at = utcnow()
    db.commit()
    return run
