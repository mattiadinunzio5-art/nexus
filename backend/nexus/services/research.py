"""Ricerca nell'archivio e risposte con citazioni."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api.schemas_research import AskOut, Claim, RetrievalHit, RetrievalOut
from ..core.config import Settings
from ..core.errors import ValidationFailedError
from ..models import Document, DocumentChunk, Source, User
from ..research import index
from ..research.answer import Passage, citation_of, concept_hits, coverage, extract_claims, sentence_support, support_level
from ..research.citations import format_citation


def _rss_mb() -> float | None:
    """Memoria attualmente usata dal processo (Linux); None se non misurabile."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        return None
    return None


def _semantic(db: Session, user: User, settings: Settings, q: str, limit: int) -> tuple[list, str]:
    rss = _rss_mb()
    mem_limit = settings.semantic_memory_limit_mb or (330 if settings.env == "production" else 0)
    if mem_limit and rss is not None and rss > mem_limit and not index.semantic_index.has(user.id):
        # Sul server con poca memoria costruire un nuovo indice potrebbe farlo cadere: si usa solo la ricerca testuale.
        return [], "non usata (memoria del server limitata: risultati dalla sola ricerca testuale)"

    if settings.embeddings == "sentence-transformers":
        try:
            emb = index.NeuralEmbedder(settings.embedding_model)
            res = index.neural_search(db, user.id, emb, q, limit)
            if res:
                return res, f"sentence-transformers ({settings.embedding_model})"
        except RuntimeError:
            pass
    return index.semantic_index.search_lsa(db, user.id, q, limit), "LSA (TF-IDF + SVD, scikit-learn)"


def retrieve(
    db: Session, user: User, settings: Settings, q: str, mode: str = "hybrid", limit: int = 10, document_ids: list[int] | None = None
) -> tuple[list[Passage], str]:
    from ..core import library

    pool = max(limit * 4, 30)
    engine = "nessuno"
    rankings = []
    owners = library.visible_owner_ids(db, user)
    if mode in ("hybrid", "text"):
        # Documenti propri e della Biblioteca: si fondono le classifiche dei due archivi.
        text_rank = []
        for o in owners:
            text_rank += index.text_search(db, o, q, pool, document_ids)
        rankings.append(sorted(text_rank, key=lambda x: -x[1])[:pool])
    if mode in ("hybrid", "semantic"):
        # Solo l'archivio dell'utente: l'indice semantico in memoria sulla Biblioteca (decine di migliaia di passaggi)
        # supererebbe la memoria del server gratuito. Per la Biblioteca vale la ricerca testuale.
        sem, engine = _semantic(db, user, settings, q, pool)
        if document_ids:
            allowed = set(
                db.scalars(select(DocumentChunk.id).where(DocumentChunk.document_id.in_(document_ids), DocumentChunk.owner_id.in_(owners)))
            )
            sem = [x for x in sem if x[0] in allowed]
        rankings.append(sem)
    fused = index.rrf(rankings)[:limit] if mode == "hybrid" else (rankings[0][:limit] if rankings else [])
    if not fused:
        return [], engine
    ids = [cid for cid, _ in fused]
    rows = db.execute(
        select(DocumentChunk, Document, Source)
        .join(Document, Document.id == DocumentChunk.document_id)
        .outerjoin(Source, Source.id == Document.source_id)
        .where(DocumentChunk.id.in_(ids), DocumentChunk.owner_id.in_(owners))
    ).all()
    by_id = {c.id: (c, d, s) for c, d, s in rows}
    passages = []
    for cid, score in fused:
        if cid not in by_id:
            continue
        c, d, s = by_id[cid]
        label = format_citation(s) if s else f"{d.title}" + (f" — {d.author}" if d.author else "") + " [documento senza scheda bibliografica]"
        passages.append(Passage(c.id, d.id, d.title, c.page, c.locator, c.text, round(score, 4), c.injection_flag, label))
    return passages, engine


_TABLE_REF = re.compile(r"\b(Table|Tabella|Tab\.|Figure|Figura|Fig\.|Tableau|Tabelle|Abbildung)\s+(\d{1,3}[A-Za-z]?)\b")


def expand_tables(db: Session, user: User, passages: list[Passage], max_extra: int = 3) -> list[Passage]:
    """Aggiunge i passaggi con le tabelle (o figure) citate dai passaggi trovati.

    Un testo come «Table 2 lists recipient nations…» rimanda ai dati di una tabella che di solito sta in un altro
    passaggio, povero di parole della domanda e quindi escluso dalla ricerca. Qui si cerca, nello stesso documento,
    il passaggio con la didascalia («Table 2.») e lo si aggiunge in coda, con punteggio più basso.
    """
    from ..core import library

    if not passages:
        return passages
    owners = library.visible_owner_ids(db, user)
    have = {p.chunk_id for p in passages}
    ordinals = dict(db.execute(select(DocumentChunk.id, DocumentChunk.ordinal).where(DocumentChunk.id.in_(list(have)))).all())
    wanted: list[tuple[int, str, int]] = []
    for p in passages:
        for m in _TABLE_REF.finditer(p.text or ""):
            key = (p.document_id, f"{m.group(1)} {m.group(2)}.", ordinals.get(p.chunk_id, 0))
            if key[:2] not in [w[:2] for w in wanted]:
                wanted.append(key)
    extra: list[Passage] = []
    low = min((p.score for p in passages), default=0.0)
    for doc_id, caption, near in wanted:
        if len(extra) >= max_extra:
            break
        rows = db.execute(
            select(DocumentChunk, Document, Source)
            .join(Document, Document.id == DocumentChunk.document_id)
            .outerjoin(Source, Source.id == Document.source_id)
            .where(DocumentChunk.document_id == doc_id, DocumentChunk.owner_id.in_(owners), DocumentChunk.text.contains(caption))
            .limit(20)
        ).all()
        # La didascalia compare anche nell'elenco delle tabelle a inizio documento: si sceglie quella più vicina
        # al passaggio che la cita (a parità, quella che viene dopo).
        rows = [r for r in rows if r[0].id not in have]
        if not rows:
            continue
        c, d, s = min(rows, key=lambda r: (abs(r[0].ordinal - near), r[0].ordinal < near))
        have.add(c.id)
        label = format_citation(s) if s else f"{d.title}" + (f" — {d.author}" if d.author else "") + " [documento senza scheda bibliografica]"
        extra.append(Passage(c.id, d.id, d.title, c.page, c.locator, c.text, round(low * 0.9, 4), c.injection_flag, label))
    return passages + extra


_NUMTOK = re.compile(r"(?<![\w.])\d[\d.,]*(?![\w])")


MAX_ROW_SCAN = 300  # passaggi letti al massimo per cercare righe di tabella

_ROW = re.compile(r"([A-ZÀ-Ý][\w'’.*-]*(?:\s+(?:[a-zà-ÿ'’]{1,4}\s+)?[A-ZÀ-Ýa-zà-ÿ][\w'’.*-]*){0,3})\*?((?:\s+[-–]?\d[\d.,]*%?){2,12})")


# Righe con una sola cifra («Italy 1,508.8»): valgono solo in una tabella, cioè con una didascalia o tante righe così.
_ROW1 = re.compile(r"(?<![\w.,])([A-ZÀ-Ý][\w'’.*/-]*(?:\s+(?:[a-zà-ÿ'’]{1,4}\s+)?[A-ZÀ-Ý][\w'’.*/-]*){0,3})\*?\s+([-–]?\d[\d.,]*%?)(?![\d\w])")
_CAPTION = re.compile(r"\b(?:Table|Tabella|Tab\.)\s+\d+[.:]\s+", re.I)


def _row_lines(text: str) -> list[str]:
    """Righe di tabella: un'etichetta seguita da almeno due numeri (es. «Italia* 594 405 205 1 204»), oppure da un solo
    numero quando il testo è una tabella («Table 2. … Austria 677.8 … Italy 1,508.8»: prova Marshall, 27/12).

    Nei segmenti le righe sono unite da spazi: le righe si riconoscono dal modello «nome + numeri», non dagli a capo."""
    out = [ln for ln in (text or "").splitlines() if len(_NUMTOK.findall(ln)) >= 2 and len(ln) <= 240]
    out += [m.group(0).strip() for m in _ROW.finditer(text or "")]
    singles = [m.group(0).strip() for m in _ROW1.finditer(text or "")]
    if len(singles) >= 4 and (_CAPTION.search(text or "") or len(singles) >= 8):
        out += singles
    return list(dict.fromkeys(out))


def table_row_claims(query: str, passages: list[Passage], max_claims: int = 3) -> list[dict]:
    """Affermazioni dalle righe di tabella che nominano un concetto della domanda, con la didascalia della tabella
    («Table 2. European Recovery Program Recipients … (in current $ millions): Italy 1,508.8»). Le frasi estratte non le
    trovano: una tabella non ha frasi, e la riga da sola non nomina il tema (che sta nella didascalia o nel titolo)."""
    from ..research.answer import concepts, coverage, support_level
    from ..research.text import stem, terms

    cs = concepts(query)
    n = len(cs)
    if not n:
        return []
    need = 0.5 if n <= 1 else max(0.5, 2 / n)
    out, seen = [], set()
    for p in passages:
        text = p.text or ""
        cap = _CAPTION.search(text)
        if cap is None:
            continue
        # La didascalia: dal «Table N.» fino alla parentesi con l'unità («(in current $ millions)»), se c'è, altrimenti
        # fino alla prima riga della tabella. Le date della didascalia («April 3, 1948») non sono righe.
        close = text.find(")", cap.start(), cap.start() + 260)
        rows_all = [(text.find(r, cap.start()), r) for r in _row_lines(text[cap.start():]) if not _CAPTION.match(r)]
        if close > 0:
            end = close + 1
        else:
            end = min((x for x, _ in rows_all if x > cap.end()), default=cap.start() + 200)
        rows = [r for x, r in rows_all if x >= end]
        caption = re.sub(r"\s+", " ", text[cap.start():end]).strip()[:240]
        for r in rows:
            words = {stem(w) for w in terms(r)}
            if not any(f in words or any(w.startswith(f) for w in words if len(f) >= 5) for _, fs in cs for f in fs):
                continue  # la riga non nomina niente della domanda
            claim = f"{caption.rstrip(' :.')}: {r}"
            cov = coverage(query, f"{claim} {p.document_title}")
            if cov < need or claim.lower() in seen:
                continue
            seen.add(claim.lower())
            out.append({"type": "documented_fact", "text": claim, "support": support_level(cov), "coverage": round(cov, 2),
                        "evidence": [p.chunk_id], "citations": [citation_of(p)],
                        "note": "Riga di tabella con la sua didascalia: valore come scritto nel documento."})
            if len(out) >= max_claims:
                return out
    return out


def expand_rows(db: Session, user: User, q: str, passages: list[Passage], document_ids: list[int] | None = None,
                max_extra: int = 3) -> list[Passage]:
    """Aggiunge i passaggi con righe di tabella che nominano i termini della domanda.

    La ricerca a parole premia i passaggi discorsivi: una tabella («Italia* 594 405 205 1 204») ha pochissime parole
    e resta fuori, e così nascono i falsi «dato mancante». Qui si leggono i passaggi dei documenti interessati (quelli
    indicati o quelli già trovati) e si aggiungono quelli in cui una riga con numeri contiene un concetto della domanda.
    """
    from ..core import library
    from ..research.answer import concepts
    from ..research.text import stem, terms

    docs = list(dict.fromkeys(document_ids or [p.document_id for p in passages]))[:20]
    if not docs:
        return passages
    owners = library.visible_owner_ids(db, user)
    forms = [f for _, fs in concepts(q) for f in fs if len(f) >= 4]
    if not forms:
        return passages
    have = {p.chunk_id for p in passages}
    from sqlalchemy import or_

    # Il database filtra i passaggi che contengono almeno un concetto della domanda: in memoria arrivano solo id e testo
    # di pochi passaggi (sul server gratuito caricare migliaia di passaggi interi faceva cadere la ricerca).
    # I concetti che stanno nel titolo del documento («Marshall Plan» nel rapporto CRS) sono in quasi ogni riga, note e
    # bibliografia comprese: non distinguono la riga che risponde. Contano i concetti che il titolo non ha («Italia»).
    titles = dict(db.execute(select(Document.id, Document.title).where(Document.id.in_(docs))).all())

    def title_forms(doc_id: int) -> set[str]:
        words = {stem(w) for w in terms(titles.get(doc_id) or "")} | set(terms(titles.get(doc_id) or ""))
        return {f for f in forms if f in words or any(w.startswith(f) for w in words if len(f) >= 5)}

    # Il filtro del database usa prima le parole distintive: con «marshall» e «plan» quasi tutti i passaggi dei
    # documenti del progetto passavano il filtro, il limite di MAX_ROW_SCAN li tagliava e la tabella 2 restava fuori
    # (prova Marshall in produzione, 27/12: circa 700 passaggi).
    in_titles = set().union(*(title_forms(d) for d in docs)) if docs else set()
    distinctive = [f for f in dict.fromkeys(forms) if f not in in_titles] or list(dict.fromkeys(forms))
    cand = db.execute(
        select(DocumentChunk.id, DocumentChunk.text, DocumentChunk.ordinal, DocumentChunk.document_id)
        .where(DocumentChunk.document_id.in_(docs), DocumentChunk.owner_id.in_(owners),
               or_(*[DocumentChunk.text.ilike(f"%{f}%") for f in distinctive[:12]]))
        .order_by(DocumentChunk.document_id, DocumentChunk.ordinal)
        .limit(MAX_ROW_SCAN)
    ).all()
    tf_cache: dict[int, set[str]] = {}
    scored = []
    for cid, ctext, ordinal, doc_id in cand:
        if cid in have:
            continue
        if doc_id not in tf_cache:
            tf_cache[doc_id] = title_forms(doc_id)
        common = tf_cache[doc_id] if tf_cache[doc_id] != set(forms) else set()
        best = 0.0
        for ln in _row_lines(ctext):
            words = {stem(w) for w in terms(ln)}
            hit = sum(1 for f in set(forms) - common if f in words or any(w.startswith(f) for w in words if len(f) >= 5))
            best = max(best, hit)
        if best:
            if _CAPTION.search(ctext):
                best += 0.5  # una tabella con didascalia prima di una nota a piè di pagina con gli stessi termini
            scored.append((best, ordinal, cid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    low = min((p.score for p in passages), default=0.0)
    extra = []
    top = [cid for _, _, cid in scored[:max_extra]]
    rows = {c.id: (c, d, s) for c, d, s in db.execute(
        select(DocumentChunk, Document, Source).join(Document, Document.id == DocumentChunk.document_id)
        .outerjoin(Source, Source.id == Document.source_id).where(DocumentChunk.id.in_(top or [-1]))).all()}
    for cid in top:
        c, d, s = rows[cid]
        label = format_citation(s) if s else f"{d.title}" + (f" — {d.author}" if d.author else "") + " [documento senza scheda bibliografica]"
        extra.append(Passage(c.id, d.id, d.title, c.page, c.locator, c.text, round(low * 0.85, 4), c.injection_flag, label))
    return passages + extra


def to_hit(q: str, p: Passage, top: float | None = None) -> RetrievalHit:
    found, missing = concept_hits(q, p.text)
    sup, best = sentence_support(q, p.text)
    return RetrievalHit(
        chunk_id=p.chunk_id, document_id=p.document_id, document_title=p.document_title, page=p.page, locator=p.locator,
        text=p.text, score=p.score, relevance=round(p.score / top, 3) if top else 0.0, coverage=round(coverage(q, p.text), 2),
        support=support_level(sup), matched_terms=found, missing_terms=missing, best_sentence=best,
        citation=citation_of(p), injection_flag=p.injection_flag, source_label=p.source_label,
    )


def hits(q: str, passages: list[Passage]) -> list[RetrievalHit]:
    top = max((p.score for p in passages), default=0.0)
    return [to_hit(q, p, top) for p in passages]


def answer_status(claims: list[Claim]) -> str:
    sup = [c.support for c in claims if c.type != "missing"]
    if "strong" in sup:
        return "supported"
    return "partial" if any(s in ("partial", "weak") for s in sup) else "unsupported"


def search(db: Session, user: User, settings: Settings, q: str, mode: str, limit: int) -> RetrievalOut:
    passages, engine = retrieve(db, user, settings, q, mode, limit)
    return RetrievalOut(query=q, mode=mode, semantic_engine=engine if mode != "text" else "—", hits=hits(q, passages))


LOCAL_DISCLAIMER = (
    "Modalità locale: nessun modello AI è stato usato. Le affermazioni sono frasi estratte alla lettera dai "
    "documenti, con la loro collocazione. Interpretazioni, ipotesi e stime non vengono generate."
)


AI_DISCLAIMER = (
    "Risposta generata da un modello AI a partire SOLO dai passaggi recuperati. Ogni affermazione è stata controllata: "
    "quelle presentate come fatti senza evidenze adeguate sono state declassate. Verifica sempre le fonti citate."
)


def series_context(db: Session, user: User, project_id: int, question: str, max_series: int = 4) -> list[dict]:
    """Le serie del progetto lette nella finestra della domanda (anni nominati ± 1): valori veri, non medie."""
    from ..agents.workflow import WINDOW_VALUES, fmt_num, question_window
    from ..models import Series
    from . import project_scope

    from ..research.answer import concepts
    from ..research.text import stem, terms

    window = question_window(question)
    # Solo le serie di cui la domanda parla («PIL», «prezzi», «Italia»…): alla domanda «Quanto ricevette l'Italia dal
    # Piano Marshall?» le serie del PIL pro capite del progetto, dall'anno 1 al 2022, non rispondono (prova del 27/12).
    forms = {f for _, fs in concepts(question) for f in fs if len(f) >= 3}
    _CONTEXT = {"gdp", "pil", "price", "prezz", "inflation", "inflazion", "rate", "tass", "unemploy", "disoccup",
                "population", "popolazion", "export", "import", "debt", "debit", "wage", "salar", "production", "produzion"}

    def about(series) -> bool:
        words = {stem(w) for w in terms(f"{series.name} {series.category or ''} {series.unit or ''}")} | set(terms(series.name))
        hit = {f for f in forms if f in words or any(w.startswith(f) for w in words if len(f) >= 4)}
        # Un paese in comune non basta (la serie del PIL dell'Italia non dice quanto l'Italia ricevette): serve il
        # fenomeno misurato, oppure una finestra di anni nella domanda insieme al paese.
        return bool(hit & _CONTEXT or any(f.startswith(tuple(_CONTEXT)) for f in hit) or (window and hit))

    out = []
    for s in db.scalars(select(Series).where(project_scope.scope_filter(db, user, Series, "series", project_id)).limit(max_series)):
        if not about(s):
            continue
        vals = [(o.date, o.value) for o in s.observations if o.value is not None
                and (window is None or (o.date[:4].isdigit() and window[0] <= int(o.date[:4]) <= window[1]))]
        if not vals:
            continue
        step = max(1, -(-len(vals) // WINDOW_VALUES))
        shown = vals[::step] + ([vals[-1]] if (len(vals) - 1) % step else [])
        cut = 7 if s.frequency in ("M", "W", "D", "Q") else 4
        span = f"{window[0]}–{window[1]}" if window else f"{vals[0][0][:4]}–{vals[-1][0][:4]}"
        hi = max(vals, key=lambda x: x[1])
        lo = min(vals, key=lambda x: x[1])
        (d0, v0), (d1, v1) = vals[0], vals[-1]
        change = f"; variazione dal primo all'ultimo valore ({d0[:cut]} → {d1[:cut]}): {fmt_num(v1 - v0)}"
        if v0:
            change += f" ({(v1 / v0 - 1) * 100:+.1f}%)"
        text = (f"Serie «{s.name}» ({s.unit or 'unità n.d.'}), valori {span}: "
                + ", ".join(f"{d[:cut]}: {fmt_num(v)}" for d, v in shown)
                + f". Massimo {fmt_num(hi[1])} ({hi[0][:cut]}), minimo {fmt_num(lo[1])} ({lo[0][:cut]}){change}."
                + " Calcoli di NEXUS sui dati della serie.")
        out.append({"label": f"Serie: {s.name} — {s.source_label}", "text": text})
    return out


def ask(db: Session, user: User, settings: Settings, question: str, document_ids: list[int] | None, limit: int, use_ai: bool = False,
        project_id: int | None = None) -> AskOut:
    series_ctx: list[dict] = []
    if project_id is not None:
        from . import project_scope

        if not document_ids:
            document_ids = list(db.scalars(project_scope.item_ids(db, user, project_id, "document"))) or [-1]
        series_ctx = series_context(db, user, project_id, question)
    if use_ai:
        from . import ai, assist

        from ..agents import llm

        try:
            client = ai.client_for(db, user, settings)
        except llm.ProviderError:
            client = None
        # La domanda tradotta dall'AI si aggiunge alla ricerca: trova i passaggi scritti nell'altra lingua.
        try:
            light = ai.client_for(db, user, settings, light=True)
        except llm.ProviderError:
            light = client
        extra = assist.translate_query(light, question)
        passages, _ = retrieve(db, user, settings, " ".join([question, *extra]), "hybrid", limit, document_ids)
        passages = expand_rows(db, user, question, expand_tables(db, user, passages), document_ids)
        try:
            return _ask_ai(db, user, settings, question, passages, translations=extra, series_ctx=series_ctx)
        except ValidationFailedError as exc:
            if not str(exc).startswith("Risposta AI non disponibile"):
                raise  # nessun provider configurato: va detto, non nascosto
            # Servizio AI al limite o non raggiungibile: si risponde in modalità locale (frasi testuali e serie),
            # dicendolo, invece di lasciare l'utente senza risposta.
            fallback = str(exc)
    else:
        fallback = ""
    if not use_ai or fallback:
        passages, _ = retrieve(db, user, settings, question, "hybrid", limit, document_ids)
        passages = expand_rows(db, user, question, expand_tables(db, user, passages), document_ids)
    rows = table_row_claims(question, passages)
    found = extract_claims(question, passages)
    if rows:  # una riga di tabella risponde: le frasi «non trovato» non servono più
        found = rows + [c for c in found if c["type"] != "missing"]
    claims = [Claim(**c) for c in found][:6]
    if series_ctx:  # dati delle serie del progetto: valori calcolati da NEXUS, non frasi di un documento
        claims = [c for c in claims if c.type != "missing"] + [
            Claim(type="documented_fact", text=x["text"], support="strong", coverage=1.0, evidence=[], citations=[x["label"]],
                  note="Valori della serie del progetto nella finestra della domanda.") for x in series_ctx] or claims
    return AskOut(
        question=question,
        mode="local_extractive",
        provider="none",
        claims=claims,
        passages=hits(question, passages),
        disclaimer=LOCAL_DISCLAIMER,
        answer_status=answer_status(claims),
        issues=[f"Risposta AI non disponibile ora ({fallback[:200]}): risposta locale, senza AI. Riprova tra qualche minuto per la versione AI."]
        if fallback else [],
    )


def _passage_classes(db: Session, passages) -> dict[int, str]:
    """Classe (primaria/secondaria) della scheda di ogni documento dei passaggi; "" se non classificabile."""
    from .studio import classify_evidence

    out: dict[int, str] = {}
    for did in {p.document_id for p in passages}:
        d = db.get(Document, did)
        src = db.get(Source, d.source_id) if d is not None and d.source_id else None
        out[did] = (src.evidence_class or classify_evidence(src)) if src is not None else ""
    return out


def _ask_ai(db: Session, user: User, settings: Settings, question: str, passages, translations: list[str] | None = None,
            series_ctx: list[dict] | None = None) -> AskOut:
    from ..agents import guard, llm, prompts
    from ..core.errors import ValidationFailedError
    from ..research.safety import wrap_untrusted
    from . import ai

    try:
        client = ai.client_for(db, user, settings)
    except llm.ProviderError as exc:
        raise ValidationFailedError(str(exc)) from exc
    if client is None:
        raise ValidationFailedError("Nessun provider AI configurato: usa la risposta locale o configura un provider in Sistema.")
    hit_list = hits(question, passages)
    if not passages and not series_ctx:
        return AskOut(question=question, mode="ai_grounded", provider=client.provider, model=client.model, passages=[],
                      claims=[Claim(type="missing", text="Nessun passaggio dell'archivio risponde alla domanda.", support="none", evidence=[])],
                      disclaimer=AI_DISCLAIMER + " Il modello non è stato interrogato perché non c'erano evidenze.")
    # Fonti primarie prima e marcate come tali: il modello deve citarle per prime (non un'enciclopedia).
    cls = _passage_classes(db, passages)
    passages = sorted(passages, key=lambda p: {"primary": 0, "": 1, "secondary": 2}.get(cls.get(p.document_id, ""), 1))
    ids = {f"E{i}": p for i, p in enumerate(passages, start=1)}
    sids = {f"S{i}": x for i, x in enumerate(series_ctx or [], start=1)}
    tag = {"primary": " [fonte primaria]", "secondary": " [fonte secondaria]"}
    block = "\n".join([wrap_untrusted(k, f"{p.document_title}, {p.locator}{tag.get(cls.get(p.document_id, ''), '')}", p.text) for k, p in ids.items()]
                      + [wrap_untrusted(k, x["label"], x["text"]) for k, x in sids.items()])
    try:
        res = client.complete(prompts.ROLES["synthesizer"], f"Domanda: {question}\n\nEvidenze:\n{block}")
        data = guard.parse_json(res.text)
    except (llm.ProviderError, guard.ParseError) as exc:
        raise ValidationFailedError(f"Risposta AI non disponibile: {exc}") from exc
    claims, issues = guard.validate_claims(data.get("claims"), {**{k: {"text": p.text} for k, p in ids.items()},
                                                                **{k: {"text": x["text"]} for k, x in sids.items()}})
    chunk_of = {k: p.chunk_id for k, p in ids.items()}
    for c in claims:
        order = list(ids) + list(sids)
        c["evidence"] = sorted(c["evidence"], key=lambda e: order.index(e) if e in order else 999)  # primarie prima
        c["citations"] = list(dict.fromkeys(citation_of(ids[e]) if e in ids else sids[e]["label"] for e in c["evidence"]))
        c["evidence"] = [chunk_of[e] for e in c["evidence"] if e in chunk_of]
    from . import activity

    activity.record(db, user=user, actor="ai", action="research.ask_ai", summary=f"Domanda all'archivio con {client.provider}: «{question[:80]}»")
    db.commit()
    claim_objs = [Claim(**c) for c in claims]
    if not any(c.type != "missing" and c.support != "none" for c in claim_objs):
        claim_objs.insert(0, Claim(type="missing", text="Le fonti recuperate non sostengono una risposta alla domanda.", support="none",
                                   evidence=[], note="Nessuna affermazione del modello è risultata sostenuta dai passaggi citati."))
    return AskOut(question=question, mode="ai_grounded", provider=client.provider, model=res.model, claims=claim_objs,
                  passages=hit_list, disclaimer=AI_DISCLAIMER, answer_status=answer_status(claim_objs),
                  issues=issues + res.notes + ([f"Ricerca estesa con la traduzione: «{'», «'.join(translations)}»."] if translations else []))
