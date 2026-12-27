"""Modulo di feedback strutturato: invio senza account, limiti, lettura riservata, notifica agli amministratori."""

from __future__ import annotations

from nexus.api.routes import feedback as fb_route

H = {"X-Nexus-Client": "web"}

FULL = {
    "name": "Prof. Rossi", "email": "rossi@example.org", "role": "docente", "affiliation": "Università di Prova",
    "subject": "Rapporto MSA", "tried": "Ho letto il rapporto", "helped": "Le citazioni puntuali",
    "wrong": "Una data", "missing": "Gli importi per anno", "use_again": "si", "value": "20 € al mese",
    "usefulness": 4, "accuracy": 5, "contact_ok": True, "source": "email-prova",
}


def _reset():
    fb_route.limiter._hits.clear()


def test_invio_completo_e_lettura(client):
    _reset()
    r = client.post("/api/feedback", json=FULL, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["ok"] is True and r.json()["id"] > 0
    rows = client.get("/api/feedback").json()
    assert len(rows) == 1
    got = rows[0]
    for k in ("name", "email", "role", "affiliation", "subject", "tried", "helped", "wrong", "missing",
              "use_again", "value", "usefulness", "accuracy", "contact_ok", "source"):
        assert got[k] == FULL[k], k
    # Notifica agli amministratori
    notes = client.get("/api/notifications").json()
    assert any("Nuovo feedback da Prof. Rossi (Università di Prova)" in n["title"] for n in notes)


def test_vuoto_rifiutato(client):
    _reset()
    r = client.post("/api/feedback", json={"name": "X"}, headers=H)
    assert r.status_code == 422
    assert client.get("/api/feedback").json() == []


def test_valori_fuori_scala_rifiutati(client):
    _reset()
    assert client.post("/api/feedback", json={**FULL, "usefulness": 6}, headers=H).status_code == 422
    assert client.post("/api/feedback", json={**FULL, "use_again": "boh"}, headers=H).status_code == 422
    assert client.post("/api/feedback", json={**FULL, "tried": "x" * 4001}, headers=H).status_code == 422


def test_bot_con_campo_nascosto_non_salvato(client):
    _reset()
    r = client.post("/api/feedback", json={**FULL, "website": "http://spam"}, headers=H)
    assert r.status_code == 201
    assert client.get("/api/feedback").json() == []


def test_limite_invii_per_indirizzo(client):
    _reset()
    for _ in range(5):
        assert client.post("/api/feedback", json={"tried": "ok"}, headers=H).status_code == 201
    r = client.post("/api/feedback", json={"tried": "ok"}, headers=H)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "too_many"


def test_ordine_dal_piu_recente(client):
    _reset()
    client.post("/api/feedback", json={"tried": "primo"}, headers=H)
    client.post("/api/feedback", json={"tried": "secondo"}, headers=H)
    assert [f["tried"] for f in client.get("/api/feedback").json()] == ["secondo", "primo"]
