"""Schemi API — Financial Intelligence (Fase 4)."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, computed_field, model_validator

from ..core import licenses

from .schemas import CleanStr, ORMModel, UTCDateTime

SeriesCategory = Literal["stocks", "indices", "bonds", "commodities", "precious_metals", "fx", "crypto", "rates",
                         "inflation", "public_debt", "gdp", "unemployment", "trade_balance", "other"]
Frequency = Literal["D", "W", "M", "Q", "A"]


def world_bank_category(indicator: str | None) -> SeriesCategory | None:
    """Inferisce solo famiglie WDI note; gli altri indicatori restano classificabili dall'utente."""
    code = (indicator or "").strip().upper()
    if code.startswith("NY.GDP.DEFL."):  # deflatore del PIL: misura di inflazione, non di PIL
        return "inflation"
    if code.startswith("NY.GDP."):
        return "gdp"
    if code.startswith("FP.CPI.") or code in {"FP.CPI.TOTL", "FP.CPI.TOTL.ZG"}:
        return "inflation"
    if code.startswith("SL.UEM."):
        return "unemployment"
    return None


class SeriesImportIn(BaseModel):
    connector: Literal["world-bank", "fred", "owid", "eurostat", "ecb", "istat"]
    category: SeriesCategory = "other"
    # world-bank: indicator + country · fred: series_id · owid: slug + entity · eurostat: dataset + filters · ecb/istat: dataset (dataflow) + key
    indicator: str | None = None
    country: str | None = None
    series_id: str | None = None
    slug: str | None = None
    entity: str | None = None
    dataset: str | None = None
    filters: dict[str, str] = Field(default_factory=dict)
    key: str | None = None

    @model_validator(mode="after")
    def _required(self):
        need = {"world-bank": ("indicator", "country"), "fred": ("series_id",), "owid": ("slug", "entity"), "eurostat": ("dataset",), "ecb": ("dataset", "key"), "istat": ("dataset", "key")}
        missing = [f for f in need[self.connector] if not getattr(self, f)]
        if missing:
            raise ValueError(f"Campi obbligatori per {self.connector}: {', '.join(missing)}")
        if self.connector == "world-bank":
            inferred = world_bank_category(self.indicator)
            if inferred is not None:
                self.category = inferred
        return self


class SeriesOut(ORMModel):
    id: int
    # Elemento della Biblioteca NEXUS (dati aperti condivisi, sola lettura).
    library: bool = False
    name: str
    category: str
    country: str
    connector: str
    source_series_id: str
    source_label: str
    source_url: str
    license_note: str
    unit: str
    frequency: Frequency
    start_date: str | None
    end_date: str | None
    source_last_updated: str
    retrieved_at: UTCDateTime | None
    from_cache: bool
    observation_count: int
    missing_count: int
    description: str
    is_demo: bool
    last_value: float | None = None
    last_date: str | None = None
    created_at: UTCDateTime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def license_id(self) -> str | None:
        """Scheda del registro licenze (NEXUS Copyright & Data Policy); None per fonti non registrate (es. CSV propri)."""
        return licenses.for_series(self.source_url, self.source_series_id)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def license_status(self) -> str:
        """verified | user_declared | not_declared | restricted. Un CSV caricato dall'utente non è mai «verified», anche se
        indica l'URL di una fonte registrata: la licenza è verificata solo per i dati presi dal connettore della fonte."""
        return licenses.license_status(self.license_id, self.license_note, trusted_origin=self.connector != "upload")


class ObservationOut(BaseModel):
    series_id: int
    date: str
    value: float | None
    source_series_id: str
    source_label: str
    source_url: str
    license_id: str | None
    license_status: str


class SeriesDetailOut(SeriesOut):
    observations: list[ObservationOut]
    import_warnings: list[str] = Field(default_factory=list)


class SeriesUpdate(BaseModel):
    name: Annotated[CleanStr, StringConstraints(min_length=1, max_length=300)] | None = None
    category: SeriesCategory | None = None


class CompareIn(BaseModel):
    series_ids: list[int] = Field(min_length=2, max_length=8)
    target_frequency: Frequency | None = None
    method: Literal["last", "mean", "sum"] = "last"
    mode: Literal["returns", "levels"] = "returns"


class CredentialIn(BaseModel):
    provider: Literal["fred", "openai-compatible", "openai-compatible-backup", "anthropic", "ollama"]
    secret: Annotated[str, StringConstraints(max_length=500)] = ""
    base_url: Annotated[str, StringConstraints(max_length=300)] = ""
    model: Annotated[str, StringConstraints(max_length=120)] = ""


class CredentialOut(BaseModel):
    provider: str
    configured: bool
    hint: str
    config: dict
    updated_at: UTCDateTime | None


class Preset(BaseModel):
    connector: str
    label: str
    category: SeriesCategory
    params: dict
