"""Audit Fase 1: stati di licenza espliciti, Biblioteca senza contenuti a redistribuzione limitata, tetto complessivo e
token dell'AI condivisa."""

import pytest

from nexus.agents import llm
from nexus.core import library, licenses
from nexus.services import documents, finance


@pytest.mark.parametrize("lic,declared,trusted,expected", [
    ("world_bank_wdi", "", True, "verified"),
    ("world_bank_wdi", "", False, "not_declared"),       # stessa licenza, ma l'origine non è un connettore: non si verifica
    ("fred", "", True, "not_declared"),                  # FRED: licenza da controllare serie per serie
    ("fred", "Copyright 2020 Example Corp", True, "restricted"),
    (None, "", False, "not_declared"),
    (None, "CC BY 4.0", False, "user_declared"),
    (None, "CC BY-NC 4.0", False, "restricted"),
    (None, "Tutti i diritti riservati", False, "restricted"),
    (None, "solo per uso personale", False, "restricted"),
])
def test_license_status_is_explicit_and_never_guessed(lic, declared, trusted, expected):
    assert licenses.license_status(lic, declared, trusted) == expected
    assert expected in licenses.LICENSE_STATES


def test_personal_upload_without_license_still_works_and_is_not_verified(client):
    # Un CSV caricato a mano con l'URL di FRED non diventa "verificato": l'origine è l'utente, non il connettore.
    csv = "date,value\n2020-01-01,1\n2021-01-01,2\n"
    s = client.post("/api/finance/series/upload",
                    data={"name": "Mia", "source_label": "FRED", "source_url": "https://fred.stlouisfed.org/series/GDP",
                          "category": "other", "unit": "x"},
                    files={"file": ("a.csv", csv, "text/csv")})
    assert s.status_code in (200, 201), s.text
    assert s.json()["license_status"] in ("not_declared", "user_declared")
    obs = s.json()["observations"][0]
    assert obs["series_id"] == s.json()["id"] and obs["source_series_id"] == s.json()["source_series_id"]
    assert obs["source_label"] == "FRED" and obs["license_status"] in ("not_declared", "user_declared")
    from nexus.agents.workflow import Runner
    from nexus.models import Series, User
    with client.app.state.database.session_factory() as db:
        series = db.get(Series, s.json()["id"])
        owner = db.get(User, series.owner_id)
        evidence = Runner(db, None, owner, client.app.state.settings, None)._series_evidence(series)
        assert evidence["ref"]["source_series_id"] == series.source_series_id
        assert evidence["provenance"]["source_url"] == series.source_url
        assert evidence["provenance"]["license_status"] in ("not_declared", "user_declared")
    d = client.post("/api/documents", files={"file": ("appunti.txt", b"Appunti personali senza licenza.", "text/plain")})
    assert d.status_code in (200, 201), d.text
    assert d.json()["license_status"] == "not_declared"


def test_library_refuses_restricted_text(client, settings):
    library.reset_cache()
    with client.app.state.database.session_factory() as db:
        lib = library.ensure_library_user(db)
        with pytest.raises(Exception, match="limita la redistribuzione"):
            documents.import_bytes(db, lib, settings, filename="x.txt", data=b"testo", origin="gutenberg",
                                   origin_url="https://www.gutenberg.org/ebooks/1", license_note="All rights reserved")
        doc = documents.import_bytes(db, lib, settings, filename="y.txt", data=b"testo libero", origin="gutenberg",
                                     origin_url="https://www.gutenberg.org/ebooks/2")
        assert doc.id
        with pytest.raises(Exception, match="licenza registrata"):  # la regola precedente resta valida
            finance.import_csv(db, lib, name="X", source_label="Ignota", source_url="https://example.org/x.csv",
                               category="other", unit="x", text="date,value\n2020-01-01,1\n", date_col=None, value_col=None)
    library.reset_cache()


class TokenLLM(llm.LLMClient):
    provider, model = "fake", "fake-1"

    def __init__(self):
        self.calls = 0

    def complete(self, system, user, max_tokens=4000):
        self.calls += 1
        return llm.LLMResult(text="ok", provider="fake", model="fake-1", input_tokens=100, output_tokens=20)


def test_platform_ai_total_cap_and_token_log(client, monkeypatch):
    from nexus.api.schemas_finance import CredentialIn
    from nexus.models import User
    from nexus.services import ai, credentials

    settings = client.app.state.settings
    settings.ai_token_prices_eur_per_1m = {"fake-1": {"input": 1.0, "output": 2.0}}
    db = client.app.state.database.session_factory()
    try:
        admin = User(email="admin2@example.org", display_name="Admin", role="admin")
        a = User(email="a@example.org", display_name="A")
        b = User(email="b@example.org", display_name="B")
        db.add_all([admin, a, b])
        db.commit()
        credentials.set_credential(db, admin, settings, CredentialIn(provider="anthropic", secret="sk-test"))
        with pytest.raises(Exception, match="limite complessivo"):
            ai.set_platform(db, admin, settings, True, "anthropic", 5, total_daily_limit=2)
        ai.set_platform(db, admin, settings, True, "anthropic", 2, total_daily_limit=3,
                        daily_budget_eur=1.0, user_daily_budget_eur=0.5)
        inner = TokenLLM()
        monkeypatch.setattr(llm, "AnthropicClient", lambda *x, **k: inner)
        ca, cb = ai.client_for(db, a, settings), ai.client_for(db, b, settings)
        ca.complete("s", "u")
        ca.complete("s", "u")
        cb.complete("s", "u")
        with pytest.raises(llm.ProviderError, match="limite complessivo"):  # B è sotto il suo limite, la piattaforma no
            cb.complete("s", "u")
        assert inner.calls == 3
        st = ai.status(db, admin, settings)["platform_today"]
        assert st["requests"] == 3 and st["input_tokens"] == 300 and st["output_tokens"] == 60
        assert st["failed"] == 0 and st["reserved_eur"] == 0
        assert st["spend_eur"] == pytest.approx(0.00042)
        assert st["daily_budget_eur"] == 1.0 and st["pricing_status"] == "configured"
        assert "platform_today" not in ai.status(db, a, settings)  # i consumi complessivi li vede solo l'admin
    finally:
        db.close()


def test_platform_ai_api_validates_total_limit(client):
    r = client.put("/api/agents/ai/platform", json={"enabled": False, "provider": "anthropic", "daily_limit": 10,
                                                    "total_daily_limit": 0})
    assert r.status_code in (403, 404, 422)


def test_platform_ai_budget_reserves_cost_and_fails_closed_for_unpriced_model(client, monkeypatch):
    from nexus.api.schemas_finance import CredentialIn
    from nexus.models import User
    from nexus.services import ai, credentials

    settings = client.app.state.settings
    settings.ai_token_prices_eur_per_1m = {"fake-1": {"input": 1.0, "output": 2.0}}
    db = client.app.state.database.session_factory()
    try:
        admin = User(email="budget-admin@example.org", display_name="Admin", role="admin")
        user = User(email="budget-user@example.org", display_name="User")
        db.add_all([admin, user]); db.commit()
        credentials.set_credential(db, admin, settings, CredentialIn(provider="anthropic", secret="sk-test"))
        ai.set_platform(db, admin, settings, True, "anthropic", 10, daily_budget_eur=0.001, user_daily_budget_eur=0.001)
        inner = TokenLLM()
        monkeypatch.setattr(llm, "AnthropicClient", lambda *x, **k: inner)
        client_ai = ai.client_for(db, user, settings)
        with pytest.raises(llm.ProviderError, match="Budget giornaliero"):
            client_ai.complete("system", "user")
        assert inner.calls == 0
        assert ai.usage_today(db, user) == 0

        ai.set_platform(db, admin, settings, True, "anthropic", 10, daily_budget_eur=1.0, user_daily_budget_eur=1.0)
        settings.ai_token_prices_eur_per_1m = {}
        client_ai = ai.client_for(db, user, settings)
        with pytest.raises(llm.ProviderError, match="non configurata"):
            client_ai.complete("system", "user")
        assert inner.calls == 0
    finally:
        db.close()




def test_platform_ai_without_budget_works_without_prices(client, monkeypatch):
    """Senza budget in euro l'AI condivisa resta usabile anche senza tariffe (valgono i limiti di richieste)."""
    from nexus.api.schemas_finance import CredentialIn
    from nexus.models import User
    from nexus.services import ai, credentials

    settings = client.app.state.settings
    settings.ai_token_prices_eur_per_1m = {}
    db = client.app.state.database.session_factory()
    try:
        admin = User(email="noprice-admin@example.org", display_name="Admin", role="admin")
        user = User(email="noprice-user@example.org", display_name="User")
        db.add_all([admin, user]); db.commit()
        credentials.set_credential(db, admin, settings, CredentialIn(provider="anthropic", secret="sk-test"))
        ai.set_platform(db, admin, settings, True, "anthropic", 10)
        inner = TokenLLM()
        monkeypatch.setattr(llm, "AnthropicClient", lambda *x, **k: inner)
        ai.client_for(db, user, settings).complete("system", "user")
        assert inner.calls == 1
        assert ai.usage_today(db, user) == 1
        st = ai.status(db, user, settings)["usage_today"]
        assert st["spend_eur"] == 0.0 and st["reserved_eur"] == 0.0
    finally:
        db.close()


def test_platform_ai_concurrent_requests_cannot_both_pass_last_slot(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from nexus.api.schemas_finance import CredentialIn
    from nexus.models import User
    from nexus.services import ai, credentials

    settings = client.app.state.settings
    settings.ai_token_prices_eur_per_1m = {"fake-1": {"input": 1.0, "output": 1.0}}
    db = client.app.state.database.session_factory()
    started, release = Event(), Event()

    class BlockingLLM(TokenLLM):
        def complete(self, system, user, max_tokens=4000):
            self.calls += 1
            started.set()
            assert release.wait(5)
            return llm.LLMResult(text="ok", provider="fake", model="fake-1", input_tokens=1, output_tokens=1)

    try:
        admin = User(email="concurrent-admin@example.org", display_name="Admin", role="admin")
        a = User(email="concurrent-a@example.org", display_name="A")
        b = User(email="concurrent-b@example.org", display_name="B")
        db.add_all([admin, a, b]); db.commit()
        credentials.set_credential(db, admin, settings, CredentialIn(provider="anthropic", secret="sk-test"))
        ai.set_platform(db, admin, settings, True, "anthropic", 1, total_daily_limit=1)
        inner = BlockingLLM()
        monkeypatch.setattr(llm, "AnthropicClient", lambda *a, **k: inner)

        def first_call():
            with client.app.state.database.session_factory() as session:
                ca = ai.client_for(session, a, settings)
                ca.inner = inner
                return ca.complete("s", "u")

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(first_call)
            assert started.wait(5)
            with client.app.state.database.session_factory() as session:
                cb = ai.client_for(session, b, settings)
                cb.inner = inner
                with pytest.raises(llm.ProviderError, match="limite complessivo"):
                    cb.complete("s", "u")
            release.set()
            first.result(timeout=5)
        assert inner.calls == 1
    finally:
        release.set()
        db.close()


def test_platform_ai_records_failed_provider_requests(client, monkeypatch):
    from nexus.api.schemas_finance import CredentialIn
    from nexus.models import User
    from nexus.services import ai, credentials

    settings = client.app.state.settings
    settings.ai_token_prices_eur_per_1m = {"fake-1": {"input": 1.0, "output": 1.0}}
    db = client.app.state.database.session_factory()

    class BrokenLLM(TokenLLM):
        def complete(self, system, user, max_tokens=4000):
            self.calls += 1
            raise llm.ProviderError("simulated provider error")

    try:
        admin = User(email="failed-admin@example.org", display_name="Admin", role="admin")
        user = User(email="failed-user@example.org", display_name="User")
        db.add_all([admin, user]); db.commit()
        credentials.set_credential(db, admin, settings, CredentialIn(provider="anthropic", secret="sk-test"))
        ai.set_platform(db, admin, settings, True, "anthropic", 10)
        broken = BrokenLLM()
        monkeypatch.setattr(llm, "AnthropicClient", lambda *a, **k: broken)
        shared = ai.client_for(db, user, settings)
        with pytest.raises(llm.ProviderError, match="simulated provider error"):
            shared.complete("system", "user")
        usage = ai.status(db, user, settings)["usage_today"]
        assert usage["requests"] == 1 and usage["failed"] == 1
        assert usage["reserved_eur"] == 0 and usage["spend_eur"] > 0
        assert broken.calls == 1
    finally:
        db.close()
