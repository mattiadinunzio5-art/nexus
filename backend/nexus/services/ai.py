"""Selezione del provider AI per utente e costruzione del client."""

from __future__ import annotations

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
        return {"day": date.today().isoformat(), "count": 0, "input_tokens": 0, "output_tokens": 0}
    return {"input_tokens": 0, "output_tokens": 0, **pref.value}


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
    limite giornaliero dell'utente o al tetto complessivo (i costi sono a carico dell'amministratore)."""

    def __init__(self, inner: llm.LLMClient, db: Session, user: User, daily_limit: int,
                 admin_id: int | None = None, total_limit: int | None = None):
        self.inner, self.db, self.user, self.limit = inner, db, user, daily_limit
        self.admin_id, self.total_limit = admin_id, total_limit
        self.provider, self.model = inner.provider, inner.model

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> llm.LLMResult:
        mine = _today_usage(self.db, self.user.id, USAGE_KEY)
        if mine["count"] >= self.limit:
            raise llm.ProviderError(f"Limite giornaliero dell'AI condivisa raggiunto ({self.limit} richieste): riprova domani "
                                    "o configura un tuo provider in Sistema. Le funzioni locali restano disponibili.")
        total = _today_usage(self.db, self.admin_id, TOTAL_USAGE_KEY) if self.admin_id else None
        if total is not None and self.total_limit is not None and total["count"] >= self.total_limit:
            raise llm.ProviderError("L'AI condivisa ha raggiunto il limite complessivo di oggi per tutta la piattaforma: riprova "
                                    "domani o configura un tuo provider in Sistema. Le funzioni locali restano disponibili.")
        # La richiesta si conta PRIMA di inviarla: anche una risposta fallita può essere fatturata dal fornitore.
        mine["count"] += 1
        _save_usage(self.db, self.user.id, USAGE_KEY, mine)
        if total is not None:
            total["count"] += 1
            _save_usage(self.db, self.admin_id, TOTAL_USAGE_KEY, total)
        self.db.commit()
        res = self.inner.complete(system, user, max_tokens)
        try:  # i token, se il fornitore li riporta, si aggiungono dopo la risposta
            tin, tout = int(res.input_tokens or 0), int(res.output_tokens or 0)
            if tin or tout:
                for uid, key in ((self.user.id, USAGE_KEY), (self.admin_id, TOTAL_USAGE_KEY)):
                    if uid is None:
                        continue
                    u = _today_usage(self.db, uid, key)
                    u["input_tokens"] += tin
                    u["output_tokens"] += tout
                    _save_usage(self.db, uid, key, u)
                self.db.commit()
        except Exception:  # noqa: BLE001 - il conteggio dei token non deve far perdere la risposta già pagata
            self.db.rollback()
        return res


def set_platform(db: Session, admin: User, settings: Settings, enabled: bool, provider: str, daily_limit: int,
                 total_daily_limit: int = DEFAULT_TOTAL_LIMIT) -> dict:
    """L'amministratore condivide (o smette di condividere) il proprio provider con tutti gli utenti."""
    if provider not in ("ollama", "openai-compatible", "anthropic"):
        raise ValidationFailedError("Scegli un provider AI da condividere.")
    if enabled:
        secret, cfg = credentials.get_secret(db, admin, settings, provider)
        if secret is None and not cfg:
            raise ValidationFailedError("Configura prima le credenziali di questo provider (Sistema → Credenziali).")
    if total_daily_limit < daily_limit:
        raise ValidationFailedError("Il limite complessivo non può essere più basso del limite di un singolo utente.")
    value = {"enabled": enabled, "provider": provider, "daily_limit": daily_limit, "total_daily_limit": total_daily_limit}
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
    if plat and user.role == "admin":  # i consumi di tutta la piattaforma li vede solo l'amministratore
        tot = _today_usage(db, plat[0].id, TOTAL_USAGE_KEY)
        out["platform_today"] = {"requests": tot["count"], "input_tokens": tot["input_tokens"], "output_tokens": tot["output_tokens"],
                                 "total_daily_limit": int(plat[1].get("total_daily_limit", DEFAULT_TOTAL_LIMIT))}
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
        return LimitedClient(client, db, user, int(plat[1].get("daily_limit", DEFAULT_DAILY_LIMIT)),
                             admin_id=plat[0].id, total_limit=int(plat[1].get("total_daily_limit", DEFAULT_TOTAL_LIMIT)))
    return client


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
