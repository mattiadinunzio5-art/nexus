"""Aiuti AI controllati: revisione di un capitolo, traduzione della domanda, proposte estratte da un documento.

Regole comuni:
- l'AI non scrive testo al posto dell'utente: segnala, traduce o propone;
- ogni segnalazione o proposta deve citare alla lettera il testo da cui nasce: ciò che non si ritrova
  nel testo viene scartato (nessuna citazione inventata);
- senza AI configurata la revisione usa controlli locali e le altre funzioni lo dichiarano.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..agents import guard, llm
from ..core.config import Settings
from ..core.errors import ValidationFailedError
from ..models import DocumentChunk, Source, User
from ..models.graph import ENTITY_TYPES, RELATION_TYPES
from ..research.safety import UNTRUSTED_POLICY, wrap_untrusted
from ..studio.citations import CITE_RX
from . import activity, ai

SYSTEM = ("Sei un assistente di ricerca di NEXUS per studenti universitari. Rispondi SOLO con JSON valido, in italiano. "
          "Non inventare fatti, fonti, date o numeri. " + UNTRUSTED_POLICY)

_SENT = re.compile(r"[^.!?\n]+[.!?]?")
_STRONG = re.compile(r"\b(dimostra(?:no)?|prova(?:no)? che|certamente|sicuramente|senza dubbio|sempre|mai|tutti|nessuno|"
                     r"inevitabilmente|indiscutibil\w+|causato|ha causato|hanno causato)\b", re.IGNORECASE)
_NUM = re.compile(r"\d")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _client(db: Session, user: User, settings: Settings, light: bool = False) -> llm.LLMClient | None:
    try:
        return ai.client_for(db, user, settings, light=light)
    except llm.ProviderError:
        return None


# --- 1. Revisione di un capitolo ------------------------------------------------------------


def _local_review(body: str) -> list[dict]:
    issues = []
    for m in _SENT.finditer(body):
        s = m.group(0).strip()
        if len(s) < 25 or s.startswith("#") or CITE_RX.search(s):
            continue
        if _NUM.search(CITE_RX.sub("", s)):
            issues.append({"kind": "uncited", "quote": s, "comment": "Contiene un dato numerico senza citazione: indica la fonte con [@id]."})
        elif _STRONG.search(s):
            issues.append({"kind": "overclaim", "quote": s,
                           "comment": f"Formulazione forte («{_STRONG.search(s).group(0)}») senza citazione: va sostenuta da una fonte o attenuata."})
    return issues[:20]


def review_section(db: Session, user: User, settings: Settings, report_id: int, section_id: int) -> dict:
    from .studio import get_report

    r = get_report(db, user, report_id, "viewer")
    sec = next((s for s in r.sections if s.id == section_id), None)
    if sec is None:
        raise ValidationFailedError("Sezione inesistente.")
    body = sec.body or ""
    if len(body.strip()) < 40:
        raise ValidationFailedError("La sezione è troppo breve per una revisione: scrivi almeno qualche frase.")
    local = _local_review(body)
    client = _client(db, user, settings)
    if client is None:
        return {"mode": "local", "provider": "none", "issues": local,
                "note": "Controlli locali: frasi con numeri o affermazioni forti senza citazione. Per una revisione più completa attiva l'AI in Sistema."}
    ids = sorted({int(m.group(1)) for m in CITE_RX.finditer(body)})
    srcs = {s.id: s for s in db.scalars(select(Source).where(Source.id.in_(ids)))} if ids else {}
    from ..research.citations import format_citation

    cited = "\n".join(f"[@{i}] {format_citation(srcs[i])}" for i in ids if i in srcs) or "(nessuna fonte citata)"
    prompt = (
        "Rivedi questo capitolo di una tesi. NON riscriverlo. Segnala solo problemi concreti:\n"
        "- uncited: affermazione fattuale o numero senza citazione [@id];\n"
        "- overclaim: affermazione più forte di quanto una fonte possa sostenere (causalità, generalizzazioni);\n"
        "- inconsistency: contraddizioni interne al testo (date, cifre, nomi);\n"
        "- clarity: frase ambigua o poco chiara.\n"
        'Rispondi con {"issues": [{"kind": "...", "quote": "frase copiata ALLA LETTERA dal testo", "comment": "perché, in una frase"}]}, '
        "massimo 12 voci. Se non ci sono problemi, lista vuota.\n\n"
        f"Fonti citate nel capitolo:\n{cited}\n\n" + wrap_untrusted("T", sec.title, body[:14000])
    )
    try:
        res = client.complete(SYSTEM, prompt, 2500)
        data = guard.parse_json(res.text)
    except (llm.ProviderError, guard.ParseError) as exc:
        return {"mode": "local", "provider": "none", "issues": local, "note": f"AI non disponibile ({exc}): mostrati i controlli locali."}
    nb = _norm(body)
    issues, dropped = [], 0
    for it in (data.get("issues") or [])[:20]:
        if not isinstance(it, dict):
            continue
        q, kind = str(it.get("quote", "")).strip(), str(it.get("kind", ""))
        if kind not in ("uncited", "overclaim", "inconsistency", "clarity") or len(q) < 8 or _norm(q) not in nb:
            dropped += 1  # citazione non presente nel testo: scartata
            continue
        issues.append({"kind": kind, "quote": q, "comment": str(it.get("comment", ""))[:500]})
    seen = {_norm(i["quote"]) for i in issues}
    issues += [i for i in local if _norm(i["quote"]) not in seen]
    activity.record(db, user=user, actor="ai", action="studio.review", entity_type="report", entity_id=r.id,
                    summary=f"Revisione AI della sezione «{sec.title[:60]}» con {client.provider}")
    db.commit()
    note = "Segnalazioni dell'AI verificate sul testo (ogni frase citata esiste nel capitolo), più i controlli locali. Decidi tu cosa cambiare."
    if dropped:
        note += f" {dropped} segnalazioni scartate perché citavano frasi non presenti nel testo."
    return {"mode": "ai", "provider": client.provider, "model": client.model, "issues": issues[:25], "note": note}


# --- 2. Traduzione della domanda --------------------------------------------------------------


def translate_query(client: llm.LLMClient | None, q: str) -> list[str]:
    """La domanda in inglese (o in italiano se è in inglese), per cercare anche i documenti nell'altra lingua."""
    if client is None or not q.strip():
        return []
    try:
        res = client.complete(SYSTEM, 'Traduci questa ricerca: se è in italiano in inglese, se è in inglese in italiano. '
                                      'Usa i termini tecnici del settore. Rispondi con {"translations": ["..."]} (massimo 2 varianti brevi).\n'
                                      + wrap_untrusted("Q", "ricerca", q[:500]), 300)
        data = guard.parse_json(res.text)
    except Exception:  # noqa: BLE001 - la traduzione è un di più: qualunque errore non deve bloccare la risposta
        return []
    out = [str(t).strip()[:300] for t in (data.get("translations") or []) if str(t).strip()]
    return [t for t in out if _norm(t) != _norm(q)][:2]


def _event_conflicts(db: Session, user: User, events: list[dict]) -> int:
    """Segna gli eventi proposti che sembrano lo stesso fatto di un evento già in archivio ma con un anno diverso."""
    from ..core import library
    from ..models import HistoricalEvent

    if not events:
        return 0
    owners = library.visible_owner_ids(db, user)
    existing = db.execute(select(HistoricalEvent.title, HistoricalEvent.start_year).where(HistoricalEvent.owner_id.in_(owners)).limit(5000)).all()

    def words(t: str) -> set[str]:
        # Le parole generiche («crisi», «crash», «trattato»…) non bastano a dire che è lo stesso fatto.
        return {w for w in re.findall(r"\w+", _norm(t)) if len(w) > 3 and not w.isdigit()} - _GENERIC

    n = 0
    for ev in events:
        mine = words(ev["title"])
        for title, year in existing:
            other = words(title or "")
            shared = mine & other
            if (len(shared) >= 2 and len(shared) / len(mine | other) >= 0.6 and year is not None
                    and year != ev["start_year"]):
                ev["conflict"] = f"Simile a «{title}» ({year}) già in archivio: anno diverso, controlla la fonte."
                n += 1
                break
    return n


# --- 3. Proposte da un documento --------------------------------------------------------------

_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")
_MONTHS = ("gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre|"
           "january|february|march|april|may|june|july|august|september|october|november|december")
_FULL_DATE = re.compile(r"\b\d{1,2}(?:º|°)?\s+(?:" + _MONTHS + r")\s+(?:1[5-9]\d\d|20\d\d)\b|\b\d{1,2}[./]\d{1,2}[./](?:1[5-9]|20)\d\d\b", re.IGNORECASE)
EXTRACT_BATCH_CHARS = 4000
EXTRACT_MAX_CHARS = 20000
_GENERIC = {"crisi", "trattato", "accordo", "legge", "firma", "nascita", "inizio", "fine", "riforma", "piano", "programma",
            "decisione", "regolamento", "crash", "market", "stock", "della", "delle", "degli", "dello", "anno", "anni",
            "pubblicazione", "assemblea", "generale", "conferenza", "riunione", "governo", "politica", "economica"}


def _listy(text: str) -> bool:
    """Passaggio fatto soprattutto di voci brevi senza frasi (elenchi, riquadri di navigazione, indici).

    I segmenti salvati hanno le righe unite da spazi: oltre alle righe si guarda la densità di punti fermi
    (la prosa ne ha uno ogni 15–30 parole) e la quota di parole con l'iniziale maiuscola (alta nei titoli in fila)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 4:
        short = sum(1 for ln in lines if len(ln) < 70 and not ln.rstrip().endswith((".", ";", ":")))
        if short / len(lines) > 0.6:
            return True
    words = text.split()
    if len(words) < 25:
        return False
    stops = len(re.findall(r"[.!?;](?:\s|$)", text))
    caps = sum(1 for w in words if w[:1].isupper()) / len(words)
    return stops / len(words) < 1 / 45 and caps > 0.3


_DAY_MONTH = re.compile(r"\b\d{1,2}(?:º|°)?\s+(?:" + _MONTHS + r")\b", re.IGNORECASE)


def _chunk_score(text: str) -> float:
    if _listy(text):
        return -1.0
    # Anche le date senza anno («deciso il 13 settembre»): nei testi d'epoca l'anno è spesso detto prima.
    return (3 * len(_FULL_DATE.findall(text)) + 2 * len(_DAY_MONTH.findall(text)) + len(set(_YEAR.findall(text)))
            + min(len(text), 1200) / 1200)


def _pick_chunks(chunks: list, budget: int) -> list:
    """I passaggi migliori di ogni fascia del documento, entro il budget di caratteri, in ordine di lettura."""
    if sum(len(c.text) for c in chunks) <= budget:
        return [c for c in chunks if not _listy(c.text)] or list(chunks)
    bands = max(1, min(8, len(chunks) // 6))
    per_band = budget // bands
    picked = []
    for b in range(bands):
        band = chunks[b * len(chunks) // bands:(b + 1) * len(chunks) // bands]
        size = 0
        for c in sorted(band, key=lambda c: (-_chunk_score(c.text), c.ordinal)):
            if _chunk_score(c.text) <= 0 or size + len(c.text) > per_band:
                continue
            picked.append(c)
            size += len(c.text)
    return sorted(picked, key=lambda c: c.ordinal) or chunks[:max(1, budget // 1200)]


def _title_words(t: str) -> set[str]:
    return {w for w in re.findall(r"\w+", _norm(t)) if len(w) > 3 and not w.isdigit()}


def _same_event(a: dict, b: dict) -> bool:
    """Due proposte sullo stesso fatto: stessa frase di prova, o titoli molto simili con anni vicini."""
    if _norm(a["quote"]) == _norm(b["quote"]):
        return True
    wa, wb = _title_words(a["title"]), _title_words(b["title"])
    if not wa or not wb or abs(a["start_year"] - b["start_year"]) > 1:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.5 or (len(wa & wb - _GENERIC) >= 2)


def _year_supported(y: int, quote: str, chunk_text: str) -> bool:
    """L'anno proposto si legge nella citazione o accanto a essa nel passaggio (entro ~300 caratteri)."""
    if str(y) in quote:
        return True
    if _DAY_MONTH.search(quote) and str(y) in chunk_text:
        return True  # «il 13 settembre»: l'anno è detto altrove nello stesso passaggio
    i = _norm(chunk_text).find(_norm(quote))
    near = _norm(chunk_text)[max(0, i - 300): i + len(quote) + 300] if i >= 0 else ""
    return str(y) in near


_TRUNC = re.compile(r"\b(?:del|dal|nel|al|of|in)\s+\d{1,3}$", re.IGNORECASE)


def _reuse_existing_entities(db: Session, user: User, out: dict) -> int:
    """Entità proposte già presenti (nome o alias normalizzati): si usa il nome esistente anche nelle relazioni."""
    from ..discovery.kg import find_entity

    renamed: dict[str, str] = {}
    for en in out["entities"]:
        dup = find_entity(db, user, en["name"], en["entity_type"])
        if dup is not None:
            renamed[_norm(en["name"])] = dup.name
            en["existing_id"], en["name"] = dup.id, dup.name
    for r in out["relations"]:
        r["source"] = renamed.get(_norm(r["source"]), r["source"])
        r["target"] = renamed.get(_norm(r["target"]), r["target"])
    return len(renamed)


def _link_same_passage(out: dict) -> int:
    """Entità senza relazioni proposte → «involved_in» verso gli eventi proposti dallo stesso passaggio.

    Il legame è documentato dalla stessa frase di prova dell'entità; serve a non lasciare nodi isolati nel grafo.
    """
    def key(x: str) -> str:
        return _norm(x)

    connected = {key(r["source"]) for r in out["relations"]} | {key(r["target"]) for r in out["relations"]}
    added = 0
    for en in out["entities"]:
        if key(en["name"]) in connected:
            continue
        for ev in out["events"]:
            if ev["chunk_id"] == en["chunk_id"]:
                out["relations"].append({"source": en["name"], "target": ev["title"], "relation_type": "involved_in",
                                         "quote": en["quote"], "chunk_id": en["chunk_id"], "locator": en["locator"], "auto": True})
                connected.add(key(en["name"]))
                added += 1
                break
    return added


def extract_from_document(db: Session, user: User, settings: Settings, document_id: int) -> dict:
    from .documents import get_document

    doc = get_document(db, user, document_id)
    client = _client(db, user, settings, light=True)
    if client is None:
        raise ValidationFailedError("Le proposte dai documenti richiedono l'AI: attivala in Sistema (o chiedi all'amministratore l'AI condivisa).")
    chunks = list(db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == doc.id).order_by(DocumentChunk.ordinal)))
    if not chunks:
        raise ValidationFailedError("Il documento non contiene testo estratto.")
    # Si scelgono i passaggi più ricchi di fatti datati (date complete, anni, frasi vere), saltando elenchi e riquadri
    # di navigazione, fino a ~EXTRACT_MAX_CHARS caratteri divisi in parti da ~4.000: i fornitori gratuiti rifiutano
    # le richieste lunghe (HTTP 413). Nei documenti lunghi la scelta copre tutto il testo (non solo l'inizio): il
    # documento è diviso in fasce e da ogni fascia si prendono i passaggi migliori.
    picked = _pick_chunks(chunks, EXTRACT_MAX_CHARS)
    skipped_list = sum(1 for c in chunks if _listy(c.text))
    ev = {f"P{i}": c for i, c in enumerate(picked, start=1)}
    batches, cur, cur_size = [], [], 0
    for k, c in ev.items():
        if cur and cur_size + len(c.text) > EXTRACT_BATCH_CHARS:
            batches.append(cur)
            cur, cur_size = [], 0
        cur.append(k)
        cur_size += len(c.text)
    if cur:
        batches.append(cur)
    data: dict[str, list] = {"events": [], "entities": [], "relations": []}
    failures: list[str] = []
    for keys in batches:
        block = "\n".join(wrap_untrusted(k, ev[k].locator or f"segmento {ev[k].ordinal}", ev[k].text) for k in keys)
        prompt = (
            "Dai passaggi seguenti proponi elementi per l'archivio storico dell'utente. Solo ciò che i passaggi affermano esplicitamente.\n"
            '{"events": [{"title": "...", "start_year": 1973, "start_month": 9, "start_day": 13, "end_year": null, "countries": ["..."], "description": "una frase", "evidence": "P1", "quote": "frase copiata ALLA LETTERA"}],\n'
            ' "entities": [{"name": "...", "entity_type": "' + "|".join(t for t in ENTITY_TYPES if t != "event") + '", "evidence": "P2", "quote": "..."}],\n'
            ' "relations": [{"source": "nome entità o titolo evento", "target": "...", "relation_type": "' + "|".join(RELATION_TYPES) + '", "evidence": "P3", "quote": "..."}]}\n'
            "Massimo 4 eventi, 6 entità, 4 relazioni. Titoli in italiano. Citazioni brevi (una frase). "
            "Un evento è un fatto con data che il passaggio DESCRIVE in una frase (chi fece che cosa): non usare voci di "
            "elenchi, indici, riquadri di navigazione o titoli di altre voci. Il titolo nomina il fatto e chi lo compie "
            "(es. «Riallineamento della lira nello SME», non «Firma a Lussemburgo»). L'anno deve comparire nella frase "
            "citata o subito accanto; mese e giorno solo se il passaggio li indica, altrimenti null. Non proporre due "
            "volte lo stesso fatto. "
            "Nelle relazioni usa esattamente i nomi delle entità e i titoli degli eventi che proponi, e collega ogni entità "
            "ad almeno un altro elemento quando il passaggio lo permette.\n\n" + block
        )
        part = None
        for _ in range(2):  # una risposta con JSON incompleto si richiede una volta
            try:
                part = guard.parse_json(client.complete(SYSTEM, prompt, 3500).text)
                break
            except guard.ParseError as exc:
                part, err = None, str(exc)
            except llm.ProviderError as exc:
                part, err = None, str(exc)
                break
        if part is None:
            failures.append(err)
            continue
        for key in data:
            data[key] += [x for x in (part.get(key) or []) if isinstance(x, dict)]
    if len(failures) == len(batches):
        raise ValidationFailedError(f"Proposte AI non disponibili: {failures[0]}")

    def anchor(it: dict) -> DocumentChunk | None:
        c = ev.get(str(it.get("evidence", "")))
        q = str(it.get("quote", "")).strip()
        return c if c is not None and len(q) >= 8 and _norm(q) in _norm(c.text) else None

    out: dict[str, list] = {"events": [], "entities": [], "relations": []}
    dropped = weak = wrong_year = dup_events = 0
    for it in (data.get("events") or [])[:24]:
        c = anchor(it) if isinstance(it, dict) else None
        try:
            y = int(it.get("start_year")) if c else None
            ye = int(it["end_year"]) if c and it.get("end_year") not in (None, "") else None
        except (TypeError, ValueError):
            y = None
        title = re.sub(r"\s+", " ", str(it.get("title", "") if isinstance(it, dict) else "")).strip()[:300]
        if c is None or y is None or not (-3000 <= y <= 2100) or (ye is not None and ye < y):
            dropped += 1
            continue
        if len(title.split()) < 3 or _TRUNC.search(title):
            weak += 1
            continue
        if not _year_supported(y, str(it["quote"]), c.text) or (ye is not None and not _year_supported(ye, str(it["quote"]), c.text)):
            wrong_year += 1
            continue
        try:
            m = int(it["start_month"]) if it.get("start_month") not in (None, "") else None
            d = int(it["start_day"]) if m and it.get("start_day") not in (None, "") else None
        except (TypeError, ValueError):
            m = d = None
        m = m if m and 1 <= m <= 12 else None
        d = d if m and d and 1 <= d <= 31 else None
        cand = {"title": title, "start_year": y, "start_month": m, "start_day": d, "end_year": ye,
                "countries": [str(x)[:120] for x in (it.get("countries") or [])][:10],
                "description": str(it.get("description", ""))[:1000], "quote": str(it["quote"]).strip(),
                "chunk_id": c.id, "locator": c.locator}
        if any(_same_event(cand, o) for o in out["events"]):
            dup_events += 1
            continue
        out["events"].append(cand)
    for it in (data.get("entities") or [])[:18]:
        c = anchor(it) if isinstance(it, dict) else None
        if c is None or it.get("entity_type") not in ENTITY_TYPES or it.get("entity_type") == "event" or not str(it.get("name", "")).strip():
            dropped += 1
            continue
        out["entities"].append({"name": str(it["name"]).strip()[:200], "entity_type": it["entity_type"], "quote": str(it["quote"]).strip(),
                                "chunk_id": c.id, "locator": c.locator})
    for it in (data.get("relations") or [])[:12]:
        c = anchor(it) if isinstance(it, dict) else None
        if c is None or it.get("relation_type") not in RELATION_TYPES or not it.get("source") or not it.get("target"):
            dropped += 1
            continue
        out["relations"].append({"source": str(it["source"])[:200], "target": str(it["target"])[:200], "relation_type": it["relation_type"],
                                 "quote": str(it["quote"]).strip(), "chunk_id": c.id, "locator": c.locator})
    reused = _reuse_existing_entities(db, user, out)
    linked = _link_same_passage(out)
    conflicts = _event_conflicts(db, user, out["events"])
    activity.record(db, user=user, actor="ai", action="documents.extract", entity_type="document", entity_id=doc.id,
                    summary=f"Proposte AI da «{doc.title[:60]}»: {len(out['events'])} eventi, {len(out['entities'])} entità, {len(out['relations'])} relazioni")
    db.commit()
    note = ("Proposte dell'AI, ciascuna con il passaggio che la sostiene: nulla è salvato finché non lo aggiungi tu. "
            "Gli eventi aggiunti restano «da verificare».")
    if dropped:
        note += f" {dropped} proposte scartate perché il passaggio citato non si ritrova nel documento o i dati non erano validi."
    if wrong_year:
        note += f" {wrong_year} eventi scartati perché l'anno proposto non compare nella frase citata né accanto."
    if weak:
        note += f" {weak} eventi scartati perché il titolo era troppo generico o troncato."
    if dup_events:
        note += f" {dup_events} doppioni dello stesso fatto riuniti."
    unread = len(chunks) - len(picked) - skipped_list
    if unread > 0:
        note += (f" Documento lungo: letti {len(picked)} passaggi su {len(chunks)}, scelti in tutto il testo tra quelli con più "
                 f"date; {skipped_list} passaggi erano elenchi o indici e sono stati saltati.")
    if reused:
        note += (f" {reused} entità esistono già nel grafo (stesso nome o alias): sono indicate con il nome già in uso, così le "
                 "relazioni si collegano a quelle invece di creare doppioni.")
    if linked:
        note += (f" {linked} relazioni «coinvolto in» sono state aggiunte da NEXUS tra entità ed eventi citati nello stesso passaggio "
                 "(stessa frase di prova), per non lasciare entità isolate nel grafo.")
    if conflicts:
        note += (f" {conflicts} eventi proposti sono in conflitto con eventi già in archivio (stesso fatto, anno diverso): "
                 "sono segnati e non vanno aggiunti senza controllare la fonte.")
    if failures:
        note += f" {len(failures)} parti del documento su {len(batches)} non sono state lette dall'AI ({failures[0][:120]})."
    return {"provider": client.provider, "model": client.model, "document_id": doc.id, **out, "note": note}


def apply_proposals(db: Session, user: User, document_id: int, out: dict) -> dict:
    """Aggiunge in blocco le proposte già controllate da NEXUS (citazione ritrovata, anno nella frase, doppioni riuniti).

    Gli eventi entrano «da verificare», collegati alla scheda del documento e al suo progetto; le entità già presenti
    non vengono ricreate; le relazioni usano i nomi delle entità e degli eventi appena aggiunti o esistenti."""
    from ..api.schemas_history import EntityIn, EventIn, RelationIn
    from ..discovery.kg import event_entity, find_entity
    from . import graph, history, project_scope
    from .documents import get_document

    doc = get_document(db, user, document_id)
    ids: dict[str, int] = {}
    added = {"events": 0, "entities": 0, "relations": 0}
    errors: list[str] = []
    for ev in out.get("events", []):
        if ev.get("conflict"):
            errors.append(f"evento «{ev['title']}» non aggiunto: {ev['conflict']}")
            continue
        try:
            e = history.create_event(db, user, EventIn(
                title=ev["title"], start_year=ev["start_year"], start_month=ev.get("start_month"), start_day=ev.get("start_day"),
                end_year=ev.get("end_year"), countries=ev.get("countries", []), description=ev.get("description", ""),
                reliability="unverified",
                reliability_note=f"Proposto dall'AI dal documento «{doc.title}»{', ' + ev['locator'] if ev.get('locator') else ''}: «{ev['quote']}»"[:2000]))
            if doc.source_id:
                history.link_source(db, user, e.id, doc.source_id, ev.get("locator") or "", "")
            if doc.project_id:
                project_scope.add(db, user, doc.project_id, "event", e.id)
            ent = event_entity(db, e.id)
            if ent is not None:
                ids[_norm(ev["title"])] = ent.id
            added["events"] += 1
        except Exception as exc:  # noqa: BLE001 - una voce non valida non ferma le altre
            db.rollback()
            errors.append(f"evento «{ev.get('title', '')}»: {exc}")
    for en in out.get("entities", []):
        try:
            if en.get("existing_id"):
                ids[_norm(en["name"])] = en["existing_id"]
                continue
            x = graph.create_entity(db, user, EntityIn(name=en["name"], entity_type=en["entity_type"], document_id=doc.id,
                                                       description=f"Dal documento «{doc.title}»: «{en['quote']}»"[:10000]))
            ids[_norm(en["name"])] = x.id
            if doc.project_id:
                project_scope.add(db, user, doc.project_id, "entity", x.id)
            added["entities"] += 1
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            dup = find_entity(db, user, en.get("name", ""), en.get("entity_type"))
            if dup is not None:
                ids[_norm(en["name"])] = dup.id
            else:
                errors.append(f"entità «{en.get('name', '')}»: {exc}")
    for r in out.get("relations", []):
        a = ids.get(_norm(r["source"])) or getattr(find_entity(db, user, r["source"]), "id", None)
        b = ids.get(_norm(r["target"])) or getattr(find_entity(db, user, r["target"]), "id", None)
        if not a or not b or a == b:
            errors.append(f"relazione «{r['source']} → {r['target']}»: entità non trovate")
            continue
        try:
            rel = graph.create_relation(db, user, RelationIn(
                source_entity_id=a, target_entity_id=b, relation_type=r["relation_type"],
                provenance="sourced" if doc.source_id else "ai_hypothesis", source_id=doc.source_id, chunk_id=r.get("chunk_id"),
                evidence_note=f"«{r['quote']}»{' — ' + r['locator'] if r.get('locator') else ''}"[:2000]))
            if doc.project_id:
                project_scope.add(db, user, doc.project_id, "relation", rel.id)
            added["relations"] += 1
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            errors.append(f"relazione «{r['source']} → {r['target']}»: {exc}")
    db.commit()
    return {"added": added, "skipped": errors[:30]}
