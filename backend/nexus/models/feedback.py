"""Feedback strutturato di chi prova NEXUS (docenti, ricercatori, studenti): validazione con utilizzatori esterni."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database.base import Base, utcnow


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Chi l'ha scritto: un utente con account, oppure nessuno (il modulo è aperto anche a chi ha ricevuto un rapporto
    # per email e non ha un account).
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="altro", nullable=False)
    affiliation: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    # Che cosa ha visto o usato: un rapporto ricevuto, la demo, un proprio progetto.
    subject: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    tried: Mapped[str] = mapped_column(Text, default="", nullable=False)
    helped: Mapped[str] = mapped_column(Text, default="", nullable=False)
    wrong: Mapped[str] = mapped_column(Text, default="", nullable=False)
    missing: Mapped[str] = mapped_column(Text, default="", nullable=False)
    use_again: Mapped[str] = mapped_column(String(10), default="", nullable=False)  # si | forse | no
    value: Mapped[str] = mapped_column(String(300), default="", nullable=False)  # «quanto varrebbe per te?»
    usefulness: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1-5
    accuracy: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1-5: affidabilità di fatti e citazioni
    contact_ok: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lang: Mapped[str] = mapped_column(String(5), default="it", nullable=False)
    source: Mapped[str] = mapped_column(String(60), default="", nullable=False)  # da dove arriva (es. email-felisini)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
