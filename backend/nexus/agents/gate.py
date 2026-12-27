"""Cancello finale della War Room: nel risultato entrano solo le affermazioni che si ritrovano in un punto preciso delle fonti.

Una regola sola al posto di tante correzioni caso per caso. Per ogni affermazione si cerca, nelle evidenze che cita, una
finestra (la frase della fonte con quella prima e quella dopo, oppure titolo, intestazioni e riga di una tabella) che
contenga TUTTE le sue cifre, i paesi, le date complete e le sigle. Le cifre possono anche essere un calcolo semplice di
quelle della finestra (due terzi di 450 = 300, una somma, una differenza). Se la finestra non c'è, l'affermazione non
entra nel risultato: resta nell'elenco delle escluse, con il motivo, e il rapporto dice quante sono.

Si escludono anche le affermazioni «da verificare», le congetture e le frasi rimaste in inglese: nel rapporto restano
fatti ritrovabili nelle fonti, interpretazioni che non aggiungono cifre o nomi, e le lacune dichiarate.
"""

from __future__ import annotations

import re

from . import completeness as cp

_COUNTRIES = [
    (r"\bFrancia\b|\bfrances[ei]\b", r"\bFrance\b|\bFrench\b"), (r"\bItalia\b|\bitalian[aoie]\b", r"\bItal(?:y|ian)\b"),
    (r"Germania|tedesc[aoih]+\b", r"German|\bBonn\b"), (r"Regno Unito|\bbritannic|\bingles", r"United Kingdom|\bU\.?\s?K\.?\b|Brit(?:ain|ish)|England|English"),
    (r"\bBelgio\b|\bbelg[ai]", r"\bBelgi"), (r"Paesi Bassi|\bOlanda\b|olandes", r"Netherlands|Dutch|Holland"),
    (r"\bGrecia\b|\bgrec[aoih]", r"\bGree(?:ce|k)"), (r"\bTurchia\b|\bturc[aoh]", r"\bTurk"), (r"\bSpagna\b|spagnol", r"\bSpa(?:in|nish)"),
    (r"\bDanimarca\b|danes", r"\bDen(?:mark|ish)"), (r"\bNorvegia\b|norveges", r"\bNorw"), (r"\bPortogallo\b|portoghes", r"\bPortug"),
    (r"\bIndocina\b", r"Indo-?China"), (r"\bJugoslavia\b", r"Yugoslav"), (r"\bIran\b", r"\bIran"), (r"\bGiappone\b", r"\bJapan"),
]
# Paesi in più per gli elenchi delle tabelle (non servono alle altre regole del cancello).
_COUNTRIES_EXTRA = [
    (r"\bAustria\b", r"\bAustria\b"), (r"\bIrlanda\b", r"\bIreland\b"), (r"\bIslanda\b", r"\bIceland\b"),
    (r"\bSvezia\b", r"\bSweden\b"), (r"\bIndonesia\b", r"\bIndonesia\b"), (r"\bTrieste\b", r"\bTrieste\b"),
    (r"\bSvizzera\b", r"\bSwitzerland\b"),
]
_ACR_MAP = {"CED": ["EDC", "European Defen"], "USA": ["U.S.", "United States", "US"], "NATO": ["NATO", "North Atlantic"],
            "PIL": ["GDP", "GNP", "gross national", "gross domestic"], "ONU": ["UN", "United Nations"], "UEP": ["EPU"], "CECA": ["ECSC", "Coal and Steel"],
            "OECE": ["OEEC"], "FY": ["FY", "fiscal"], "MDAP": ["MDAP", "Mutual Defense Assistance"],
            "MSA": ["MSA", "Mutual Security"], "OSP": ["OSP", "off-shore", "offshore"], "NSC": ["NSC", "National Security Council"],
            "UNKRA": ["UNKRA", "Korean Reconstruction"]}
_IT_MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
_EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
_FULL_DATE = re.compile(r"\b(\d{1,2})\s+(" + "|".join(_IT_MONTHS) + r")\s+(1[5-9]\d\d|20\d\d)\b", re.I)
_SPECULATION = re.compile(r"\b(?:è plausibile che|è probabile che|è possibile che|presumibilmente|si può ipotizzare|potrebbe(?:ro)? essere stat|"
                          r"verosimilmente|con ogni probabilità|avrebber[oa] potuto|suggerisc\w* che|suggerend\w* che|lascia(?:no)? supporre|"
                          r"potenziali beneficiari|presumibil\w*|"
                          r"must have been|would (?:include|have)|probably|presumably)\b", re.I)
_FRACTIONS = (0.5, 1 / 3, 2 / 3, 0.25, 0.75, 0.1, 0.2)
_PART = re.compile(r"\b(?:di questi|di queste|di cui|tra questi|tra queste|di tali)\b", re.I)
_PART_EN = re.compile(r"\bof (?:which|these|this|them|those)\b|\bincluding\b|\bincluded\b|\bout of\b|\bamong (?:them|these)\b|\bdi cui\b", re.I)
_DATELINE = re.compile(r"\s*(?:[A-Z][A-Za-z .]{2,40},\s+)?(?:" + "|".join(_EN_MONTHS) + r")\s+\d{1,2},\s*(?:1[5-9]\d\d|20\d\d)")


def _sentences_around(text: str, pos: int) -> str:
    """La frase che contiene `pos` con quella prima e quella dopo (una domanda e la sua risposta, «these countries»)."""
    a, b = cp._sentence_bounds(text, pos)
    a0 = cp._sentence_bounds(text, a - 1)[0] if a > 0 else a
    b1 = cp._sentence_bounds(text, b + 1)[1] if b < len(text) else b
    return text[a0:b1]


def _windows(text: str, values: list[set[float]]) -> list[tuple[str, str]]:
    """(finestra, frase centrale) attorno a ogni punto in cui compare alla lettera una cifra dell'affermazione (la prima
    che si trova: «due terzi … circa 300 milioni» si cerca attorno ai 450, il 300 è un calcolo)."""
    out = []
    lit = next((v for v in values if any(True for _ in cp._source_hits(text, v))), None)
    if lit is None:
        # Nessuna cifra alla lettera: le frasi con una frazione o una percentuale, dove il valore può essere un calcolo.
        for m in re.finditer(r"two-thirds|one-third|three-quarters|one-half|\bhalf\b|per ?cent|%|due terzi|un terzo|la metà", text, re.I):
            a, b = cp._sentence_bounds(text, m.start())
            out.append((_sentences_around(text, m.start()), text[a:b]))
        return out
    for m in cp._source_hits(text, lit):
        ctx, table = cp.figure_context(text, m.start())
        if table:
            out.append((ctx, ctx))
        else:
            a, b = cp._sentence_bounds(text, m.start())
            out.append((_sentences_around(text, m.start()), text[a:b]))
    return out


def _numbers(window: str) -> list[float]:
    from .guard import _readings

    vals: list[float] = []
    for m in cp._NUMTOK.finditer(cp._spaces(window)):
        vals.extend(_readings(re.sub(r"\s", "", m.group(0))))
    return vals


def _value_ok(cands: set[float], nums: list[float]) -> bool:
    close = lambda a, b: abs(a - b) <= max(abs(b) * 0.02, 0.01)  # noqa: E731
    for v in cands:
        if any(close(v, n) for n in nums):
            return True
        if any(close(v, n * f) for n in nums for f in _FRACTIONS):
            return True
        if any(close(v, a + b) or close(v, abs(a - b)) for i, a in enumerate(nums[:40]) for b in nums[i + 1:40]):
            return True
        if any(close(v, a / b * 100) for a in nums[:40] for b in nums[:40] if b and a != b):  # una percentuale
            return True
    return False


def _date_in(window: str, d: tuple[int, int, int]) -> bool:
    day, month, year = d
    en, it = _EN_MONTHS[month - 1], _IT_MONTHS[month - 1]
    return bool(re.search(rf"\b{en}\s+{day},\s*{year}|\b{day}\s+{en}\s+{year}|\b{day}\s+{it}\s+{year}", window, re.I))


def _date_no_year(core: str, d: tuple[int, int, int], context: str) -> bool:
    """«entro il 30 giugno» in una riunione del 1954: giorno e mese nella frase, l'anno nel contesto o nella data del documento."""
    day, month, year = d
    en, it = _EN_MONTHS[month - 1], _IT_MONTHS[month - 1]
    return bool(re.search(rf"\b{en}\s+{day}\b|\b{day}\s+{en}\b|\b{day}\s+{it}\b", core, re.I)) and str(year) in context


def _acronym_ok(acr: str, window: str, forms: list[set[str]]) -> bool:
    if re.search(rf"\b{re.escape(acr)}\b", window):
        return True
    if any(re.search(re.escape(x), window, re.I) for x in _ACR_MAP.get(acr, [])):
        return True
    return any(acr.lower() in f and cp._has(f, window) for f in forms)


_EN_COMMON = {"the", "of", "and", "in", "to", "was", "were", "which", "this", "these", "those", "for", "with", "by", "from",
              "received", "placed", "contracts", "million", "had", "have", "has", "its", "their", "that", "would", "been"}
_IT_COMMON = {"il", "lo", "la", "di", "del", "della", "dei", "che", "per", "con", "nel", "nella", "fu", "è", "le", "gli", "un", "una", "dal", "alla", "e"}


def _english(text: str) -> bool:
    words = re.findall(r"[a-zà-ù']+", (text or "").lower())
    en, it = sum(w in _EN_COMMON for w in words), sum(w in _IT_COMMON for w in words)
    return len(words) >= 5 and en >= 3 and en > 2 * it


_PAIR_IT = re.compile(r"([A-Za-zÀ-ù][\w\-’'. ()]{1,40}?)\s*[:]?\s*(\d[\d.,]*)\s*(?:milion|miliard)?", re.I)


def _list_pairs(text: str) -> list[tuple[str, str, str]]:
    """Le coppie paese-cifra di un elenco («Austria 676,8 milioni, Belgio-Lussemburgo 555,5 milioni, Danimarca 271,4…»):
    (paese, espressione inglese del paese, cifra). Vuoto se i paesi con la loro cifra sono meno di tre."""
    # Le migliaia separate da uno spazio, anche stretto («2 713,6», «2\u202f713,6»): una cifra sola.
    text = re.sub(r"(?<=\d)[\u202f\u00a0 ](?=\d{3}(?!\d))", "", text or "")
    out = []
    for it, en in _COUNTRIES + _COUNTRIES_EXTRA:
        for m in re.finditer(it, text, re.I):
            tail = text[m.end():m.end() + 45]
            n = re.match(r"[\w\-’'. ()]{0,35}?[\s:]\s*(\d[\d.,]*\d|\d)", tail)
            if n:
                out.append((m.group(0), en, n.group(1)))
                break
    return out if len(out) >= 3 else []


def _pair_in(en: str, value: str, texts: list[str]) -> bool:
    """Il paese (in inglese) seguito, entro pochi caratteri, dalla sua cifra in una delle fonti: una riga di tabella."""
    vals = cp._claim_values(value)
    if not vals:
        return False
    for t in texts:
        for m in re.finditer(en, t, re.I):
            near = _numbers(t[m.end():m.end() + 45])[:3]
            if near and _value_ok(vals[0], near[:1]):
                return True
    return False


def _short_title_countries(text: str) -> str:
    """Il titolo breve di una legge nella stessa fonte («This title may be cited as the "Greek-Turkish Assistance Act of
    1948"»): i paesi che nomina valgono per le cifre della legge (prova Marshall, 27/12)."""
    return " ".join(m.group(1) for m in re.finditer(r"may be cited as (?:the )?[“\"']([^”\"']{3,120})[”\"']", text or "", re.I))


def check(claim: dict, evidence: dict[str, dict], forms: list[set[str]]) -> str | None:
    """None se l'affermazione si ritrova in una finestra di una fonte citata; altrimenti il motivo."""
    text = claim.get("text", "")
    cited_texts = [evidence[i].get("text", "") for i in claim.get("evidence", []) if i in evidence]
    on_series = any(evidence[i].get("kind") == "series" for i in claim.get("evidence", []) if i in evidence)
    # Gli elenchi per paese delle serie («l'Italia passò da 4.498 a 6.371…») hanno il loro controllo delle cifre: la
    # regola delle righe di tabella vale per le fonti testuali (War Room Marshall 58, 27/12).
    pairs = [] if on_series else _list_pairs(text)
    if pairs:
        # Un elenco di importi per paese preso da una tabella: ogni paese deve avere la sua cifra nella riga della fonte
        # (prova Marshall, 27/12: tabella della MSA per paese). La finestra della tabella intera conterrebbe tutte le
        # cifre e tutti i paesi anche con le cifre scambiate tra un paese e l'altro.
        bad = [f"{name} {v}" for name, en, v in pairs if not _pair_in(en, v, cited_texts)]
        if not bad:
            return None
        return "nell'elenco per paese queste coppie non si ritrovano nella stessa riga della fonte: " + ", ".join(bad[:6])
    cited = [evidence[i] for i in claim.get("evidence", []) if i in evidence and evidence[i].get("kind") in ("passage", "event")]
    series = [evidence[i] for i in claim.get("evidence", []) if i in evidence and evidence[i].get("kind") == "series"]
    if series and not cited:
        return None  # i fatti sulle serie hanno già il loro controllo delle cifre (valori della finestra della serie)
    # Le cifre, non i giorni delle date («27 luglio»): quelli si controllano con la data intera.
    plain = _FULL_DATE.sub(lambda m: f"{m.group(2)} {m.group(3)}", text)
    plain = re.sub(r"\b(?:FY|anno fiscale|esercizio(?: finanziario| fiscale)?)\s*'?(\d{2,4})\b", "FY", plain)  # «FY 54» è un anno
    values = [v for v in cp._claim_values(plain) if max(v) >= 10 or any(x != int(x) for x in v)]
    countries = [(re.sub(r"\\b|[^A-Za-zà-ù ]", "", it.split("|")[0]).strip().capitalize(), en) for it, en in _COUNTRIES if re.search(it, text, re.I)]
    dates = [(int(m.group(1)), _IT_MONTHS.index(m.group(2).lower()) + 1, int(m.group(3))) for m in _FULL_DATE.finditer(text)]
    acronyms = [a for a in dict.fromkeys(re.findall(r"\b[A-Z]{2,6}\b", text)) if a not in ("II", "III", "IV", "VI", "VII", "VIII", "IX", "XI")]
    if not cited:
        return "nessuna fonte citata" if (values or countries or dates) else None
    if values:
        windows = [w for e in cited for w in _windows(e.get("text", ""), values)]
        if not windows:
            return "la prima cifra non compare nelle fonti citate"
    else:
        windows = [(e.get("text", ""), e.get("text", "")) for e in cited]  # senza cifre: basta la fonte intera
    # La data del documento: il titolo o la riga d'intestazione («Washington, November 25, 1953»), non una frase qualsiasi.
    heads = [str(e.get("doc_title") or "") + " " + (m.group(0) if (m := _DATELINE.match(e.get("text", ""))) else "") for e in cited]
    # Le sigle valgono in tutto il documento, e nelle serie citate («PIL» per «GDP per capita»).
    full = [e.get("text", "") + " " + str(e.get("doc_title") or "") for e in cited] + [str(e.get("label") or "") + " " + e.get("text", "")[:300] for e in series]
    best = None
    for w, core in windows:
        nums = _numbers(w)
        missing = [f"cifra {next(iter(v)):g}" for v in values if not _value_ok(v, nums)]
        titles = " ".join(_short_title_countries(e.get("text", "")) for e in cited)
        missing += [f"paese {name}" for name, rx in countries if not re.search(rx, w, re.I) and not re.search(rx, titles, re.I)]
        # La data nella stessa frase della cifra: «il 27 luglio … NSC 5433/1» fondeva due frasi con date diverse.
        missing += [f"data {d[0]}/{d[1]}/{d[2]}" for d in dates
                    if not (_date_in(core, d) or any(_date_in(h, d) for h in heads) or _date_no_year(core, d, w + " " + " ".join(heads)))]
        missing += [f"sigla {a}" for a in acronyms if not any(_acronym_ok(a, x, forms) for x in [w, *full])]
        if len(values) >= 2 and _PART.search(text) and not _PART_EN.search(w):
            missing.append("la relazione «di cui / di questi» (nella fonte le cifre non sono una parte dell'altra)")
        if not missing:
            return None
        if best is None or len(missing) < len(best):
            best = missing
    return "non si ritrova in un unico punto delle fonti: manca " + ", ".join(best or [])


def apply(result: dict, evidence: list[dict], question: str) -> list[dict]:
    """Toglie dal risultato le affermazioni che non passano il cancello e le restituisce (con il motivo)."""
    ev = {e["id"]: e for e in evidence}
    forms = cp.key_phrases(question, evidence)
    kept, excluded = [], []
    for c in result.get("claims", []):
        t = c.get("type")
        why = None
        if t == "missing":
            kept.append(c)
            continue
        if t == "to_verify":
            why = "da verificare: " + str(c.get("note", ""))[:200]
        elif _english(c.get("text", "")):
            why = "frase rimasta in inglese"
        elif _SPECULATION.search(c.get("text", "")):
            why = "congettura"
        else:
            why = check(c, ev, forms)
        if why:
            excluded.append({"text": c.get("text", ""), "type": t, "reason": why, "evidence": c.get("evidence", [])})
        else:
            kept.append(c)
    result["claims"] = kept
    result["excluded"] = excluded
    return excluded
