"""Dipendenze FastAPI condivise."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..database.session import Database
from ..models import User
from ..security.identity import ensure_local_user


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_db(request: Request) -> Iterator[Session]:
    yield from get_database(request).session()


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def request_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    from ..services.auth import COOKIE_NAME

    return request.cookies.get(COOKIE_NAME)


def get_current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "local":
        return ensure_local_user(db)
    from ..services import auth, demo

    token = request_token(request)
    if demo.is_demo_token(token):
        return _demo_user(request, db, settings, token)
    if settings.auth_mode == "supabase":
        from ..security import supabase_auth

        token = request_token(request)
        if not token:
            raise auth.AuthError("Accesso richiesto.")
        if token.startswith(auth.ASSISTANT_PREFIX):
            # Token per l'assistente: creato dall'utente in Account, dura 30 giorni, revocabile.
            user, session = auth.user_from_token(db, token)
            request.state.session_id = session.id
            return user
        user = supabase_auth.user_for(db, settings, supabase_auth.verify_token(settings, token))
        request.state.session_id = None
        return user
    user, session = auth.user_from_token(db, request_token(request))
    request.state.session_id = session.id
    return user


def _demo_user(request: Request, db: Session, settings: Settings, token: str) -> User:
    from ..services import auth, demo

    if not settings.demo_enabled:
        raise auth.AuthError("La demo non è disponibile.")
    lang = demo.check_token(settings, token)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path not in demo.DEMO_ALLOWED_WRITES:
        raise auth.ForbiddenError(demo.READ_ONLY_MESSAGE_EN if lang == "en" else demo.READ_ONLY_MESSAGE)
    user = demo.demo_user(db, lang)
    if user is None:
        demo.ensure_demo(request.app.state.database, settings, lang)
        user = demo.demo_user(db, lang)
    request.state.session_id = None
    return user


def require_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    from ..services.auth import ForbiddenError

    if user.role not in ("admin", "owner"):
        raise ForbiddenError("Riservato agli amministratori.")
    return user


DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
AdminUser = Annotated[User, Depends(require_admin)]
AppSettings = Annotated[Settings, Depends(get_settings_dep)]
