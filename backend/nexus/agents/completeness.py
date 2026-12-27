"""Controlli di completezza e di attribuzione del rapporto della War Room.

- Fatti chiave delle fonti primarie (date degli eventi, cifre degli impegni) che il rapporto non riporta: si aggiungono
  citando la fonte alla lettera, senza farli riscrivere all'AI.
- Parole attribuite al paese sbagliato: «il governo italiano ammise…» quando l'unica fonte è un dibattito britannico.
- Frasi in inglese, glossario delle sigle, dati mancanti che i dati stessi mostrano.
"""
from __future__ import annotations

import re

from . import dates as dt

# --- Paese di una fonte -------------------------------------------------------------------------------------------

_COUNTRY = [
    ("Regno Unito", re.compile(r"hansard|house of (?:commons|lords)|camera dei (?:comuni|lord)|parliament\.uk|"
                               r"bank of england|hm treasury|\bwestminster\b|uk parliament", re.I)),
    ("Italia", re.compile(r"banca d['’]italia|camera dei deputati|senato della repubblica|gazzetta ufficiale|\bistat\b|"
                          r"ministero del tesoro|consiglio dei ministri|presidenza del consiglio", re.I)),
    ("Germania", re.compile(r"bundesbank|bundestag|bundesrat", re.I)),
    ("Francia", re.compile(r"banque de france|assemblée nationale|journal officiel de la république", re.I)),
    ("Stati Uniti", re.compile(r"federal reserve|\bfred\b|u\.s\. (?:congress|treasury)|congressional record", re.I)),
    ("Comunità europea", re.compile(r"eur-lex|gazzetta ufficiale delle comunità|consiglio delle comunità|commissione delle comunità|"
                                    r"\b\d{2}/\d{1,4}/cee\b|official journal of the european", re.I)),
]


def source_country(e: dict) -> str:
    """Paese o istituzione di una fonte, dal titolo e dall'ente («Camera dei Comuni» → Regno Unito). Vuoto se non si sa.
    La Gazzetta ufficiale delle Comunità va prima di quella italiana."""
    hay = f"{e.get('label', '')} {e.get('doc_title', '')} {e.get('source', '')}"
    if _COUNTRY[-1][1].search(hay):
        return "Comunità europea"
    return next((name for name, rx in _COUNTRY if rx.search(hay)), "")


_IT_ACTOR = re.compile(r"\b(?:il\s+)?governo(?:\s+italiano)?\b|\bl['’]Italia\b|\bRoma\b|\bil\s+Tesoro\b|"
                       r"\bautorità italiane\b|\bministro (?:del Tesoro|delle Finanze)\b", re.I)
_SAYS = re.compile(r"\b(?:ammi(?:se|sero|ttere)|riconobbe|dichiar[òa]|afferm[òa]|sostenne|intendeva|intende|annunci[òa]|"
                   r"promise|decise|voleva|si impegn[òa]|disse|ha ammesso|ha dichiarato|ha riconosciuto)\b", re.I)


def flag_misattribution(claims: list[dict], evidence: list[dict]) -> int:
    """«Il governo (italiano) ammise / intendeva…» con fonti tutte di un altro paese (es. un dibattito alla Camera dei
    Comuni): attribuzione da controllare. Un deputato britannico che critica il proprio governo non è il governo italiano."""
    country = {e["id"]: source_country(e) for e in evidence if e.get("kind") == "passage"}
    flagged = 0
    for c in claims:
        if c.get("type") not in ("documented_fact", "estimate", "interpretation"):
            continue
        text = c.get("text", "")
        actor = _IT_ACTOR.search(text)
        if not actor or not _SAYS.search(text):
            continue
        if re.search(r"britannic|inglese|regno unito|londra|major|lamont", text, re.I):
            continue  # la frase dice già di quale governo si tratta
        cited = [country.get(i) for i in c.get("evidence", []) if i in country]
        # Gli atti comunitari parlano degli impegni dell'Italia: non sono «un altro paese».
        foreign = {k for k in cited if k and k not in ("Italia", "Comunità europea")}
        if cited and all(k in foreign for k in cited):
            who = ", ".join(sorted(foreign))
            c["type"] = "to_verify"
            c["note"] = (f"Attribuzione da controllare: la frase parla del governo o dell'Italia, ma le fonti citate sono "
                         f"di un altro paese ({who}). Chi parla nella fonte? " + str(c.get("note", ""))).strip()
            flagged += 1
    return flagged


# --- Fatti chiave delle fonti primarie ----------------------------------------------------------------------------

_KEY_EVENT_Q = re.compile(r"usc|sospe|abbandon|SME|AEC|ERM|accordi di cambio|svalut|riallinea|cambio", re.I)
_COMMIT_Q = re.compile(r"impegn|condizion|obiettiv|programma|prestito|risanament|vincol", re.I)
_COMMIT_WORDS = re.compile(r"fabbisogno|avanzo|disavanzo|saldo primario|debito|privatizzaz|aggregat[oi] monetari|\bM2\b|"
                           r"inflazion|spesa|entrate|obiettiv", re.I)
_NUM = re.compile(r"(?<![\w/,.])\d{1,3}(?:[. ]\d{3})*(?:,\d+)?(?![\w/])")


def _spaces(t: str) -> str:
    return re.sub(r"[\u202f\u00a0\u2009]", " ", t)


def _norm(n: str) -> str:
    return re.sub(r"[. ]", "", n)
MAX_KEY_FACTS = 4


def _quote(e: dict, sent: str, limit: int = 420) -> str:
    sent = re.sub(r"\s+", " ", sent).strip()
    if len(sent) > limit:
        sent = sent[:limit - 3].rsplit(" ", 1)[0] + "…"
    where = (e.get("doc_title") or e.get("label") or "la fonte primaria").strip()
    return f"Secondo {where}: «{sent}»"


def _reported(claims: list[dict], day: int, month: str, kind: str) -> bool:
    """Un fatto documentato del rapporto nomina già quel giorno e quell'evento."""
    day_rx = re.compile(rf"\b{day}\s+{month}", re.I)
    return any(c.get("type") == "documented_fact" and day_rx.search(c.get("text", "")) and dt.EVENTS[kind].search(c.get("text", ""))
               for c in claims)


def _dated_events(text: str) -> list[tuple[str, list[tuple[int, str, str]]]]:
    """(brano da citare, [(giorno, mese, evento)]): le frasi che legano una data a un evento, e anche quelle in cui
    l'evento arriva una o due frasi dopo la data senza «pochi giorni dopo» in mezzo («… nella giornata del 16 settembre …
    La sterlina abbandonava gli Accordi di cambio; analoga decisione veniva presa per la lira»)."""
    sents = [s for _, s in dt._sentences(text or "")]
    out = []
    for i, sent in enumerate(sents):
        pairs = dt.event_pairs(sent)
        if pairs:
            out.append((sent, pairs))
            continue
        if dt.DAY_DATE.search(sent) or not dt.EVENTS["uscita"].search(sent):
            continue
        for j in range(i - 1, max(-1, i - 3), -1):
            dates = list(dt.DAY_DATE.finditer(sents[j]))
            if dates:
                between = " ".join(sents[j:i + 1])
                if not dt._SHIFT.search(" ".join(sents[j + 1:i + 1]) + " " + sents[j][dates[-1].end():]):
                    d = dates[-1]
                    out.append((between, [(int(d.group(1)), d.group(2).lower(), "uscita")]))
                break
            if dt.EVENTS["uscita"].search(sents[j]):
                break
    return out


def add_primary_key_facts(claims: list[dict], evidence: list[dict], question: str) -> int:
    """Se una fonte primaria lega una data a un evento chiave della domanda (uscita, sospensione, riallineamento) o elenca
    gli impegni con le cifre, e il rapporto non li riporta come fatto documentato, si aggiunge la frase della fonte
    citata alla lettera. Le cifre e le date restano quelle del documento: l'AI non le riscrive."""
    primaries = [e for e in evidence if e.get("kind") == "passage" and e.get("source_class") == "primary"]
    if not primaries:
        return 0
    added = 0
    seen: set[str] = set()
    reported = {_norm(n) for c in claims if c.get("type") == "documented_fact" for n in _NUM.findall(_spaces(c.get("text", "")))}
    if _KEY_EVENT_Q.search(question or ""):
        for e in primaries:
            for quote, pairs in _dated_events(e.get("text", "")):
                if quote in seen or all(_reported(claims, d, m, k) for d, m, k in pairs):
                    continue
                if added >= MAX_KEY_FACTS:
                    break
                seen.add(quote)
                claims.append({"type": "documented_fact", "support": "strong", "evidence": [e["id"]], "text": _quote(e, quote, 650),
                               "note": "Fatto chiave della fonte primaria aggiunto in automatico: il rapporto non lo riportava."})
                added += 1
    if _COMMIT_Q.search(question or ""):
        for e in primaries:
            for _, sent in dt._sentences(_spaces(e.get("text", ""))):
                nums = {_norm(n) for n in _NUM.findall(sent) if not re.fullmatch(r"1[89]\d\d|20\d\d", n)}
                if len(nums) < 3 or not _COMMIT_WORDS.search(sent) or sent in seen:
                    continue
                if len(nums & reported) >= 0.8 * len(nums):
                    continue  # il rapporto riporta già quasi tutte queste cifre
                if added >= MAX_KEY_FACTS:
                    break
                seen.add(sent)
                claims.append({"type": "documented_fact", "support": "strong", "evidence": [e["id"]], "text": _quote(e, sent, 800),
                               "note": "Impegni con le cifre della fonte primaria, riportati alla lettera: il rapporto non li conteneva."})
                reported |= nums
                added += 1
    return added


# --- Dati mancanti -------------------------------------------------------------------------------------------------

_NOT_REPORTED = re.compile(r"non (?:sono |vengono |è )?(?:riportat|disponibil|present|fornit|indicat)|mancano i valori", re.I)
_SERIES_TOPIC = re.compile(r"tass[oi] di cambio|\bcambio\b|tass[oi] ufficial|tass[oi] d['’]interesse|quotazion", re.I)


def drop_false_series_gaps(claims: list[dict], evidence: list[dict]) -> int:
    """«I valori del tasso di cambio non sono riportati» quando una serie del cambio è tra le evidenze: falso."""
    series = " ".join(e.get("label", "") for e in evidence if e.get("kind") == "series")
    if not series:
        return 0
    keep = []
    for c in claims:
        t = c.get("text", "")
        topic = _SERIES_TOPIC.search(t)
        if (c.get("type") == "missing" and _NOT_REPORTED.search(t) and topic
                and not re.search(r"giornalier|quotidian|settimanal|infragiornalier", t, re.I)
                and re.search(r"cambio|lira|marco|dollar|ecu" if "cambio" in topic.group(0).lower() or "quotaz" in topic.group(0).lower()
                              else r"tass|sconto|interess", series, re.I)):
            continue
        keep.append(c)
    removed = len(claims) - len(keep)
    claims[:] = keep
    return removed


# --- Dichiarazioni di assenza («le fonti non contengono…») -----------------------------------------------------------
# Non un elenco di frasi fatte (l'AI ne inventa sempre di nuove) ma la struttura: una parola di assenza, oppure un
# riferimento alle fonti seguito da una negazione e da un verbo che dice cosa le fonti riportano o permettono.
_ABSENT_WORD = re.compile(r"\bmanca(?:no|nte|nti|va|vano)?\b|\bmancanz|\bassent[ie]\b|\bassenza\b|\blacun[ae]\b|"
                          r"\bnon si dispone\b|\bnon (?:è|e') dato (?:sapere|conoscere)|\b(?:alcuna|nessuna) informazion|"
                          r"\bnessun (?:dato|riferimento|elemento|riscontro|documento)\b|\bnon (?:è|sono) (?:stat[oaie] )?"
                          r"(?:possibil[ei]|reperit|trovat|individuat|disponibil|ricostruibil|quantificabil|verificabil)", re.I)
_SOURCE_WORD = re.compile(r"\b(?:fonti|fonte|evidenze|evidenza|documenti|documento|documentazione|materiale|materiali|testi|testo|"
                          r"atti|archivi|tabelle|tabella|serie|dati disponibili|dati raccolti|informazioni disponibili)\b", re.I)
_NEG_REPORT = re.compile(r"\b(?:non|né|ne)\s+(?:(?:lo|la|li|le|ne|ci|vi|si)\s+)?(?:\w+\s+){0,2}?"
                         r"(?:contien|conten|riport|fornisc|forni|indic|includ|specific|precis|consent|permett|menzion|offr|"
                         r"document|chiarisc|dettagli|quantific|dic[eo]|dicon|citan|cita\b|tratt|riguard|copr|present|registr|"
                         r"rend\w* possibil|danno|dà|da conto|attest|riferisc|mostran?o (?:i|il|la|le|gli) dat)", re.I)
_NEG_STATE = re.compile(r"\bnon (?:sono|è|risulta|risultano|vengono|viene) (?:\w+ ){0,2}?(?:riportat|disponibil|present|fornit|"
                        r"indicat|document|specificat|quantificat|precisat)|"
                        # «rimangono non documentati», «restano sconosciuti», «restano privi di riscontro»
                        r"\b(?:rimang\w+|rest\w+|risult\w+|appai\w+|sono|è) (?:\w+ ){0,2}?(?:non (?:documentat|riportat|attestat|"
                        r"quantificat|specificat|chiarit|disponibil|reperibil|ricostruibil|coperti)|sconosciut|ignot|privi di|"
                        r"priv[oa] di|scoperti|da (?:documentare|chiarire|ricostruire))", re.I)


# «(il rapporto) non fornisce dati», «non riportano cifre»: verbo al presente (un fatto storico è al passato: «il governo
# non fornì dati») seguito da un oggetto che è un'informazione.
_NEG_INFO = re.compile(r"\bnon (?:\w+ ){0,2}?(?:fornisc\w*|riporta(?:no)?|contien\w*|conten\w*|offr\w*|indica(?:no)?|"
                       r"specifica(?:no)?|precisa(?:no)?|dettaglia(?:no)?|quantifica(?:no)?|documenta(?:no)?|presenta(?:no)?)\s+"
                       r"(?:\w+ ){0,3}?(?:dat[io]|informazion\w*|cifre|dettagli|element\w*|import\w*|valori|notizi\w*|riferiment\w*)\b", re.I)
# «le fonti documentano esclusivamente…», «è possibile ricostruire solamente…»: dire che cosa le fonti coprono SOLTANTO
# è un modo di dichiarare che il resto manca.
_ONLY = re.compile(r"\b(?:solamente|soltanto|esclusivamente|unicamente|solo)\b", re.I)
_RECONSTRUCT = re.compile(r"\b(?:è possibile|si può|si possono|consentono di|permettono di) (?:\w+ ){0,2}?ricostruire\b", re.I)


def is_absence(text: str) -> bool:
    """La frase dichiara che un dato non c'è («le fonti a disposizione non forniscono alcuna informazione», «le evidenze
    non consentono di verificare gli importi», «tali dati restano mancanti», «le fonti documentano esclusivamente…»)."""
    t = text or ""
    if _ABSENT_WORD.search(t) or _NEG_STATE.search(t) or _NEG_INFO.search(t):
        return True
    for m in _SOURCE_WORD.finditer(t):  # «le fonti … non forniscono», «le fonti … documentano esclusivamente», entro poche parole
        window = t[m.end():m.end() + 90]
        if _NEG_REPORT.search(window) or (_ONLY.search(window) and re.search(
                r"\b(?:document|ricostru|emerg|consent|permett|riport|contien|conten|fornisc|riguard|copr|tratt)", window, re.I)):
            return True
    return bool(_RECONSTRUCT.search(t) and _ONLY.search(t))


_BUT = re.compile(r"(?:,|;)\s+(?:ma|tuttavia|però|mentre)\s+|\.\s+(?:Tuttavia|Però|Ma)\b,?\s*")


def split_absence(claims: list[dict]) -> int:
    """«Il Comitato Harriman esprimeva preoccupazioni sul grano, ma non fornisce dati sui finanziamenti»: il fatto resta
    nell'analisi, la parte che dichiara l'assenza diventa una lacuna a sé (che poi viene controllata su tutte le fonti).
    Senza la divisione l'intera frase finiva nei Limiti e il fatto si perdeva, oppure la lacuna restava nell'analisi."""
    out, n = [], 0
    for c in claims:
        t = c.get("text", "")
        m = _BUT.search(t) if c.get("type") not in ("missing",) and is_absence(t) else None
        if m:
            left, right = t[:m.start()].strip(), t[m.end():].strip()
            if len(left) > 30 and not is_absence(left) and is_absence(right):
                left = re.sub(r"^Con le fonti (?:\w+ ){0,3}?(?:\([^)]*\) )?si (?:può|possono) ricostruire che\s+", "", left, flags=re.I)
                out.append({**c, "text": left[:1].upper() + left[1:].rstrip(".,;") + "."})
                gap = right[:1].upper() + right[1:]
                if re.match(r"(?i)non\b", right) and c.get("stage"):  # il soggetto era il documento della tappa
                    gap = f"«{str(c['stage'])[:90]}» {right}"
                out.append({"type": "missing", "text": gap, "evidence": [], "stage": c.get("stage"),
                            "note": "Parte di un'affermazione che dichiarava un dato assente: separata e controllata su tutte le fonti."})
                n += 1
                continue
        out.append(c)
    claims[:] = out
    return n


_INTERNAL = re.compile(r"\s*\[fonte (?:primaria|secondaria)\]|\s*\((?:E\d+(?:,\s*)?)+\)", re.I)


def strip_internal_labels(t: str) -> str:
    """Etichette interne del motore copiate nel testo: «[fonte primaria]», «(E7, E8, E15)»."""
    return _INTERNAL.sub("", t)


class _AbsenceMatcher:
    """Compatibilità: `_SAYS_ABSENT.search(t)` come prima, ma con il rilevatore strutturale."""

    @staticmethod
    def search(text: str):
        return is_absence(text) or None


_SAYS_ABSENT = _AbsenceMatcher()
_GDP_TOPIC = re.compile(r"\bPIL\b|prodotto interno|pil pro capite|reddito pro capite|\bGDP\b", re.I)
_COUNTRY_TOPIC = re.compile(r"singoli paesi|per paese|ciascun paese|paesi (?:beneficiari|riceventi)|ricevut[io] dai", re.I)
_AMOUNT_TOPIC = re.compile(r"\bimport[io]\b|stanziat|autorizzat|\bfondi\b|somme|dotazion", re.I)
_COUNTRIES = re.compile(r"\b(?:Austria|Belgi(?:um|o)|Denmark|Danimarca|France|Francia|Germany|Germania|Greece|Grecia|Iceland|Islanda|"
                        r"Ireland|Irlanda|Ital(?:y|ia)|Netherlands|Paesi Bassi|Norway|Norvegia|Portugal|Portogallo|Sweden|Svezia|"
                        r"Turkey|Turchia|United Kingdom|Regno Unito)\b")
# Importi dell'ordine dei programmi pubblici: «$5.3 billion», «1.204 milioni». Non «$20,000 per annum» (uno stipendio).
_MONEY = re.compile(r"\d[\d.,]*\s?(?:billion|million|miliard|milion|bn\b)", re.I)
_FINER = re.compile(r"giornalier|quotidian|settimanal|mensil|trimestral|per mese|regional|provincial|settor", re.I)


def flag_false_gaps(claims: list[dict], evidence: list[dict]) -> int:
    """Lacune dichiarate che le evidenze smentiscono («le fonti non contengono il PIL pro capite» con una serie del PIL
    tra le evidenze, «non riportano gli importi» con «$5.3 billion» in un passaggio): diventano «da verificare» con il
    motivo, invece di restare tra i limiti o le interpretazioni come se fossero vere."""
    series = " ".join(e.get("label", "") for e in evidence if e.get("kind") == "series")
    passages = [e for e in evidence if e.get("kind") == "passage"]
    n = 0
    for c in claims:
        t = c.get("text", "")
        if c.get("type") not in ("missing", "interpretation", "documented_fact") or not _SAYS_ABSENT.search(t):
            continue
        why = []
        if _FINER.search(t):
            continue  # lacuna su un dettaglio più fine (dati giornalieri, regionali) che una serie annuale non colma
        if _GDP_TOPIC.search(t) and re.search(r"GDP|PIL|prodotto interno|Maddison", series, re.I):
            why.append("tra le evidenze c'è una serie del PIL")
        if _COUNTRY_TOPIC.search(t):
            hit = next((e for e in passages if len(set(_COUNTRIES.findall(e.get("text", "")))) >= 3 and _MONEY.search(e.get("text", ""))), None)
            if hit:
                why.append(f"{hit['id']} riporta importi per più paesi")
        if _AMOUNT_TOPIC.search(t):
            hit = next((e for e in passages if _MONEY.search(e.get("text", ""))), None)
            if hit:
                m = _MONEY.search(hit["text"])
                why.append(f"{hit['id']} riporta importi (es. «{hit['text'][max(0, m.start() - 20):m.end() + 25].strip()}»)")
        if why:
            c["type"] = "to_verify"
            c["note"] = ("Lacuna smentita dalle evidenze: " + "; ".join(why) + ". " + str(c.get("note", ""))).strip()
            n += 1
    return n


def add_evidence_gaps(claims: list[dict], evidence: list[dict]) -> int:
    """Lacune che i dati mostrano da soli: un prestito senza alcun documento sulla sua erogazione effettiva."""
    passages = " ".join(e.get("text", "") for e in evidence if e.get("kind") == "passage")
    missing = " ".join(c.get("text", "") for c in claims if c.get("type") == "missing")
    added = 0
    # «operazioni di erogazione» in un regolamento descrive il meccanismo, non dice che il prestito è stato versato
    if re.search(r"\bprestit", passages, re.I) and not re.search(r"erogat[aoei]\b|versat[aoei]\b|tranche|prima rata|seconda rata", passages, re.I) \
            and not re.search(r"erogaz|tranche|versament", missing, re.I):
        claims.append({"type": "missing", "evidence": [], "text": "Mancano documenti sull'erogazione effettiva del prestito: date e importi "
                       "delle tranche versate non compaiono nelle fonti raccolte.",
                       "note": "Lacuna rilevata in automatico: nessuna fonte del progetto parla di erogazione o di tranche."})
        added += 1
    return added


# --- Lingua --------------------------------------------------------------------------------------------------------

_EN = {"the", "of", "and", "was", "were", "its", "is", "to", "which", "from", "with", "by", "that", "this", "has", "had",
       "on", "as", "are", "be", "been", "into", "after", "their", "inferred", "suspended", "membership"}
_IT = {"il", "lo", "la", "di", "del", "della", "dei", "e", "che", "per", "con", "da", "nel", "nella", "fu", "è", "le",
       "gli", "un", "una", "dal", "alla", "al", "sono", "non", "si"}


def is_english(text: str) -> bool:
    words = re.findall(r"[a-zà-ù']+", (text or "").lower())
    if len(words) < 5:
        return False
    en = sum(w in _EN for w in words)
    it = sum(w in _IT for w in words)
    return en >= 3 and en > 2 * it


def flag_english(claims: list[dict]) -> int:
    """Frasi rimaste in inglese dopo il verificatore: «da verificare», con la nota che vanno tradotte."""
    n = 0
    for c in claims:
        if c.get("type") != "missing" and is_english(c.get("text", "")):
            if c.get("type") != "to_verify":
                c["type"] = "to_verify"
            c["note"] = ("Frase in inglese: va tradotta e ricontrollata sulla fonte. " + str(c.get("note", ""))).strip()
            n += 1
    return n


_GLOSSARY = [
    (r"\b([Dd])all['’]SME\b", r"\1allo SME"), (r"\b([Dd])ell['’]SME\b", r"\1ello SME"), (r"\b([Nn])ell['’]SME\b", r"\1ello SME"),
    (r"\b([Aa])ll['’]SME\b", r"\1llo SME"), (r"\b([Ss])ull['’]SME\b", r"\1ullo SME"), (r"\bl['’]SME\b", "lo SME"), (r"\bL['’]SME\b", "Lo SME"),
    (r"\b([Dd])alla ERM\b", r"\1agli AEC"), (r"\b([Dd])ella ERM\b", r"\1egli AEC"), (r"\b([Nn])ella ERM\b", r"\1egli AEC"),
    (r"\b([Aa])lla ERM\b", r"\1gli AEC"), (r"\bla ERM\b", "gli AEC"), (r"\bLa ERM\b", "Gli AEC"),
    (r"\b([Dd])all['’]ERM\b", r"\1agli AEC"), (r"\b([Dd])ell['’]ERM\b", r"\1egli AEC"), (r"\b([Nn])ell['’]ERM\b", r"\1egli AEC"),
    (r"\b([Aa])ll['’]ERM\b", r"\1gli AEC"), (r"\bl['’]ERM\b", "gli AEC"), (r"\bERM\b", "AEC"),
    (r"\blira/mark\b", "lira/marco"), (r"\b(?:il|del|al|dal|nel) mark\b", lambda m: m.group(0)[:-4] + "marco"),
    (r"\b([Ll])a (contenimento|deprezzamento|rafforzamento|riallineamento|prestito|fabbisogno|disavanzo|avanzo|debito)\b", r"il \2"),
    (r"\b([Uu])na (forte |netta |brusca |rapida )?(deprezzamento|rafforzamento|riallineamento|contenimento|aumento|calo)\b",
     lambda m: ("Un " if m.group(1) == "U" else "un ") + (m.group(2) or "") + m.group(3)),
    # Calchi dall'inglese militare (prova MSA): «droni di scavo (minesweepers)».
    (r"\bdron[ei] di scavo(?: \(minesweepers?\))?", "dragamine"), (r"\bdragamine \(minesweepers?\)", "dragamine"),
    (r"\bminesweepers?\b", "dragamine"),
    # EDC è la Comunità europea di difesa (CED), non l'Euratom.
    (r"\b([Ss]ull|[Dd]ell|[Aa]ll|[Nn]ell|[Ll])['’]Euratom \(EDC\)",
     lambda m: {"sull": "sulla", "dell": "della", "all": "alla", "nell": "nella", "l": "la"}[m.group(1).lower()] + " Comunità europea di difesa (CED)"),
    (r"\bEuratom \(EDC\)", "Comunità europea di difesa (CED)"), (r"\(EDC\)", "(CED)"),
    (r"\bEuropean Defen[cs]e Community\b", "Comunità europea di difesa"),
    (r"\bmotosbarcator\w*|\bmotor[\u2011-]?torpedin\w*|\bmotosiluranti\b", "motosiluranti"),
    (r"\botto[\u2011-]novembre\b", "ottobre-novembre"),
    (r"\b([Ii]l|[Ll]o|[Ll]a|[Dd]el|[Dd]ella|[Dd]al|[Nn]el|[Aa]l|[Aa]lla)\s+The\s+", r"\1 "),
]


def apply_glossary(claims: list[dict]) -> None:
    """Sigle e concordanze uniformi in tutto il rapporto: ERM → AEC, «dell'SME» → «dello SME», «una deprezzamento» → «un»."""
    for c in claims:
        t = c.get("text", "")
        for rx, rep in _GLOSSARY:
            t = re.sub(rx, rep, t)
        t = re.sub(r"\b([Ll])a il\b", "il", t)
        t = italian_decimals(t)
        t = strip_meta_lead(strip_internal_labels(t))
        if _US_CONTEXT.search(t):  # il legislativo degli Stati Uniti è il Congresso, non il Parlamento
            t = re.sub(r"\b(il|del|al|dal|nel|sul|Il|Del|Al|Dal|Nel|Sul) Parlamento\b", r"\1 Congresso", t)
        c["text"] = t


_META_LEAD = re.compile(r"^(?:L['’]interpretazione di questa affermazione|Questa affermazione|L['’]affermazione(?: precedente)?|"
                        r"Questa tappa|La tappa)\s+(?:indica|suggerisce|mostra|evidenzia|significa|implica)\s+che\s+", re.I)


def strip_meta_lead(t: str) -> str:
    """«L'interpretazione di questa affermazione indica che X» → «X»: il gergo del motore non va nel rapporto."""
    m = _META_LEAD.match(t)
    if not m:
        return t
    rest = t[m.end():]
    return rest[:1].upper() + rest[1:]


def align_series_names(claims: list[dict], evidence: list[dict]) -> int:
    """Un paese col nome della serie citata: la serie «Germany» di Maddison/OWID non è la «Germania occidentale»."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        labels = " ".join(ev[i].get("label", "") for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "series")
        if re.search(r"\bGermany\b", labels) and not re.search(r"West|Federal|FRG", labels):
            t = re.sub(r"\bGermania (?:occidentale|Ovest)\b", "Germania", c.get("text", ""))
            if t != c.get("text"):
                c["text"], n = t, n + 1
    return n


_US_CONTEXT = re.compile(r"Stati Uniti|statunitens|\bUSA\b|\bU\.S\.|american[aoie]|Truman|Congresso|Economic Cooperation|"
                         r"Foreign Assistance|Mutual Security|Piano Marshall", re.I)


def italian_decimals(t: str) -> str:
    """Decimali col punto scritti dal modello in un testo italiano: «+41.6%» → «+41,6%», «2.713.6» → «2.713,6»,
    «5.3 miliardi» → «5,3 miliardi». Le migliaia col punto («2.713») restano come sono."""
    t = re.sub(r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+)\.(\d{1,2})(?![\d.,])", r"\1,\2", t)
    return re.sub(r"(?<![\w.,])([+-]?\d+)\.(\d{1,2})(?=\s?(?:%|per ?cento|miliard|milion|punti))", r"\1,\2", t)


# --- Ipotesi che ripetono fatti ------------------------------------------------------------------------------------

def drop_repeated_hypotheses(claims: list[dict], words) -> int:
    """Ipotesi o interpretazioni che ripetono quasi alla lettera un fatto documentato (≥ 75% di parole in comune)."""
    facts = [w for c in claims if c.get("type") == "documented_fact" and (w := words(c.get("text", "")))]
    keep = []
    for c in claims:
        if c.get("type") in ("hypothesis", "interpretation"):
            w = words(c.get("text", ""))
            if w and any(len(w & f) / len(w) >= 0.75 for f in facts):
                continue
        keep.append(c)
    removed = len(claims) - len(keep)
    claims[:] = keep
    return removed


# --- Cifre: unità e riferimento (prova MSA, 17/12) ----------------------------------------------------------------

_UNIT = {"thousand": 1e3, "mila": 1e3, "million": 1e6, "millions": 1e6, "milione": 1e6, "milioni": 1e6, "mln": 1e6, "mn": 1e6,
         "billion": 1e9, "billions": 1e9, "miliardo": 1e9, "miliardi": 1e9, "mld": 1e9, "bn": 1e9}
_UNIT_IT = {1e3: "mila", 1e6: "milioni", 1e9: "miliardi"}
_AMOUNT = re.compile(r"(?<![\w.,])(\d{1,3}(?:(?:[.,]|\s(?=\d{3}\b))\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s?"
                     r"(thousand|millions?|billions?|milion[ei]|miliard[oi]|mila|mln|mld|mn|bn)\b", re.I)
_NUMTOK = re.compile(r"(?<![\w.,])\d{1,3}(?:(?:[.,]|\s(?=\d{3}\b))\d{3})+(?:[.,]\d+)?|(?<![\w.,])\d+(?:[.,]\d+)?")
_FACT_TYPES = ("documented_fact", "estimate", "interpretation")


def _claim_values(text: str) -> list[set[float]]:
    """Le cifre di un'affermazione, ognuna con le sue letture possibili (anni esclusi): «38.150.000 $», «2 665», «4,007»."""
    from .guard import _readings

    out = []
    for m in _NUMTOK.finditer(_spaces(text or "")):
        tok = re.sub(r"\s", "", m.group(0))
        if re.fullmatch(r"1[5-9]\d\d|20\d\d", tok):
            continue
        # In un testo italiano «3.000» è tremila e «1,561» è un decimale: una lettura sola, se il numero è scritto così.
        it = None if is_english(text) else _it_value(tok)
        out.append({it} if it is not None else _readings(tok))
    return out


def _source_hits(text: str, cands: set[float]):
    """Le posizioni nella fonte dei numeri che valgono una delle letture `cands`."""
    from .guard import _readings

    for m in _NUMTOK.finditer(text):
        if any(abs(r - v) <= max(abs(v) * 1e-3, 1e-4) for r in _readings(re.sub(r"\s", "", m.group(0))) for v in cands):
            yield m


def _it_value(num: str) -> float | None:
    """Numero scritto in italiano: punto o spazio per le migliaia, virgola per i decimali («1.561» = 1561). Un punto
    senza tre cifre dopo («5.3») è un decimale all'inglese."""
    n = re.sub(r"[\s\u202f\u00a0]", "", num)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", n):
        return float(n.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d+(?:,\d+)?", n):
        return float(n.replace(",", "."))
    if re.fullmatch(r"\d+\.\d+", n):
        return float(n)
    return None


_TABLE_UNIT = re.compile(r"\b(?:in\s+)?(thousands?|millions?|billions?)\s+of\b|\(\s*(?:in\s+)?(thousands?|millions?|billions?)\b|"
                         r"\b(migliaia|milioni|miliardi)\s+di\b", re.I)


def _source_amounts(text: str, digits: str):
    """Gli importi della fonte con la loro unità: scritta dopo il numero («$1,561 million») o, per un numero in una tabella,
    nel titolo o nelle intestazioni («(Millions of dollars)»). Solo i numeri con le stesse cifre, più quelli con un'unità."""
    taken = set()
    for sm in _AMOUNT.finditer(text):
        taken.add(sm.start(1))
        if (u := _UNIT.get(sm.group(2).lower())) is not None:
            yield re.sub(r"\s", "", sm.group(1)), u
    for m in _NUMTOK.finditer(text):
        if m.start() in taken or re.sub(r"\D", "", m.group(0)) != digits:
            continue
        ctx, is_table = figure_context(text, m.start())
        if is_table and (u := _TABLE_UNIT.search(ctx)):
            word = next(g for g in u.groups() if g).lower()
            yield re.sub(r"\s", "", m.group(0)), {"thousand": 1e3, "migliaia": 1e3, "million": 1e6, "milioni": 1e6,
                                                   "billion": 1e9, "miliardi": 1e9}[word[:-1] if word.endswith("s") else word]


def fix_units(claims: list[dict], evidence: list[dict]) -> int:
    """«1.561 miliardi di dollari» dove la fonte dice «$1,561 million»: stesse cifre, unità mille volte più grande. Se
    nessuna evidenza citata dà quel valore e una la dà con le stesse cifre in un'altra unità, si rimette l'unità della
    fonte (milioni, miliardi, mila). Le cifre restano quelle scritte: cambia solo la parola dell'unità."""
    from .guard import _readings

    ev = {e["id"]: e for e in evidence}
    fixed = 0
    for c in claims:
        if c.get("type") not in _FACT_TYPES or is_english(c.get("text", "")):
            continue
        srcs = [_spaces(ev[i].get("text", "")) for i in c.get("evidence", []) if i in ev]
        if not srcs:
            continue
        text, changes = _spaces(c.get("text", "")), []
        for m in _AMOUNT.finditer(text):
            mult, val = _UNIT.get(m.group(2).lower()), _it_value(m.group(1))
            if mult is None or val is None:
                continue
            want, digits, other = val * mult, re.sub(r"\D", "", m.group(1)), set()
            found = False
            for t in srcs:
                for num, smult in _source_amounts(t, digits):
                    if any(abs(r * smult - want) <= max(want * 1e-3, 1.0) for r in _readings(num)):
                        found = True
                        break
                    if re.sub(r"\D", "", num) == digits and smult != mult:
                        other.add(smult)
                if found:
                    break
            if not found and len(other) == 1 and (new := _UNIT_IT.get(other.pop())):
                changes.append((m.start(2), m.end(2), new, m.group(2)))
        if changes:
            for a, b, new, _ in reversed(changes):
                text = text[:a] + new + text[b:]
            c["text"] = text
            c["note"] = (f"Unità corretta sulla fonte ({', '.join(f'{o} → {n}' for _, _, n, o in changes)}). " + str(c.get("note", ""))).strip()
            fixed += 1
    return fixed


def _flat(t: str) -> str:
    """Minuscole, senza trattini né spazi doppi: «Off-Shore  Procurement» → «offshore procurement»."""
    return re.sub(r"\s+", " ", re.sub(r"(?<=\w)-(?=\w)", "", (t or "").lower())).strip()


_PHRASE = re.compile(r"\b[A-Z][a-zA-Z'’-]+(?:\s+[A-Z][a-zA-Z'’-]+)+")
_ACRONYM = re.compile(r"\b[A-Z]{3,6}\b")
_PROGRAM = re.compile(r"(?:Program|Programme|Procurement|Agency|Act|Fund|Plan|Administration|Assistance|Aid|Agreement|Treaty|"
                      r"Community|Office|Board|Council|Committee|Organization|Union|Bank|Pact)$")
_NOT_TOPIC = re.compile(r"^(?:Regno Unito|Stati Uniti|United Kingdom|United States|Germania Occidentale|Paesi Bassi|Quale|Quali|Come|Che)\b")


def key_phrases(question: str, evidence: list[dict]) -> list[set[str]]:
    """I nomi propri del tema scritti nella domanda («Offshore Procurement», «Mutual Security Agency», sigle) che anche
    le fonti usano. Per ognuno le forme con cui si riconosce: il nome, la sigla (anche quella delle fonti: «off-shore
    procurement» → OSP) e, per i nomi di due parole, le singole parole lunghe («offshore»)."""
    texts = [e.get("text", "") for e in evidence if e.get("kind") == "passage"]
    flat = _flat(" ".join(texts))
    out = []
    for ph in dict.fromkeys(m.group(0) for m in _PHRASE.finditer(question or "")):
        if _NOT_TOPIC.match(ph) or _flat(ph) not in flat:
            continue
        words = ph.split()
        forms = {_flat(ph)}
        letters = re.sub(r"[^A-Za-z]", "", ph)
        rx = re.compile(r"[\s-]*".join(re.escape(ch) for ch in letters), re.I)
        for t in texts:
            if (m := rx.search(t)):
                forms.add("".join(w[0] for w in re.split(r"[\s-]+", m.group(0)) if w).lower())
                break
        forms.add("".join(w[0] for w in words).lower())
        if len(words) == 2:
            forms |= {_flat(w) for w in words if len(w) >= 6}
        out.append({f for f in forms if len(f) >= 3})
    for acr in dict.fromkeys(_ACRONYM.findall(question or "")):
        if re.search(rf"\b{acr}\b", " ".join(texts)):
            out.append({acr.lower()})
    return out


def _has(forms: set[str], text: str) -> bool:
    # Due letture del trattino: «off-shore» = «offshore», ma «offshore-procurement» = «offshore procurement».
    flats = (_flat(text), re.sub(r"\s+", " ", re.sub(r"(?<=\w)-(?=\w)", " ", (text or "").lower())))
    return any(re.search(rf"(?<!\w){re.escape(f)}(?!\w)", flat) for f in forms for flat in flats)


def _sentence_bounds(text: str, pos: int) -> tuple[int, int]:
    """La frase che contiene `pos`: i punti dopo una sigla («U.S.», «Mr.») non chiudono la frase."""
    def ends(i: int, j: int):
        for m in re.finditer(r"[.!?;]\s+|\n\s*\n", text[i:j]):
            before = re.search(r"(\w+)$", text[i:i + m.start()])
            w = before.group(1) if before else ""
            if m.group(0).startswith("\n") or len(w) >= 3 or w.isdigit():
                yield i + m.end()
    start = max([0, *[e for e in ends(max(0, pos - 1500), pos)]])
    nxt = next(iter(ends(pos, min(len(text), pos + 1500))), min(len(text), pos + 600))
    return start, nxt


def figure_context(text: str, pos: int, anaphora: bool = False) -> tuple[str, bool]:
    """Il testo che dice a che cosa si riferisce la cifra in `pos`: per una tabella (riga con più numeri, o celle su righe
    brevi) il titolo sopra la tabella, le intestazioni e la riga; per la prosa la frase. Restituisce (testo, è_tabella)."""
    ls = text.rfind("\n", 0, pos) + 1
    le = text.find("\n", pos)
    le = len(text) if le < 0 else le
    line = text[ls:le]

    def tabular(ln: str) -> bool:
        # Riga di tabella: soprattutto numeri («United Kingdom 2,665 3,865 4,007»), o una cella breve («2,665»). Una
        # frase con qualche numero («Sec. 401. … fiscal year 1952 … $38,150,000 …») non lo è.
        toks = ln.split()
        nums = sum(bool(re.search(r"\d", x)) for x in toks)
        return bool(toks) and ((nums >= 3 and nums / len(toks) >= 0.4 and len(ln) <= 300)
                               or (len(ln.strip()) <= 60 and nums and (len(toks) <= 3 or nums / len(toks) >= 0.5)))
    if not tabular(line):
        a, b = _sentence_bounds(text, pos)
        if anaphora and a > 0 and re.search(r"\b(?:these|this|such|those|said|questi|queste|tali)\b", text[a:b], re.I):
            a = _sentence_bounds(text, a - 1)[0]  # «About $600 million of these contracts»: i contratti della frase prima
        return text[a:b], False
    lines = text[:ls].split("\n")[:-1] if ls else []
    heads, caption = [], ""
    for ln in reversed(lines[-40:]):
        if tabular(ln) or len(ln.strip()) <= 60:
            if ln.strip() and not re.search(r"\d", ln):
                heads.append(ln.strip())
            continue
        caption = ln.strip()[-300:]
        break
    return " | ".join([caption, *reversed(heads[:6]), line.strip()]), True


def _table_title(ctx: str) -> str:
    """Il primo pezzo non vuoto sopra la riga della cifra (titolo o intestazione della tabella)."""
    parts = ctx.split(" | ")
    return next((p for p in parts[:-1] if p.strip()), "")


def table_caption(text: str, claim: str) -> str:
    """Il titolo della tabella da cui viene la prima cifra dell'affermazione, se la cifra sta in una tabella."""
    for cands in [c for c in _claim_values(claim) if max(c) >= 10][:4]:
        for m in _source_hits(text, cands):
            ctx, is_table = figure_context(text, m.start())
            return _table_title(ctx)[:300] if is_table else ""
    return ""


def flag_label_mismatch(claims: list[dict], evidence: list[dict], question: str) -> int:
    """Una cifra attribuita al tema della domanda («il programma di Offshore Procurement finanziò 2.665 milioni») che
    nella fonte sta in una tabella o in una frase che di quel tema non parla (le spese per la difesa dei paesi NATO,
    un aiuto al governo francese): l'affermazione diventa «da verificare» con il testo a cui la cifra si riferisce."""
    phrases = key_phrases(question, evidence)
    ev = {e["id"]: e for e in evidence}
    flat_all = _flat(" ".join(e.get("text", "") for e in evidence if e.get("kind") == "passage"))
    flagged = 0
    for c in claims:
        # Anche interpretazioni e ipotesi: «il 36% dei fondi dell'Offshore Procurement» inventato su una cifra di un altro
        # programma resta un errore anche se presentato come lettura.
        if c.get("type") not in ("documented_fact", "estimate", "interpretation", "hypothesis"):
            continue
        text = c.get("text", "")
        cited = [ev[i] for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "passage"]
        # I nomi propri del tema: quelli della domanda e i programmi nominati dall'affermazione che le fonti usano
        # («Mutual Security Program»). Un nome che è il titolo del documento citato non si cerca nella frase (la legge
        # stessa non ripete il suo nome accanto a ogni cifra), ma sì nelle tabelle.
        own = [{_flat(m.group(0))} for m in _PHRASE.finditer(text)
               if _PROGRAM.search(m.group(0)) and not _NOT_TOPIC.match(m.group(0)) and _flat(m.group(0)) in flat_all]
        titles = _flat(" ".join(e.get("doc_title") or e.get("label", "") for e in cited))
        named = [f for f in phrases if _has(f, text)] + [f for f in own if f not in phrases]
        figs = [v for v in _claim_values(text) if max(v) >= 10][:6]
        if not named or not cited or not figs:
            continue
        contexts = [figure_context(e.get("text", ""), m.start(), anaphora=True) for v in figs for e in cited for m in _source_hits(e.get("text", ""), v)]
        if not contexts:
            continue  # cifre non trovate: lo segnala check_figures
        if any(_has(f, ctx) or (not table and f in own and any(x in titles for x in f)) for f in named for ctx, table in contexts):
            continue
        ctx, is_table = contexts[0]
        title = _table_title(ctx) if is_table else ""
        where = f"nella tabella «{title[:160]}»" if title else "nella frase «" + re.sub(r"\s+", " ", ctx.split(" | ")[-1])[:200] + "»"
        c["type"] = "to_verify"
        c["note"] = (f"La cifra nella fonte sta {where}, che non parla di «{sorted(named[0], key=len)[-1]}»: "
                     "verificare a che cosa si riferisce. " + str(c.get("note", ""))).strip()
        flagged += 1
    return flagged


_MONEY_SENT = re.compile(r"\$\s?\d|\d[\d,.]*\s?(?:million|billion|thousand|milion|miliard)|\bper ?cent\b|%|two-thirds|one-third|"
                         r"due terzi|un terzo", re.I)


def key_sentences(text: str, phrases: list[set[str]]) -> list[str]:
    """Le frasi di un testo che nominano il tema (una delle forme di `phrases`) insieme a un importo."""
    t, pos, out = _spaces(text or ""), 0, []
    while pos < len(t):
        a, b = _sentence_bounds(t, pos)
        b = max(b, pos + 1)
        sent = re.sub(r"\s+", " ", t[a:b]).strip()
        pos = b
        if sent and len(sent) <= 600 and _MONEY_SENT.search(sent) and any(_has(f, sent) for f in phrases):
            out.append(sent)
    return out


def missed_key_sentences(evidence: list[dict], question: str, claims: list[dict], limit: int = 6) -> list[tuple[str, str]]:
    """Frasi delle fonti che parlano del tema della domanda con importi («two-thirds of the total of $450 million
    "regular" off-shore procurement contracts…») e le cui cifre nessuna affermazione riporta: (id evidenza, frase)."""
    phrases = key_phrases(question, evidence)
    if not phrases:
        return []
    # Riportate sono le cifre che un'affermazione lega al tema: «200 milioni» scritti come aiuto alla bilancia dei pagamenti
    # non riportano i 200 milioni di «off-shore purchase» della stessa fonte (prova MSA, d507).
    reported = {re.sub(r"\D", "", n).lstrip("0") for c in claims if any(_has(f, c.get("text", "")) for f in phrases)
                for n in _NUMTOK.findall(_spaces(c.get("text", "")))}
    found: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for e in evidence:
        if e.get("kind") != "passage":
            continue
        t = _spaces(e.get("text", ""))
        pos = 0
        while pos < len(t):
            a, b = _sentence_bounds(t, pos)
            b = max(b, pos + 1)
            sent = re.sub(r"\s+", " ", t[a:b]).strip()
            pos = b
            if not sent or len(sent) > 600 or sent in seen or not _MONEY_SENT.search(sent):
                continue
            hits = sum(_has(f, sent) for f in phrases)
            nums = {re.sub(r"\D", "", n).lstrip("0") for n in _NUMTOK.findall(sent)}
            nums = {n for n in nums if n and not re.fullmatch(r"1[89]\d\d|20\d\d", n)}
            if not hits or not nums or nums & reported:
                continue
            seen.add(sent)
            if _ITEM.search(sent):  # una voce di una ripartizione «(A) … (D)»: tutta la ripartizione, con il suo totale
                lo = max(0, t.rfind("\n\n", 0, a) + 1, a - 900)
                hi = t.find("\n\n", b)
                sent = re.sub(r"\s+", " ", t[lo:min(len(t), b + 300) if hi < 0 else min(hi, b + 300)]).strip()[:1300]
            a2, b2 = _sentence_bounds(t, b)
            nxt = re.sub(r"\s+", " ", t[a2:b2]).strip() if b < len(t) else ""
            if nxt and len(nxt) < 400 and _MONEY_SENT.search(nxt) and re.match(r"(?:In addition|Moreover|Furthermore|Also|Of this|Of these|Inoltre)\b", nxt):
                sent = f"{sent} {nxt}"  # «In addition French contracts … about $180 million»: il seguito della stessa notizia
            found.append((hits * 2 + len(_MONEY_SENT.findall(sent)), e["id"], sent))
    found.sort(key=lambda x: -x[0])
    return [(eid, sent) for _, eid, sent in found[:limit]]


_REGION = [  # destinatari di una cifra diversi dall'Europa: «military assistance to the other American Republics»
    (re.compile(r"\b(?:other\s+)?American\s+Republics\b|\bLatin\s+America\b", re.I), re.compile(r"americh|american[ae]|latin", re.I),
     "le altre Repubbliche americane"),
    (re.compile(r"\bNear\s+East\b|\bMiddle\s+East\b", re.I), re.compile(r"vicino oriente|medio oriente|near east|middle east", re.I),
     "il Vicino Oriente"),
    (re.compile(r"\bAsia\b|\bFar\s+East\b|\bPacific\b", re.I), re.compile(r"asia|estremo oriente|pacific", re.I), "l'Asia e il Pacifico"),
    (re.compile(r"\bAfrica\b", re.I), re.compile(r"africa", re.I), "l'Africa"),
]


def flag_region_scope(claims: list[dict], evidence: list[dict]) -> int:
    """Una cifra che la fonte assegna a un'altra area («$38,150,000 … for military assistance to the other American
    Republics») riportata senza quell'area («38.150.000 $ per l'assistenza militare»): «da verificare»."""
    ev = {e["id"]: e for e in evidence}
    flagged = 0
    for c in claims:
        if c.get("type") not in ("documented_fact", "estimate", "interpretation", "hypothesis"):
            continue
        text = c.get("text", "")
        for v in _claim_values(text)[:6]:
            if max(v) < 100:
                continue  # numeri piccoli (articoli, percentuali, titoli): troppo comuni per legarli a una frase
            hit = None
            for e in (ev[i] for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "passage"):
                t = e.get("text", "")
                for m in _source_hits(t, v):
                    ctx, _ = figure_context(t, m.start())
                    near = ctx[max(0, ctx.find(m.group(0)) - 200):] if m.group(0) in ctx else ctx
                    hit = next(((name, rx) for rx, it, name in _REGION if rx.search(near[:400]) and not it.search(text)), None)
                    if hit:
                        break
                if hit:
                    break
            if hit:
                c["type"] = "to_verify"
                c["note"] = (f"Nella fonte la cifra è destinata a {hit[0]}: l'affermazione non lo dice. " + str(c.get("note", ""))).strip()
                flagged += 1
                break
    return flagged


_RANK = {"documented_fact": 0, "estimate": 1, "interpretation": 2, "to_verify": 3, "hypothesis": 4}


def dedupe_by_figures(claims: list[dict]) -> int:
    """Due affermazioni con le stesse cifre (almeno una ≥ 10, anni esclusi), una fonte in comune e molte parole in comune
    («684 milioni» detto due volte, una come fatto e una da verificare): resta quella col tipo più solido, con le
    evidenze unite."""
    from .workflow import _words

    def figs_of(t: str) -> frozenset:  # importi e quantità: niente anni né giorni del mese («13 settembre»)
        t = _spaces(t)
        return frozenset(re.sub(r"\D", "", m.group(0)).lstrip("0") for m in _NUMTOK.finditer(t)
                         if not re.fullmatch(r"1[5-9]\d\d|20\d\d", m.group(0))
                         and not re.match(r"\s*(?:°|º)?\s*(?:gen|feb|mar|apr|mag|giu|lug|ago|set|ott|nov|dic)", t[m.end():], re.I))

    out, removed = [], 0
    for c in claims:
        figs = figs_of(c.get("text", ""))
        w = _words(c.get("text", ""))
        twin = None
        if c.get("type") in _RANK and figs and max(len(f) for f in figs) >= 3:
            for o in out:
                if (o.get("type") in _RANK and figs_of(o.get("text", "")) == figs
                        and set(o.get("evidence") or []) & set(c.get("evidence") or [])
                        and (ow := _words(o.get("text", ""))) and len(w & ow) / max(1, len(w | ow)) >= 0.35):
                    twin = o
                    break
        if twin is None:
            out.append(c)
            continue
        removed += 1
        ev = list(dict.fromkeys(list(twin.get("evidence") or []) + list(c.get("evidence") or [])))
        if _RANK[c["type"]] < _RANK[twin["type"]]:
            twin.clear()
            twin.update(c)
        twin["evidence"] = ev
    claims[:] = out
    return removed


_GAP_Q = re.compile(r"non permett\w* di stabilire|che cosa (?:le fonti )?non|cosa manca|lacun|per paese", re.I)
_Q_COUNTRY = [("Italia", r"\bItal(?:ia|y|ian)"), ("Francia", r"\bFran(?:cia|ce|ch)"),
              ("Germania occidentale", r"\bGerman(?:ia|y)|West German|Repubblica federale|Federal Republic"),
              ("Regno Unito", r"\bRegno Unito|United Kingdom|\bU\.?K\.?\b|Britain|British|britannic"),
              ("Belgio", r"\bBelgi"), ("Paesi Bassi", r"Paesi Bassi|Netherlands|Dutch"), ("Danimarca", r"Danimarca|Denmark"),
              ("Norvegia", r"Norvegia|Norway"), ("Grecia", r"Grecia|Greece"), ("Turchia", r"Turchia|Turkey")]


def _clauses(text: str) -> list[str]:
    # «…150 milioni per il Regno Unito per la contingenza e 150 milioni di offshore procurement per la Francia»: due importi.
    return [x for x in re.split(r";|\(\s*[a-hA-H1-9]\s*\)|,\s+(?:and|e|mentre|while|with)\s+|—|\s+(?:e|and)\s+(?=(?:\$\s?)?\d)", text or "")
            if x.strip()]


def _country_amount(clause: str, rx: str, money, phrases: list[set[str]]) -> bool:
    if not re.search(rx, clause, re.I) or not money.search(clause):
        return False
    if re.search(r"next largest|successiv|subito dopo", clause, re.I):
        return False
    return not phrases or any(_has(f, clause) for f in phrases)


def _amount_near_country(text: str, rx: str, money) -> bool:
    """Un importo con il paese a non più di 40 caratteri, che non sia «next largest» («contracts are being made with the
    British for $112 million in Plan K»)."""
    # Nella stessa proposizione, e non un aiuto («Austria, Germany, and the Netherlands with $100 million to $200 million
    # each» di mutual-security aid; «…forces in Germany, and (b) $150 million for France»).
    # (frasi divise sui punti che chiudono una frase: «U.K. to cover» non chiude la frase)
    for sent in re.split(r"(?<=[a-z0-9\]][.;])\s+(?=[A-Z])", text or ""):
        for cl in _clauses(sent):
            if re.search(r"\baid\b|assistance|defen[cs]e support|contingenc|aiut|assistenz|contingenz", cl, re.I):
                continue
            for m in money.finditer(cl):
                near = cl[max(0, m.start() - 40):m.end() + 40]
                if re.search(rx, near, re.I) and not re.search(r"next largest|successiv|subito dopo", near, re.I):
                    return True
    return False


_LIST_COUNTRY = [("Austria", r"\bAustria"), ("Irlanda", r"Irlanda|Ireland"), ("Islanda", r"Islanda|Iceland"),
                 ("Portogallo", r"Portogallo|Portugal"), ("Svezia", r"Svezia|Sweden"), ("Lussemburgo", r"Lussemburgo|Luxembourg"),
                 ("Trieste", r"Trieste"), ("Svizzera", r"Svizzera|Switzerland")]
_UNIT_ANY = re.compile(r"\$|dollar|milion|miliard|million|billion", re.I)


def _listed_amount(text: str, rx: str) -> bool:
    """Un elenco o una tabella di importi per paese («Austria 677,8; Belgio-Lussemburgo 559,3; Danimarca 273,0…» in
    milioni di dollari; «Denmark ..... 273.0»): il paese seguito, entro pochi caratteri, da una cifra, in un testo che
    dice l'unità di misura. Nella prova Marshall (26/12) i paesi di un elenco così risultavano «senza importi»."""
    if not _UNIT_ANY.search(text or ""):
        return False

    def followed(r: str) -> bool:
        for m in re.finditer(r, text or "", re.I):
            tail = text[m.end():m.end() + 40]
            if (re.match(r"[\w\-’'. ]{0,30}?[\s:.\-–(]\s*\$?\s?\d[\d.,]*", tail)
                    and not re.search(r"next largest|successiv|subito dopo", tail, re.I)):
                return True
        return False

    # Solo un elenco vero: almeno tre paesi, ciascuno con la sua cifra. Una frase con un solo paese e un importo
    # («$150 million for U.K. to cover the contingency») la giudicano le regole sulle proposizioni.
    return followed(rx) and sum(followed(r) for _, r in _Q_COUNTRY + _LIST_COUNTRY) >= 3


def add_country_gaps(claims: list[dict], evidence: list[dict], question: str) -> int:
    """La domanda chiede importi per paese e che cosa le fonti non permettono di stabilire: per ogni paese della domanda
    senza un importo né nelle affermazioni né in una frase delle fonti sul tema, si aggiunge il dato mancante. Nella prova
    MSA i Limiti non dicevano che mancavano gli importi OSP per Germania occidentale e Regno Unito."""
    if not _GAP_Q.search(question or ""):
        return 0
    asked = [(name, rx) for name, rx in _Q_COUNTRY if re.search(rx, question or "", re.I)]
    phrases = key_phrases(question, evidence)
    topic = next((ph for ph in _PHRASE.findall(question or "") if not _NOT_TOPIC.match(ph) and _PROGRAM.search(ph)), "")
    money = re.compile(r"\$\s?\d|\d[\d.,\s]*\s?(?:million|billion|milion|miliard)", re.I)
    ev_by = {e.get("id"): e for e in evidence}
    added = 0
    for name, rx in asked:
        # Un importo DEL paese sul tema: paese, cifra e tema nella stessa proposizione («$150 million for U.K. to cover the
        # contingency…» non è un importo OSP; «…con Italia e Regno Unito subito dopo» non è un importo per il Regno Unito).
        if any(c.get("type") in _FACT_TYPES + ("to_verify",) and any(_country_amount(cl, rx, money, phrases) for cl in _clauses(c.get("text", "")))
               for c in claims):
            continue
        if any(c.get("type") == "missing" and re.search(rx, c.get("text", ""), re.I) for c in claims):
            continue
        if any(c.get("type") in _FACT_TYPES + ("to_verify",) and _listed_amount(c.get("text", ""), rx)
               and (not phrases or any(_has(f, c.get("text", "") + " " + " ".join(
                   str(ev_by.get(i, {}).get("text", "")) + " " + str(ev_by.get(i, {}).get("doc_title") or "")
                   for i in c.get("evidence", []))) for f in phrases))
               for c in claims):
            continue  # un elenco di importi per paese (sul tema, o tratto da una fonte sul tema) lo comprende
        if phrases and any(_listed_amount(e.get("text", ""), rx) for e in evidence
                           if e.get("kind") == "passage" and any(_has(f, e.get("text", "") + " " + str(e.get("doc_title") or "")) for f in phrases)):
            continue  # una tabella di importi per paese in un documento sul tema
        if phrases and any(_country_amount(cl, rx, money, phrases)
                           for e in evidence if e.get("kind") == "passage" for s in key_sentences(e.get("text", ""), phrases)
                           for cl in _clauses(s)):
            continue  # una fonte dà un importo sul tema per quel paese: non è una lacuna
        if phrases and any(_amount_near_country(e.get("text", ""), rx, money) for e in evidence
                           if e.get("kind") == "passage" and any(_has(f, e.get("text", "") + " " + str(e.get("doc_title") or "")) for f in phrases)):
            continue  # in un documento sul tema un importo sta accanto al paese («with the British for $112 million in Plan K»)
        what = f"di {topic}" if topic else "del tema della domanda"
        claims.append({"type": "missing", "evidence": [], "support": "none", "coverage": 0.0,
                       "text": f"Le fonti raccolte non indicano importi {what} per {name}.",
                       "note": "Lacuna aggiunta in automatico: nessuna affermazione né frase delle fonti dà un importo per questo paese."})
        added += 1
    return added


_ITEM = re.compile(r"\(\s*[A-Ha-h1-9]\s*\)")
_OTHER_PURPOSE = re.compile(r"bilancia dei pagamenti|\baiut[oi]\b|assistenza economica|sostegno (?:al|del) bilancio|\bprestit|"
                            r"\bdon[oi]\b|sovvenzion|finanziament|economic aid|balance of payments|budget(?:ary)? support", re.I)


def _item_context(text: str, pos: int) -> str:
    """La voce di una ripartizione («(D) $200 million … off-shore purchase …») che contiene `pos`, o la sua frase."""
    a, b = _sentence_bounds(text, pos)
    sent = text[a:b]
    marks = [m.start() + a for m in _ITEM.finditer(sent)]
    before = [x for x in marks if x <= pos]
    after = [x for x in marks if x > pos]
    if before:
        return text[before[-1]:(after[0] if after else b)]
    return sent if len(sent) <= 400 else text[max(a, pos - 200):min(b, pos + 200)]


def flag_topic_reassigned(claims: list[dict], evidence: list[dict], question: str) -> int:
    """La cifra che la fonte lega al tema della domanda («(D) $200 million … off-shore purchase») presentata come un'altra
    cosa («un finanziamento di 200 milioni per la bilancia dei pagamenti»): l'affermazione diventa «da verificare»."""
    phrases = key_phrases(question, evidence)
    if not phrases:
        return 0
    ev = {e["id"]: e for e in evidence}
    flagged = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in ("documented_fact", "estimate", "interpretation", "hypothesis") or any(_has(f, text) for f in phrases):
            continue
        if not _OTHER_PURPOSE.search(text):
            continue
        for v in [x for x in _claim_values(text) if max(x) >= 10][:6]:
            hit = next((e for e in (ev[i] for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "passage")
                        for m in _source_hits(e.get("text", ""), v)
                        if any(_has(f, _item_context(e.get("text", ""), m.start())) for f in phrases)), None)
            if hit:
                name = sorted(next(f for f in phrases), key=len)[-1]
                c["type"] = "to_verify"
                c["note"] = (f"Nella fonte questa cifra è legata a «{name}»: l'affermazione la presenta come un'altra cosa. "
                             + str(c.get("note", ""))).strip()
                flagged += 1
                break
    return flagged


_ELSEWHERE = re.compile(r"\bCorea\b|\bKorea|\bGiappone\b|\bAmerica latina\b|Repubbliche americane|\bAsia\b|\bAfrica\b|Vicino Oriente|Medio Oriente|"
                        r"\bIndia\b|\bPakistan\b|\bFormosa\b|\bFilippine\b", re.I)


def off_topic_candidates(claims: list[dict], question: str, evidence: list[dict]) -> list[dict]:
    """Affermazioni senza nessuna parola della domanda, a parte i nomi propri del tema (che compaiono anche nei paragrafi
    fuori tema: il personale della Mutual Security Agency). Le giudica poi il controllo di pertinenza."""
    from ..research.crosslang import expand_terms
    from ..research.text import terms

    name_words = {w for f in key_phrases(question, evidence) for x in f for w in x.split()}
    name_words |= {w for ph in _PHRASE.findall(question or "") if not _NOT_TOPIC.match(ph) for w in terms(ph)}
    q = set(expand_terms(terms(question))) - name_words
    out = []
    for c in claims:
        if c.get("type") not in ("documented_fact", "estimate", "interpretation", "hypothesis"):
            continue
        words = set(terms(c.get("text", ""))) - name_words
        elsewhere = _ELSEWHERE.search(c.get("text", "")) and not _ELSEWHERE.search(question or "")
        if (words and not (words & q)) or elsewhere:  # o un'area che la domanda non nomina (la ricostruzione in Corea)
            out.append(c)
    return out



_PART_WORDS = re.compile(r"\b(?:di questi|di queste|di cui|tra questi|tra queste|inclus[io]|compres[io]|fra questi|parte di (?:questi|tali))\b", re.I)
_ADDITION = re.compile(r"\b(?:in addition|besides|on top of|additional(?:ly)?|in più|inoltre)\b", re.I)


def flag_addition_as_part(claims: list[dict], evidence: list[dict]) -> int:
    """«Di questi contratti, la Francia ne ricevette 180 milioni» dove la fonte dice «In addition French contracts … $180
    million»: una cifra IN PIÙ presentata come parte del totale. L'affermazione diventa «da verificare»."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES or not _PART_WORDS.search(text):
            continue
        for v in [x for x in _claim_values(text) if max(x) >= 10]:
            ctx = next((_item_context(e.get("text", ""), m.start()) for e in (ev[i] for i in c.get("evidence", []) if i in ev)
                        for m in _source_hits(e.get("text", ""), v) if _ADDITION.search(_item_context(e.get("text", ""), m.start()))), None)
            if ctx:
                c["type"] = "to_verify"
                c["note"] = ("Nella fonte la cifra è in più rispetto al totale («" + re.sub(r"\s+", " ", ctx)[:140]
                             + "»), non una sua parte. " + str(c.get("note", ""))).strip()
                n += 1
                break
    return n


_MONTHS_IT = {m: i + 1 for i, m in enumerate(["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
                                              "settembre", "ottobre", "novembre", "dicembre"])}
_DATE_IT = re.compile(r"\b(\d{1,2})\s+(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)"
                      r"(?:\s+(1[5-9]\d\d|20\d\d))?", re.I)
_FOLLOWS = re.compile(r"\b(?:in linea con|in seguito a|a seguito d|in base a|conformemente a|in attuazione d|secondo la decisione|"
                      r"dando seguito a|per attuare|come stabilito da)", re.I)


def flag_date_order(claims: list[dict]) -> int:
    """Un'azione datata che seguirebbe («in linea con», «in seguito a») una decisione di una data successiva: «il 27
    luglio 1954 … in linea con la decisione del 25 settembre 1954». Anacronismo: «da verificare»."""
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES or not _FOLLOWS.search(text):
            continue
        dates, year = [], None
        for m in _DATE_IT.finditer(text):
            year = int(m.group(3)) if m.group(3) else year
            if year:
                dates.append((m.start(), (year, _MONTHS_IT[m.group(2).lower()], int(m.group(1)))))
        f = _FOLLOWS.search(text)
        before = [d for p, d in dates if p < f.start()]
        after = [d for p, d in dates if p > f.start()]
        if before and after and after[0] > before[0]:
            c["type"] = "to_verify"
            c["note"] = ("Ordine delle date incoerente: l'azione è datata prima della decisione a cui si richiama. "
                         + str(c.get("note", ""))).strip()
            n += 1
    return n


_CTRY = [("Francia", r"\bFran(?:cia|ce|ch)\b|\bfrances"), ("Italia", r"\bItal(?:ia|y|ian)"), ("Regno Unito", r"Regno Unito|United Kingdom|\bU\.?K\.?\b|Britain|British|britannic"),
         ("Germania", r"\bGerman(?:ia|y)|tedesc"), ("Belgio", r"\bBelgi"), ("Paesi Bassi", r"Paesi Bassi|Netherlands|olandes")]


def flag_country_figures(claims: list[dict], evidence: list[dict]) -> int:
    """Più cifre attribuite a un paese di quante la fonte gliene dia: «per la Francia 150 milioni … e ulteriori 150
    milioni di contingenza» quando la seconda cifra, nella fonte, è del Regno Unito."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES:
            continue
        named = [(name, rx) for name, rx in _CTRY if re.search(rx, text, re.I)]
        if len(named) != 1:
            continue
        name, rx = named[0]
        cited = [ev[i] for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "passage"]
        counts: dict = {}
        for v in [x for x in _claim_values(text) if max(x) >= 10]:
            counts[frozenset(v)] = counts.get(frozenset(v), 0) + 1
        for v, k in counts.items():
            if k < 2:
                continue
            ctxs = [_item_context(e.get("text", ""), m.start()) for e in cited for m in _source_hits(e.get("text", ""), set(v))]
            mine = sum(1 for x in ctxs if re.search(rx, x, re.I))
            others = [nm for x in ctxs for nm, r2 in _CTRY if nm != name and re.search(r2, x, re.I) and not re.search(rx, x, re.I)]
            if ctxs and mine < k and others:
                c["type"] = "to_verify"
                c["note"] = (f"La fonte attribuisce una delle cifre a {others[0]}, non a {name}. " + str(c.get("note", ""))).strip()
                n += 1
                break
    return n


_SECTORS = [(r"aeromobil|aerei\b|aeronautic|velivol", r"aircraft|airplane|aviation|aeronaut|plane|jet"),
            (r"veicoli blindati|blindat|carri armati", r"armou?red|tank"), (r"munizion", r"ammunition|munition|shell"),
            (r"\barmi\b|armament", r"\barms\b|weapon|armament|gun"), (r"ricambi", r"spare|parts"),
            (r"naval|navi\b|cantier", r"ship|naval|vessel|boat|minesweeper|craft"), (r"elettronic|radar", r"electronic|radio|radar"),
            (r"meccanica pesante|metalmeccanic|metallurgi|siderurg|acciai", r"steel|metal|engineering|machine"),
            (r"tessil", r"textile|cloth|uniform"), (r"chimic", r"chemical|explosive")]


def flag_unsourced_sectors(claims: list[dict], evidence: list[dict]) -> int:
    """Settori industriali nominati da un'affermazione («aeromobili, veicoli blindati, armi e munizioni») che nessuna fonte
    citata nomina: il settore è inventato o dedotto. «Da verificare» con l'elenco dei settori senza fonte."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES + ("hypothesis",):
            continue
        src = " ".join(ev[i].get("text", "") for i in c.get("evidence", []) if i in ev)
        missing = [re.search(rf"(?:{it})\w*", text, re.I).group(0) for it, en in _SECTORS
                   if re.search(it, text, re.I) and not re.search(en, src, re.I) and not re.search(it, src, re.I)]
        if missing:
            c["type"] = "to_verify"
            c["note"] = (f"Settori non nominati dalle fonti citate: {', '.join(missing)}. " + str(c.get("note", ""))).strip()
            n += 1
    return n


_AMOUNT_GAP = re.compile(r"ammontar|import|cifr|quant|valor|per anno|per paese|milion|miliard", re.I)


def gap_really_disproved(gap: str, quote: str, cited: list[dict]) -> bool:
    """Una lacuna si toglie solo se la citazione che la smentisce sta davvero nella fonte indicata e, per una lacuna sugli
    importi, contiene un importo. Nella prova MSA «le fonti non permettono di stabilire l'ammontare dei contratti per anno»
    era tolta citando un documento senza importi (nessun contratto in Germania)."""
    flat = lambda t: re.sub(r"\s+", " ", (t or "").lower()).strip()  # noqa: E731
    q = flat(quote).strip("«»\"'… .")
    if not cited or not q or not any(q[:80] in flat(e.get("text", "")) for e in cited):
        return False
    if _AMOUNT_GAP.search(gap) and not _MONEY_SENT.search(quote):
        return False
    return True



_ANAPHOR_C = re.compile(r"\b(?:the|these|those|both)\s+(?:(?:two|three|four|five|six|several|other)\s+)?countries\b(?!\s*\[)", re.I)
_NO_EARMARK = re.compile(r"without (?:any )?earmark|not (?:been )?earmarked|no earmarking|unallocated|not allocated|senza (?:alcuna )?destinazione", re.I)


def flag_country_referents(claims: list[dict], evidence: list[dict]) -> int:
    """Paesi che la fonte non nomina accanto alla cifra: «the three countries» sciolto in «Francia, Italia e Germania»
    (erano Grecia, Turchia e Iran), o un destinatario («in pratica alla Germania Ovest») dove la fonte dice «without any
    earmarking as to the ultimate recipient». L'affermazione diventa «da verificare»."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES + ("hypothesis",):
            continue
        named = [(nm, rx) for nm, rx in _CTRY if re.search(rx, text, re.I)]
        if not named:
            continue
        cited = [ev[i] for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "passage"]
        why = None
        for v in [x for x in _claim_values(text) if max(x) >= 10]:
            ctxs = [_item_context(e.get("text", ""), m.start()) for e in cited for m in _source_hits(e.get("text", ""), v)]
            # «These two countries»: i paesi possono stare nella frase prima («Both in France and Italy…»)
            wide = [figure_context(e.get("text", ""), m.start(), anaphora=True)[0] for e in cited for m in _source_hits(e.get("text", ""), v)]
            if not ctxs:
                continue
            if all(_ANAPHOR_C.search(x) for x in ctxs) and not any(re.search(rx, x, re.I) for x in wide for _, rx in named):
                why = "la fonte parla di «" + _ANAPHOR_C.search(ctxs[0]).group(0) + "» senza nominarli: i paesi dell'affermazione non sono nella fonte"
            elif any(_NO_EARMARK.search(x) for x in ctxs) and all(not re.search(rx, x, re.I) for x in ctxs for _, rx in named):
                why = "la fonte dice che la cifra non ha un destinatario stabilito"
            if why:
                break
        if why:
            c["type"] = "to_verify"
            c["note"] = (f"Paesi non sostenuti: {why}. " + str(c.get("note", ""))).strip()
            n += 1
    return n


_QUOTED = re.compile(r"[«\"“]([^»\"”]{3,40})[»\"”]")


def flag_quoted_terms(claims: list[dict], evidence: list[dict]) -> int:
    """Un termine della fonte citato tra virgolette («contingency») che le fonti citate non usano accanto al paese
    dell'affermazione: la «contingency» del Regno Unito attribuita alla Francia."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES:
            continue
        # Solo i termini inglesi della fonte («contingency», «Lisbon commitment», «pay-as-you-go»): una parola italiana tra
        # virgolette («regolari», «impegno di Lisbona») è una traduzione e non si cerca alla lettera nelle fonti inglesi.
        terms_q = [t.strip() for t in _QUOTED.findall(text) if _english_term(t)]
        if not terms_q:
            continue
        named = [(nm, rx) for nm, rx in _CTRY if re.search(rx, text, re.I)]
        cited = _plain(" \n".join(ev[i].get("text", "") for i in c.get("evidence", []) if i in ev))
        for t in terms_q:
            hits = [m.start() for m in re.finditer(re.escape(_plain(t)), cited)]
            if not hits:
                ok = False
            elif len(named) == 1:
                ok = any(re.search(named[0][1], figure_context(cited, h, anaphora=True)[0] + " " + _item_context(cited, h), re.I) for h in hits)
            else:
                ok = True
            if not ok:
                c["type"] = "to_verify"
                where = f" per {named[0][0]}" if len(named) == 1 and hits else ""
                c["note"] = (f"Il termine «{t}» non compare nelle fonti citate{where}. " + str(c.get("note", ""))).strip()
                n += 1
                break
    return n


def fix_acronyms(claims: list[dict], evidence: list[dict]) -> int:
    """Sigle scritte male rispetto alla fonte («USCONCEUR» per «USCINCEUR»): se la sigla non compare nelle fonti citate e
    una sigla delle fonti differisce di una o due lettere, si usa quella della fonte."""
    ev = {e["id"]: e for e in evidence}
    fixed = 0

    def close(a: str, b: str) -> bool:
        if a == b or abs(len(a) - len(b)) > 1:
            return False
        if len(a) == len(b):
            return sum(x != y for x, y in zip(a, b)) <= 2
        long, short = (a, b) if len(a) > len(b) else (b, a)
        return any(long[:i] + long[i + 1:] == short for i in range(len(long)))
    for c in claims:
        text = c.get("text", "")
        src = " ".join(ev[i].get("text", "") for i in c.get("evidence", []) if i in ev)
        if not src:
            continue
        known = set(re.findall(r"\b[A-Z]{5,12}\b", src))
        for acr in set(re.findall(r"\b[A-Z]{5,12}\b", text)) - known:
            cand = [k for k in known if close(acr, k)]
            if len(cand) == 1:
                text = re.sub(rf"\b{acr}\b", cand[0], text)
                c["note"] = (f"Sigla corretta sulla fonte ({acr} → {cand[0]}). " + str(c.get("note", ""))).strip()
                fixed += 1
        c["text"] = text
    return fixed


_SPECULATION = re.compile(r"\b(?:è plausibile che|è probabile che|è possibile che|presumibilmente|si può ipotizzare|potrebbe(?:ro)? essere stat|"
                          r"verosimilmente|con ogni probabilità)\b", re.I)


def drop_failed_speculation(claims: list[dict]) -> list[str]:
    """Congetture («è plausibile che una parte dei 38 milioni sia andata a imprese italiane») che il verificatore o i
    controlli hanno già declassato: non sono dati da verificare ma ipotesi senza appoggio, e si tolgono."""
    out, removed = [], []
    for c in claims:
        if c.get("type") == "to_verify" and _SPECULATION.search(c.get("text", "")):
            removed.append(c["text"][:120])
            continue
        out.append(c)
    claims[:] = out
    return removed


def verifier_contradicts_itself(reason: str, claim: str) -> bool:
    """Il verificatore scrive «la fonte dice X, non Y» quando l'affermazione dice già X e non Y («acquistati in Italia, non
    negli Stati Uniti» su una frase che dice «in Italia»): il giudizio non va applicato."""
    m = re.search(r"([\wÀ-ÿ' ]{3,60}),\s+non\s+((?:in |negli |nel |nella |nei |a |al |alla |per |di )?[\wÀ-ÿ' ]{3,40})", reason or "")
    if not m:
        return False
    x = " ".join(m.group(1).split()[-2:]).lower()
    y = " ".join(m.group(2).split()[:3]).lower()
    low = (claim or "").lower()
    return x in low and y not in low



_EN_WORDS = {"as", "you", "go", "of", "the", "and", "for", "to", "pay", "type", "program", "programme", "commitment", "contingency",
             "procurement", "offshore", "regular", "support", "defense", "defence", "aid", "plan", "agreement", "special"}


def _english_term(t: str) -> bool:
    words = re.findall(r"[a-zà-ù]+", _plain(t))
    return bool(words) and any(w in _EN_WORDS or re.search(r"(?:ment|tion|ency|ance|ship|ness|ing)$", w) for w in words) \
        and not any(w in ("di", "del", "della", "dei", "delle", "per", "il", "la", "le", "gli") for w in words)


def _plain(t: str) -> str:
    """Minuscole, senza virgolette né trattini (anche quelli tipografici): «pay‑as‑you‑go» = “pay as you go”."""
    t = re.sub(r"[\u2010-\u2015\-]", " ", (t or "").lower())
    t = re.sub(r"[«»\"“”‘’']", "", t)
    return re.sub(r"\s+", " ", t)


# Le grandezze di un titolo di tabella (spese, produzione, contratti…); «defense», «military» sono solo qualificazioni.
_TITLE_MEASURE = [(r"expenditure|spending|outlay", r"spes"),
                  (r"production|output", r"produzion"), (r"contract|procurement|purchase", r"contratt|acquist|commess|procurement"),
                  (r"deliver", r"consegn"), (r"\baid\b|assistance|grant", r"aiut|assistenz|sovvenzion"),
                  (r"requirement|request", r"fabbisogn|richiest"), (r"appropriation|authori[sz]ation", r"stanziament|autorizz"),
                  (r"import", r"importazion"), (r"export", r"esportazion"), (r"budget", r"bilanc")]


def flag_table_title_mismatch(claims: list[dict], evidence: list[dict]) -> int:
    """Cifre prese da una tabella e descritte come un'altra grandezza: «valori di produzione bellica del Regno Unito: 2 665,
    3 865…» dalla tabella «Defense Expenditures of NATO Countries». Se il titolo nomina grandezze riconoscibili e
    l'affermazione non ne nomina nessuna, diventa «da verificare»."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES:
            continue
        for v in [x for x in _claim_values(text) if max(x) >= 10][:4]:
            title = next((_table_title(ctx) for e in (ev[i] for i in c.get("evidence", []) if i in ev)
                          for m in _source_hits(e.get("text", ""), v) for ctx, tab in [figure_context(e.get("text", ""), m.start())]
                          if tab and _table_title(ctx)), "")
            wanted = [it for en, it in _TITLE_MEASURE if re.search(en, title, re.I)]
            if title and wanted and not all(re.search(it, text, re.I) for it in wanted):
                c["type"] = "to_verify"
                c["note"] = (f"Le cifre vengono dalla tabella «{title[:120]}»: l'affermazione le descrive come un'altra grandezza. "
                             + str(c.get("note", ""))).strip()
                n += 1
                break
    return n


_EN_DATE_RX = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(1[5-9]\d\d|20\d\d)\b")
_EN_MONTH = {m: i + 1 for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September",
                                             "October", "November", "December"])}


def flag_source_date_order(claims: list[dict], evidence: list[dict]) -> int:
    """«Il 27 luglio 1954 il Dipartimento, a seguito della politica del NSC, inviò istruzioni»: la frase non data la
    decisione, ma la fonte la data al 25 settembre 1954. Si cerca nelle fonti citate la sigla che segue «a seguito di»,
    «in linea con» (NSC, MSA…) e le date vicine: se sono tutte successive all'azione, è un anacronismo."""
    ev = {e["id"]: e for e in evidence}
    n = 0
    for c in claims:
        text = c.get("text", "")
        if c.get("type") not in _FACT_TYPES or c.get("type") == "to_verify":
            continue
        f = _FOLLOWS.search(text)
        if not f:
            continue
        acr = re.search(r"\b([A-Z]{2,6})\b", text[f.end():f.end() + 60])
        dates, year = [], None
        for m in _DATE_IT.finditer(text):
            year = int(m.group(3)) if m.group(3) else year
            if year:
                dates.append((year, _MONTHS_IT[m.group(2).lower()], int(m.group(1))))
        if not acr or len(dates) != 1:
            continue
        src = " ".join(ev[i].get("text", "") for i in c.get("evidence", []) if i in ev)
        near = []  # la prima data dopo ogni menzione della sigla («NSC 5433/1, approved September 25, 1954»)
        for m in re.finditer(rf"\b{acr.group(1)}\b", src):
            d = _EN_DATE_RX.search(src[m.end():m.end() + 150])
            if d:
                near.append((int(d.group(3)), _EN_MONTH[d.group(1)], int(d.group(2))))
        if near and all(x > dates[0] for x in near):
            c["type"] = "to_verify"
            c["note"] = (f"Ordine delle date incoerente: nelle fonti la decisione {acr.group(1)} è successiva all'azione datata nella frase. "
                         + str(c.get("note", ""))).strip()
            n += 1
    return n



def fix_program_names(claims: list[dict], evidence: list[dict]) -> int:
    """Nomi di programmi o leggi storpiati («Mutua Security Act») corretti sul nome più simile delle fonti
    («Mutual Security Act»)."""
    import difflib

    names = {re.sub(r"^(?:The|A|An)\s+", "", m.group(0)) for e in evidence if e.get("kind") == "passage"
             for m in _PHRASE.finditer(e.get("text", "")) if _PROGRAM.search(m.group(0))}
    if not names:
        return 0
    low = {n.lower(): n for n in names}
    fixed = 0
    for c in claims:
        t = c.get("text", "")
        for m in list(_PHRASE.finditer(t)):
            # «Il Mutua Security Act»: l'articolo a inizio frase non fa parte del nome
            ph = re.sub(r"^(?:(?:Il|Lo|La|Le|Gli|I|Un|Una|Del|Della|Dello|Nel|Nella|Al|Alla|Dal|Dalla|Sul|Sulla)\s+)+", "", m.group(0))
            if not _PROGRAM.search(ph) or ph.lower() in low or " " not in ph:
                continue
            best = difflib.get_close_matches(ph.lower(), list(low), n=1, cutoff=0.9)
            if best:
                t = t.replace(ph, low[best[0]])
                fixed += 1
        c["text"] = t
    return fixed
