"""Research Studio: rapporti, capitoli, appunti, citazioni verificabili, esportazione."""

from __future__ import annotations

import re
from collections import Counter

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api.schemas_studio import ChapterIn, CheckItem, DocTable, NoteIn, QuoteIn, ReportCheck, ReportCreate, ReportUpdate, SectionIn
from ..core.errors import ConfirmationRequiredError, NotFoundError, ValidationFailedError
from ..models import Document, Note, Project, Report, ReportSection, ReportSectionVersion, ResearchRun, Series, SimulationRun, Source, User
from ..models.studio import STANDARD_SECTIONS
from ..research.citations import VERIFICATION_LABEL, format_citation
from ..studio import charts, citations, export
from . import activity

from ..models.source import VERIFIED_STATES as VERIFIED  # noqa: E402

MAX_VERSIONS = 50  # versioni conservate per sezione


def _project(db: Session, user: User, project_id: int | None) -> None:
    from . import sharing

    if project_id is not None and sharing.RANK.get(sharing.role_in(db, user, project_id) or "", 0) < sharing.RANK["editor"]:
        raise ValidationFailedError("Progetto inesistente o senza permessi di modifica.")


def create_report(db: Session, user: User, data: ReportCreate, origin: str = "manual") -> Report:
    _project(db, user, data.project_id)
    r = Report(owner_id=user.id, origin=origin, **data.model_dump())
    r.sections = [ReportSection(ordinal=i, key=k, title=t, body="", embeds=[]) for i, (k, t) in enumerate(STANDARD_SECTIONS)]
    db.add(r)
    db.flush()
    activity.record(db, user=user, actor="user", action="report.create", entity_type="report", entity_id=r.id, summary=f"Creato il rapporto «{r.title}»")
    db.commit()
    db.refresh(r)
    return r


def list_reports(db: Session, user: User, project_id: int | None = None) -> list[Report]:
    from . import sharing

    shared = sharing.shared_project_ids(db, user)
    stmt = select(Report).where((Report.owner_id == user.id) | (Report.project_id.in_(shared)))
    if project_id is not None:
        stmt = stmt.where(Report.project_id == project_id)
    return list(db.scalars(stmt.order_by(Report.updated_at.desc())))


def get_report(db: Session, user: User, report_id: int, minimum: str = "viewer") -> Report:
    """Accesso: proprietario, oppure membro del progetto del rapporto con il ruolo minimo richiesto."""
    from . import sharing

    r = db.get(Report, report_id)
    if r is None:
        raise NotFoundError("Rapporto non trovato.")
    if r.owner_id == user.id:
        return r
    role = sharing.role_in(db, user, r.project_id)
    if role is None:
        raise NotFoundError("Rapporto non trovato.")
    if sharing.RANK[role] < sharing.RANK[minimum]:
        from .auth import ForbiddenError

        raise ForbiddenError("Permessi insufficienti: accesso in sola lettura.")
    return r


def _owner(db: Session, r: Report) -> User:
    # Fonti, serie e simulazioni di un rapporto appartengono al suo proprietario.
    return db.get(User, r.owner_id)


def _to_draft(r: Report) -> None:
    # Ogni modifica a un rapporto approvato lo riporta in bozza: l'approvazione vale per il contenuto approvato.
    r.status = "draft"
    # Anche una modifica alle sole sezioni aggiorna la data del rapporto (l'app ricarica verifica e cronologia).
    from ..database.base import utcnow

    r.updated_at = utcnow()


def update_report(db: Session, user: User, report_id: int, data: ReportUpdate) -> Report:
    r = get_report(db, user, report_id, "editor")
    changes = data.model_dump(exclude_unset=True)
    if "project_id" in changes:
        _project(db, user, changes["project_id"])
    for field in ("source_ids", "consulted_ids"):
        if changes.get(field) is not None:
            ids = list(dict.fromkeys(changes[field]))
            found = set(db.scalars(select(Source.id).where(Source.owner_id == r.owner_id, Source.id.in_(ids))))
            if set(ids) - found:
                raise ValidationFailedError(f"Fonti inesistenti: {sorted(set(ids) - found)}")
            changes[field] = ids
    if changes.get("consulted_ids"):
        # Una fonte «consultata» entra in bibliografia anche se non è citata.
        base = changes.get("source_ids", list(r.source_ids))
        changes["source_ids"] = base + [i for i in changes["consulted_ids"] if i not in base]
    for k, v in changes.items():
        setattr(r, k, v)
    _to_draft(r)
    db.commit()
    db.refresh(r)
    return r


def _snapshot(db: Session, user: User, r: Report, sec: ReportSection, reason: str) -> None:
    """Conserva la versione corrente della sezione prima di modificarla (le più vecchie oltre MAX_VERSIONS si scartano)."""
    db.add(ReportSectionVersion(report_id=r.id, section_id=sec.id, author_id=user.id, title=sec.title, body=sec.body,
                                embeds=list(sec.embeds or []), reason=reason))
    db.flush()
    old = list(db.scalars(select(ReportSectionVersion.id).where(ReportSectionVersion.section_id == sec.id)
                          .order_by(ReportSectionVersion.id.desc()).offset(MAX_VERSIONS)))
    if old:
        from sqlalchemy import delete

        db.execute(delete(ReportSectionVersion).where(ReportSectionVersion.id.in_(old)))


def update_section(db: Session, user: User, report_id: int, section_id: int, data: SectionIn) -> Report:
    r = get_report(db, user, report_id, "editor")
    sec = next((s for s in r.sections if s.id == section_id), None)
    if sec is None:
        raise NotFoundError("Sezione non trovata.")
    new_embeds = [e.model_dump() for e in data.embeds] if data.embeds is not None else None
    changed = ((data.title is not None and data.title != sec.title) or (data.body is not None and data.body != sec.body)
               or (new_embeds is not None and new_embeds != list(sec.embeds or [])))
    if changed and (sec.body or sec.embeds or sec.key == "chapter"):
        _snapshot(db, user, r, sec, "edit")
    if data.title is not None:
        if sec.key != "chapter":
            raise ValidationFailedError("Il titolo delle sezioni obbligatorie non è modificabile.")
        sec.title = data.title
    if data.body is not None:
        sec.body = data.body
    if new_embeds is not None:
        sec.embeds = new_embeds
    _to_draft(r)
    db.commit()
    db.refresh(r)
    return r


def add_chapter(db: Session, user: User, report_id: int, data: ChapterIn) -> Report:
    r = get_report(db, user, report_id, "editor")
    anchor = next((s for s in r.sections if s.key == data.after_key or str(s.id) == data.after_key), None)
    if anchor is None:
        raise ValidationFailedError("Sezione di riferimento inesistente.")
    for s in r.sections:
        if s.ordinal > anchor.ordinal:
            s.ordinal += 1
    r.sections.append(ReportSection(ordinal=anchor.ordinal + 1, key="chapter", title=data.title, body="", embeds=[]))
    _to_draft(r)
    db.commit()
    db.refresh(r)
    r.sections.sort(key=lambda s: s.ordinal)
    return r


def delete_chapter(db: Session, user: User, report_id: int, section_id: int) -> Report:
    r = get_report(db, user, report_id, "editor")
    sec = next((s for s in r.sections if s.id == section_id), None)
    if sec is None or sec.key != "chapter":
        raise ValidationFailedError("Si possono eliminare solo i capitoli aggiuntivi, non le sezioni obbligatorie.")
    r.sections.remove(sec)
    for i, s in enumerate(sorted(r.sections, key=lambda x: x.ordinal)):
        s.ordinal = i
    _to_draft(r)
    db.commit()
    db.refresh(r)
    return r


def move_chapter(db: Session, user: User, report_id: int, section_id: int, direction: int) -> Report:
    r = get_report(db, user, report_id, "editor")
    ordered = sorted(r.sections, key=lambda s: s.ordinal)
    i = next((k for k, s in enumerate(ordered) if s.id == section_id), None)
    if i is None or ordered[i].key != "chapter":
        raise ValidationFailedError("Solo i capitoli aggiuntivi possono essere spostati.")
    j = i + direction
    if 0 <= j < len(ordered):
        ordered[i].ordinal, ordered[j].ordinal = ordered[j].ordinal, ordered[i].ordinal
    _to_draft(r)
    db.commit()
    db.refresh(r)
    return r


def delete_report(db: Session, user: User, report_id: int, confirm: bool) -> None:
    r = get_report(db, user, report_id)
    if r.owner_id != user.id:
        from .auth import ForbiddenError

        raise ForbiddenError("Solo il proprietario può eliminare il rapporto.")
    if not confirm:
        raise ConfirmationRequiredError("Eliminare un rapporto richiede conferma (confirm=true).")
    db.delete(r)
    activity.record(db, user=user, actor="user", action="report.delete", entity_type="report", entity_id=report_id, summary=f"Eliminato il rapporto «{r.title}»")
    db.commit()


# --- Cronologia delle versioni -------------------------------------------------------------------


def list_versions(db: Session, user: User, report_id: int, section_id: int) -> list[dict]:
    r = get_report(db, user, report_id)
    if not any(s.id == section_id for s in r.sections):
        raise NotFoundError("Sezione non trovata.")
    rows = db.scalars(select(ReportSectionVersion).where(ReportSectionVersion.section_id == section_id, ReportSectionVersion.report_id == r.id)
                      .order_by(ReportSectionVersion.id.desc()))
    out = []
    for v in rows:
        author = db.get(User, v.author_id) if v.author_id else None
        out.append({"id": v.id, "created_at": v.created_at, "reason": v.reason, "title": v.title, "body": v.body, "embeds": v.embeds,
                    "words": len(v.body.split()), "author": (author.display_name or author.email) if author else ""})
    return out


def restore_version(db: Session, user: User, report_id: int, section_id: int, version_id: int) -> Report:
    r = get_report(db, user, report_id, "editor")
    sec = next((s for s in r.sections if s.id == section_id), None)
    v = db.get(ReportSectionVersion, version_id)
    if sec is None or v is None or v.section_id != sec.id or v.report_id != r.id:
        raise NotFoundError("Versione non trovata.")
    _snapshot(db, user, r, sec, "restore")  # anche il ripristino è annullabile
    sec.body = v.body
    sec.embeds = list(v.embeds or [])
    if sec.key == "chapter":
        sec.title = v.title
    _to_draft(r)
    activity.record(db, user=user, actor="user", action="report.restore_version", entity_type="report", entity_id=r.id,
                    summary=f"Ripristinata una versione di «{sec.title}» del {v.created_at:%d/%m/%Y %H:%M}")
    db.commit()
    db.refresh(r)
    return r


# --- Verifica e bibliografia -------------------------------------------------------------------


def _bibliography(db: Session, user: User, r: Report) -> tuple[list[Source], list[int], dict[int, int]]:
    ordered = sorted(r.sections, key=lambda s: s.ordinal)
    cited = citations.cited_ids([s.body for s in ordered])
    sources = {s.id: s for s in db.scalars(select(Source).where(Source.owner_id == user.id, Source.id.in_(cited + list(r.source_ids))))}
    invalid = [i for i in cited if i not in sources]
    order = [i for i in cited if i in sources] + [i for i in r.source_ids if i in sources and i not in cited]
    numbering = {sid: n for n, sid in enumerate(order, start=1)}
    return [sources[i] for i in order], invalid, numbering


def _year_of(d: str | None) -> int | None:
    try:
        return int(d[:5] if d and d.startswith("-") else (d or "")[:4])
    except ValueError:
        return None


def _run_of(db: Session, user: User, r: Report):
    if not (r.origin or "").startswith("research_run:"):
        return None
    run = db.get(ResearchRun, int(r.origin.split(":", 1)[1]))
    return run if run is not None and run.owner_id == user.id else None


def _run_evidence_text(db: Session, user: User, r: Report) -> str:
    run = _run_of(db, user, r)
    return "\n".join(f"{e.get('label', '')} {e.get('text', '')}" for e in (run.evidence if run else []))


def _coherence(db: Session, user: User, r: Report) -> list[dict]:
    """Coerenza tra grafici, tabelle, testo e fonti. Ogni problema: sezione, tipo, dettaglio."""
    import re

    from ..studio import trace as tr

    issues: list[dict] = []
    n_fig = n_tab = 0
    for sec in sorted(r.sections, key=lambda x: x.ordinal):
        values: dict[str, dict[str, float]] = {}
        for e in sec.embeds:
            if e["type"] == "table":
                n_tab += 1
                if not (e.get("source_note") or "").strip():
                    issues.append({"section": sec.title, "kind": "table_source", "detail": f"Tabella «{e.get('caption') or 'senza didascalia'}» senza fonte dichiarata."})
                if e.get("document_id") and not _owned(db, Document, e["document_id"], user):
                    issues.append({"section": sec.title, "kind": "table_document", "detail": f"Il documento {e['document_id']} da cui proviene la tabella non esiste più."})
                continue
            n_fig += 1
            if e["type"] not in ("series", "compare"):
                continue
            ids = [e["series_id"]] if e["type"] == "series" else e["series_ids"]
            series = [x for x in (_owned(db, Series, i, user) for i in ids) if x is not None]
            for x in series:
                a, b = _year_of(x.start_date), _year_of(x.end_date)
                lo, hi = e.get("start_year"), e.get("end_year")
                if (lo is not None and b is not None and lo > b) or (hi is not None and a is not None and hi < a):
                    issues.append({"section": sec.title, "kind": "period", "detail": f"Il periodo del grafico ({lo or '…'}–{hi or '…'}) è fuori dai dati di «{x.name}» ({a}–{b})."})
                if x.frequency == "A":
                    values[x.name] = {o.date[:4]: o.value for o in x.observations if o.value is not None}
            units = {x.unit for x in series if x.unit}
            if e["type"] == "compare" and len(units) > 1 and not e.get("rebase"):
                issues.append({"section": sec.title, "kind": "units", "detail": f"Confronto tra unità diverse ({', '.join(sorted(units))}) senza ribasare a 100."})
        for m in tr.numeric_mismatches(sec.body, values):
            issues.append({"section": sec.title, "kind": "value", "detail": f"Nel testo {m['year']}: {', '.join(f'{v:g}' for v in m['text_values'])}; "
                           f"nel grafico «{m['series']}»: {m['data_value']:g}.", "sentence": m["sentence"]})
    text = " ".join(s.body for s in r.sections)
    source_text = _run_evidence_text(db, user, r)
    for kind, n, label in (("figure_ref", n_fig, "Figura"), ("table_ref", n_tab, "Tabella")):
        # «Tabella 2 del rapporto CRS» rimanda a una tabella della fonte, non del rapporto.
        refs = {int(x) for x in re.findall(rf"\b{label}\s+(\d+)(?!\s+(?:del|della|dello|dei|delle|di|in|nel|nella|of)\b)", text, re.I)}
        eng = {"Figura": "Figure", "Tabella": "Table"}[label]
        # «Tabella 2» che compare nei documenti della ricerca è la tabella della fonte (es. la Tabella 2 del CRS), non del rapporto.
        missing = sorted(i for i in refs if i > n and not re.search(rf"\b(?:{label}|{eng})\s+{i}\b", source_text, re.I))
        if missing:
            issues.append({"section": "", "kind": kind, "detail": f"Il testo rimanda a {label} {', '.join(map(str, missing))}, ma il rapporto ne contiene {n}."})
    return issues


def trace(db: Session, user: User, report_id: int) -> dict:
    """Tracciabilità: affermazioni rilevanti ↔ fonti (e pagine), uso della bibliografia, coerenza."""
    from ..studio import trace as tr

    r = get_report(db, user, report_id)
    owner = _owner(db, r)
    bib, invalid, numbering = _bibliography(db, owner, r)
    by_id = {s.id: s for s in bib}
    classes = {s.id: s.evidence_class or "" for s in bib}
    sections = []
    for sec in sorted(r.sections, key=lambda x: x.ordinal):
        claims = tr.analyze_section(sec.key, sec.body, by_id, classes)
        sections.append({"section_id": sec.id, "key": sec.key, "title": sec.title, "claims": claims})
    all_claims = [c for x in sections for c in x["claims"]]
    uses: dict[int, list[str]] = {}
    for c in all_claims:
        for ref in c["citations"]:
            if ref["valid"]:
                uses.setdefault(ref["source_id"], []).append(ref["locator"])
    cited = set(citations.cited_ids([s.body for s in r.sections]))
    consulted = set(r.consulted_ids or [])
    usage = []
    for s in bib:
        status = "cited" if s.id in cited else ("consulted" if s.id in consulted else "unused")
        usage.append({"source_id": s.id, "number": numbering.get(s.id), "citation": format_citation(s), "status": status,
                      "evidence_class": s.evidence_class or "", "verification_status": s.verification_status,
                      "verified": s.verification_status in VERIFIED, "locators": sorted({x for x in uses.get(s.id, []) if x})})
    cited_refs = [ref for c in all_claims for ref in c["citations"] if ref["valid"]]
    summary = {
        "claims": len(all_claims),
        "supported": sum(1 for c in all_claims if c["status"] == "supported"),
        "paragraph": sum(1 for c in all_claims if c["status"] == "paragraph"),
        "unsupported": sum(1 for c in all_claims if c["status"] == "unsupported"),
        "invalid": sum(1 for c in all_claims if c["status"] == "invalid_citation"),
        "exempt": sum(1 for c in all_claims if c["status"] == "exempt"),
        "with_page": sum(1 for ref in cited_refs if ref["has_page"]),
        "citations": len(cited_refs),
        "primary_cited": sum(1 for u in usage if u["status"] == "cited" and u["evidence_class"] == "primary"),
        "secondary_cited": sum(1 for u in usage if u["status"] == "cited" and u["evidence_class"] == "secondary"),
        "unclassified_cited": sum(1 for u in usage if u["status"] == "cited" and not u["evidence_class"]),
        "unused": sum(1 for u in usage if u["status"] == "unused"),
    }
    return {"report_id": r.id, "summary": summary, "sections": sections, "bibliography": usage,
            "invalid_citations": invalid, "coherence": _coherence(db, owner, r)}


def check(db: Session, user: User, report_id: int) -> ReportCheck:
    r = get_report(db, user, report_id)
    user = _owner(db, r)
    bib, invalid, numbering = _bibliography(db, user, r)
    empty = [s.title for s in r.sections if s.key != "chapter" and not s.body.strip()]
    unverified = [{"id": s.id, "citation": format_citation(s), "status": VERIFICATION_LABEL[s.verification_status]} for s in bib if s.verification_status not in VERIFIED]
    problems = []
    for s in r.sections:
        for e in s.embeds:
            if e["type"] == "series" and not _owned(db, Series, e["series_id"], user):
                problems.append(f"«{s.title}»: serie {e['series_id']} inesistente")
            if e["type"] == "simulation" and not _owned(db, SimulationRun, e["simulation_id"], user):
                problems.append(f"«{s.title}»: simulazione {e['simulation_id']} inesistente")
            if e["type"] == "compare":
                for sid in e["series_ids"]:
                    if not _owned(db, Series, sid, user):
                        problems.append(f"«{s.title}»: serie {sid} inesistente nel confronto")
    warnings = []
    if r.contains_ai_text:
        warnings.append("Il rapporto contiene testo generato o estratto automaticamente: rivedilo prima dell'approvazione.")
    if not bib:
        warnings.append("Nessuna fonte in bibliografia.")
    cited_n = len(citations.cited_ids([s.body for s in r.sections]))
    body_sections = [s for s in r.sections if s.key not in ("abstract", "limitations") and s.body.strip()]
    uncited = [s.title for s in body_sections if not citations.CITE_RX.search(s.body)]
    embeds = [e for s in r.sections for e in s.embeds]
    no_caption = sum(1 for e in embeds if not (e.get("caption") or "").strip() and e["type"] != "series")
    words = sum(len(s.body.split()) for s in r.sections if s.key not in ("evidence", "methodology"))  # il testo, non gli elenchi
    coverage = _content_coverage(db, user, r)
    checklist = [
        CheckItem(key="sections", label="Tutte le sezioni sono compilate", ok=not empty, blocking=True, detail=", ".join(empty)),
        CheckItem(key="citations_valid", label="Le citazioni rimandano a fonti esistenti", ok=not invalid, blocking=True,
                  detail=", ".join(f"@{i}" for i in invalid)),
        CheckItem(key="embeds", label="Grafici e tabelle sono disponibili", ok=not problems, blocking=True, detail="; ".join(problems)),
        CheckItem(key="cited", label="Il testo cita le fonti", ok=cited_n > 0, blocking=False,
                  detail=f"{cited_n} fonti citate" if cited_n else "Nessuna citazione [@id] nel testo: la bibliografia non dimostra nulla."),
        CheckItem(key="sections_cited", label="Ogni capitolo argomentativo ha almeno una citazione", ok=not uncited, blocking=False, detail=", ".join(uncited)),
        CheckItem(key="verified", label="Le fonti citate sono verificate sull'originale", ok=not unverified, blocking=False,
                  detail=f"{len(unverified)} da verificare in Bibliography" if unverified else ""),
        CheckItem(key="captions", label="Tabelle e confronti hanno una didascalia", ok=no_caption == 0, blocking=False,
                  detail=f"{no_caption} senza didascalia" if no_caption else ""),
        CheckItem(key="author", label="Autore indicato (frontespizio)", ok=bool(r.author.strip()), blocking=False),
        CheckItem(key="length", label="Lunghezza adeguata (almeno 1.500 parole di testo per una tesina)", ok=words >= 1500, blocking=False,
                  detail=f"{words} parole, esclusi elenco delle evidenze e metodologia"),
    ]
    for item in coverage:
        checklist.append(item)
    t = trace(db, user, report_id)
    sm = t["summary"]
    unsupported = [c["text"] for x in t["sections"] for c in x["claims"] if c["status"] == "unsupported"]
    unused = [u["citation"] for u in t["bibliography"] if u["status"] == "unused"]
    checklist += [
        CheckItem(key="claims_supported", label="Le affermazioni rilevanti (numeri, date, nessi causali) hanno una fonte", ok=not unsupported, blocking=False,
                  detail=f"{len(unsupported)} senza supporto, es. «{unsupported[0][:120]}»" if unsupported else f"{sm['claims']} affermazioni controllate"),
        CheckItem(key="pages", label="Le citazioni indicano la pagina", ok=sm["citations"] == 0 or sm["with_page"] == sm["citations"], blocking=False,
                  detail=f"{sm['with_page']} su {sm['citations']} con pagina o collocazione"),
        CheckItem(key="bib_used", label="Ogni voce della bibliografia è citata o indicata come consultata", ok=not unused, blocking=False,
                  detail="; ".join(x[:80] for x in unused[:3])),
        CheckItem(key="evidence_class", label="Fonti citate classificate come primarie o secondarie", ok=sm["unclassified_cited"] == 0, blocking=False,
                  detail=f"{sm['primary_cited']} primarie, {sm['secondary_cited']} secondarie, {sm['unclassified_cited']} non indicate"),
        CheckItem(key="coherence", label="Grafici, tabelle, testo e fonti sono coerenti", ok=not t["coherence"], blocking=False,
                  detail="; ".join(i["detail"] for i in t["coherence"][:3])),
    ]
    if r.contains_ai_text:
        checklist.append(CheckItem(key="ai", label="Testo automatico rivisto", ok=False, blocking=False, detail="Rileggi le parti estratte o generate da NEXUS."))
    return ReportCheck(ready=not (empty or invalid or problems or any(i.blocking and not i.ok for i in coverage)), checklist=checklist, empty_sections=empty, invalid_citations=invalid, unverified_sources=unverified,
                       cited_sources=len([1 for s in bib if s.id in set(citations.cited_ids([x.body for x in r.sections]))]), bibliography_size=len(bib), embed_problems=problems, warnings=warnings)


_AMOUNT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(miliardi|milioni|billion|million)\s+(?:di\s+)?(dollari|lire|ecu|marchi|sterline|dollars|pounds)", re.I)


def _no_critiques(run) -> str:
    """Controargomentazioni senza obiezioni (tutte già nel rapporto o nei Limiti): si dice perché, invece di lasciare la
    sezione vuota (nel rapporto 19 compariva «None»)."""
    ran = any(st.agent == "skeptic" and st.status == "executed" for st in run.steps)
    return ("- La controanalisi non ha sollevato obiezioni oltre a quelle già riportate: i punti incerti sono nei Limiti."
            if ran else "- Controanalisi non eseguita: nessuna obiezione da riportare.")


def figure_conflicts(text: str) -> list[str]:
    """Importi della stessa unità (es. «miliardi di dollari») con valori diversi nel testo: vanno spiegati o scelti.

    Si confrontano solo i totali più grandi per unità (gli importi minori sono di solito parti del totale): due totali
    che differiscono di oltre il 5% sono un conflitto da chiarire, come «12,7» e «14 miliardi di dollari» per lo stesso piano."""
    by_unit: dict[str, set[float]] = {}
    for m in _AMOUNT.finditer(text or ""):
        unit = f"{m.group(2).lower()} di {m.group(3).lower()}"
        by_unit.setdefault(unit, set()).add(float(m.group(1).replace(",", ".")))
    out = []
    paras = [p for p in re.split(r"\n\s*\n|\n", text or "") if p.strip()]
    for unit, vals in by_unit.items():
        top = sorted(vals, reverse=True)
        big = [v for v in top if v >= top[0] * 0.75]  # valori dello stesso ordine del massimo
        if len(big) >= 2 and big[0] > big[-1] * 1.05:
            if _explained(paras, big):
                continue  # il testo dice perché le cifre differiscono: non è più un conflitto
            out.append(f"{', '.join(f'{v:g}' for v in sorted(big))} {unit}")
    return out


_EXPLAIN = re.compile(r"di cui|of which|in più|oltre ai|in addition|una parte|quota|su un totale|finanziat|seconda metà|saldo|"
                      r"differenz|discrepan|divergen|non coincid|stime divers|cifre divers|fonti divers|mentre (?:secondo|per)|"
                      r"a seconda|includ|esclud|al netto|al lordo|prezzi correnti|prezzi costanti|nominal|reale|differ|whereas", re.I)


def _explained(paras: list[str], vals: list[float]) -> bool:
    """Un paragrafo che nomina almeno due delle cifre in conflitto e spiega la differenza (fonti, definizioni, prezzi)."""
    def has(p: str, v: float) -> bool:
        return any(x in p for x in {f"{v:g}", f"{v:g}".replace(".", ",")})
    # Il rapporto mette un'affermazione per riga: la spiegazione può stare nella riga accanto (684 milioni in totale, poi
    # «circa 600 milioni … finanziati con fondi del 1952»), quindi si guardano anche tre righe consecutive.
    groups = paras + ["\n".join(paras[i:i + 3]) for i in range(len(paras))]
    return any(sum(has(p, v) for v in vals) >= 2 and _EXPLAIN.search(p) for p in groups)


def _content_coverage(db: Session, user: User, r: Report) -> list[CheckItem]:
    """Per i rapporti di una ricerca: ogni documento raccolto è trattato nel testo e ogni sotto-domanda ha una risposta."""
    from ..research.text import terms

    run = _run_of(db, user, r)
    if run is None:
        return []
    text = "\n".join(s.body for s in r.sections if s.key in ("analysis", "conclusions"))
    cited = set(int(x) for x in re.findall(r"\[@(\d+)", text))
    docs: dict[int, str] = {}
    for e in run.evidence:
        if e["kind"] == "passage":
            d = db.get(Document, e["ref"].get("document_id"))
            if d is not None and d.source_id:
                docs[d.source_id] = d.title
    missing_docs = [t for sid, t in docs.items() if sid not in cited]
    conflicts = figure_conflicts("\n".join(sec.body for sec in r.sections if sec.key not in ("evidence", "methodology")))
    limits = next((sec.body for sec in r.sections if sec.key == "limitations"), "")
    to_verify = [ln.removeprefix("- [Da verificare] ") for ln in limits.splitlines() if ln.startswith("- [Da verificare]")]
    words = set(terms(text))
    unanswered = []
    for q in run.plan.get("sub_questions", []):
        qt = set(terms(q))
        if qt and len(qt & words) / len(qt) < 0.6:
            unanswered.append(q)
    return [
        CheckItem(key="coverage_docs", label="Ogni documento raccolto dalla ricerca è trattato nell'analisi o nelle conclusioni",
                  ok=not missing_docs, blocking=True,
                  detail=(f"{len(missing_docs)} su {len(docs)} non citati: " + "; ".join(t[:60] for t in missing_docs[:4])) if missing_docs
                  else f"{len(docs)} documenti citati"),
        # Controllo lessicale (parole della sotto-domanda nel testo): utile ma impreciso, quindi non blocca.
        CheckItem(key="coverage_questions", label="Ogni parte della domanda ha una risposta nel testo", ok=not unanswered, blocking=False,
                  detail=("Senza risposta: " + " | ".join(q[:100] for q in unanswered[:3])) if unanswered else
                  f"{len(run.plan.get('sub_questions', []))} sotto-domande trattate"),
        # Dati puntuali presi solo da fonti secondarie o «dati mancanti» che i documenti sembrano contenere: finché
        # restano nei Limiti come «[Da verificare]», il rapporto non è pronto (pronto deve voler dire controllato).
        CheckItem(key="run_approved", label="La ricerca da cui nasce il rapporto è approvata", ok=run.status == "approved", blocking=True,
                  detail="Approvata" if run.status == "approved" else "Ricerca non ancora approvata nella War Room"),
        # Blocca finché il testo non sceglie una cifra o spiega in un paragrafo perché le fonti differiscono.
        CheckItem(key="figures_consistent", label="Nessuna cifra in conflitto per la stessa grandezza", ok=not conflicts, blocking=True,
                  detail=("Da scegliere o spiegare nello stesso paragrafo (fonti, definizioni, prezzi): " + " | ".join(conflicts[:3]))
                  if conflicts else "Nessun conflitto rilevato o conflitti spiegati"),
        CheckItem(key="content_to_verify", label="Nessun dato resta «da verificare» sulle fonti", ok=not to_verify, blocking=True,
                  detail=(f"{len(to_verify)} da controllare (sezione Limiti): " + " | ".join(t[:90] for t in to_verify[:3])) if to_verify
                  else "Nessun dato in sospeso"),
    ] + report_criteria(r, run)


_META_TEXT = re.compile(r"\b(?:altri agenti|gli agenti|l['’]agente|questa affermazione|la tappa|le tappe|synthesizer|historian|skeptic)\b|"
                        r"\bfatt[oi] documentat[oi]\b|\b(?:come|quale) (?:interpretazione|ipotesi)\b|"
                        r"\bl['’]interpretazione (?:contenuta|riportata|fornita)\b|"
                        r"\[fonte (?:primaria|secondaria)\]|\((?:E\d+(?:,\s*)?)+\)", re.I)
_LABEL_LINE = re.compile(r"^\s*-?\s*\[([^\]]+)\]\s*(.+)$")


def _sentences(body: str) -> list[str]:
    out = []
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("###") or line.startswith("[Testo redatto") or line.startswith("[Abstract"):
            continue
        m = _LABEL_LINE.match(line)
        out += [m.group(2)] if m else [x for x in _SENT.split(line) if x.strip()]
    return out


def _union_twin(text: str, others: list[str]) -> bool:
    """La voce fonde due frasi presenti altrove (≥ 75% delle sue radici nella loro unione, almeno 5 radici da ciascuna)."""
    from ..research.text import stem, terms

    w = {stem(t) for t in terms(text)}
    if len(w) < 12:
        return False
    sets = sorted(({stem(t) for t in terms(o)} for o in others), key=lambda o: len(w & o), reverse=True)[:2]
    return len(sets) == 2 and all(len(w & o) >= 5 for o in sets) and len(w & (sets[0] | sets[1])) / len(w) >= 0.75


def report_criteria(r: Report, run) -> list[CheckItem]:
    """I quattro criteri di un rapporto nato da una ricerca (definiti dopo le prove sul Piano Marshall, 16/12/2026):
    1. Analisi, Conclusioni e Abstract non contengono cifre che nessuna affermazione della ricerca riporta;
    2. le lacune («mancano», «le fonti non forniscono…») stanno solo nei Limiti;
    3. ogni affermazione compare con una sola classe (non «fatto» in una sezione e «da verificare» in un'altra);
    4. nel testo non c'è la discussione tra agenti né il loro gergo («la tappa», «questa affermazione»)."""
    from ..agents.completeness import is_absence

    body = {s.key: s.body for s in r.sections}
    prose_keys = ("analysis", "conclusions", "abstract")
    claims = (run.result or {}).get("claims", []) if run else []
    allowed = {n.replace(".", "").replace(",", "") for c in claims if c.get("type") != "missing"
               for n in _NUM.findall(_CITE.sub("", c.get("text", "")))}
    allowed |= {n.replace(".", "").replace(",", "") for n in _NUM.findall(" ".join(
        [run.question if run else ""] + [c.get("stage", "") for c in claims]))}
    labels = {e.get("label", "") for e in (run.evidence if run else [])}
    bad_nums, gaps, meta = [], [], []
    for k in prose_keys:
        for sent in _sentences(body.get(k, "")):
            clean = _CITE.sub("", sent)
            for lab in labels:
                clean = clean.replace(f"({lab})", "")
            clean = re.sub(r"Punti da completare o verificare: \d+", "", clean)
            extra = [n for n in _NUM.findall(clean) if n.replace(".", "").replace(",", "") not in allowed]
            if extra:
                bad_nums.append(f"{', '.join(extra[:3])} in «{sent[:90]}»")
            if is_absence(sent) and not sent.startswith("Punti da completare"):
                gaps.append(sent[:110])
    for k in prose_keys + ("counterarguments",):
        meta += [x[:110] for x in _sentences(body.get(k, "")) if _META_TEXT.search(x)]
    limit_lines = [m.group(2) for ln in body.get("limitations", "").splitlines() if (m := _LABEL_LINE.match(ln))]
    others = [x for k in prose_keys + ("counterarguments",) for x in _sentences(body.get(k, ""))]
    twins = [t[:110] for t in limit_lines if _near_twin(t, [{"text": o} for o in others]) or _union_twin(t, others)]
    ok_all = run is not None
    return [
        CheckItem(key="criteria_figures", label="Criterio 1 — Nel testo solo cifre riportate dalle affermazioni della ricerca",
                  ok=ok_all and not bad_nums, blocking=True, detail=" | ".join(bad_nums[:3]) or "Tutte le cifre hanno un'affermazione"),
        CheckItem(key="criteria_gaps", label="Criterio 2 — Le lacune stanno solo nei Limiti", ok=ok_all and not gaps, blocking=True,
                  detail=" | ".join(gaps[:3]) or "Nessuna lacuna fuori dai Limiti"),
        CheckItem(key="criteria_one_class", label="Criterio 3 — Ogni affermazione compare con una sola classe", ok=ok_all and not twins,
                  blocking=True, detail=("Anche nei Limiti: " + " | ".join(twins[:3])) if twins else "Nessun doppione tra le sezioni"),
        CheckItem(key="criteria_meta", label="Criterio 4 — Niente discussione tra agenti nel testo", ok=ok_all and not meta, blocking=True,
                  detail=" | ".join(meta[:3]) or "Nessuna frase interna del motore"),
    ]


def _owned(db: Session, model, oid: int, user: User):
    o = db.get(model, oid)
    return o if o is not None and o.owner_id == user.id else None


def set_status(db: Session, user: User, report_id: int, status: str) -> Report:
    r = get_report(db, user, report_id, "editor")
    if status == "approved":
        c = check(db, user, report_id)
        if not c.ready:
            raise ValidationFailedError("Il rapporto non può essere approvato: completa le sezioni e correggi citazioni e allegati.", details=c.model_dump())
    r.status = status
    activity.record(db, user=user, actor="user", action=f"report.{status}", entity_type="report", entity_id=r.id,
                    summary=f"Rapporto «{r.title}» {'approvato' if status == 'approved' else 'riportato in bozza'}")
    db.commit()
    db.refresh(r)
    return r


# --- Vista ed esportazione ----------------------------------------------------------------------


def _in_range(date: str, e: dict) -> bool:
    try:
        y = int(date[:5] if date.startswith("-") else date[:4])
    except ValueError:
        return True
    return (e.get("start_year") is None or y >= e["start_year"]) and (e.get("end_year") is None or y <= e["end_year"])


def _period(e: dict) -> str:
    a, b = e.get("start_year"), e.get("end_year")
    return f", {a if a is not None else '…'}–{b if b is not None else '…'}" if a is not None or b is not None else ""


def _compare_figure(db: Session, user: User, e: dict) -> export.Figure:
    series = [x for x in (_owned(db, Series, sid, user) for sid in e["series_ids"]) if x is not None]
    if not series:
        return export.Figure(caption=e.get("caption") or "Confronto non disponibile", note="serie eliminate o inesistenti")
    annual = all(s.frequency == "A" for s in series)
    key = (lambda d: d[:4]) if annual else (lambda d: d[:7])
    data = {s.name: {key(o.date): o.value for o in s.observations if _in_range(o.date, e) and o.value is not None} for s in series}
    x = sorted(set().union(*[set(v) for v in data.values()]))
    note_extra = ""
    if e.get("rebase"):
        common = [d for d in x if all(d in v for v in data.values())]
        if common:
            b = common[0]
            data = {n: {d: (val / v[b] * 100 if v[b] else None) for d, val in v.items()} for n, v in data.items()}
            note_extra = f" Valori ribasati: {b} = 100."
    units = sorted({s.unit for s in series if s.unit})
    png = charts.line_chart(e.get("caption") or "Confronto", x, {n: [v.get(d) for d in x] for n, v in data.items()},
                            "indice" if e.get("rebase") else (units[0] if len(units) == 1 else ""))
    sources = "; ".join(dict.fromkeys(s.source_label for s in series))
    return export.Figure(caption=(e.get("caption") or "Confronto tra serie") + _period(e), png=png, note=f"Fonti: {sources}.{note_extra}")


def _figure(db: Session, user: User, e: dict) -> export.Figure:
    if e["type"] == "compare":
        return _compare_figure(db, user, e)
    if e["type"] == "series":
        s = _owned(db, Series, e["series_id"], user)
        if s is None:
            return export.Figure(caption=e.get("caption") or "Serie non disponibile", note="serie eliminata o inesistente")
        obs = [o for o in s.observations if _in_range(o.date, e)]
        png = charts.line_chart(s.name, [o.date[:7] if s.frequency != "A" else o.date[:4] for o in obs], {s.name: [o.value for o in obs]}, s.unit, s.source_label)
        return export.Figure(caption=(e.get("caption") or s.name) + _period(e), png=png,
                             note=f"Fonte: {s.source_label}; unità: {s.unit or 'n.d.'}; ultimo aggiornamento dichiarato: {s.source_last_updated or 'n.d.'}")
    sim = _owned(db, SimulationRun, e["simulation_id"], user)
    if sim is None:
        return export.Figure(caption=e.get("caption") or "Simulazione non disponibile", note="simulazione eliminata o inesistente")
    res = sim.result.get("results", {})
    label = sim.result.get("label", "")
    png = None
    if sim.kind == "debt":
        series = {"Base": res["baseline"]["debt"]}
        if "rate_shock" in res:
            series["Shock tassi"] = res["rate_shock"]["debt"]
        if "crisis" in res:
            series["Crisi"] = res["crisis"]["debt"]
        png = charts.line_chart(sim.title, [str(y) for y in res["years"]], series, "% PIL")
    elif "fan" in res:
        fan = res["fan"]
        png = charts.line_chart(sim.title, [str(f["t"]) for f in fan], {"95° perc.": [f["p95"] for f in fan], "Mediana": [f["p50"] for f in fan], "5° perc.": [f["p5"] for f in fan]})
    elif sim.kind == "backtest":
        eq = res["equity"]
        png = charts.line_chart(sim.title, [x["date"][:7] for x in eq], {"Strategia": [x["strategy"] for x in eq], "Buy & hold": [x["benchmark"] for x in eq]})
    return export.Figure(caption=e.get("caption") or sim.title, png=png, note=f"{label} Metodo: {sim.result.get('method', '')}")


def _alpha_key(src: Source) -> str:
    return ((src.authors[0] if src.authors else "") or src.title or "").lower()


def _match_bib(linked: Source, bib: list[Source]) -> Source | None:
    """La fonte collegata all'evento è in bibliografia, oppure ne cita il titolo (es. una nota «… «Titolo» (R45079) …» del kit)."""
    import re

    for b in bib:
        if b.id == linked.id:
            return b
    text = (linked.title or "").lower()
    for b in bib:
        core = re.sub(r"\s*\([^)]*\)\s*$", "", b.title or "").strip().lower()
        if len(core) >= 20 and core in text:
            return b
    return None


def _chronology(db: Session, user: User, bib: list[Source]) -> list[export.ChronoItem]:
    from ..models import EventSource, HistoricalEvent

    if not bib:
        return []
    rows = db.execute(select(HistoricalEvent, EventSource, Source).join(EventSource, EventSource.event_id == HistoricalEvent.id)
                      .join(Source, Source.id == EventSource.source_id).where(HistoricalEvent.owner_id == user.id)).all()
    seen: dict[int, export.ChronoItem] = {}
    order: dict[int, tuple] = {}
    for ev, link, linked in rows:
        src = _match_bib(linked, bib)
        if src is None:
            continue
        who = citations._surname(src)
        ref = (f"{who} {src.year or 's.d.'}" if who else citations.short_title(src)) + (f", {link.pages}" if link.pages else "")
        if ev.id in seen:
            if ref not in seen[ev.id].source:
                seen[ev.id].source += f"; {ref}"
            continue
        date = "/".join(str(x) for x in (ev.start_day, ev.start_month) if x) + ("/" if ev.start_month else "") + str(ev.start_year)
        seen[ev.id] = export.ChronoItem(date=date, text=ev.title, source=ref)
        order[ev.id] = (ev.start_year, ev.start_month or 0, ev.start_day or 0)
    return [seen[k] for k in sorted(seen, key=lambda k: order[k])]


def build_view(db: Session, user: User, report_id: int) -> export.ReportView:
    r = get_report(db, user, report_id)
    user = _owner(db, r)
    bib, invalid, numbering = _bibliography(db, user, r)
    style = r.citation_style or "numeric"
    by_id = {s.id: s for s in bib}
    notes = citations.Notes(format_citation) if style == "footnotes" else None
    sections = []
    for s in sorted(r.sections, key=lambda x: x.ordinal):
        figs = [_figure(db, user, e) for e in s.embeds if e["type"] in ("series", "simulation", "compare")]
        tables = [export.Table(e.get("caption", ""), e["columns"], e["rows"], e.get("source_note", "")) for e in s.embeds if e["type"] == "table"]
        if notes:
            notes.new_chapter()
        body = export.paragraphs(citations.render_styled(s.body, style, numbering, by_id, notes))
        sections.append(export.SectionView(s.title, body, figs, tables, key=s.key, numbered=s.key != "abstract"))
    notices = []
    if r.status != "approved":
        notices.append("BOZZA: rapporto non ancora approvato dall'autore.")
    if r.contains_ai_text:
        notices.append("Parti del testo sono state generate o estratte automaticamente da NEXUS: verificare prima dell'uso.")
    if invalid:
        notices.append(f"Citazioni non valide (fonti inesistenti): {invalid}.")
    unv = sum(1 for s in bib if s.verification_status not in VERIFIED)
    if unv:
        notices.append(f"{unv} fonti in bibliografia non sono verificate (segnalate).")
    cited_set = set(citations.cited_ids([s.body for s in r.sections]))
    consulted = set(r.consulted_ids or [])

    def _label(s: Source) -> str:
        lab = VERIFICATION_LABEL[s.verification_status]
        if s.id not in cited_set:
            lab += "; consultata, non citata nel testo" if s.id in consulted else "; non citata nel testo"
        return lab

    entries = [export.BibEntry(numbering[s.id] if style == "numeric" else None, format_citation(s), s.verification_status in VERIFIED,
                               _label(s)) for s in (bib if style == "numeric" else sorted(bib, key=_alpha_key))]
    project = ""
    if r.project_id:
        p = db.get(Project, r.project_id)
        project = p.title if p else ""
    thesis = r.template == "thesis"
    return export.ReportView(r.title, r.subtitle, r.author, "Approvato" if r.status == "approved" else "Bozza",
                             datetime.now().strftime("%d/%m/%Y %H:%M"), sections, entries, notices,
                             style=style, template=r.template or "standard", footnotes=notes.items if notes else [], project=project,
                             chronology=_chronology(db, user, bib) if thesis else [],
                             source_notes=[export.BibEntry(None, format_citation(s), s.verification_status in VERIFIED, VERIFICATION_LABEL[s.verification_status])
                                           for s in sorted(bib, key=_alpha_key)] if thesis else [])


def export_report(db: Session, user: User, report_id: int, fmt: str) -> tuple[bytes, str]:
    v = build_view(db, user, report_id)
    if fmt == "latex":
        from ..studio.bibtex import cite_key, source_to_bibtex

        r = get_report(db, user, report_id)
        bib, _, _ = _bibliography(db, _owner(db, r), r)
        taken: set[str] = set()
        data = export.to_latex_zip(v, "\n".join(source_to_bibtex(s, cite_key(s.authors, s.year, s.title, taken)) for s in bib))
    else:
        data = export.to_pdf(v) if fmt == "pdf" else export.to_docx(v)
    activity.record(db, user=user, actor="user", action=f"report.export_{fmt}", entity_type="report", entity_id=report_id,
                    summary=f"Esportato «{v.title}» in {fmt.upper()} ({v.status})")
    db.commit()
    return data, v.title


# --- Citazioni da Ask the Archive e tabelle dai documenti ------------------------------------------


def add_quote(db: Session, user: User, report_id: int, section_id: int, data: QuoteIn) -> Report:
    """Aggiunge alla sezione una citazione testuale con il riferimento [@fonte, collocazione]."""
    r = get_report(db, user, report_id, "editor")
    sec = next((s for s in r.sections if s.id == section_id), None)
    if sec is None:
        raise NotFoundError("Sezione non trovata.")
    doc = db.get(Document, data.document_id)
    owner = _owner(db, r)
    if doc is None or doc.owner_id != owner.id:
        raise NotFoundError("Documento non trovato.")
    if not doc.source_id:
        raise ValidationFailedError("Il documento non ha una scheda bibliografica: collegala nella pagina del documento, poi riprova.",
                                    details={"document_id": doc.id, "code": "no_source"})
    loc = data.locator.strip()
    text = " ".join(data.text.split()).strip("«»\"' ")
    para = (data.comment.strip() + " " if data.comment.strip() else "") + f"«{text}» [@{doc.source_id}{', ' + loc if loc else ''}]"
    if sec.body.strip():
        _snapshot(db, user, r, sec, "quote")
    sec.body = (sec.body.rstrip() + "\n\n" + para) if sec.body.strip() else para
    _to_draft(r)
    activity.record(db, user=user, actor="user", action="report.quote", entity_type="report", entity_id=r.id,
                    summary=f"Citazione da «{doc.title}» aggiunta a «{sec.title}»")
    db.commit()
    db.refresh(r)
    return r


def document_table(db: Session, user: User, settings, document_id: int) -> DocTable:
    """Legge un CSV/XLSX importato come tabella (max 12 colonne, 200 righe) con la nota sulla fonte."""
    import csv
    import io

    from . import documents

    d = documents.get_document(db, user, document_id)
    if d.kind not in ("csv", "xlsx"):
        raise ValidationFailedError("Solo i documenti CSV o XLSX possono diventare tabelle.")
    raw = documents.file_bytes(settings, d)
    rows: list[list[str]] = []
    if d.kind == "csv":
        text = raw.decode("utf-8-sig", errors="replace")
        head = text.split("\n", 1)[0]
        delim = ";" if head.count(";") >= head.count(",") else ","
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    else:
        import openpyxl

        ws = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True).worksheets[0]
        rows = [["" if c is None else str(c).strip() for c in r] for r in ws.iter_rows(values_only=True)]
    # la tabella finisce alla prima riga vuota; dopo possono esserci righe «Fonte;…» e «URL;…»
    table: list[list[str]] = []
    tail: list[list[str]] = []
    for r in rows:
        if not any(r):
            if table:
                tail = rows[rows.index(r) + 1:]
                break
            continue
        table.append(r)
    if not table:
        raise ValidationFailedError("Il file non contiene una tabella leggibile.")
    meta = {r[0].strip().lower(): r[1].strip() for r in tail if len(r) >= 2}
    source_note = ""
    if meta.get("fonte"):
        source_note = "Fonte: " + meta["fonte"] + (f" — {meta['url']}" if meta.get("url") else "")
    elif d.source_id:
        src = db.get(Source, d.source_id)
        source_note = "Fonte: " + format_citation(src) if src else ""
    else:
        source_note = f"Fonte: documento «{d.title}»" + (f" — {d.license_note}" if d.license_note else "")
    columns = table[0][:12]
    body = [(r + [""] * len(columns))[: len(columns)] for r in table[1:201]]
    return DocTable(caption=d.title[:300], columns=columns, rows=body, source_note=source_note[:600], truncated=len(table) - 1 > 200 or len(table[0]) > 12)


# --- Da una ricerca della War Room ------------------------------------------------------------------


CLAIM_LABEL = {"documented_fact": "Fatto documentato", "interpretation": "Interpretazione", "hypothesis": "Ipotesi", "estimate": "Stima", "missing": "Dato mancante",
               "to_verify": "Da verificare"}
_PRIMARY_TITLE = re.compile(r"\b(regolament|decision|direttiv|trattato|treaty|regulation|directive|hansard|oireachtas|resoconto|"
                            r"gazzetta|official journal|celex|legge|decreto|statut|verbale|minutes|parliament|parlament|camera de|"
                            r"foreign relations of the united states|frus|statutes at large|public law|house of commons|house of lords|"
                            r"debates|bollettino|relazione annuale|considerazioni finali|banca d.italia|bank of england|bundesbank|"
                            r"accordo|agreement|convenzione|convention|act\b|senato|senate|congress|normattiva|archivio|archive)", re.I)
_SECONDARY_HINT = re.compile(r"(wikipedia|enciclopedia|encyclopedia|treccani|britannica|blog|manuale|handbook|history of|storia di)", re.I)


def classify_evidence(src) -> str:
    """Classificazione automatica di una fonte non classificata: atti, testi normativi, resoconti e statistiche
    ufficiali d'epoca → primaria; enciclopedie, libri, articoli, capitoli, pagine web → secondaria; altrimenti "".

    Le enciclopedie (anche Wikipedia) restano secondarie anche quando il titolo nomina un trattato o una legge."""
    hay = " ".join(str(getattr(src, k, "") or "") for k in ("title", "publisher", "container", "url"))
    if _SECONDARY_HINT.search(hay):
        return "secondary"
    if src.source_type in ("archive", "dataset"):
        return "primary"
    if _PRIMARY_TITLE.search(hay):
        return "primary"
    if src.source_type in ("book", "article", "chapter", "web"):
        return "secondary"
    return ""


def _mode_line(run) -> str:
    if run.mode != "ai":
        return "- Modalità: motore locale, senza modelli AI"
    used = list(dict.fromkeys(f"{s.provider}, {s.model}" if s.model else s.provider
                              for s in run.steps if s.executor == "ai" and s.status == "executed" and s.provider))
    name = "; ".join(used) if used else run.provider + (", " + run.model if run.model else "")
    ok = sum(1 for s in run.steps if s.executor == "ai" and s.status == "executed")
    ko = sum(1 for s in run.steps if s.executor == "ai" and s.status == "failed")
    if ko and not ok:
        return f"- Modalità: AI richiesta ({name}), ma nessuna richiesta è riuscita: tutto il lavoro è stato svolto dagli agenti locali"
    if ko:
        return f"- Modalità: mista — AI ({name}) per {ok} passaggi, agenti locali dove l'AI non è riuscita"
    return f"- Modalità: AI ({name})"


def _ai_calls_line(run) -> str:
    ok = sum(1 for s in run.steps if s.executor == "ai" and s.status == "executed")
    ko = sum(1 for s in run.steps if s.executor == "ai" and s.status == "failed")
    pauses = int((run.checkpoint or {}).get("pauses", 0))
    if not ok and not ko:
        return "- Richieste al modello AI: nessuna (motore locale)."
    line = f"- Richieste al modello AI: {ok} riuscite, {ko} non riuscite"
    return line + (f"; {pauses} {'pausa' if pauses == 1 else 'pause'} per il limite di richieste del fornitore." if pauses else ".")


def _short(text: str, n: int) -> str:
    """Testo accorciato a fine parola, con «…» (mai «del 24 giugno 198»)."""
    text = (text or "").strip()
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0].rstrip(",;:—- ")
    return cut + "…"


def _step_label(step) -> str:
    """Come la Metodologia dichiara un agente: mai «ai» se il modello non ha prodotto il risultato."""
    if step.status == "skipped":
        return "non eseguito"
    if step.status == "failed":
        return f"{step.executor} non riuscito"
    return step.executor


def _analysis_text(claims: list[dict], cite) -> str:
    """Analisi per tappe (sottotitolo per ogni tappa, in ordine cronologico) e poi la lettura d'insieme."""
    def line(c):
        return f"[{CLAIM_LABEL.get(c['type'], c['type'])}] {c['text']} {cite(c.get('evidence', []))}".strip()

    shown = [c for c in claims if c["type"] not in ("missing", "to_verify") and not _is_absence(c)]
    if not any(c.get("stage") for c in shown):
        return "\n\n".join(line(c) for c in shown)
    parts, current = [], None
    for c in [c for c in shown if c.get("stage")]:
        if c["stage"] != current:
            current = c["stage"]
            parts.append(f"### {current}")
        parts.append(line(c))
    rest = [c for c in shown if not c.get("stage")]
    if rest:
        parts.append("### Lettura d'insieme")
        parts += [line(c) for c in rest]
    return "\n\n".join(parts)


def _is_absence(c: dict) -> bool:
    """Affermazione che dichiara un dato assente («le fonti non contengono…»): appartiene ai Limiti, non all'Analisi."""
    return c.get("type") != "missing" and bool(_SAYS_ABSENT.search(c.get("text", "")))


_FIG = re.compile(r"\d+(?:[.,]\d+)*")


def _figs(text: str) -> list[str]:
    """Cifre significative di una frase (non gli anni né i numeri di una cifra), normalizzate: 2.713,6 = 2713,6 = 2713.6."""
    out = []
    for n in _FIG.findall(_CITE.sub("", text)):
        k = n.replace(".", "").replace(",", "")
        if len(k) >= 3 and not re.fullmatch(r"1[5-9]\d\d|20[0-4]\d", n):
            out.append(k)
    return out


def _near_twin(text: str, claims: list[dict]) -> dict | None:
    """La stessa affermazione detta due volte con parole diverse:
    - stesse cifre (almeno 4, e il 70% di quelle della frase più breve): la tabella degli aiuti in inglese e in italiano;
    - oppure almeno il 70% delle radici delle parole della più breve nell'altra, con lunghezze simili e almeno 8 parole
      («Marshall propose…» / «Marshall affermò…»). Misurato sui doppioni veri della prova del 16/12 (77%)."""
    from ..research.text import stem, terms

    w = {stem(t) for t in terms(text)}
    fw = _figs(text)
    for c in claims:
        other = c.get("text", "")
        fo = _figs(other)
        if len(fw) >= 4 and len(fo) >= 4:
            shared = len(set(fw) & set(fo))
            if shared >= 4 and shared / min(len(set(fw)), len(set(fo))) >= 0.7:
                return c
        if len(w) < 8:
            continue
        o = {stem(t) for t in terms(other)}
        # Lunghezze simili: una critica che riprende un fatto e aggiunge un'obiezione non è un doppione.
        if len(o) >= 8 and max(len(w), len(o)) <= 1.5 * min(len(w), len(o)) and len(w & o) / min(len(w), len(o)) >= 0.7:
            return c
    return None


_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý«\[])")


class _Absence:
    @staticmethod
    def search(text: str):
        from ..agents.completeness import is_absence

        return is_absence(text) or None


_SAYS_ABSENT = _Absence()


_CAUSAL = re.compile(r"in seguito (?:a|al|alla|alle|ai|agli)\b|a seguito d\w*|a causa d\w*|grazie a\w*|per effetto d\w*|"
                     r"di conseguenza|determinando|provoc\w+|portò a|portarono a|ne derivò|conseguenza", re.I)


def grounded_prose(text: str, claims: list[dict]) -> tuple[str, list[str]]:
    """Testo libero dell'AI (abstract, conclusioni) ridotto alle frasi fondate sulle affermazioni del rapporto: si tolgono
    le frasi con cifre che nessuna affermazione mostrata contiene e le frasi che dichiarano lacune (stanno nei Limiti,
    dove ogni lacuna è controllata contro le evidenze). Restituisce il testo e le frasi tolte."""
    from ..agents.completeness import _SAYS_ABSENT

    from ..research.text import terms

    shown = [c for c in claims if c.get("type") not in ("missing", "to_verify") and not _SAYS_ABSENT.search(c.get("text", ""))]
    facts = [c for c in shown if c.get("type") in ("documented_fact", "estimate")]
    allowed = {n.replace(".", "").replace(",", "") for c in shown for n in _NUM.findall(_CITE.sub("", c.get("text", "")))}
    # Le frasi della prosa si fondano sui fatti documentati: un'interpretazione debole non diventa «in base alle fonti».
    vocab = {w for c in (facts or shown) for w in terms(c.get("text", ""))}
    linked = " ".join(c.get("text", "") for c in facts).lower()
    keep, dropped = [], []
    for sent in _SENT.split(text.strip()):
        if not sent.strip():
            continue
        nums = [n for n in _NUM.findall(_CITE.sub("", sent)) if n.replace(".", "").replace(",", "") not in allowed]
        content = {w for w in terms(sent) if len(w) > 3}
        # Una frase dell'AI deve parlare delle cose che le affermazioni dicono: almeno metà delle sue parole di contenuto.
        ungrounded = len(content) >= 4 and len(content & vocab) / len(content) < 0.5
        # Un nesso causale («in seguito alle indicazioni di Dillon, il NSC stabilì…») solo se un fatto lo scrive.
        causal = [m.group(0).lower() for m in _CAUSAL.finditer(sent)]
        invented = any(k not in linked for k in causal)
        if nums or _SAYS_ABSENT.search(sent) or ungrounded or invented or _twin_of_unshown(sent, claims) or _pct_wrong_years(sent, shown):
            dropped.append(sent)
        else:
            keep.append(sent)
    return " ".join(keep).strip(), dropped


_YEAR_RX = re.compile(r"\b(1[5-9]\d\d|20[0-4]\d)\b")
_PCT_RX = re.compile(r"[+-]?\s?(\d+(?:[.,]\d+)?)\s?%")


def _pct_wrong_years(sent: str, shown: list[dict]) -> bool:
    """Una percentuale riportata con anni diversi da quelli a cui la riferisce l'affermazione: «Regno Unito +7,9% nel
    1947-1952» quando +7,9% è il 1947-1951 (nel 1947-1952 è +7,4%). Gli anni della percentuale nell'affermazione sono
    quelli scritti poco prima; devono comparire tutti negli anni della frase."""
    years_s = set(_YEAR_RX.findall(sent))
    if not years_s:
        return False
    for m in _PCT_RX.finditer(sent):
        key = m.group(1).replace(",", ".")
        spans = []
        for c in shown:
            t = c.get("text", "")
            for mc in _PCT_RX.finditer(t):
                if mc.group(1).replace(",", ".") == key:
                    spans.append(set(_YEAR_RX.findall(t[max(0, mc.start() - 110):mc.start()])))
        spans = [y for y in spans if y]
        if spans and not any(y <= years_s for y in spans):
            return True
    return False


def _twin_of_unshown(sent: str, claims: list[dict]) -> bool:
    """La frase ripete un'affermazione che sta nei Limiti (da verificare o mancante): non può stare anche nel testo."""
    return _near_twin(sent, [c for c in claims if c.get("type") in ("missing", "to_verify")]) is not None


def _cite_where_figures_are(claims: list[dict], ev: dict) -> int:
    """Un'affermazione sui valori di una serie non si cita con un documento che quei valori non li contiene (il PIL
    attribuito al Foreign Assistance Act): se tutte le cifre sono nelle serie citate, i passaggi senza nessuna di quelle
    cifre escono dalle citazioni dell'affermazione."""
    from ..agents.workflow import _figures

    n = 0
    for c in claims:
        ids = [i for i in c.get("evidence", []) if i in ev]
        series = [ev[i] for i in ids if ev[i].get("kind") == "series"]
        if not series:
            continue
        vals = [x for e in series for _, x in ((e.get("stats") or {}).get("window") or {}).get("values") or [] if x is not None]
        figs = [v for v, pos in _figures(c.get("text", "")) if not 1800 <= v <= 2100 and "%" not in c["text"][pos:pos + 12]]
        if not figs or not all(any(abs(w - v) <= max(abs(v) * 0.001, 0.0001) for w in vals) for v in figs):
            continue
        keep = [i for i in ids if ev[i].get("kind") != "passage"
                or any(abs(w - v) <= max(abs(v) * 0.001, 0.0001) for w, _ in _figures(ev[i].get("text", "")) for v in figs)]
        if len(keep) < len(ids):
            c["evidence"], n = keep, n + 1
    return n


_RANK = {"to_verify": 0, "missing": 0, "hypothesis": 1, "interpretation": 2, "estimate": 3, "documented_fact": 4}


def one_class(claims: list[dict]) -> int:
    """Stessa affermazione con piccole varianti e classi diverse (es. «propose» fatto documentato, «stabilì» da
    verificare): resta una sola copia, con la classe più prudente. Restituisce quante copie sono state tolte."""
    out: list[dict] = []
    removed = 0
    for c in claims:
        twin = _near_twin(c.get("text", ""), out)
        if twin is None:
            out.append(c)
            continue
        removed += 1
        from ..agents.completeness import is_english

        rc, rt = _RANK.get(c.get("type"), 2), _RANK.get(twin.get("type"), 2)
        # La copia più prudente prende il posto dell'altra; a parità, quella in italiano (non «Belgium/Luxembourg»).
        more = len(set(_NUM.findall(c.get("text", "")))) > len(set(_NUM.findall(twin.get("text", ""))))
        # La copia più prudente prende il posto dell'altra; a parità, quella in italiano (non «Belgium/Luxembourg») e
        # quella con più cifre (i due terzi dei 450 milioni E i 180 milioni «in più», non solo i primi).
        if rc < rt or (rc == rt and ((is_english(twin.get("text", "")) and not is_english(c.get("text", ""))) or more)):
            out[out.index(twin)] = c
    # Una voce da verificare che fonde due affermazioni già documentate (≥ 75% delle sue radici nella loro unione):
    # le parti sono verificate una per una, la fusione è un doppione e non resta anche nei Limiti.
    from ..research.text import stem, terms

    shown = [c for c in out if c.get("type") in ("documented_fact", "interpretation", "estimate")]
    keep = []
    for c in out:
        if c.get("type") == "to_verify":
            w = {stem(t) for t in terms(c.get("text", ""))}
            parts = sorted(shown, key=lambda o: len(w & {stem(t) for t in terms(o.get("text", ""))}), reverse=True)[:2]
            union = set().union(*({stem(t) for t in terms(o.get("text", ""))} for o in parts)) if parts else set()
            if len(w) >= 12 and len(parts) == 2 and len(w & union) / len(w) >= 0.75 and \
                    all(len(w & {stem(t) for t in terms(o.get("text", ""))}) >= 5 for o in parts):
                removed += 1
                continue
        keep.append(c)
    claims[:] = keep
    return removed


_FIRMS = re.compile(r"\b(?:S\.?p\.?A\.?|Ltd\.?|Inc\.|Company|Corporation|Société|GmbH|AG)\b|\b(?:Fiat|Ansaldo|Breda|Piaggio|Macchi|Finmeccanica|"
                    r"Oto Melara|Montecatini|Dassault|Renault|Schneider|Krupp|Vickers|Rolls-Royce|Hawker|Fiat-|Alfa Romeo)\b")


def _report_claims(claims: list[dict], run, year_of=None) -> list[dict]:
    """Le affermazioni della War Room che entrano nel rapporto, ripassate dal cancello con le regole di oggi (anche per
    una War Room già approvata): niente interpretazioni deboli, niente «di questi» che la fonte non scrive, PNL e anno
    delle tappe corretti sulle fonti."""
    from ..agents import gate
    from ..agents.workflow import _doc_year

    ev = {e["id"]: e for e in run.evidence}
    forms = __import__("nexus.agents.completeness", fromlist=["key_phrases"]).key_phrases(run.question, run.evidence)
    out, weak = [], []
    for c in claims:
        t = c.get("type")
        if t in ("documented_fact", "estimate", "interpretation") and gate.check(c, ev, forms):
            continue
        if t == "interpretation" and c.get("support") in ("weak", "none"):
            weak.append(c)  # un'interpretazione debole («prima del 1952 le commesse erano regolate…») non va nel rapporto…
            continue
        src = " ".join(ev[i].get("text", "") for i in c.get("evidence", []) if i in ev)
        if re.search(r"Gross National Product|\bGNP\b", src) and not re.search(r"Gross Domestic|\bGDP\b", src):
            c["text"] = re.sub(r"\b[Pp]rodotto [Ii]nterno [Ll]ordo\b(?: \(PIL\))?|\bPIL\b", "prodotto nazionale lordo (PNL)", c.get("text", ""))
        out.append(c)
    # …tranne quando è l'unica affermazione, ritrovata alla lettera nella fonte, su un documento della ricerca (la legge del
    # 1951 restava senza citazioni: il trasferimento del 10% tra titoli è testo esplicito della legge).
    doc = lambda c: {(ev[i].get("ref") or {}).get("document_id") for i in c.get("evidence", []) if i in ev}  # noqa: E731
    covered = set().union(*[doc(c) for c in out]) if out else set()
    for c in weak:
        if re.search(r"\d", c.get("text", "")) and doc(c) - covered:
            out.append(c)
            covered |= doc(c)
    # Le tappe in ordine di anno (un'affermazione reintegrata non va in fondo, dopo il 1954).
    out.sort(key=lambda c: (c.get("stage") or "9999")[:4] if (c.get("stage") or "")[:4].isdigit() else "9999")
    # Anno delle tappe dalla data dei documenti (una War Room vecchia aveva «1954» per un memorandum del 1952).
    for c in out:
        st = c.get("stage")
        cited = [ev[i] for i in c.get("evidence", []) if i in ev and ev[i].get("kind") == "passage"]
        if st and cited and re.match(r"\d{4} — ", st):
            # La data del documento: l'intestazione del passaggio, poi l'anno della scheda bibliografica, poi il testo.
            head = re.match(r"\s*(?:[A-Z][A-Za-z .]{2,40},\s+)?(?:January|February|March|April|May|June|July|August|September|October|"
                            r"November|December)\s+\d{1,2},\s*(1[5-9]\d\d|20\d\d)", cited[0].get("text", ""))
            y = int(head.group(1)) if head else (year_of(cited[0]) if year_of else None) \
                or _doc_year(cited[0].get("doc_title") or "", [e.get("text", "") for e in cited])
            if y:
                c["stage"] = f"{y} — " + st.split(" — ", 1)[1]
    return out


def _question_gaps(run, claims: list[dict], more: list[dict] | None = None) -> list[dict]:
    """La domanda chiede che cosa le fonti non permettono di stabilire, ma il rapporto non dichiara lacune: si aggiungono
    quelle che si possono dimostrare (nessun importo sul tema per un paese della domanda; nessuna impresa nominata)."""
    from ..agents import completeness as cp

    if any(c.get("type") == "missing" for c in claims) or not cp._GAP_Q.search(run.question or ""):
        return []
    shown = [dict(c) for c in claims if c.get("type") in ("documented_fact", "estimate")]
    phrases = cp.key_phrases(run.question, run.evidence)
    topical = [c for c in shown if not phrases or any(cp._has(f, c.get("text", "")) for f in phrases)]
    gaps: list[dict] = []
    # Si guardano anche gli altri passaggi dei documenti raccolti: una lacuna non si dichiara se un documento del progetto
    # ha l'importo (i 112 milioni «Plan K» per il Regno Unito stavano in un passaggio non scelto come evidenza).
    cp.add_country_gaps(topical, list(run.evidence) + list(more or []), run.question)
    gaps += [c for c in topical if c.get("type") == "missing"]
    if re.search(r"\bimpres", run.question or "", re.I) and not any(_FIRMS.search(c.get("text", "")) for c in shown) \
            and not any(_FIRMS.search(e.get("text", "")) for e in run.evidence if e.get("kind") == "passage"):
        gaps.append({"type": "missing", "evidence": [], "support": "none", "coverage": 0.0,
                     "text": "Le fonti raccolte non nominano le singole imprese che ricevettero i contratti.",
                     "note": "Lacuna dimostrata: nessuna fonte raccolta nomina un'impresa."})
    return gaps


def _conclusions(res: dict, claims: list[dict], cite) -> str:
    """Conclusioni dalla sintesi; se manca, solo le affermazioni documentate e sostenute, con le citazioni (niente testo nuovo)."""
    # Niente prosa libera dell'AI nelle conclusioni: nel rapporto 22 conteneva nessi causali capovolti e giudizi d'impatto
    # senza fonte. Le conclusioni sono i fatti documentati, tappa per tappa, con le citazioni.
    if any(c.get("stage") for c in claims):
        # Una riga per tappa (il primo fatto documentato) e la lettura d'insieme: la risposta segue tutta la cronologia.
        # Per ogni tappa il fatto con più cifre (i 684 milioni, i 13 milioni sui 400), in ordine di anno; niente ripetizioni.
        best: dict = {}
        for c in claims:
            st = c.get("stage")
            if st and c.get("type") == "documented_fact" and not _is_absence(c):
                score = len(set(_NUM.findall(c.get("text", ""))))
                if st not in best or score > best[st][0]:
                    best[st] = (score, c)
        order = sorted(best, key=lambda st: (st[:4] if st[:4].isdigit() else "9999"))
        lines, used = [], set()
        for st in order:
            c = best[st][1]
            used.add(c["text"][:120])
            lines.append(f"- {st}: {c['text']} {cite(c.get('evidence', []))}".rstrip())
        lines += [f"- {c['text']} {cite(c.get('evidence', []))}".rstrip() for c in claims
                  if not c.get("stage") and c.get("type") in ("interpretation", "documented_fact") and not _is_absence(c)
                  and c["text"][:120] not in used and _near_twin(c["text"], [best[st][1] for st in order]) is None][:3]
        missing = sum(1 for c in claims if c.get("type") in ("missing", "to_verify") or _is_absence(c))
        if missing:
            lines.append(f"- Punti da completare o verificare: {missing}, elencati nei Limiti.")
        return "In sintesi, tappa per tappa:\n" + "\n".join(lines)
    keep = [c for c in claims if c.get("type") == "documented_fact" and c.get("support", "strong") in ("strong", "partial")
            and not _is_absence(c)][:5]
    lines = [f"- {c['text']} {cite(c.get('evidence', []))}".rstrip() for c in keep]
    missing = sum(1 for c in claims if c.get("type") in ("missing", "to_verify") or _is_absence(c))
    if missing:
        lines.append(f"- Punti da completare o verificare: {missing}, elencati nei Limiti.")
    if not lines:
        return "[Conclusioni non generate: nessuna affermazione documentata e sostenuta dalle evidenze.]"
    return "Affermazioni documentate e sostenute dalle evidenze raccolte:\n" + "\n".join(lines)


def _introduction(db: Session, run, source_of: dict) -> str:
    """Domanda, sotto-domande della pianificazione e base documentaria (non la sola domanda ripetuta)."""
    lines = [f"Questo rapporto risponde alla domanda: «{run.question}»."]
    subs = (run.plan or {}).get("sub_questions") or []
    if subs:
        lines.append("Per rispondere la domanda è stata scomposta in: " + "; ".join(s.rstrip("?. ") for s in subs) + ".")
    docs = {e["ref"].get("document_id") for e in run.evidence if e["kind"] == "passage"}
    n_ev = sum(1 for e in run.evidence if e["kind"] == "event")
    series = [e["label"].removeprefix("Serie: ") for e in run.evidence if e["kind"] == "series"]
    classes = Counter(e.get("source_class", "") for e in run.evidence if e["kind"] == "passage")
    base = f"La base documentaria comprende {len(docs)} documenti"
    if classes.get("primary") or classes.get("secondary"):
        base += f" (passaggi da fonti primarie: {classes.get('primary', 0)}, secondarie: {classes.get('secondary', 0)})"
    base += f", {n_ev} eventi dell'archivio storico" + (f" e {len(series)} serie ({'; '.join(series)})" if series else "") + "."
    lines.append(base)
    lines.append("L'Analisi segue le tappe in ordine cronologico; i dati che i documenti non contengono sono elencati nei Limiti.")
    return " ".join(lines)


def _evidence_list(evidence: list[dict], source_of: dict, cite) -> str:
    """Evidenze raggruppate per documento: una riga per documento con le collocazioni, non una per passaggio."""
    groups: dict = {}
    for e in evidence:
        if e["kind"] == "passage":
            k = ("doc", e["ref"].get("document_id"))
            g = groups.setdefault(k, {"title": e.get("doc_title") or e["label"].rsplit(", ", 1)[0], "source": e["source"], "ids": [], "locs": []})
            g["ids"].append(e["id"])
            loc = e["label"].rsplit(", ", 1)[1] if ", " in e["label"] else ""
            if loc and loc not in g["locs"]:
                g["locs"].append(loc)
        else:
            groups[("x", e["id"])] = {"title": e["label"], "source": e["source"], "ids": [e["id"]], "locs": []}
    lines = []
    for (kind, _), g in groups.items():
        ref = f" {cite(g['ids'][:1])}" if kind == "doc" and g["ids"][0] in source_of else ""
        where = f" ({', '.join(g['locs'][:8])}{'…' if len(g['locs']) > 8 else ''})" if g["locs"] else ""
        title = g["title"] if kind == "doc" else g["title"]
        lines.append(f"- {', '.join(g['ids'])}: {title}{where} — {g['source']}{ref}")
    return "\n".join(lines)


def from_research_run(db: Session, user: User, run_id: int, settings=None, draft_unapproved: bool = False) -> Report:
    run = db.get(ResearchRun, run_id)
    if run is None or run.owner_id != user.id:
        raise NotFoundError("Ricerca non trovata.")
    if run.status != "approved" and not (draft_unapproved and run.status == "awaiting_approval"):
        raise ValidationFailedError("Solo una ricerca approvata può diventare un rapporto.",
                                    details={"status": run.status, "how": f"Approva la ricerca nella War Room (POST /api/research/runs/{run.id}/decision "
                                                                         "con decision «approve») e poi crea il rapporto."})
    ev = {e["id"]: e for e in run.evidence}
    # Le evidenze da documenti collegati a una scheda bibliografica diventano citazioni verificabili.
    source_of: dict[str, int] = {}
    for e in run.evidence:
        if e["kind"] == "passage":
            d = db.get(Document, e["ref"].get("document_id"))
            if d and d.source_id:
                source_of[e["id"]] = d.source_id

    def where(e: dict) -> str:
        """Collocazione nel documento: l'articolo se il passaggio lo contiene, altrimenti la posizione registrata da NEXUS."""
        m = re.search(r"(?m)^\s*([Aa]rticolo|ARTICOLO|[Aa]rticle|ARTICLE|[Aa]rt\.)\s*(\d{1,3}|[IVXL]{1,7})\b", e.get("text", ""))
        if m:
            return f"art. {m.group(2)}"
        label = e.get("label", "")
        return label.rsplit(", ", 1)[1] if ", " in label else ""

    def cite(ids) -> str:
        parts = []
        for i in ids:
            key = i if isinstance(i, str) else next((k for k, e in ev.items() if e["ref"].get("chunk_id") == i), None)
            if key in source_of:
                loc = where(ev[key])
                parts.append(f"[@{source_of[key]}{', ' + loc if loc else ''}]")
            elif key in ev:
                parts.append(f"({ev[key]['label']})")
        # Stessa fonte e collocazione una sola volta; al massimo 4 citazioni per frase (niente blocchi da 7).
        return " ".join(list(dict.fromkeys(parts))[:4])

    res = run.result
    def year_of(e: dict) -> int | None:
        d = db.get(Document, (e.get("ref") or {}).get("document_id"))
        src = db.get(Source, d.source_id) if d is not None and d.source_id else None
        return src.year if src is not None else None

    claims = _report_claims([dict(c) for c in res.get("claims", [])], run, year_of)
    one_class(claims)
    _cite_where_figures_are(claims, ev)
    r = create_report(db, user, ReportCreate(title=f"Ricerca: {run.question[:280]}", project_id=run.project_id), origin=f"research_run:{run.id}")
    r.contains_ai_text = run.mode == "ai"
    no_abstract = ("[Abstract non generato: la sintesi AI non è riuscita o la ricerca è in modalità locale. "
                   "Le affermazioni sostenute sono nelle sezioni Analisi e Conclusioni.]")
    abstract, dropped_abs = grounded_prose(res.get("abstract") or "", claims)
    if not re.search(r"\d", abstract):
        # Un abstract senza cifre non dice che cosa le fonti dimostrano: si aggiungono i fatti documentati con gli importi.
        money = [c for c in claims if c.get("type") == "documented_fact" and re.search(r"\d[\d.,\s]*\s?(?:milion|miliard)", c.get("text", ""))]
        extra = " ".join(c["text"].rstrip(".") + "." for c in money[:3])
        abstract = (abstract + " " + extra).strip() if extra else abstract
    from ..models import DocumentChunk

    doc_ids = {(e.get("ref") or {}).get("document_id") for e in run.evidence if e.get("kind") == "passage"} - {None}
    more = [{"kind": "passage", "text": ch.text, "doc_title": (db.get(Document, ch.document_id).title if db.get(Document, ch.document_id) else "")}
            for ch in db.scalars(select(DocumentChunk).where(DocumentChunk.document_id.in_(doc_ids)))] if doc_ids else []
    claims += _question_gaps(run, claims, more)
    series_labels = " ".join(e.get("label", "") for e in run.evidence if e.get("kind") == "series")
    if re.search(r"\bGermany\b", series_labels) and not re.search(r"West|Federal|FRG", series_labels):
        abstract = re.sub(r"\bGermania (?:occidentale|Ovest)\b", "Germania", abstract)
    by_text = {c["text"][:150]: c for c in claims}
    _META = re.compile(r"\b(?:altri agenti|gli agenti|l['’]agente|agente \w+|historian|economist|synthesizer)\b", re.I)

    def critique_line(c: dict) -> str | None:
        if _META.search(c.get("text", "")) or re.search(r"\[E\d+\]|\bE\d{1,3}\b", c.get("text", "")) \
                or re.match(r"\s*L['’]affermazione (?:che|secondo cui|per cui)", c.get("text", "")):
            return None  # discussione tra agenti, non contenuto del rapporto
        twin = by_text.get(c["text"][:150]) or _near_twin(c["text"], claims)
        if twin is not None:
            return None  # stessa affermazione già nel rapporto con la sua classe (niente «fatto» qui e «da verificare» nei Limiti)
        return f"- [{CLAIM_LABEL.get(c.get('type'), c.get('type'))}] {c['text']} {cite(c.get('evidence', []))}".rstrip()

    body = {
        "abstract": (abstract + ("\n\n[Abstract generato da modello AI; tenute solo le frasi con cifre presenti nel rapporto]"
                                 if run.mode == "ai" else "")) if abstract else no_abstract,
        "introduction": _introduction(db, run, source_of),
        "methodology": "\n".join([
            _mode_line(run),
            f"- Pianificazione: {run.plan.get('method', 'n.d.')}; query: {', '.join(run.plan.get('search_queries', []))}",
            f"- Evidenze raccolte: {len(run.evidence)} (documenti, eventi d'archivio, serie)",
            f"- Agenti: " + ", ".join(f"{s.agent} ({_step_label(s)})" for s in run.steps),
            _ai_calls_line(run),
            *([f"- Cancello finale: {len(res['excluded'])} affermazioni della War Room escluse dal rapporto perché non si ritrovano "
               "in un unico punto delle fonti (cifre, paesi, date e sigle), o perché da verificare, congetture o in inglese."]
              if res.get("excluded") else []),
            (f"- Approvata dall'utente il {run.decided_at:%d/%m/%Y}" if run.decided_at else "- Approvazione: n.d.") if run.status == "approved"
            else "- Ricerca NON ancora approvata dall'utente: bozza di lavoro, da approvare nella War Room prima dell'uso.",
        ]),
        "analysis": _analysis_text(claims, cite),
        "evidence": _evidence_list(run.evidence, source_of, cite),
        "counterarguments": "\n".join(
            [x for c in res.get("critiques", []) if c.get("type") != "missing" and (x := critique_line(c))]
            + [f"- [Controllo automatico] {x}" for x in res.get("limitations", [])]) or _no_critiques(run),
        "conclusions": _conclusions(res, claims, cite),
        "limitations": "\n".join([f"- [Dato mancante] {c['text']}" for c in claims if c["type"] == "missing"] +
                                  [f"- [Dato mancante, dichiarato dall'analisi] {c['text']}" for c in claims
                                   if c["type"] not in ("missing", "to_verify") and _is_absence(c)] +
                                  [f"- [Da verificare] {c['text']} — {c.get('note', '')}".rstrip(" —") for c in claims if c["type"] == "to_verify"]),
    }
    classified = []
    for sid in dict.fromkeys(source_of.values()):
        src = db.get(Source, sid)
        if src is not None and src.owner_id == user.id and not src.evidence_class:
            cls = classify_evidence(src)
            if cls:
                src.evidence_class = cls
                classified.append(f"«{_short(src.title, 90)}»: {'primaria' if cls == 'primary' else 'secondaria'}")
    if classified:
        body["methodology"] += ("\n- Fonti classificate automaticamente da NEXUS (atti e resoconti d'epoca = primarie; studi e pagine "
                                "divulgative = secondarie; modificabili nella scheda): " + "; ".join(classified))
    review = run.result.get("review") or []
    if review:
        body["methodology"] += "\n- Controlli finali del motore: " + " ".join(review)
    embeds, sim_note = _run_figures(db, user, run, settings)
    if sim_note:
        body["methodology"] += "\n" + sim_note
    if settings is not None and run.mode == "ai":
        notes = _ai_write(db, user, settings, run.question, body)
        if notes:
            body["methodology"] += "\n" + "\n".join(notes)
    for k in ("abstract", "analysis", "conclusions", "counterarguments", "limitations"):
        body[k] = _strip_internal(body.get(k, ""))
    for s in r.sections:
        s.body = body.get(s.key, "")
        if s.key in embeds:
            s.embeds = embeds[s.key]
    db.commit()
    db.refresh(r)
    return r


def _it_num(v: float) -> str:
    """Numero in formato italiano, senza notazione scientifica: 36220 → «36.220», 41.6 → «41,6»."""
    s = f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.2f}".rstrip("0").rstrip(".")
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _run_figures(db: Session, user: User, run, settings) -> tuple[dict, str]:
    """Grafico delle serie raccolte, tabella dei loro dati principali e una simulazione dell'Economic Laboratory."""
    from . import finance

    ids = list(dict.fromkeys(e["ref"]["series_id"] for e in run.evidence if e["kind"] == "series" and e.get("ref", {}).get("series_id")))
    series = []
    for sid in ids[:4]:
        try:
            series.append(finance.get_series(db, user, sid))
        except Exception:  # noqa: BLE001 - una serie non più visibile non blocca il rapporto
            continue
    if not series:
        return {}, ""
    from ..agents.workflow import question_window

    window = question_window(" ".join([run.question, *(run.plan or {}).get("sub_questions", [])]))
    lo, hi = (window if window else (None, None))
    units = {x.unit for x in series if x.unit}
    if len(series) > 1 and len(units) > 1:  # unità diverse: un grafico per serie, nessun confronto improprio
        analysis: list[dict] = [{"type": "series", "series_id": x.id, "start_year": lo, "end_year": hi,
                                 "caption": f"«{x.name[:150]}»" + (f", {lo}–{hi}" if lo else "") + f" ({x.unit})"} for x in series]
    else:
        analysis = [{"type": "compare", "series_ids": [x.id for x in series], "rebase": False, "start_year": lo, "end_year": hi,
                     "caption": "Le serie raccolte dalla ricerca" + (f" nella finestra della domanda ({lo}–{hi})" if lo else "")
                                + ", ciascuna con la sua fonte"}]
    rows = []
    in_window = False
    for x in series:
        obs = sorted((o for o in x.observations if o.value is not None), key=lambda o: o.date)
        if window:  # la tabella riguarda gli anni della domanda, non l'intera serie (es. dall'anno 1 al 2022)
            inside = [o for o in obs if lo <= int(str(o.date)[:4]) <= hi]
            if inside:
                obs, in_window = inside, True
        if not obs:
            continue
        first, last = obs[0], obs[-1]
        peak = max(obs, key=lambda o: o.value)
        y = lambda o: str(o.date)[:4]  # noqa: E731
        rows.append([x.name[:100], f"{y(first)}: {_it_num(first.value)}", f"{y(last)}: {_it_num(last.value)}",
                     f"{y(peak)}: {_it_num(peak.value)}", (x.unit or "")[:60]])
    if rows:
        analysis.append({"type": "table", "caption": "Dati principali delle serie (primo, ultimo e massimo valore"
                                                    + (f" nella finestra della domanda, {lo}–{hi})" if in_window else ")"),
                         "columns": ["Serie", "Primo valore", "Ultimo valore", "Massimo", "Unità"], "rows": rows,
                         "source_note": "; ".join(dict.fromkeys(x.source_label for x in series if x.source_label))[:600]})
    out = {"analysis": analysis}
    note = ""
    main = max(series, key=lambda x: len(x.observations))
    last_year = _year_of(main.end_date)
    if window and last_year is not None and last_year > window[1] + 2:
        # Domanda storica: una proiezione dall'ultimo dato (es. dal 2022 per il 1947–1952) non ha senso.
        note = (f"- Simulazione non eseguita: la domanda riguarda il {window[0] + 1}–{window[1] - 1}, mentre una simulazione "
                f"dell'Economic Laboratory partirebbe dall'ultimo dato della serie ({last_year}).")
    elif len([o for o in main.observations if o.value is not None]) >= 12:
        try:
            from ..api.schemas_lab import BootstrapIn
            from . import lab

            sim = lab.run(db, user, "monte_carlo_bootstrap",
                          BootstrapIn(title=f"Simulazione: {main.name[:150]}", series_id=main.id, years=5, n_paths=1000), settings)
            out.setdefault("conclusions", []).append({"type": "simulation", "simulation_id": sim.id,
                                   "caption": f"Economic Laboratory: 5 anni di traiettorie dalle variazioni storiche di «{main.name[:120]}» "
                                              "(bootstrap a blocchi). Esercizio di simulazione, non una previsione."})
            note = (f"- Simulazione: Economic Laboratory, bootstrap a blocchi delle variazioni storiche della serie «{main.name}» "
                    "(1.000 traiettorie, 5 anni). Le fasce sono un prodotto del modello, non probabilità degli eventi."
                    + _sim_summary(sim))
        except Exception as exc:  # noqa: BLE001 - la simulazione è un di più: se non si può fare, si dichiara
            note = f"- Simulazione non eseguita: {str(exc)[:200]}"
    return out, note


def _sim_summary(sim) -> str:
    """Il risultato della simulazione in una frase (valore iniziale, mediana e fascia 5–95% all'orizzonte), se disponibile."""
    try:
        res = sim.result or {}
        fin = (res.get("results") or res).get("final") or {}
        if fin.get("p50") is None:
            return ""
        from ..agents.workflow import fmt_num

        return (f" Risultato all'orizzonte: partenza {fmt_num(fin.get('start'))}, mediana {fmt_num(fin['p50'])}"
                + (f", fascia 5–95% {fmt_num(fin['p5'])}–{fmt_num(fin['p95'])}" if fin.get("p5") is not None and fin.get("p95") is not None else "")
                + ".")
    except Exception:  # noqa: BLE001 - la frase di riepilogo è un di più
        return ""


_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_CITE = re.compile(r"\[@\d+(?:, [^\]]+)?\]")


def _ai_write(db: Session, user: User, settings, question: str, body: dict) -> list[str]:
    """L'AI di NEXUS riscrive in prosa Abstract, Analisi e Conclusioni dai soli contenuti della ricerca.

    Controlli: devono restare tutte le citazioni [@N] e nessuna nuova; ogni cifra del testo nuovo deve esistere
    nel testo di partenza. Se un controllo fallisce, la sezione resta nella forma verificata dal motore.
    """
    from ..agents import llm
    from . import ai

    try:
        client = ai.client_for(db, user, settings)
    except llm.ProviderError:
        client = None
    if client is None:
        return ["- Stesura: nessun modello AI disponibile; il testo è il dossier del motore."]
    notes = []
    system = ("Sei il redattore di NEXUS, piattaforma di ricerca in storia economica. Scrivi in italiano accademico chiaro. "
              "Usa SOLO le informazioni del testo fornito: niente fatti, nomi, date o cifre nuove. Mantieni ESATTAMENTE ogni marcatore "
              "di citazione nella forma [@123] o [@123, art. 4] accanto alla frase che sostiene, e non aggiungerne altri. Distingui fatti, interpretazioni e "
              "ipotesi come nel testo, ma col tono e non nominando le classi: mai «fatto documentato», «interpretazione», «da verificare» "
              "o «dato mancante» come etichette nel testo. Non scrivere che cosa manca: le lacune stanno solo nei Limiti. "
              "Rispondi solo con il testo della sezione, senza titoli.")
    # Le conclusioni restano l'elenco dei fatti documentati: riscritte in prosa diventavano giudizi d'impatto e nessi causali.
    plan = [("analysis", "Riscrivi questi punti in uno o due paragrafi scorrevoli, senza aggiungere giudizi né nessi causali.", 2500)]
    for key, task, tokens in plan:
        src = body.get(key, "")
        if not src.strip() or src.startswith("["):
            continue
        # Un'analisi per tappe si riscrive un blocco alla volta (richieste piccole; i sottotitoli restano quelli del motore).
        blocks = re.split(r"(?m)^(### .+)$", src) if key == "analysis" and "### " in src else [src]
        out, kept, failed, reasons = [], 0, 0, []
        for blk in blocks:
            if not blk.strip() or blk.startswith("### "):
                out.append(blk.strip())
                continue
            allowed = blk + "\n" + question + "\n" + "\n".join(b for b in blocks if b.startswith("### "))
            prompt = f"Domanda di ricerca: {question}\n\n{task}\n\nTesto:\n{blk.strip()}"
            text, why = "", ""
            try:
                for attempt in range(2):  # un secondo tentativo con l'indicazione precisa dell'errore
                    res = client.complete(system, prompt, tokens)
                    # Le lacune stanno solo nei Limiti: le frasi che le dichiarano si tolgono dalla stesura (prima il
                    # controllo guardava anche la domanda, che chiedeva «che cosa manca?», e le lasciava passare).
                    text = _without_gaps(_strip_internal(res.text.strip()))
                    why = _unfaithful(allowed, text)  # cifre ammesse: quelle del testo, della domanda e dei sottotitoli
                    if not why:
                        break
                    prompt += (f"\n\nLa stesura precedente non è valida ({why}). Riscrivila mantenendo ogni citazione [@N] "
                               "del testo e senza cifre che il testo non contiene.")
            except llm.ProviderError as exc:
                failed += 1
                out.append(blk.strip())
                notes.append(f"- Stesura AI di una parte di «{key}» non riuscita ({str(exc)[:120]}): resta il testo del motore.")
                continue
            if not why:
                out.append(text)
                kept += 1
            else:
                failed += 1
                reasons.append(why)
                out.append(blk.strip())
        if kept:
            body[key] = "\n\n".join(x for x in out if x) + (
                "\n\n[Testo redatto dal modello AI di NEXUS sulle sole evidenze della ricerca; citazioni e cifre controllate"
                + (f"; {failed} parti restano nella forma del motore" if failed else "") + ".]")
            notes.append(f"- Stesura di «{key}»: modello AI di NEXUS ({client.provider}), {kept} parti riscritte con controllo di citazioni e cifre"
                         + (f", {failed} lasciate nella forma del motore perché non superavano i controlli ({reasons[0][:200]})."
                            if failed and reasons else "."))
        elif failed:
            notes.append(f"- Stesura AI di «{key}» scartata dai controlli ({(reasons[0] if reasons else 'errore del servizio')[:240]}): "
                         "resta il testo del motore, che riporta le stesse affermazioni con le loro citazioni.")
    fixed = 0
    for key in ("abstract", "counterarguments", "conclusions"):  # revisione dell'italiano, a contenuto invariato
        src = body.get(key, "")
        if not src.strip() or src.startswith("["):
            continue
        try:
            out = _proofread(client, src)
        except llm.ProviderError:
            out = None
        if out and out != src:
            body[key] = out
            fixed += 1
    if fixed:
        notes.append(f"- Revisione dell'italiano (modello AI di NEXUS) su {fixed} sezioni, con cifre, citazioni e contenuto controllati riga per riga.")
    if body.get("abstract", "").startswith("[Abstract non generato") and not body.get("conclusions", "").startswith("["):
        try:
            res = client.complete(system, f"Domanda di ricerca: {question}\n\nScrivi un abstract di 4-6 frasi, senza citazioni, "
                                           f"basato solo su queste conclusioni:\n{body['conclusions']}", 800)
            text = res.text.strip()
            if text and _faithful(body["conclusions"] + "\n" + question, text, citations=False):
                body["abstract"] = text + "\n\n[Abstract generato dal modello AI di NEXUS dalle conclusioni controllate]"
                notes.append("- Abstract: modello AI di NEXUS, dalle conclusioni.")
        except llm.ProviderError:
            pass
    return notes


def _proofread(client, text: str) -> str | None:
    """Correzione di grammatica e refusi con controllo riga per riga: stesse righe, stesse etichette [Classe], stesse
    citazioni, stesse cifre e almeno il 75% delle parole di contenuto. Se un controllo non passa, resta il testo originale."""
    from ..agents import prompts
    from ..research.text import terms

    res = client.complete(prompts.ROLES["proofreader"], f"Testo da correggere:\n{text}", 3000)
    new = res.text.strip()
    a, b = [x for x in text.splitlines() if x.strip()], [x for x in new.splitlines() if x.strip()]
    if len(a) != len(b):
        return None
    for x, y in zip(a, b):
        lx, ly = _LABEL_LINE.match(x), _LABEL_LINE.match(y)
        if (lx and lx.group(1)) != (ly and ly.group(1)) or _cited_ids(x) != _cited_ids(y):
            return None
        if sorted(re.findall(r"\d+", x)) != sorted(re.findall(r"\d+", y)):
            return None
        wx, wy = set(terms(x)), set(terms(y))
        if wx and len(wx & wy) / len(wx) < 0.75:
            return None
        if _SAYS_ABSENT.search(y) and not _SAYS_ABSENT.search(x):
            return None  # il revisore non può aggiungere lacune
    return "\n".join(b) if "\n" in text else " ".join(b)


def _cited_ids(text: str) -> set[str]:
    return set(re.findall(r"\[@(\d+)", text))


def _faithful(src: str, text: str, citations: bool = True) -> bool:
    return not _unfaithful(src, text, citations)


def _unfaithful(src: str, text: str, citations: bool = True) -> str:
    """Perché il testo riscritto non è fedele al testo di partenza («» = fedele): citazioni perse o nuove, cifre nuove."""
    if not text or len(text) < 40:
        return "testo vuoto o troppo breve"
    probs = []
    if citations:  # stesse fonti; la collocazione può essere riscritta
        lost, new = _cited_ids(src) - _cited_ids(text), _cited_ids(text) - _cited_ids(src)
        if lost:
            probs.append("citazioni omesse: " + ", ".join(f"[@{i}]" for i in sorted(lost)))
        if new:
            probs.append("citazioni non presenti nel testo di partenza: " + ", ".join(f"[@{i}]" for i in sorted(new)))
    nums_src = {n.replace(".", "").replace(",", "") for n in _NUM.findall(_CITE.sub("", src))}
    extra = [n for n in _NUM.findall(_CITE.sub("", text)) if n.replace(".", "").replace(",", "") not in nums_src]
    if extra:
        probs.append("cifre non presenti nel testo di partenza: " + ", ".join(dict.fromkeys(extra[:6])))
    kept_nums = {n.replace(".", "").replace(",", "") for n in _NUM.findall(_CITE.sub("", text))}
    lost = [n for n in _NUM.findall(_CITE.sub("", src)) if n.replace(".", "").replace(",", "") not in kept_nums and len(n) >= 2]
    if lost:
        probs.append("cifre omesse: " + ", ".join(dict.fromkeys(lost[:6])))  # i 180 milioni «in più» sparivano
    low_src = src.lower()
    new_links = [m.group(0) for m in _CAUSAL.finditer(text) if m.group(0).lower() not in low_src]
    if new_links:
        probs.append("nessi causali non presenti nel testo di partenza: " + ", ".join(dict.fromkeys(new_links[:3])))
    judged = [m.group(0) for m in _JUDGEMENT.finditer(text) if m.group(0).lower()[:6] not in low_src]
    if judged:
        probs.append("giudizi non presenti nel testo di partenza: " + ", ".join(dict.fromkeys(judged[:3])))
    names = [w for w in re.findall(r"(?<=[a-zà-ù,;:] )[A-Z][\w'’-]+", text) if w.lower() not in low_src]
    if names:
        probs.append("nomi non presenti nel testo di partenza: " + ", ".join(dict.fromkeys(names[:4])))
    if _SAYS_ABSENT.search(text):
        probs.append("dichiara dati mancanti (le lacune vanno solo nei Limiti)")
    if _CLASS_NAMES.search(_LABELS_RX.sub("", text)):
        probs.append("nomina le classi delle affermazioni («fatto documentato», «interpretazione»…) invece di renderle col tono")
    return "; ".join(probs)


_JUDGEMENT = re.compile(r"\b(?:rilevant\w*|significativ\w*|predominant\w*|decisiv\w*|notevol\w*|cruciale|fondamental\w*|"
                        r"diversificat\w*|ingent\w*|massicc\w*|consistent\w*|sostanzial\w*)", re.I)

# Le classi si mostrano come etichette tra parentesi quadre ([Fatto documentato]); nella prosa non si nominano.
_LABELS_RX = re.compile(r"\[(?:Fatto documentato|Interpretazione|Ipotesi|Stima|Dato mancante|Da verificare)[^\]]*\]")
_CLASS_NAMES = re.compile(r"\bfatt[oi] documentat[oi]\b|\bdat[oi] mancant[ei]\b|\b(?:come|quale) (?:interpretazione|ipotesi)\b|"
                          r"\bl['’]interpretazione (?:contenuta|riportata|fornita)\b", re.I)


def _strip_internal(text: str) -> str:
    from ..agents.completeness import strip_internal_labels

    text = re.sub(r"(?<![\w)])([+-])\s+(?=\d)", r"\1", strip_internal_labels(text))  # «+ 41,6 %» → «+41,6%»
    return re.sub(r"(\d)\s+%", r"\1%", text)


def _without_gaps(text: str) -> str:
    """Toglie da un testo in prosa le frasi che dichiarano lacune, paragrafo per paragrafo."""
    paras = []
    for para in text.split("\n\n"):
        kept = [x for x in _SENT.split(para.strip()) if x.strip() and not _SAYS_ABSENT.search(x)]
        if kept:
            paras.append(" ".join(kept))
    return "\n\n".join(paras)


# --- Appunti ------------------------------------------------------------------------------------------------


def _note_refs(db: Session, user: User, data: NoteIn) -> None:
    _project(db, user, data.project_id)
    if data.source_id is not None and not _owned(db, Source, data.source_id, user):
        raise ValidationFailedError("Fonte inesistente.")
    if data.document_id is not None and not _owned(db, Document, data.document_id, user):
        raise ValidationFailedError("Documento inesistente.")


def list_notes(db: Session, user: User, project_id: int | None = None) -> list[Note]:
    from . import sharing

    if project_id is not None:
        sharing.require(db, user, project_id, "viewer")
        stmt = select(Note).where(Note.project_id == project_id)
    else:
        stmt = select(Note).where(Note.owner_id == user.id)
    return list(db.scalars(stmt.order_by(Note.updated_at.desc())))


def create_note(db: Session, user: User, data: NoteIn) -> Note:
    _note_refs(db, user, data)
    n = Note(owner_id=user.id, **data.model_dump())
    db.add(n)
    db.commit()
    db.refresh(n)
    return n


def update_note(db: Session, user: User, note_id: int, data: NoteIn) -> Note:
    n = _owned(db, Note, note_id, user)
    if n is None:
        raise NotFoundError("Appunto non trovato.")
    _note_refs(db, user, data)
    for k, v in data.model_dump().items():
        setattr(n, k, v)
    db.commit()
    db.refresh(n)
    return n


def delete_note(db: Session, user: User, note_id: int, confirm: bool) -> None:
    n = _owned(db, Note, note_id, user)
    if n is None:
        raise NotFoundError("Appunto non trovato.")
    if not confirm:
        raise ConfirmationRequiredError("Eliminare un appunto richiede conferma (confirm=true).")
    db.delete(n)
    db.commit()
