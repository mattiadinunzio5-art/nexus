"""Ricerca nell'archivio e risposte con citazioni."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api.schemas_research import AskOut, Claim, RetrievalHit, RetrievalOut
from ..core.config import Settings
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


def ask(db: Session, user: User, settings: Settings, question: str, document_ids: list[int] | None, limit: int, use_ai: bool = False) -> AskOut:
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
        passages = expand_tables(db, user, passages)
        return _ask_ai(db, user, settings, question, passages, translations=extra)
    passages, _ = retrieve(db, user, settings, question, "hybrid", limit, document_ids)
    passages = expand_tables(db, user, passages)
    claims = [Claim(**c) for c in extract_claims(question, passages)]
    return AskOut(
        question=question,
        mode="local_extractive",
        provider="none",
        claims=claims,
        passages=hits(question, passages),
        disclaimer=LOCAL_DISCLAIMER,
        answer_status=answer_status(claims),
    )


def _ask_ai(db: Session, user: User, settings: Settings, question: str, passages, translations: list[str] | None = None) -> AskOut:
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
    if not passages:
        return AskOut(question=question, mode="ai_grounded", provider=client.provider, model=client.model, passages=[],
                      claims=[Claim(type="missing", text="Nessun passaggio dell'archivio risponde alla domanda.", support="none", evidence=[])],
                      disclaimer=AI_DISCLAIMER + " Il modello non è stato interrogato perché non c'erano evidenze.")
    ids = {f"E{i}": p for i, p in enumerate(passages, start=1)}
    block = "\n".join(wrap_untrusted(k, f"{p.document_title}, {p.locator}", p.text) for k, p in ids.items())
    try:
        res = client.complete(prompts.ROLES["synthesizer"], f"Domanda: {question}\n\nEvidenze:\n{block}")
        data = guard.parse_json(res.text)
    except (llm.ProviderError, guard.ParseError) as exc:
        raise ValidationFailedError(f"Risposta AI non disponibile: {exc}") from exc
    claims, issues = guard.validate_claims(data.get("claims"), {k: {"text": p.text} for k, p in ids.items()})
    chunk_of = {k: p.chunk_id for k, p in ids.items()}
    for c in claims:
        c["citations"] = [citation_of(ids[e]) for e in c["evidence"]]
        c["evidence"] = [chunk_of[e] for e in c["evidence"]]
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
