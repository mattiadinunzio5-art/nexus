"""Eccezioni di dominio e gestori uniformi.

Tutte le risposte di errore hanno la forma::

    {"error": {"code": "...", "message": "...", "details": ...}}
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .logging import logger


class NexusError(Exception):
    status_code = status.HTTP_400_BAD_REQUEST
    code = "bad_request"

    def __init__(self, message: str, details: Any | None = None):
        super().__init__(message)
        self.message = message
        self.details = details


class NotFoundError(NexusError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class ConfirmationRequiredError(NexusError):
    """Operazione distruttiva richiesta senza conferma esplicita."""

    status_code = status.HTTP_409_CONFLICT
    code = "confirmation_required"


class ReadOnlyError(NexusError):
    """Elemento condiviso in sola lettura (Biblioteca NEXUS)."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "read_only"


class ValidationFailedError(NexusError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    code = "validation_error"


def _payload(code: str, message: str, details: Any | None = None) -> dict:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return {"error": body}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(NexusError)
    async def _nexus(_: Request, exc: NexusError):
        return JSONResponse(status_code=exc.status_code, content=_payload(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        details = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()
        ]
        missing = [str(e["loc"][-1]) for e in exc.errors() if e.get("type") == "missing" and e.get("loc")]
        msg = "Dati non validi." if not missing else f"Dati non validi: manca il campo {', '.join(f'«{m}»' for m in missing[:5])}."
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=_payload("validation_error", msg, details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        allow = (exc.headers or {}).get("Allow") or (exc.headers or {}).get("allow")
        if exc.status_code == 405 and allow:  # dire quale metodo usare, non solo «Method Not Allowed»
            return JSONResponse(status_code=405, headers={"Allow": allow},
                                content=_payload(code, f"Metodo non consentito su questo indirizzo: usa {allow}.", {"allow": allow}))
        return JSONResponse(status_code=exc.status_code, content=_payload(code, str(exc.detail)))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        logger.exception("Errore non gestito: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_payload("internal_error", "Errore interno. Dettagli nel log del server."),
        )
