"""Feedback strutturato di chi prova NEXUS.

Il modulo è aperto anche senza account: i docenti che ricevono un rapporto per email non hanno un accesso a NEXUS.
Per questo l'invio è limitato (dimensioni, numero di invii per indirizzo IP, campo nascosto contro i bot) e la lettura
è riservata agli amministratori, che ricevono una notifica per ogni feedback nuovo.
"""

from __future__ import annotations

import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select

from ...core.errors import NexusError, ValidationFailedError
from ...models import Feedback, User
from ...services import notifications
from ..deps import DB, AdminUser, request_token

router = APIRouter(prefix="/feedback", tags=["feedback"])

Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class FeedbackIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    email: Short = ""
    role: Literal["docente", "ricercatore", "dottorando", "studente", "altro"] = "altro"
    affiliation: Short = ""
    subject: Short = ""
    tried: Long = ""
    helped: Long = ""
    wrong: Long = ""
    missing: Long = ""
    use_again: Literal["si", "forse", "no", ""] = ""
    value: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    usefulness: int | None = Field(default=None, ge=1, le=5)
    accuracy: int | None = Field(default=None, ge=1, le=5)
    contact_ok: bool = False
    lang: Literal["it", "en"] = "it"
    source: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    # Campo nascosto nel modulo: una persona lo lascia vuoto, i bot lo riempiono.
    website: str = ""


class FeedbackOut(BaseModel):
    id: int
    name: str
    email: str
    role: str
    affiliation: str
    subject: str
    tried: str
    helped: str
    wrong: str
    missing: str
    use_again: str
    value: str
    usefulness: int | None
    accuracy: int | None
    contact_ok: bool
    lang: str
    source: str
    created_at: str


class TooManyError(NexusError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "too_many"


class _Limiter:
    """Al massimo `max` invii per indirizzo in `window` secondi (in memoria, per processo)."""

    def __init__(self, max_hits: int = 5, window: int = 3600):
        self.max, self.window = max_hits, window
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            if len(hits) >= self.max:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True


limiter = _Limiter()


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


def _author(request: Request, db) -> User | None:
    """L'utente con account, se il modulo è inviato da dentro NEXUS; altrimenti nessuno (invio anonimo)."""
    if not request_token(request):
        return None
    from ..deps import get_current_user

    try:
        return get_current_user(request, db)
    except Exception:  # token scaduto o di prova: il feedback si accetta lo stesso, senza autore
        return None


def _out(f: Feedback) -> FeedbackOut:
    return FeedbackOut(**{k: getattr(f, k) for k in FeedbackOut.model_fields if k != "created_at"},
                       created_at=f.created_at.isoformat())


@router.post("", status_code=status.HTTP_201_CREATED, summary="Invia un feedback (anche senza account)")
def create_feedback(data: FeedbackIn, request: Request, db: DB) -> dict:
    if data.website:
        return {"ok": True}  # bot: si risponde come se fosse andato a buon fine, senza salvare nulla
    answers = (data.tried, data.helped, data.wrong, data.missing, data.value, data.use_again)
    if not any(answers) and data.usefulness is None and data.accuracy is None:
        raise ValidationFailedError("Rispondi ad almeno una domanda.")
    if not limiter.allow(_client_ip(request)):
        raise TooManyError("Troppi invii da questo indirizzo: riprova tra un'ora.")
    author = _author(request, db)
    fields = data.model_dump(exclude={"website"})
    if author is not None:
        fields["name"] = fields["name"] or (author.display_name or "")
        fields["email"] = fields["email"] or (author.email or "")
    fb = Feedback(user_id=author.id if author else None, **fields)
    db.add(fb)
    db.flush()
    who = fb.name or fb.email or "anonimo"
    where = f" ({fb.affiliation})" if fb.affiliation else ""
    for admin in db.scalars(select(User).where(User.role.in_(("admin", "owner")))):
        notifications.create(db, admin, f"Nuovo feedback da {who}{where}",
                             f"Lo userebbe di nuovo: {fb.use_again or '—'} · utilità {fb.usefulness or '—'}/5 · "
                             f"affidabilità {fb.accuracy or '—'}/5. Leggilo in Amministrazione, in fondo alla pagina.")
    db.commit()
    return {"ok": True, "id": fb.id}


@router.get("", response_model=list[FeedbackOut], summary="Tutti i feedback ricevuti (solo amministratori)")
def list_feedback(db: DB, admin: AdminUser) -> list[FeedbackOut]:
    rows = db.scalars(select(Feedback).order_by(Feedback.created_at.desc()).limit(500))
    return [_out(f) for f in rows]
