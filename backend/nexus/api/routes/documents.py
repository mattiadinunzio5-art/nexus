from typing import Annotated, Literal

from pydantic import BaseModel, Field

from fastapi import APIRouter, File, Form, Query, UploadFile, status

from ...services import documents as svc
from ..deps import DB, AppSettings, CurrentUser
from ..schemas_finance import SeriesCategory, SeriesDetailOut
from ..schemas_research import ChunkOut, DocumentOut, DocumentUpdate, GutenbergImportIn

router = APIRouter(prefix="/documents", tags=["documents"])


class TableSeriesIn(BaseModel):
    column: int = Field(ge=0, le=20)
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(default="", max_length=100)
    category: SeriesCategory = "other"


@router.get("", response_model=list[DocumentOut])
def list_documents(db: DB, user: CurrentUser, project_id: int | None = None,
                   category: Literal["source_material", "user_work", "dataset"] | None = None,
                   origin: Literal["mine", "library"] | None = None):
    return svc.list_documents(db, user, project_id, category, origin)


@router.post("", response_model=DocumentOut, status_code=status.HTTP_201_CREATED,
             summary="Importa un documento (PDF, DOCX, CSV, XLSX, TXT, MD)")
async def upload(
    db: DB,
    user: CurrentUser,
    settings: AppSettings,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=300)] = None,
    category: Annotated[Literal["source_material", "user_work", "dataset"], Form()] = "source_material",
    project_id: Annotated[int | None, Form()] = None,
    author: Annotated[str, Form(max_length=300)] = "",
    create_source: Annotated[bool, Form()] = False,
    source_url: Annotated[str, Form(max_length=1000)] = "",
):
    limit = settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    doc = svc.import_bytes(
        db, user, settings, filename=file.filename or "documento", data=data, title=(title or "").strip() or None,
        category=category, project_id=project_id, author=author.strip(),
    )
    if create_source and not doc.source_id:
        # Scheda bibliografica creata e collegata insieme al caricamento (titolo, autore, anno dal titolo, URL), con la classe
        # primaria/secondaria proposta da NEXUS: tutto modificabile nella Bibliografia.
        from ...agents.workflow import _title_year
        from ...api.schemas_research import SourceIn
        from ...services import sources
        from ...services.studio import classify_evidence

        src = sources.create_source(db, user, SourceIn(title=doc.title[:500], authors=[author.strip()] if author.strip() else [],
                                                        year=_title_year(doc.title), url=source_url.strip(),
                                                        source_type="web" if source_url.strip() else "other"))
        src.evidence_class = classify_evidence(src)
        doc.source_id = src.id
        if project_id:
            from ...services import project_scope

            try:
                project_scope.add(db, user, project_id, "source", src.id)
            except Exception:  # noqa: BLE001 - già collegata o progetto in sola lettura: la scheda resta comunque
                db.rollback()
        db.commit()
        db.refresh(doc)
    return doc


@router.post("/gutenberg", response_model=DocumentOut, status_code=status.HTTP_201_CREATED,
             summary="Importa un singolo testo da Project Gutenberg (su richiesta dell'utente)")
def import_gutenberg(data: GutenbergImportIn, db: DB, user: CurrentUser, settings: AppSettings):
    return svc.import_gutenberg(db, user, settings, data.ebook_id, data.title, data.author, data.project_id)


def _trash_out(t) -> dict:
    return {"id": t.id, "document_id": t.document_id, "title": t.title, "filename": t.filename, "kind": t.kind, "size_bytes": t.size_bytes,
            "deleted_at": t.created_at.isoformat(), "purge_after": t.purge_after.isoformat(), "recoverable": bool(t.trash_key)}


@router.get("/trash", summary="Cestino: documenti eliminati ancora recuperabili")
def list_trash(db: DB, user: CurrentUser) -> list[dict]:
    from ...services import filesafety

    return [_trash_out(t) for t in filesafety.list_trash(db, user)]


@router.post("/trash/{trash_id}/restore", response_model=DocumentOut, summary="Ripristina un documento dal cestino (contenuto verificato con SHA-256)")
def restore_from_trash(trash_id: int, db: DB, user: CurrentUser, settings: AppSettings):
    from ...services import filesafety

    return filesafety.restore(db, user, settings, trash_id)


@router.delete("/trash/{trash_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Elimina definitivamente dal cestino (verificato)")
def purge_from_trash(trash_id: int, db: DB, user: CurrentUser, settings: AppSettings, confirm: bool = False) -> None:
    from ...services import filesafety

    filesafety.purge_one(db, user, settings, trash_id, confirm)


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: int, db: DB, user: CurrentUser):
    return svc.get_document(db, user, document_id)


@router.patch("/{document_id}", response_model=DocumentOut)
def update_document(document_id: int, data: DocumentUpdate, db: DB, user: CurrentUser):
    return svc.update_document(db, user, document_id, data)


@router.get("/{document_id}/chunks", response_model=list[ChunkOut])
def get_chunks(document_id: int, db: DB, user: CurrentUser, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    return svc.get_chunks(db, user, document_id, offset, limit)


@router.get("/{document_id}/file", summary="Scarica il file originale")
def download(document_id: int, db: DB, user: CurrentUser, settings: AppSettings):
    d = svc.get_document(db, user, document_id)
    from urllib.parse import quote

    from fastapi import Response

    media = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv", "txt": "text/plain", "md": "text/markdown"}
    return Response(svc.file_bytes(settings, d), media_type=media.get(d.kind, "application/octet-stream"),
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(d.filename)}"})


@router.delete("/{document_id}", summary="Elimina (recuperabile dal cestino): completata solo dopo la verifica sullo storage")
def delete_document(document_id: int, db: DB, user: CurrentUser, settings: AppSettings, confirm: bool = False) -> dict:
    return svc.delete_document(db, user, settings, document_id, confirm)


@router.post("/{document_id}/extract", summary="Proposte AI di eventi, entità e relazioni, ciascuna con il passaggio che la sostiene")
def extract(document_id: int, db: DB, user: CurrentUser, settings: AppSettings, apply: bool = False) -> dict:
    """Con ``apply=true`` le proposte controllate vengono anche aggiunte (eventi «da verificare»): niente click uno per uno."""
    from ...services import assist

    out = assist.extract_from_document(db, user, settings, document_id)
    if apply:
        out["applied"] = assist.apply_proposals(db, user, document_id, out)
    return out


@router.get("/{document_id}/tables", summary="Tabelle di dati (data + numeri) trovate nel testo del documento")
def document_tables(document_id: int, db: DB, user: CurrentUser):
    from ...services import doc_tables

    return doc_tables.find_tables(db, user, document_id)


@router.post("/{document_id}/tables/{index}/series", status_code=status.HTTP_201_CREATED, response_model=SeriesDetailOut,
             summary="Crea una serie da una colonna di una tabella del documento (fonte: documento e pagina)")
def table_to_series(document_id: int, index: int, data: TableSeriesIn, db: DB, user: CurrentUser):
    from ...services import doc_tables, finance

    s, warnings = doc_tables.create_series(db, user, document_id, index, data.column, data.name, data.unit, data.category)
    out = finance.to_out(db, s, detail=True)
    out.import_warnings = warnings
    return out
