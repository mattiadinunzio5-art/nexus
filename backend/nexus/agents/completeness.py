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
