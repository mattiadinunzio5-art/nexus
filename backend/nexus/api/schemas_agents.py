"""Schemi API — AI Research / War Room (Fase 5)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from .schemas import CleanStr, ORMModel, UTCDateTime


class RunCreate(BaseModel):
    question: Annotated[CleanStr, StringConstraints(min_length=5, max_length=2000)]
    project_id: int | None = None
    document_ids: list[int] | None = Field(default=None, max_length=50)
    series_ids: list[int] | None = Field(default=None, max_length=8)


class StepOut(ORMModel):
    ordinal: int
    agent: str
    status: Literal["executed", "skipped", "failed"]
    executor: Literal["local", "ai", "none"]
    provider: str
    model: str
    summary: str
    output: dict
    issues: list
    error: str | None
    duration_ms: int
    input_tokens: int | None
    output_tokens: int | None


class RunOut(ORMModel):
    id: int
    question: str
    status: str
    mode: Literal["local", "ai"]
    provider: str
    model: str
    project_id: int | None
    plan: dict
    evidence: list
    result: dict
    error: str | None
    decision_note: str
    decided_at: UTCDateTime | None
    finished_at: UTCDateTime | None
    attempts: int = 0
    heartbeat_at: UTCDateTime | None = None
    started_at: UTCDateTime | None = None
    checkpoint_phases: list[str] = []
    memory: dict = {}
    created_at: UTCDateTime
    steps: list[StepOut]


class RunSummary(ORMModel):
    id: int
    question: str
    status: str
    mode: str
    provider: str
    created_at: UTCDateTime
    error: str | None = None


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    note: Annotated[CleanStr, StringConstraints(max_length=2000)] = ""
    accepted_relations: list[int] = Field(default_factory=list, description="Indici delle relazioni proposte da salvare come ipotesi AI")


class PlatformAIIn(BaseModel):
    enabled: bool
    provider: Literal["ollama", "openai-compatible", "anthropic"]
    daily_limit: int = Field(default=30, ge=1, le=1000)
    # Tetto complessivo di richieste al giorno per tutti gli utenti insieme (costi a carico dell'amministratore).
    total_daily_limit: int = Field(default=300, ge=1, le=20000)
    # Facoltativi perché il budget dipende da tariffe configurate e verificate dall'amministratore.
    daily_budget_eur: float | None = Field(default=None, gt=0, le=100000)
    user_daily_budget_eur: float | None = Field(default=None, gt=0, le=10000)


class ProviderSelectIn(BaseModel):
    provider: Literal["none", "ollama", "openai-compatible", "anthropic"]
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
