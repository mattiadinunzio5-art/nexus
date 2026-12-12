"""Verifica semantica delle cifre: che cosa misura una cifra (grandezza e segno), in che direzione va (afflusso o
deflusso, aumento o calo, apprezzamento o deprezzamento) e se è un limite (almeno / al più).

Ogni cifra di un'affermazione si legge nel suo contesto e si confronta con la stessa cifra nella fonte. Il modulo
non riscrive nulla: restituisce i problemi trovati, e chi lo usa decide (oggi: «da verificare» con il motivo).

- **contraddizione**: la fonte dice il contrario (avanzo ↔ disavanzo, afflussi ↔ deflussi, almeno ↔ al più) o una
  grandezza diversa (fabbisogno ↔ disavanzo primario);
- **incertezza**: la frase stessa dà alla cifra due significati opposti («deflussi … di afflussi»).

Se il significato non si ricava (nessuna etichetta, nessuna parola di direzione), non si segnala nulla: il modulo non
inventa interpretazioni."""

from __future__ import annotations

import re
from dataclasses import dataclass

# --- A. Grandezze economiche --------------------------------------------------------------------------------------
# (nome, segno, ambito): segno +1 avanzo, -1 disavanzo, 0 senza segno; ambito None = generico («disavanzo» da solo).
_LABELS: list[tuple[str, int, str | None, str]] = [
    ("avanzo primario", 1, "primario",
     r"(?:avanz[oi]|surplus|eccedenz[ae]|saldi? attiv[oi])\s+(?:di\s+bilancio\s+)?primari[oaie]|primary\s+surplus"),
    ("disavanzo primario", -1, "primario",
     r"(?:disavanz[oi]|deficit|passiv[oi])\s+(?:di\s+bilancio\s+)?primari[oaie]|primary\s+deficit"),
    ("saldo primario", 0, "primario", r"sald[oi]\s+primari[oaie]|primary\s+balance"),
    ("fabbisogno", -1, "fabbisogno", r"fabbisogn[oi]|borrowing\s+requirements?"),
    ("disavanzo complessivo", -1, "complessivo",
     r"(?:disavanz[oi]|deficit)\s+(?:complessiv[oi]|global[ei]|pubblic[oi]|di\s+bilancio|delle\s+amministrazioni\s+pubbliche)"
     r"|indebitamento\s+netto|overall\s+deficit|budget\s+deficit"),
    ("avanzo complessivo", 1, "complessivo", r"(?:avanz[oi]|surplus)\s+(?:complessiv[oi]|global[ei]|di\s+bilancio)|budget\s+surplus"),
    ("debito", 0, "debito", r"debito|debt"),
    ("inflazione", 0, "inflazione", r"inflazion[ei]|prezzi\s+al\s+consumo|inflation"),
    ("disavanzo", -1, None, r"disavanz[oi]|deficit"),
    ("avanzo", 1, None, r"avanz[oi]|surplus|eccedenz[ae]"),
]
_LABEL_RX = re.compile("|".join(f"(?P<l{i}>\\b(?:{rx})\\b)" for i, (_, _, _, rx) in enumerate(_LABELS)), re.I)
_INFO = {f"l{i}": (name, sign, scope) for i, (name, sign, scope, _) in enumerate(_LABELS)}
# «disavanzo» generico, ma non «disavanzo pubblico» quando è già preso dall'alternativa più specifica: l'ordine conta.

_SENT_END = re.compile(r"[.!?](?=\s+[A-ZÀ-Ý\"«(-])|\n\s*\n")
_CHAIN_GAP = 45   # cifre in elenco: «3,1 %, 4,5 % e 6,4 %»
_LABEL_REACH = 160
_FOLLOW = re.compile(r"\s*(?:%|per\s*cento|punti(?:\s+percentuali)?|miliardi|milioni|mld|mrd)?[^\w\d]{0,3}\s*(?:di|del|dell['’]|della|dello)\s*$", re.I)


def _labels(text: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.lastgroup) for m in _LABEL_RX.finditer(text or "")]


def _sentence_start(text: str, pos: int) -> int:
    start = 0
    for m in _SENT_END.finditer(text, 0, pos):
        start = m.end()
    return start


def _chain_head(text: str, pos: int, figs: list[int], labels: list[tuple[int, int, str]]) -> int:
    """Primo elemento dell'elenco di cifre a cui appartiene quella in «pos» (nessuna etichetta né fine frase in mezzo)."""
    prev = sorted(p for p in figs if p < pos)
    head = pos
    for p in reversed(prev):
        gap = text[p:head]
        if len(gap) > _CHAIN_GAP or _SENT_END.search(gap) or any(p < s < head for s, _, _ in labels):
            break
        head = p
    return head


def quantity_at(text: str, pos: int, figs: list[int], title: str = "") -> tuple[str, int, str | None] | None:
    """La grandezza a cui si riferisce la cifra in «pos»: l'etichetta subito dopo («3,1 % di avanzo primario»),
    altrimenti la più vicina prima nella stessa frase, risalendo l'elenco di cifre fino all'intestazione
    («per l'eccedenza primaria: rispettivamente 3,1 %, 4,5 % e 6,4 %»); in mancanza, il titolo della fonte."""
    labels = _labels(text)
    nxt = min((p for p in figs if p > pos), default=len(text))
    for s, e, g in labels:  # etichetta che segue: solo se legata con «di/del» e prima della cifra successiva
        if pos < s < nxt and s - pos <= 40 and _FOLLOW.search(re.sub(r"^[\d.,\s]+", "", text[pos:s])):
            return _INFO[g]
    head = _chain_head(text, pos, figs, labels)
    sent = _sentence_start(text, head)
    before = [(s, e, g) for s, e, g in labels if sent <= s and e <= head and head - e <= _LABEL_REACH]
    if before:
        return _INFO[before[-1][2]]
    in_title = {_INFO[g] for _, _, g in _labels(title)}
    return next(iter(in_title)) if len(in_title) == 1 else None


def compare_quantities(c: tuple | None, s: tuple | None) -> str | None:
    if not c or not s:
        return None
    (cn, cs, cscope), (sn, ss, sscope) = c, s
    if cn == sn:
        return None
    if cs and ss and cs != ss and (cscope == sscope or cscope is None or sscope is None):
        return f"segno invertito: nella fonte è {sn}, non {cn}"
    if cscope and sscope and cscope != sscope:
        return f"grandezza diversa: nella fonte è {sn}, non {cn}"
    return None


# --- B. Direzione -------------------------------------------------------------------------------------------------
_AXES: dict[str, dict[str, re.Pattern]] = {
    "flusso": {
        "afflussi": re.compile(r"\b(?:ri)?afflu\w*|\brientr\w*|\binflows?\b|\bentrat[ae] di capitali|\bcapital inflows?", re.I),
        "deflussi": re.compile(r"\bdeflu\w*|\bfug[ah]\w*|\bfuoriusc\w*|\boutflows?\b|\buscit[ae] di capitali|\bemorragi\w*", re.I),
    },
    "bilancio": {
        "entrate": re.compile(r"\bentrate\b|\bincass\w*|\bintroit\w*|\brevenues?\b", re.I),
        "uscite": re.compile(r"\buscite\b|\bspes[ae]\b|\besbors\w*|\bexpenditures?\b", re.I),
    },
    "variazione": {
        "aumento": re.compile(r"\baument\w*|\bcrebb\w*|\bcresc\w*|\bcrescit\w*|\bsal(?:ì|ire|ito|ita|iti|ite|iva|ivano|e|gono|irono)\b|"
                              r"\brialz\w*|\bincrement\w*|\brincar\w*|\bimpenn\w*|\brise\b|\brose\b|\bincreas\w*", re.I),
        "diminuzione": re.compile(r"\bdiminu\w*|\bcal(?:o|ò|a|ano|are|ato|ata|ati|ate|ava|avano|arono|i)\b|\bscese\b|\bscend\w*|"
                                  r"\bsces[oaie]\b|\bscesero\b|\bridu\w*|\bridott\w*|\bflession\w*|\bribass\w*|\bdecreas\w*|"
                                  r"\bdeclin\w*|\bfell\b|\bfall(?:s|ing)?\b", re.I),
    },
    "valore": {
        "apprezzamento": re.compile(r"\bapprezz\w*|\brivalut\w*|\brafforz\w*|\bappreciat\w*", re.I),
        "deprezzamento": re.compile(r"\bdeprezz\w*|\bsvalut\w*|\bindebol\w*|\bdeprecia\w*|\bdevalu\w*", re.I),
    },
}
_NEGATED = re.compile(r"\bnon\s+(?:(?:si|è|sono|era|erano|fu|furono|ha|hanno|aveva)\s+)?$", re.I)
_CLAUSE_CUT = re.compile(r"[;:]|,\s|\bmentre\b|\bma\b|\bbensì\b|\bwhile\b|\bwhereas\b", re.I)


def _context(text: str, pos: int, figs: list[int]) -> str:
    """Le parole che descrivono la cifra: dall'inizio della proposizione (risalendo l'elenco) a poco dopo la cifra."""
    labels = _labels(text)
    head = _chain_head(text, pos, figs, labels)
    lo = max(_sentence_start(text, head), head - 90)
    cuts = [m.end() for m in _CLAUSE_CUT.finditer(text, lo, head)]
    lo = cuts[-1] if cuts else lo
    end_fig = re.match(r"[\d.,\s]*", text[pos:]).end() + pos
    after = text[end_fig:end_fig + 35]
    m = _CLAUSE_CUT.search(after) or _SENT_END.search(after)
    after = after[:m.start()] if m else after
    if "(" in text[lo:pos] and ")" in after:
        after = after[:after.index(")")]
    return text[lo:pos] + " " + after


_CURRENCY = re.compile(r"\b(lir[ae]|marc(?:o|hi)|mark|dollar\w*|sterlin[ae]|pound|franc(?:o|hi)|peset[ae]|ecu|yen|fiorin[oi])\b", re.I)


def valued_currency(ctx: str) -> str | None:
    """La valuta che si apprezza o si deprezza: quella nominata più vicino prima del verbo («la lira si svalutò»),
    altrimenti subito dopo («svalutazione della lira»)."""
    m = next((m for rx in _AXES["valore"].values() for m in rx.finditer(ctx)), None)
    if not m:
        return None
    before = list(_CURRENCY.finditer(ctx, 0, m.start()))
    after = _CURRENCY.search(ctx, m.end(), m.end() + 25)
    hit = after if after and (not before or m.start() - before[-1].end() > 25) else (before[-1] if before else None)
    return hit.group(1).lower()[:4] if hit else None


def directions(ctx: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for axis, poles in _AXES.items():
        for pole, rx in poles.items():
            for m in rx.finditer(ctx):
                if not _NEGATED.search(ctx[max(0, m.start() - 25):m.start()]):  # «non aumentò» non vuol dire «calò»
                    out.setdefault(axis, set()).add(pole)
    return out


# --- C. Limiti quantitativi ---------------------------------------------------------------------------------------
_BOUNDS = [  # le forme negate prima: «non inferiore a» è un minimo, «non oltre» un massimo
    ("min", r"non\s+(?:dov\w+\s+|deve\s+|può\s+|poteva\s+)?scendere\s+sotto|non\s+inferiore\s+a|non\s+meno\s+di|non\s+al\s+di\s+sotto\s+d\w*|pari\s+almeno\s+a|almeno\s+pari\s+a|almeno|"
            r"come\s+minimo|minimo\s+di|no[nt]\s+less\s+than|at\s+least"),
    ("max", r"non\s+(?:dov\w+\s+|deve\s+|può\s+|poteva\s+)?superar\w*|non\s+superiore\s+a|non\s+oltre|non\s+più\s+di|non\s+super(?:ava|a|ò|ano|avano|erà)|non\s+eccede\w*|"
            r"al\s+massimo|al\s+più|massimo\s+di|no[nt]\s+more\s+than|at\s+most|up\s+to|not\s+exceed\w*"),
    ("min", r"oltre|più\s+di|superiore\s+a|sopra|more\s+than|over|in\s+excess\s+of"),
    ("max", r"fino\s+a|entro|meno\s+di|inferiore\s+a|sotto|less\s+than|below|within"),
]
_BOUND_RX = re.compile("|".join(f"(?P<b{i}>\\b(?:{rx}))" for i, (_, rx) in enumerate(_BOUNDS)), re.I)
_BOUND_TAIL = re.compile(r"^[^\d;:.!?]{0,18}$")  # «non superava il mezzo punto, 0,5»: poche parole in mezzo
BOUND_IT = {"min": "almeno", "max": "al più"}


def bound_at(text: str, pos: int) -> str | None:
    """«non inferiore a 37.000» → min; «non oltre 155.000» → max; «37.000» o «circa 37.000» → None."""
    before = text[max(0, pos - 45):pos]
    last = None
    for m in _BOUND_RX.finditer(before):
        if _BOUND_TAIL.match(before[m.end():]):
            last = m
    if not last:
        return None
    kind = _BOUNDS[int(last.lastgroup[1:])][0]
    if re.search(r"\bnon\s+$", before[:last.start()]) and int(last.lastgroup[1:]) >= 2:
        kind = "max" if kind == "min" else "min"  # negazione non elencata («non sopra»): si inverte
    return kind


# --- Confronto ----------------------------------------------------------------------------------------------------
@dataclass
class Issue:
    kind: str  # "contradiction" | "uncertain"
    text: str


def internal_issues(text: str, pos: int, figs: list[int], label: str) -> list[Issue]:
    """Contraddizioni dentro la frase stessa: la stessa cifra descritta con due direzioni opposte."""
    out = []
    for axis, poles in directions(_context(text, pos, figs)).items():
        if len(poles) > 1:
            out.append(Issue("uncertain", f"{label}: la frase indica insieme {' e '.join(sorted(poles))} per la stessa cifra"))
    return out


def compare_figure(claim: str, cpos: int, cfigs: list[int], src: str, spos: int, sfigs: list[int], label: str,
                   title: str = "", same_currency: bool = True) -> list[Issue]:
    """Problemi di significato tra la cifra dell'affermazione (cpos) e la stessa cifra nella fonte (spos)."""
    out = []
    q = compare_quantities(quantity_at(claim, cpos, cfigs), quantity_at(src, spos, sfigs, title))
    if q:
        out.append(Issue("contradiction", f"{label}: {q}"))
    xc, xs = _context(claim, cpos, cfigs), _context(src, spos, sfigs)
    dc, ds = directions(xc), directions(xs)
    for axis in dc.keys() & ds.keys():
        if axis == "valore" and (not same_currency or valued_currency(xc) != valued_currency(xs)):
            continue  # la lira che si svaluta è il marco che si apprezza: si confronta solo per la stessa valuta
        if len(dc[axis]) == 1 and len(ds[axis]) == 1 and dc[axis] != ds[axis]:
            out.append(Issue("contradiction", f"{label}: nella fonte è {next(iter(ds[axis]))}, non {next(iter(dc[axis]))}"))
    bc, bs = bound_at(claim, cpos), bound_at(src, spos)
    if bc and bs and bc != bs:
        out.append(Issue("contradiction", f"{label}: la fonte dice «{BOUND_IT[bs]}», l'affermazione «{BOUND_IT[bc]}»"))
    return out


def signature(text: str, figs: list[tuple[float, int]]) -> list[tuple]:
    """Il significato delle cifre di una frase (grandezza, direzioni, limite): serve a rifiutare una riscrittura che,
    lasciando uguali i numeri, ne cambia il senso («avanzo» → «disavanzo»)."""
    pos = [p for _, p in figs]
    out = []
    for v, p in figs:
        q = quantity_at(text, p, pos)
        d = directions(_context(text, p, pos))
        out.append((v, q[0] if q else None, tuple(sorted((a, tuple(sorted(s))) for a, s in d.items())), bound_at(text, p)))
    return sorted(out, key=repr)
