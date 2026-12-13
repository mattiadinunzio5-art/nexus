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
        ai.set_platform(db, admin, settings, True, "anthropic", 2, total_daily_limit=3)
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
        assert st == {"requests": 3, "input_tokens": 300, "output_tokens": 60, "total_daily_limit": 3}
        assert "platform_today" not in ai.status(db, a, settings)  # i consumi complessivi li vede solo l'admin
    finally:
        db.close()


def test_platform_ai_api_validates_total_limit(client):
    r = client.put("/api/agents/ai/platform", json={"enabled": False, "provider": "anthropic", "daily_limit": 10,
                                                    "total_daily_limit": 0})
    assert r.status_code in (403, 404, 422)
