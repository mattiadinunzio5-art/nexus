"""Selezione del provider AI per utente e costruzione del client."""

from __future__ import annotations

import math

from sqlalchemy.orm import Session

from ..agents import llm
from ..agents.providers import AI_PROVIDERS
from ..core.config import Settings
from ..core.errors import ValidationFailedError
from ..models import User, UserPreference
from . import activity, credentials

PREF_KEY = "ai.provider"
PLATFORM_KEY = "ai.platform"  # preferenza dell'amministratore: AI condivisa con tutti gli utenti
USAGE_KEY = "ai.usage"
TOTAL_USAGE_KEY = "ai.platform.usage"  # sull'amministratore: richieste e token dell'AI condivisa di TUTTI gli utenti, per giorno
DEFAULT_DAILY_LIMIT = 30
# Tetto complessivo di richieste al giorno sull'AI condivisa: senza, N utenti × limite individuale non ha limite.
DEFAULT_TOTAL_LIMIT = 300


def platform(db: Session) -> tuple[User, dict] | None:
    """L'AI della piattaforma, se un amministratore attivo l'ha condivisa: (amministratore, impostazioni)."""
    from sqlalchemy import select

    row = db.execute(
        select(User, UserPreference).join(UserPreference, UserPreference.user_id == User.id)
        .where(UserPreference.key == PLATFORM_KEY, User.role == "admin", User.is_active.is_(True)).order_by(User.id)
    ).first()
    if row is None or not row[1].value.get("enabled"):
        return None
    return row[0], dict(row[1].value)


def _own_choice(db: Session, user: User) -> str | None:
    """Provider scelto dall'utente; None se non ha scelto (o se «nessuno» non era una scelta esplicita)."""
    pref = db.get(UserPreference, (user.id, PREF_KEY))
    if not pref:
        return None
    p = pref.value.get("provider", "none")
    if p == "none" and not pref.value.get("explicit"):
        return None
    return p


def uses_platform(db: Session, user: User, settings: Settings) -> bool:
    own = _own_choice(db, user)
    if own is not None:
        return False
    return platform(db) is not None


def selected_provider(db: Session, user: User, settings: Settings) -> str:
    own = _own_choice(db, user)
    if own is not None:
        return own
    plat = platform(db)
    if plat:
        return plat[1].get("provider", "none")
    return settings.ai_provider if settings.ai_provider in {p.id for p in AI_PROVIDERS} else "none"


def _today_usage(db: Session, user_id: int, key: str) -> dict:
    from datetime import date

    pref = db.get(UserPreference, (user_id, key))
    if not pref or pref.value.get("day") != date.today().isoformat():
        return {"day": date.today().isoformat(), "count": 0, "input_tokens": 0, "output_tokens": 0,
                "failed": 0, "spend_eur": 0.0, "reserved_eur": 0.0}
    return {"input_tokens": 0, "output_tokens": 0, "failed": 0, "spend_eur": 0.0, "reserved_eur": 0.0, **pref.value}


def usage_today(db: Session, user: User) -> int:
    return int(_today_usage(db, user.id, USAGE_KEY).get("count", 0))


def _save_usage(db: Session, user_id: int, key: str, value: dict) -> None:
    pref = db.get(UserPreference, (user_id, key))
    if pref:
        pref.value = dict(value)
    else:
        db.add(UserPreference(user_id=user_id, key=key, value=dict(value)))


class LimitedClient(llm.LLMClient):
    """Client dell'AI condivisa: conta le richieste e i token di ogni utente e di tutta la piattaforma, e si ferma al
    limite giornaliero dell'utente o al tetto complessivo. I budget in euro sono attivi solo con tariffe configurate."""

    def __init__(self, inner: llm.LLMClient, db: Session, user: User, daily_limit: int,
                 admin_id: int | None = None, total_limit: int | None = None, settings: Settings | None = None,
                 platform_cfg: dict | None = None, priced_models: list[str] | None = None):
        self.inner, self.db, self.user, self.limit = inner, db, user, daily_limit
        self.admin_id, self.total_limit = admin_id, total_limit
        self.settings, self.platform_cfg = settings, platform_cfg or {}
        self.priced_models = sorted(set(priced_models or [inner.model]))
        self.provider, self.model = inner.provider, inner.model

    @staticmethod
    def _price(settings: Settings | None, model: str) -> dict | None:
        if settings is None:
            return None
        entry = settings.ai_token_prices_eur_per_1m.get(model)
        if not isinstance(entry, dict):
            return None
        try:
            input_rate, output_rate = float(entry["input"]), float(entry["output"])
        except (KeyError, TypeError, ValueError):
            return None
        if not math.isfinite(input_rate) or not math.isfinite(output_rate) or input_rate < 0 or output_rate < 0:
            return None
        return {"input": input_rate, "output": output_rate}

    def _lock_accounts(self) -> None:
        # Scrittura no-op intenzionale: acquisisce un lock di riga su PostgreSQL e il lock writer
        # di SQLite prima della lettura/aggiornamento dei contatori, anche tra processi diversi.
        ids = sorted({self.user.id, self.admin_id} - {None})
        if ids:
            from sqlalchemy import text
            marks = ",".join(str(int(i)) for i in ids)
            self.db.execute(text(f"UPDATE users SET updated_at=updated_at WHERE id IN ({marks})"))

    def _save_accounts(self, mine: dict, total: dict | None) -> None:
        _save_usage(self.db, self.user.id, USAGE_KEY, mine)
        if total is not None and self.admin_id is not None:
            _save_usage(self.db, self.admin_id, TOTAL_USAGE_KEY, total)

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> llm.LLMResult:
        self._lock_accounts()
        mine = _today_usage(self.db, self.user.id, USAGE_KEY)
        if mine["count"] >= self.limit:
            raise llm.ProviderError(f"Limite giornaliero dell'AI condivisa raggiunto ({self.limit} richieste): riprova domani "
                                    "o configura un tuo provider in Sistema. Le funzioni locali restano disponibili.")
        total = _today_usage(self.db, self.admin_id, TOTAL_USAGE_KEY) if self.admin_id else None
        if total is not None and self.total_limit is not None and total["count"] >= self.total_limit:
            raise llm.ProviderError("L'AI condivisa ha raggiunto il limite complessivo di oggi per tutta la piattaforma: riprova "
                                    "domani o configura un tuo provider in Sistema. Le funzioni locali restano disponibili.")
        # Riserva prudenziale sui byte UTF-8 (limite superiore pratico al conteggio tokenizer) e output massimo.
        # Se un budget è impostato, l'assenza di una tariffa esatta blocca la chiamata prima dell'invio.
        prices = {model: self._price(self.settings, model) for model in self.priced_models}
        price = self._price(self.settings, self.model)
        missing_models = [model for model, rate in prices.items() if rate is None]
        if missing_models:
            raise llm.ProviderError("Tariffa EUR per modello non configurata per: " + ", ".join(missing_models) + ". Chiamata AI condivisa bloccata.")
        user_budget = self.platform_cfg.get("user_daily_budget_eur")
        platform_budget = self.platform_cfg.get("daily_budget_eur")
        budget_active = user_budget is not None or platform_budget is not None
        if price is None:
            raise llm.ProviderError(f"Tariffa EUR per modello non configurata per {self.model}. Chiamata AI condivisa bloccata.")
        reserved = 0.0
        # Tariffa massima tra provider/modelli possibili (modello leggero o fallback incluso).
        reserve_price = {"input": max(v["input"] for v in prices.values()), "output": max(v["output"] for v in prices.values())}
        # Alcuni client ampliano l'output in caso di risposta troncata; prenota il massimo
        # consentito da questi client per non superare il budget in una richiesta ritentata.
        output_cap = max(max_tokens, 16000)
        input_cap = len((system + user).encode("utf-8")) + 1024  # framing, ruoli e metadati provider
        reserved = (input_cap * reserve_price["input"] + output_cap * reserve_price["output"]) / 1_000_000
        if user_budget is not None and mine["spend_eur"] + mine["reserved_eur"] + reserved > float(user_budget):
            raise llm.ProviderError("Budget giornaliero AI per utente raggiunto: richiesta bloccata.")
        if total is not None and platform_budget is not None and total["spend_eur"] + total["reserved_eur"] + reserved > float(platform_budget):
            raise llm.ProviderError("Budget giornaliero AI complessivo raggiunto: richiesta bloccata.")
        # Conta prima della chiamata: richieste fallite possono comunque essere fatturate.
        mine["count"] += 1
        mine["reserved_eur"] += reserved
        if total is not None:
            total["count"] += 1
            total["reserved_eur"] += reserved
        self._save_accounts(mine, total)
        self.db.commit()
        try:
            res = self.inner.complete(system, user, max_tokens)
        except Exception:
            self._lock_accounts()
            mine = _today_usage(self.db, self.user.id, USAGE_KEY)
            mine["failed"] += 1
            mine["reserved_eur"] = max(0.0, mine["reserved_eur"] - reserved)
            # Il costo è sconosciuto in errore: trattieni la riserva nei consumi per non sottostimare la spesa.
            mine["spend_eur"] += reserved
            total = _today_usage(self.db, self.admin_id, TOTAL_USAGE_KEY) if self.admin_id else None
            if total is not None:
                total["failed"] += 1
                total["reserved_eur"] = max(0.0, total["reserved_eur"] - reserved)
                total["spend_eur"] += reserved
            self._save_accounts(mine, total)
            self.db.commit()
            raise
        try:
            self._lock_accounts()
            mine = _today_usage(self.db, self.user.id, USAGE_KEY)
            total = _today_usage(self.db, self.admin_id, TOTAL_USAGE_KEY) if self.admin_id else None
            tin, tout = int(res.input_tokens or 0), int(res.output_tokens or 0)
            actual_price = self._price(self.settings, res.model)
            usage_reported = res.input_tokens is not None and res.output_tokens is not None
            actual = ((tin * actual_price["input"] + tout * actual_price["output"]) / 1_000_000
                      if actual_price and usage_reported else reserved)
            for usage in (mine, total):
                if usage is None:
                    continue
                usage["input_tokens"] += tin
                usage["output_tokens"] += tout
                usage["reserved_eur"] = max(0.0, usage["reserved_eur"] - reserved)
                usage["spend_eur"] += actual
            self._save_accounts(mine, total)
            self.db.commit()
        except Exception:  # noqa: BLE001 - la risposta già ottenuta non va persa se il log fallisce
            self.db.rollback()
        return res


def set_platform(db: Session, admin: User, settings: Settings, enabled: bool, provider: str, daily_limit: int,
                 total_daily_limit: int = DEFAULT_TOTAL_LIMIT, daily_budget_eur: float | None = None,
                 user_daily_budget_eur: float | None = None) -> dict:
    """L'amministratore condivide (o smette di condividere) il proprio provider con tutti gli utenti."""
    if provider not in ("ollama", "openai-compatible", "anthropic"):
        raise ValidationFailedError("Scegli un provider AI da condividere.")
    if enabled:
        secret, cfg = credentials.get_secret(db, admin, settings, provider)
        if secret is None and not cfg:
            raise ValidationFailedError("Configura prima le credenziali di questo provider (Sistema → Credenziali).")
    if total_daily_limit < daily_limit:
        raise ValidationFailedError("Il limite complessivo non può essere più basso del limite di un singolo utente.")
    if (daily_budget_eur is None) != (user_daily_budget_eur is None):
        raise ValidationFailedError("Imposta entrambi i budget in euro oppure lascia entrambi disattivati.")
    value = {"enabled": enabled, "provider": provider, "daily_limit": daily_limit, "total_daily_limit": total_daily_limit,
             "daily_budget_eur": daily_budget_eur, "user_daily_budget_eur": user_daily_budget_eur}
    pref = db.get(UserPreference, (admin.id, PLATFORM_KEY))
    if pref:
        pref.value = value
    else:
        db.add(UserPreference(user_id=admin.id, key=PLATFORM_KEY, value=value))
    activity.record(db, user=admin, actor="user", action="ai.platform",
                    summary=f"AI condivisa con tutti gli utenti: {'attiva' if enabled else 'disattivata'} ({provider}, {daily_limit} "
                            f"richieste al giorno per utente, {total_daily_limit} in tutto)")
    db.commit()
    return value


def status(db: Session, user: User, settings: Settings) -> dict:
    plat = platform(db)
    shared = uses_platform(db, user, settings)
    limit = int(plat[1].get("daily_limit", DEFAULT_DAILY_LIMIT)) if plat else 0
    out = {"provider": effective_provider(db, user, settings), "shared": shared, "shared_available": plat is not None,
           "daily_limit": limit if shared else None, "used_today": usage_today(db, user) if shared else None}
    if shared:
        own = _today_usage(db, user.id, USAGE_KEY)
        out["usage_today"] = {"requests": own["count"], "failed": own["failed"], "input_tokens": own["input_tokens"],
                              "output_tokens": own["output_tokens"], "spend_eur": round(own["spend_eur"], 8),
                              "reserved_eur": round(own["reserved_eur"], 8),
                              "daily_budget_eur": plat[1].get("user_daily_budget_eur") if plat else None}
    if plat and user.role == "admin":  # i consumi di tutta la piattaforma li vede solo l'amministratore
        tot = _today_usage(db, plat[0].id, TOTAL_USAGE_KEY)
        out["platform_today"] = {"requests": tot["count"], "input_tokens": tot["input_tokens"], "output_tokens": tot["output_tokens"],
                                 "failed": tot["failed"], "spend_eur": round(tot["spend_eur"], 8),
                                 "reserved_eur": round(tot["reserved_eur"], 8),
                                 "total_daily_limit": int(plat[1].get("total_daily_limit", DEFAULT_TOTAL_LIMIT)),
                                 "daily_budget_eur": plat[1].get("daily_budget_eur"),
                                 "pricing_status": "configured" if settings.ai_token_prices_eur_per_1m else "not_configured"}
    return out


def select_provider(db: Session, user: User, settings: Settings, provider: str, effort: str = "medium") -> dict:
    if provider not in {p.id for p in AI_PROVIDERS}:
        raise ValidationFailedError("Provider sconosciuto.")
    if provider != "none":
        secret, cfg = credentials.get_secret(db, user, settings, provider)
        if secret is None and not cfg:
            raise ValidationFailedError("Configura prima le credenziali di questo provider (Sistema → Credenziali).")
    value = {"provider": provider, "effort": effort, "explicit": True}
    pref = db.get(UserPreference, (user.id, PREF_KEY))
    if pref:
        pref.value = value
    else:
        db.add(UserPreference(user_id=user.id, key=PREF_KEY, value=value))
    activity.record(db, user=user, actor="user", action="ai.provider", summary=f"Provider AI selezionato: {provider}")
    db.commit()
    return value


def client_for(db: Session, user: User, settings: Settings, light: bool = False) -> llm.LLMClient | None:
    """Client del provider selezionato, oppure None in modalità locale.

    light=True: per i compiti semplici si usa, se esiste, un modello più piccolo dello stesso fornitore (limiti più larghi
    sui piani gratuiti). Se è configurato un fornitore di riserva compatibile OpenAI, entra in gioco quando il principale
    è al limite di richieste.
    """
    provider = selected_provider(db, user, settings)
    if provider == "none":
        return None
    plat = platform(db) if uses_platform(db, user, settings) else None
    owner = plat[0] if plat else user  # con l'AI condivisa si usano le credenziali dell'amministratore, mai mostrate
    secret, cfg = credentials.get_secret(db, owner, settings, provider)
    pref = db.get(UserPreference, (owner.id, PREF_KEY))
    effort = (pref.value.get("effort") if pref else None) or "medium"
    client: llm.LLMClient | None = None
    if provider == "ollama":
        client = llm.OllamaClient(cfg.get("base_url", ""), cfg.get("model", ""))
    elif provider == "openai-compatible":
        client = llm.OpenAICompatibleClient(cfg.get("base_url", ""), secret, cfg.get("model", ""))
        b_secret, b_cfg = credentials.get_secret(db, owner, settings, "openai-compatible-backup")
        if b_cfg.get("base_url") and b_cfg.get("model"):
            client = llm.FallbackClient(client, llm.OpenAICompatibleClient(b_cfg["base_url"], b_secret, b_cfg["model"]))
        light_model = llm.light_model_for(cfg.get("base_url", "")) if light else None
        if light_model and light_model != cfg.get("model"):
            # leggero → (se fallisce) modello principale → (se al limite) riserva
            client = llm.LightClient(llm.OpenAICompatibleClient(cfg.get("base_url", ""), secret, light_model), client)
    elif provider == "anthropic":
        if not secret:
            raise llm.ProviderError("Chiave Anthropic non configurata.")
        client = llm.AnthropicClient(secret, cfg.get("model") or None, effort=effort)
    if client is not None and plat:
        priced_models = _client_models(client)
        return LimitedClient(client, db, user, int(plat[1].get("daily_limit", DEFAULT_DAILY_LIMIT)),
                             admin_id=plat[0].id, total_limit=int(plat[1].get("total_daily_limit", DEFAULT_TOTAL_LIMIT)),
                             settings=settings, platform_cfg=plat[1], priced_models=priced_models)
    return client


def _client_models(client: llm.LLMClient) -> list[str]:
    """Tutti i modelli raggiungibili nei wrapper fallback/light devono avere una tariffa configurata."""
    models: set[str] = set()
    seen: set[int] = set()

    def visit(value) -> None:
        if id(value) in seen:
            return
        seen.add(id(value))
        model = getattr(value, "model", "")
        if model:
            models.add(str(model))
        for attr in ("primary", "backup", "light", "full", "inner"):
            nested = getattr(value, attr, None)
            if isinstance(nested, llm.LLMClient):
                visit(nested)

    visit(client)
    return sorted(models)


def effective_provider(db: Session, user: User, settings: Settings) -> str:
    """Provider realmente utilizzabile: 'none' se mancano le credenziali."""
    provider = selected_provider(db, user, settings)
    if provider == "none":
        return "none"
    plat = platform(db) if uses_platform(db, user, settings) else None
    secret, cfg = credentials.get_secret(db, plat[0] if plat else user, settings, provider)
    if provider in ("anthropic",) and not secret:
        return "none"
    if provider in ("ollama", "openai-compatible") and not cfg:
        return "none"
    return provider
