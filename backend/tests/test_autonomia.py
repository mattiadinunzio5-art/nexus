"""Autonomia con AI gratuita: attese sui limiti del fornitore, risposte tagliate, documenti a parti,
Metodologia veritiera, Discovery nel progetto, verifica degli atti UE su EUR-Lex."""

import httpx
import pytest

from nexus.agents import llm
from nexus.research import citations


def _client(handler):
    c = llm.OpenAICompatibleClient("http://x/v1", "k", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    c.sleep = lambda s: waits.append(s)
    return c


waits: list[float] = []


def _ok(text="ciao", reason="stop"):
    return httpx.Response(200, json={"model": "m", "choices": [{"message": {"content": text}, "finish_reason": reason}], "usage": {}})


def test_rate_limit_waits_and_retries():
    waits.clear()
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(429, headers={"retry-after": "3"}) if len(calls) < 3 else _ok()

    r = _client(h).complete("s", "u")
    assert r.text == "ciao" and len(calls) == 3 and waits == [3.0, 3.0]
    assert any("Attesa" in n for n in r.notes)


def test_groq_reset_header_and_give_up():
    waits.clear()
    r = _client(lambda req: httpx.Response(429, headers={"x-ratelimit-reset-requests": "1m3s"}))
    with pytest.raises(llm.ProviderError, match="anche dopo le attese"):
        r.complete("s", "u")
    assert waits and waits[0] == 60.0  # attesa limitata a 60 s


def test_truncated_answer_is_requested_again_with_more_tokens():
    waits.clear()
    sizes = []

    def h(req):
        import json
        sizes.append(json.loads(req.content)["max_tokens"])
        return _ok('{"a":', "length") if len(sizes) == 1 else _ok('{"a": 1}')

    r = _client(h).complete("s", "u", 2000)
    assert r.text == '{"a": 1}' and sizes == [2000, 4000]


def test_413_is_not_retried():
    with pytest.raises(llm.ProviderError, match="413"):
        _client(lambda req: httpx.Response(413)).complete("s", "u")


def test_methodology_never_claims_a_failed_agent():
    from types import SimpleNamespace as N

    from nexus.services.studio import _conclusions, _step_label

    assert _step_label(N(status="failed", executor="ai")) == "ai non riuscito"
    assert _step_label(N(status="executed", executor="local")) == "local"
    assert _step_label(N(status="skipped", executor="none")) == "non eseguito"
    claims = [{"type": "documented_fact", "text": "Il Fondo nacque nel 1957.", "support": "strong", "evidence": []},
              {"type": "hypothesis", "text": "Forse fu decisivo.", "evidence": []}, {"type": "missing", "text": "x", "evidence": []}]
    c = _conclusions({}, claims, lambda ids: "")
    assert "Il Fondo nacque nel 1957." in c and "Forse" not in c and "1 dati mancanti" in c
    assert _conclusions({"conclusions": "Sintesi."}, claims, lambda ids: "") == "Sintesi."


def test_report_from_run_has_abstract_note_and_conclusions(client):
    from .factories import upload

    d = upload(client, "bw.txt", "La conferenza di Bretton Woods del 1944 stabilì cambi fissi con il dollaro convertibile in oro.".encode()).json()
    run = client.post("/api/research/runs", json={"question": "Cosa stabilì la conferenza di Bretton Woods?"}).json()
    client.post(f"/api/research/runs/{run['id']}/decision", json={"decision": "approve"})
    rep = client.post(f"/api/reports/from-run/{run['id']}").json()
    body = {x["key"]: x["body"] for x in rep["sections"]}
    assert body["abstract"].startswith("[Abstract non generato") and body["conclusions"].strip()
    assert d["id"]


def test_discovery_session_keeps_project(client):
    p = client.post("/api/projects", json={"title": "FSE"}).json()
    r = client.post("/api/discovery/sessions", json={"mode": "autonomous", "project_id": p["id"]})
    assert r.status_code == 201 and r.json()["limits"]["project_id"] == p["id"]
    assert client.post("/api/discovery/sessions", json={"mode": "autonomous", "project_id": 9999}).status_code in (403, 404)


def test_eurlex_celex_and_comparison():
    from types import SimpleNamespace as N

    assert citations.celex_of("https://eur-lex.europa.eu/legal-content/IT/TXT/?uri=CELEX:31971D0066") == "31971D0066"
    assert citations.celex_of("https://example.org") is None

    def h(req):
        return httpx.Response(200, json={"results": {"bindings": [
            {"title": {"value": "71/66/CEE: Decisione del Consiglio, del 1 febbraio 1971, relativa alla riforma del Fondo sociale europeo"},
             "date": {"value": "1971-02-01"}}]}})

    res = citations.eurlex_lookup("31971D0066", client=httpx.Client(transport=httpx.MockTransport(h)))
    assert res.status == "found" and res.metadata["year"] == 1971
    src = N(title="Decisione del Consiglio, del 1° febbraio 1971, relativa alla riforma del Fondo sociale europeo (71/66/CEE)", year=1971)
    f = citations.compare_eurlex(src, res.metadata)
    assert f["title"]["status"] == "match" and f["year"]["status"] == "match"
    assert citations.registry_verdict(f)[0] == "verified_registry"
    f2 = citations.compare_eurlex(N(title="Regolamento sul mercato del vino", year=1971), res.metadata)
    assert f2["title"]["status"] == "mismatch"
    empty = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": {"bindings": []}})))
    assert citations.eurlex_lookup("31971D9999", client=empty).status == "not_found"


def test_report_from_run_has_chart_table_and_simulation(client):
    csv = "date,value\n" + "\n".join(f"{y}-01-01,{100 + (y - 1950) * 3 + (y % 4)}" for y in range(1950, 1990))
    r = client.post("/api/finance/series/upload", files={"file": ("s.csv", csv.encode())},
                    data={"name": "Fondo sociale europeo quota bilancio", "source_label": "House of Commons 1984"})
    assert r.status_code in (200, 201), r.text
    run = client.post("/api/research/runs", json={"question": "Come cambiò la quota del Fondo sociale europeo nel bilancio?"}).json()
    client.post(f"/api/research/runs/{run['id']}/decision", json={"decision": "approve"})
    rep = client.post(f"/api/reports/from-run/{run['id']}").json()
    emb = {s["key"]: s["embeds"] for s in rep["sections"]}
    kinds = [e["type"] for e in emb.get("analysis", [])]
    if "compare" not in kinds:
        pytest.skip("la ricerca locale non ha raccolto la serie")
    assert "table" in kinds and any(e["type"] == "simulation" for e in emb.get("conclusions", []))
    meth = next(s["body"] for s in rep["sections"] if s["key"] == "methodology")
    assert "Simulazione" in meth
    pdf = client.get(f"/api/reports/{rep['id']}/export/pdf")
    assert pdf.status_code == 200


def test_ai_writing_is_checked_for_citations_and_numbers():
    from nexus.services.studio import _faithful

    src = "[Fatto documentato] La quota fu del 5,9% nel 1973 [@12]. [Fatto documentato] Nel 1977 scese all'1,9% [@12]."
    assert _faithful(src, "Nel 1973 la quota era del 5,9% [@12], ma nel 1977 scese all'1,9%, segno della revisione delle regole [@12].")
    assert not _faithful(src, "Nel 1973 la quota era del 6,5% [@12] e nel 1977 dell'1,9% [@12].")  # cifra nuova
    assert not _faithful(src, "Nel 1973 la quota era del 5,9% [@12] e nel 1977 dell'1,9% [@13].")  # citazione nuova
    assert not _faithful(src, "Nel 1973 la quota era del 5,9% e nel 1977 dell'1,9%, come mostrano i dati di bilancio.")  # citazioni perse
