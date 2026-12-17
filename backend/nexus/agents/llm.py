"""Client dei provider AI intercambiabili.

Nessun provider è attivo per impostazione predefinita. Un provider viene usato
solo se l'utente ha configurato le credenziali (Sistema → Credenziali) e lo ha
selezionato. Ogni chiamata restituisce testo, modello, consumo e motivo di
arresto: la piattaforma registra tutto nel run degli agenti.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import httpx

ANTHROPIC_DEFAULT_MODEL = "claude-opus-5-5"
# Modelli che accettano il fallback lato server in caso di rifiuto (beta server-side-fallback-2026-07-01).
_FALLBACK_MODELS = {"claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}


class ProviderError(Exception):
    """Errore del provider, con messaggio comprensibile e indicazione se ritentabile."""

    def __init__(self, message: str, retryable: bool = False, retry_after: float | None = None, too_long: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after  # secondi suggeriti dal fornitore prima di riprovare (limite di richieste)
        self.too_long = too_long or "HTTP 413" in message  # richiesta oltre il limite: va ripetuta con meno testo


TOO_LONG = "Testo troppo lungo per il fornitore AI (HTTP 413): va diviso in parti più piccole."
MIN_OUTPUT_TOKENS = 1000  # sotto questo spazio per la risposta (i modelli che «ragionano» ne consumano) non vale la pena chiedere


def is_too_long(exc: BaseException) -> bool:
    return bool(getattr(exc, "too_long", False)) or "HTTP 413" in str(exc)


def estimate_tokens(text: str) -> int:
    """Stima prudente dei token di un testo (circa 3 caratteri per token, tag e numeri compresi)."""
    return len(text or "") // 3 + 1


def _request_limit(body: str) -> tuple[int, int] | None:
    """Dal messaggio di errore 413 del fornitore («Limit 8000, Requested 9234»): (limite per richiesta, token chiesti)."""
    m = re.search(r"Limit\W{0,3}(\d{3,7})\W{1,3}Requested\W{0,3}(\d{3,7})", body or "", re.I)
    return (int(m.group(1)), int(m.group(2))) if m else None


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None
    duration_ms: int = 0
    notes: list[str] = field(default_factory=list)


class LLMClient:
    provider = "none"
    model = ""

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> LLMResult:  # pragma: no cover - interfaccia
        raise NotImplementedError


class OllamaClient(LLMClient):
    provider = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float = 300.0, client: httpx.Client | None = None):
        if not model:
            raise ProviderError("Ollama: indica il nome del modello locale (es. quello scaricato con 'ollama pull').")
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.model = model
        self.http = client or httpx.Client(timeout=timeout)

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> LLMResult:
        t0 = time.perf_counter()
        try:
            r = self.http.post(
                f"{self.base_url}/api/chat",
                json={"model": self.model, "stream": False, "format": "json", "options": {"num_predict": max_tokens},
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama non raggiungibile su {self.base_url}: {type(exc).__name__}", retryable=True) from exc
        if r.status_code != 200:
            raise ProviderError(f"Ollama ha risposto HTTP {r.status_code}: {r.text[:200]}", retryable=r.status_code >= 500)
        d = r.json()
        return LLMResult(
            text=d.get("message", {}).get("content", ""), provider=self.provider, model=self.model,
            input_tokens=d.get("prompt_eval_count"), output_tokens=d.get("eval_count"),
            stop_reason=d.get("done_reason"), duration_ms=int((time.perf_counter() - t0) * 1000),
        )


class OpenAICompatibleClient(LLMClient):
    provider = "openai-compatible"

    def __init__(self, base_url: str, api_key: str | None, model: str, timeout: float = 300.0, client: httpx.Client | None = None):
        if not base_url or not model:
            raise ProviderError("AI non configurata: in Sistema → Credenziali manca l'endpoint compatibile OpenAI (URL e modello).")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = client or httpx.Client(timeout=timeout)

    # Con i piani gratuiti (es. Groq) il limite è di poche richieste al minuto: invece di fallire, si aspetta
    # quanto indica il fornitore e si riprova. Una risposta tagliata (finish_reason «length») si richiede una
    # volta con più spazio: i modelli che «ragionano» consumano token prima della risposta.
    # Attese brevi dentro la chiamata: oltre, la ricerca va in pausa nella coda e riprende più tardi (jobs.py),
    # così nessuna richiesta resta bloccata per minuti.
    MAX_ATTEMPTS = 4
    MAX_WAIT_S = 20.0
    MAX_TOTAL_WAIT_S = 30.0
    sleep = staticmethod(time.sleep)

    request_limit: int | None = None  # token per richiesta (domanda + risposta) del fornitore, imparato dal primo 413

    def _room(self, est: int) -> int | None:
        return None if not self.request_limit else self.request_limit - est - 100

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> LLMResult:
        t0 = time.perf_counter()
        waited, notes, tokens = 0.0, [], max_tokens
        est = estimate_tokens(system) + estimate_tokens(user)
        cut_at = 0  # token con cui la risposta è già arrivata tagliata
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            # Il fornitore conta nel limite della richiesta anche i token chiesti per la risposta: se il limite è noto,
            # la risposta si riduce a ciò che ci sta, e se non ci sta nemmeno il minimo si chiede di dividere il testo.
            room = self._room(est)
            if room is not None:
                if room < MIN_OUTPUT_TOKENS or room <= cut_at:
                    raise ProviderError(TOO_LONG, too_long=True)
                tokens = min(tokens, room)
            try:
                r = self.http.post(
                    f"{self.base_url}/chat/completions", headers=self.headers,
                    json={"model": self.model, "max_tokens": tokens,
                          "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
                )
            except httpx.HTTPError as exc:
                if attempt < self.MAX_ATTEMPTS and waited + 5 <= self.MAX_TOTAL_WAIT_S:
                    self.sleep(5.0)
                    waited += 5
                    continue
                raise ProviderError(f"Endpoint non raggiungibile: {type(exc).__name__}", retryable=True) from exc
            if r.status_code in (401, 403):
                raise ProviderError("Chiave AI rifiutata dal fornitore: controllala o creane una nuova, poi aggiornala in Sistema → Credenziali.")
            if r.status_code == 413:
                lim = _request_limit(r.text)
                if lim and attempt < self.MAX_ATTEMPTS:
                    self.request_limit = lim[0]
                    est = max(est, lim[1] - tokens)  # i token della domanda contati dal fornitore
                    room = self._room(est)
                    if room is not None and MIN_OUTPUT_TOKENS <= room < tokens and room > cut_at:
                        notes.append(f"Risposta ridotta a {room} token: il fornitore accetta {lim[0]} token per richiesta.")
                        tokens = room
                        continue
                raise ProviderError(TOO_LONG, retryable=False, too_long=True)
            if r.status_code == 429 or r.status_code >= 500:
                wait = min(_retry_after(r.headers, attempt), self.MAX_WAIT_S)
                if attempt < self.MAX_ATTEMPTS and waited + wait <= self.MAX_TOTAL_WAIT_S:
                    self.sleep(wait)
                    waited += wait
                    notes.append(f"Attesa di {wait:.0f} s per il limite del fornitore (HTTP {r.status_code}).")
                    continue
                if r.status_code == 429:
                    raise ProviderError("Limite di richieste raggiunto presso il fornitore AI: la richiesta va ripetuta più tardi.",
                                        retryable=True, retry_after=_retry_after(r.headers, attempt))
            if r.status_code != 200:
                raise ProviderError(_http_message(r.status_code, r.text, self.model), retryable=r.status_code >= 500)
            d = r.json()
            choice = (d.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            if choice.get("finish_reason") == "length" and tokens < 16000 and attempt < self.MAX_ATTEMPTS:
                cut_at = tokens
                grown = min(tokens * 2, 16000)
                room = self._room(est)
                if room is not None and min(grown, room) <= tokens:
                    # Più spazio per la risposta non c'è: con meno testo nella domanda la risposta ci sta.
                    raise ProviderError(TOO_LONG + " La risposta non ci sta nel limite della richiesta.", too_long=True)
                tokens = grown if room is None else min(grown, room)
                notes.append(f"Risposta tagliata: richiesta di nuovo con {tokens} token.")
                continue
            usage = d.get("usage") or {}
            res = LLMResult(
                text=text, provider=self.provider, model=d.get("model", self.model),
                input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                stop_reason=choice.get("finish_reason"), duration_ms=int((time.perf_counter() - t0) * 1000),
            )
            if notes:
                res.notes = list(getattr(res, "notes", []) or []) + notes
            return res
        raise ProviderError("Fornitore AI non disponibile dopo più tentativi.", retryable=True)


class FallbackClient(LLMClient):
    """Usa il fornitore principale; se è al limite di richieste o non raggiungibile, passa subito alla riserva."""

    def __init__(self, primary: LLMClient, backup: LLMClient):
        self.primary, self.backup = primary, backup
        self.provider, self.model = primary.provider, primary.model

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> LLMResult:
        try:
            return self.primary.complete(system, user, max_tokens)
        except ProviderError as exc:
            long = is_too_long(exc)
            if not exc.retryable and not long:
                raise
            # Testo troppo lungo per il principale (limite per richiesta del piano gratuito): la riserva, con un limite più
            # largo, riceve il testo intero; se non ci sta nemmeno lì, chi chiama lo accorcia.
            try:
                res = self.backup.complete(system, user, max_tokens)
            except ProviderError as bexc:
                if long:
                    raise exc from bexc
                # Riserva non utilizzabile: resta l'errore temporaneo del principale, così la ricerca va in pausa e riprende.
                raise ProviderError(f"{exc} (riserva non disponibile: {str(bexc)[:120]})", retryable=True, retry_after=exc.retry_after) from bexc
            why = "testo troppo lungo per il fornitore principale" if long else f"fornitore principale al limite ({str(exc)[:80]})"
            res.notes = [*res.notes, f"{why[0].upper()}{why[1:]}: risposta dal fornitore di riserva ({res.model})."]
            return res


class LightClient(LLMClient):
    """Modello leggero per i compiti semplici; se dà un errore qualsiasi (es. modello ritirato), si usa il client completo.

    Un modello leggero che risponde «non esiste» viene ricordato e non più richiesto finché il processo è attivo.
    """

    unavailable: set[str] = set()

    def __init__(self, light: LLMClient, full: LLMClient):
        self.light, self.full = light, full
        self.provider, self.model = full.provider, full.model

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> LLMResult:
        if self.light.model not in self.unavailable:
            try:
                return self.light.complete(system, user, max_tokens)
            except ProviderError as exc:
                if not exc.retryable and not is_too_long(exc):  # un testo troppo lungo non vuol dire modello ritirato
                    self.unavailable.add(self.light.model)
        return self.full.complete(system, user, max_tokens)


# Modelli più piccoli per i compiti semplici (traduzione, piano, estrazione): sui piani gratuiti hanno limiti più larghi.
LIGHT_MODELS = {"api.groq.com": "llama-3.1-8b-instant"}


def light_model_for(base_url: str) -> str | None:
    return next((m for host, m in LIGHT_MODELS.items() if host in (base_url or "")), None)


class AnthropicClient(LLMClient):
    """Anthropic Messages API tramite l'SDK ufficiale. A pagamento: usato solo con chiave dell'utente."""

    provider = "anthropic"

    def __init__(self, api_key: str, model: str | None = None, effort: str = "medium", sdk_client=None):
        import anthropic

        if not api_key and sdk_client is None:
            raise ProviderError("Anthropic: chiave API mancante.")
        self.model = model or ANTHROPIC_DEFAULT_MODEL
        self.effort = effort
        self.client = sdk_client or anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=600.0)

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> LLMResult:
        import anthropic

        t0 = time.perf_counter()
        kwargs = dict(
            model=self.model, max_tokens=max(max_tokens, 16000), system=system,
            messages=[{"role": "user", "content": user}], output_config={"effort": self.effort},
        )
        notes = []
        try:
            if self.model in _FALLBACK_MODELS:
                # In caso di rifiuto dei classificatori di sicurezza la richiesta viene
                # rieseguita lato server sul modello di ripiego raccomandato.
                resp = self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Chiave Anthropic non valida.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError("La chiave Anthropic non ha i permessi necessari.") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(f"Modello Anthropic inesistente: {self.model}") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Limite di richieste Anthropic raggiunto: riprova più tardi.", retryable=True) from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Richiesta non valida: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Errore Anthropic HTTP {exc.status_code}.", retryable=exc.status_code >= 500) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Anthropic non raggiungibile (rete).", retryable=True) from exc
        if resp.stop_reason == "refusal":
            raise ProviderError("Il modello ha rifiutato la richiesta (stop_reason: refusal).")
        if any(getattr(e, "type", "") == "fallback_message" for e in (getattr(resp.usage, "iterations", None) or [])):
            notes.append("Risposta prodotta dal modello di ripiego dopo un rifiuto.")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return LLMResult(
            text=text, provider=self.provider, model=resp.model, input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens, stop_reason=resp.stop_reason,
            duration_ms=int((time.perf_counter() - t0) * 1000), notes=notes,
        )


def _retry_after(headers, attempt: int) -> float:
    """Secondi da attendere: Retry-After, poi le intestazioni di Groq/OpenAI («2.5s», «1m3s»), altrimenti 2, 4, 8… s."""
    import re as _re

    for k in ("retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
        v = (headers.get(k) or "").strip()
        if not v:
            continue
        try:
            return max(1.0, float(v))
        except ValueError:
            m = _re.fullmatch(r"(?:(\d+)m)?(?:([\d.]+)s)?(?:(\d+)ms)?", v)
            if m and any(m.groups()):
                mins, secs, ms = m.groups()
                return max(1.0, int(mins or 0) * 60 + float(secs or 0) + int(ms or 0) / 1000)
    return float(2 ** attempt)


def _http_message(status: int, body: str, model: str = "") -> str:
    """Messaggio comprensibile per un errore HTTP del fornitore AI, con il dettaglio tecnico in coda."""
    low = (body or "").lower()
    if status == 404 and ("model" in low or "not found" in low):
        hint = (f"Il modello «{model}» non esiste più o non è disponibile presso il fornitore: "
                "scegline un altro in Sistema → Credenziali.") if model else \
            "Il modello indicato non esiste o non è disponibile presso il fornitore: controllalo in Sistema → Credenziali."
    elif status == 404:
        hint = "Indirizzo dell'endpoint non trovato: controlla l'URL in Sistema → Credenziali."
    elif status == 400:
        hint = "Il fornitore AI ha rifiutato la richiesta (parametri non accettati)."
    elif status >= 500:
        hint = "Il fornitore AI ha un problema temporaneo: riprova tra qualche minuto."
    else:
        hint = f"Il fornitore AI ha risposto con un errore (HTTP {status})."
    return f"{hint} Dettaglio: HTTP {status} {(body or '')[:160]}"
