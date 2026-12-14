"""Configurazione centralizzata.

Tutti i valori sono letti da variabili d'ambiente con prefisso ``NEXUS_`` (o da
``nexus/.env``). Nessun servizio esterno è obbligatorio.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# nexus/backend/nexus/core/config.py -> nexus/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "nexus.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["development", "test", "production"] = "development"
    database_url: str = Field(default=f"sqlite:///{DEFAULT_DB_PATH}")
    auto_migrate: bool = True
    log_level: str = "INFO"
    # Origini ammesse dal browser: elenco JSON oppure indirizzi separati da virgola.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://127.0.0.1:5173", "http://localhost:5173"]
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json

                return json.loads(v)
            return [x.strip().rstrip("/") for x in v.split(",") if x.strip()]
        return v
    # Timeout (secondi) per i controlli di raggiungibilità delle fonti esterne.
    connector_timeout: float = 6.0
    # Provider AI: "none" finché l'utente non configura volontariamente credenziali.
    ai_provider: str = "none"
    # Tariffe dichiarate dall'amministratore, EUR per milione di token; chiave = nome modello esatto.
    # Non vengono forniti valori predefiniti: senza tariffa non si può mostrare una spesa verificata.
    ai_token_prices_eur_per_1m: dict[str, dict[str, float]] = Field(default_factory=dict)

    # Cartella dei dati locali (file importati, cache dei connettori, chiave segreta).
    data_dir: Path = Field(default=PROJECT_ROOT / "data")
    max_upload_mb: int = 25
    # Motore di embedding: "lsa" (predefinito, scikit-learn) o "sentence-transformers".
    embeddings: Literal["lsa", "sentence-transformers"] = "lsa"
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    # Chiave FRED condivisa dalla piattaforma (facoltativa): usata se l'utente non ha la sua.
    fred_api_key: str = ""
    # Oltre questa memoria (MB) non si costruiscono nuovi indici semantici: protegge il server gratuito da 512 MB.
    semantic_memory_limit_mb: int = 0  # 0 = nessun limite (in produzione su Render: 330)
    # Worker della coda delle ricerche (War Room) nel processo dell'API; disattivato nei test.
    job_worker: bool = True
    # «process»: la coda gira in un processo separato a bassa priorità (l'API risponde anche mentre la War Room calcola:
    # sul piano gratuito di Render il controllo di salute oltre 5 s riavvia il servizio); «thread»: nello stesso processo.
    job_worker_mode: str = "process"
    # Chiave per cifrare le credenziali salvate (generata in data_dir se assente).
    secret_key: str | None = None
    # Cache dei connettori (ore) prima di riscaricare una serie.
    connector_cache_hours: int = 24
    # Autenticazione: "local" = utente unico locale; "multi" = account con login.
    auth_mode: Literal["local", "multi", "supabase"] = "local"
    # Versione online: account gestiti da Supabase Auth (gli stessi del sito) e file su Supabase Storage.
    supabase_url: str | None = None
    supabase_anon_key: str | None = None  # chiave pubblica (publishable/anon)
    supabase_service_key: str | None = None  # chiave segreta, SOLO sul server (per lo Storage)
    storage_backend: Literal["local", "supabase"] = "local"
    storage_bucket: str = "nexus-documents"
    # Email che diventano amministratori al primo accesso (separate da virgola).
    admin_emails: str = ""
    # URL del sito pubblico (link a registrazione e recupero password nella versione online).
    site_url: str | None = None
    session_hours: int = 24 * 7
    allow_registration: bool = True
    # Demo pubblica in sola lettura (pulsante «Prova la demo», senza account). Non disponibile in modalità local.
    demo_enabled: bool = True
    cookie_secure: bool = False  # True dietro HTTPS in produzione
    # Limiti alle operazioni automatiche.
    max_agent_steps: int = 12
    # Discovery Intelligence: limiti di ogni sessione (tempo, chiamate AI, risultati per tipo).
    discovery_max_seconds: int = 120
    discovery_max_llm_calls: int = 3
    discovery_max_items: int = 60
    # Economic Laboratory: limiti dei calcoli Monte Carlo (memoria e tempo sul server da 512 MB).
    lab_max_paths: int = 20_000
    lab_max_years: int = 100
    lab_max_cells: int = 50_000_000  # traiettorie × passi calcolati in tutto
    lab_block_cells: int = 1_000_000  # traiettorie × passi per blocco (memoria di picco)
    lab_fan_points: int = 121  # punti conservati per il ventaglio dei percentili
    # File: giorni di permanenza nel cestino e intervallo del controllo di integrità automatico (0 = disattivato).
    trash_days: int = 30
    integrity_interval_hours: int = 24

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def database_label(self) -> str:
        """Descrizione del database senza credenziali."""
        if self.is_sqlite:
            return "SQLite"
        scheme = self.database_url.split(":", 1)[0]
        base = scheme.split("+", 1)[0]
        return "PostgreSQL" if base in ("postgresql", "postgres") else base.capitalize()


@lru_cache
def get_settings() -> Settings:
    return Settings()
