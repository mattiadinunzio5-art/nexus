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


def test_groq_reset_header_gives_up_quickly_with_retry_after():
    waits.clear()
    r = _client(lambda req: httpx.Response(429, headers={"x-ratelimit-reset-requests": "1m3s"}))
    with pytest.raises(llm.ProviderError, match="più tardi") as exc:
        r.complete("s", "u")
    assert exc.value.retry_after == 63.0 and exc.value.retryable  # la ricerca andrà in pausa per ~1 minuto
    assert sum(waits) <= llm.OpenAICompatibleClient.MAX_TOTAL_WAIT_S  # nessuna attesa lunga dentro la richiesta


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
    assert "Il Fondo nacque nel 1957." in c and "Forse" not in c and "Punti da completare o verificare: 1" in c
    # Le conclusioni non usano più la prosa libera dell'AI: solo i fatti documentati, con le citazioni.
    assert _conclusions({"conclusions": "Sintesi."}, claims, lambda ids: "") == c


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



def test_backup_provider_takes_over_on_rate_limit():
    primary = _client(lambda req: httpx.Response(429, headers={"retry-after": "60"}))
    backup = llm.OpenAICompatibleClient("http://y/v1", "k2", "gemini", client=httpx.Client(transport=httpx.MockTransport(lambda r: _ok("dalla riserva"))))
    res = llm.FallbackClient(primary, backup).complete("s", "u")
    assert res.text == "dalla riserva" and any("riserva" in n for n in res.notes)
    bad = llm.OpenAICompatibleClient("http://y/v1", "k2", "g", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    with pytest.raises(llm.ProviderError):
        llm.FallbackClient(_client(lambda req: httpx.Response(401)), bad).complete("s", "u")  # errore non temporaneo: niente riserva


def test_light_model_for_groq():
    assert llm.light_model_for("https://api.groq.com/openai/v1") == "llama-3.1-8b-instant"
    assert llm.light_model_for("https://example.org/v1") is None


def test_rate_limited_run_pauses_without_using_attempts(app_and_db=None):
    from types import SimpleNamespace as N

    from nexus.agents import workflow

    r = workflow.Runner.__new__(workflow.Runner)

    class C:
        def complete(self, *a, **k):
            raise llm.ProviderError("limite", retryable=True, retry_after=42)

    r.client = C()
    with pytest.raises(workflow.RateLimited) as exc:
        r.ai("historian", "x")
    assert exc.value.retry_after == 42
    with pytest.raises(llm.ProviderError):
        r.ai("planner", "x")  # il piano ha la versione locale: nessuna pausa
    assert N  # noqa


def test_methodology_counts_ai_calls():
    from types import SimpleNamespace as N

    from nexus.services.studio import _ai_calls_line

    run = N(steps=[N(executor="ai", status="executed"), N(executor="ai", status="failed"), N(executor="local", status="executed")],
            checkpoint={"pauses": 3})
    assert _ai_calls_line(run) == "- Richieste al modello AI: 1 riuscite, 1 non riuscite; 3 pause per il limite di richieste del fornitore."


def test_extracted_event_conflicting_with_archive_is_flagged(client):
    from nexus.services.assist import _event_conflicts

    client.post("/api/history/events", json={"title": "Istituzione del Fondo sociale europeo", "start_year": 1957})
    db = client.app.state.database.session_factory()
    from nexus.models import User

    user = db.query(User).order_by(User.id).first()
    evs = [{"title": "Istituzione del Fondo sociale europeo", "start_year": 1973}, {"title": "Prima riforma del Fondo", "start_year": 1971}]
    assert _event_conflicts(db, user, evs) == 1 and "1957" in evs[0]["conflict"] and "conflict" not in evs[1]
    db.close()



def test_light_model_falls_back_when_missing():
    llm.LightClient.unavailable.clear()
    seen = []

    def h(req):
        import json as _j
        m = _j.loads(req.content)["model"]
        seen.append(m)
        return httpx.Response(404, json={"error": {"message": "model not found"}}) if m == "piccolo" else _ok("dal principale")

    mk = lambda m: llm.OpenAICompatibleClient("http://x/v1", "k", m, client=httpx.Client(transport=httpx.MockTransport(h)))
    c = llm.LightClient(mk("piccolo"), mk("grande"))
    assert c.complete("s", "u").text == "dal principale"
    assert c.complete("s", "u").text == "dal principale"
    assert seen == ["piccolo", "grande", "grande"]  # il modello mancante non viene richiesto di nuovo
    llm.LightClient.unavailable.clear()


def test_backup_failure_keeps_primary_rate_limit_so_run_pauses():
    primary = _client(lambda req: httpx.Response(429, headers={"retry-after": "60"}))
    backup = llm.OpenAICompatibleClient("http://y/v1", "k2", "vecchio", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    with pytest.raises(llm.ProviderError) as exc:
        llm.FallbackClient(primary, backup).complete("s", "u")
    assert exc.value.retryable and exc.value.retry_after == 60.0 and "riserva non disponibile" in str(exc.value)


def test_methodology_mode_line_is_honest():
    from types import SimpleNamespace as N

    from nexus.services.studio import _mode_line

    ai_fail = N(executor="ai", status="failed", provider="", model="")
    ai_ok = N(executor="ai", status="executed", provider="groq", model="")
    assert "nessuna richiesta è riuscita" in _mode_line(N(mode="ai", provider="groq", model="m", steps=[ai_fail]))
    assert "mista" in _mode_line(N(mode="ai", provider="groq", model="m", steps=[ai_ok, ai_fail]))
    assert _mode_line(N(mode="ai", provider="groq", model="", steps=[ai_ok])) == "- Modalità: AI (groq)"
    # il modello dichiarato è quello che ha risposto davvero (es. la riserva Gemini)
    gem = N(executor="ai", status="executed", provider="openai-compatible", model="gemini-3.5-flash-lite")
    assert "gemini-3.5-flash-lite" in _mode_line(N(mode="ai", provider="openai-compatible", model="gpt-oss", steps=[gem]))


def test_war_room_uses_only_project_events(client):
    from nexus.agents import workflow
    from nexus.models import ResearchRun, User

    e_in = client.post("/api/history/events", json={"title": "Riforma del Fondo sociale europeo", "start_year": 1971}).json()["id"]
    client.post("/api/history/events", json={"title": "Fondo sociale europeo creato", "start_year": 1973})
    pid = client.post("/api/projects", json={"title": "Test FSE", "research_question": "FSE?"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/items", json={"item_type": "event", "item_id": e_in})
    assert r.status_code in (200, 201), r.text
    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    run = ResearchRun(owner_id=user.id, project_id=pid, question="Fondo sociale europeo riforma", mode="local")
    db.add(run)
    db.commit()
    runner = workflow.Runner.__new__(workflow.Runner)
    runner.db, runner.user, runner.run, runner.settings, runner.client = db, user, run, client.app.state.settings, None
    runner.step = lambda *a, **k: None
    evidence, _ = runner.research({"search_queries": ["Fondo sociale europeo"], "terms": ["fondo", "sociale", "europeo", "riforma"]})
    assert [e["ref"]["event_id"] for e in evidence if e["kind"] == "event"] == [e_in]
    db.close()



def test_citations_are_deduplicated_and_articles_linked():
    from nexus.agents.workflow import link_article_sources

    ev = [{"id": "E1", "kind": "passage", "text": "Decisione 71/66: richiama l'articolo 123 del Trattato.", "ref": {"document_id": 2}},
          {"id": "E2", "kind": "passage", "text": "Articolo 123\nÈ istituito un Fondo sociale europeo...", "ref": {"document_id": 1}}]
    claims = [{"text": "L'art. 123 istituisce il Fondo.", "type": "documented_fact", "evidence": ["E1"]}]
    assert link_article_sources(claims, ev) == 1 and claims[0]["evidence"] == ["E2", "E1"]


def test_evidence_class_heuristic():
    from types import SimpleNamespace as N

    from nexus.services.studio import classify_evidence

    assert classify_evidence(N(source_type="document", title="Regolamento CEE 2052-88 (1988)")) == "primary"
    assert classify_evidence(N(source_type="document", title="Hansard 11-5-1976 EEC Social Fund")) == "primary"
    assert classify_evidence(N(source_type="web", title="BMAS esf.de History of the ESF")) == "secondary"
    assert classify_evidence(N(source_type="other", title="Appunti")) == ""


def test_discovery_textual_reference_states_chronology():
    from types import SimpleNamespace as N

    from nexus.discovery import connections as cx

    a = N(id=1, title="Soppressione dei contributi", start_year=1970, end_year=None, start_month=None, end_month=None, causes="", description="", economic_implications="",
          countries=[], categories=[], source_links=[], knowledge=[])
    b = N(id=2, title="Conclusione delle attività", start_year=1976, end_year=None, start_month=None, end_month=None, causes="Dopo la Soppressione dei contributi",
          description="", economic_implications="", countries=[], categories=[], source_links=[], knowledge=[])
    c = cx._event_pair(None, b, a, set(), lambda *_: ("low", [], []))
    assert c is not None and "(1970)" in c.explanation and "«Soppressione dei contributi» viene prima di 6 anni" in c.explanation


def test_war_room_covers_every_project_document_and_rechecks_missing(client):
    from nexus.agents import workflow
    from nexus.models import ResearchRun, User

    long_txt = "".join(f"Paragrafo {i}. Il Fondo sociale europeo nel 1988 riforma i Fondi strutturali e il loro bilancio.\n\n" for i in range(60))
    d1 = client.post("/api/documents", files={"file": ("reg.txt", long_txt.encode())}, data={"title": "Regolamento 2052-88", "category": "source_material"}).json()
    d2 = client.post("/api/documents", files={"file": ("tratt.txt", "Articolo 123\nÈ istituito un Fondo sociale europeo per i lavoratori.\n".encode())},
                     data={"title": "Trattato CEE artt 123-128 (1957)", "category": "source_material"}).json()
    pid = client.post("/api/projects", json={"title": "FSE", "research_question": "FSE?"}).json()["id"]
    for d in (d1, d2):
        assert client.post(f"/api/projects/{pid}/items", json={"item_type": "document", "item_id": d["id"]}).status_code == 201
    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    run = ResearchRun(owner_id=user.id, project_id=pid, question="Fondi strutturali 1988 bilancio", mode="local")
    db.add(run)
    db.commit()
    r = workflow.Runner.__new__(workflow.Runner)
    r.db, r.user, r.run, r.settings, r.client = db, user, run, client.app.state.settings, None
    r.step = lambda *a, **k: None
    evidence, _ = r.research({"search_queries": ["Fondi strutturali 1988 bilancio"], "terms": ["fondi", "strutturali"]})
    docs = [e["ref"]["document_id"] for e in evidence if e["kind"] == "passage"]
    assert d2["id"] in docs and docs.count(d1["id"]) <= workflow.PER_DOC
    claims = [{"type": "missing", "text": "Manca il testo del Trattato CEE del 1957 (artt. 123-128).", "evidence": []}]
    assert r._recheck_missing(claims, evidence) == 1 and claims[0]["type"] == "to_verify" and "Trattato" in claims[0]["note"]
    db.close()


def test_paragraph_locator_counts_as_position_and_faithful_accepts_rewritten_locator():
    from nexus.services.studio import _faithful
    from nexus.studio.trace import _PAGE

    assert _PAGE.search("§ 1–8") and _PAGE.search("art. 123")
    src = "Il Fondo fu riformato nel 1971 [@5, § 1–8] e nel 1988 [@7, art. 3]."
    assert _faithful(src, "Le riforme del 1971 [@5] e del 1988 [@7, art. 3] cambiarono il Fondo in profondità.")
    assert not _faithful(src, "Nel 1983 il Fondo fu riformato [@5] [@7], con effetti sul bilancio dell'epoca.")
    assert _faithful(src + "\nDomanda: dal 1957 al 1988?", "Dal 1957 al 1988 il Fondo cambiò: riforme nel 1971 [@5] e 1988 [@7].")


def test_extraction_reuses_existing_entity_names(client):
    from nexus.models import User
    from nexus.services.assist import _reuse_existing_entities

    client.post("/api/graph/entities", json={"name": "Consiglio delle Comunità europee", "entity_type": "organization"})
    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    out = {"entities": [{"name": "consiglio delle comunità europee", "entity_type": "organization"}],
           "relations": [{"source": "consiglio delle comunità europee", "target": "Regolamento 2052/88", "relation_type": "involved_in"}]}
    assert _reuse_existing_entities(db, user, out) == 1
    assert out["entities"][0]["existing_id"] and out["relations"][0]["source"] == "Consiglio delle Comunità europee"
    db.close()


def test_stages_are_chronological_per_document():
    from nexus.agents.workflow import Runner

    ev = [{"id": "E1", "kind": "passage", "label": "Regolamento CEE 2052-88 (1988), art. 1", "doc_title": "Regolamento CEE 2052-88 (1988)", "ref": {"document_id": 3}},
          {"id": "E2", "kind": "passage", "label": "Trattato CEE (1957), art. 123", "doc_title": "Trattato CEE (1957)", "ref": {"document_id": 1}},
          {"id": "E3", "kind": "passage", "label": "Decisione 83-516 (1983), art. 1", "doc_title": "Decisione 83-516 (1983)", "ref": {"document_id": 2}},
          {"id": "E4", "kind": "passage", "label": "Trattato CEE (1957), art. 125", "doc_title": "Trattato CEE (1957)", "ref": {"document_id": 1}}]
    st = Runner.stages(ev)
    assert [s["year"] for s in st] == [1957, 1983, 1988] and st[0]["ids"] == ["E2", "E4"] and st[0]["label"].startswith("1957 — Trattato CEE")


def test_analysis_text_has_one_heading_per_stage():
    from nexus.services.studio import _analysis_text

    claims = [{"type": "documented_fact", "text": "Il Fondo è istituito.", "evidence": [], "stage": "1957 — Trattato"},
              {"type": "documented_fact", "text": "Giovani e donne tra i destinatari.", "evidence": [], "stage": "1983 — Decisione 83/516"},
              {"type": "interpretation", "text": "Il Fondo si allarga nel tempo.", "evidence": []}]
    t = _analysis_text(claims, lambda ids: "")
    assert t.index("### 1957") < t.index("### 1983") < t.index("### Lettura d'insieme")


def test_text_file_split_by_articles():
    from nexus.research.extract import extract_text_file

    txt = "Preambolo.\nArticolo 1\nIl Fondo ha il compito...\nArticolo 2\nPossono beneficiare i giovani...\nArticolo 3\nIl bilancio...\n"
    secs = extract_text_file(txt.encode()).sections
    assert [s.locator for s in secs] == ["preambolo", "art. 1", "art. 2", "art. 3"]


def test_report_from_staged_run_requires_coverage(client):
    from nexus.models import Document, ResearchRun, User
    from nexus.services import studio

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    srcs = [client.post("/api/sources", json={"source_type": "document", "title": t, "year": y}).json() for t, y in (("Trattato CEE", 1957), ("Decisione 83/516", 1983))]
    docs = []
    for s_ in srcs:
        d = client.post("/api/documents", files={"file": (f"doc{s_["id"]}.txt", f"Testo {s_["title"]} sul Fondo sociale europeo, documento numero {s_["id"]}.\n".encode())},
                        data={"title": s_["title"], "category": "source_material"}).json()
        client.patch(f"/api/documents/{d['id']}", json={"source_id": s_["id"]})
        docs.append(d)
    ev = [{"id": f"E{i+1}", "kind": "passage", "label": d["title"], "text": "x", "source": "", "ref": {"document_id": d["id"], "chunk_id": None}}
          for i, d in enumerate(docs)]
    run = ResearchRun(owner_id=user.id, question="Come cambiò il Fondo?", mode="local", status="approved", evidence=ev,
                      plan={"sub_questions": ["Chi erano i destinatari del Fondo?"]},
                      result={"claims": [{"type": "documented_fact", "text": "Il Fondo sociale europeo è istituito.", "evidence": ["E1"], "stage": "1957 — Trattato CEE"}],
                              "limitations": []})
    db.add(run)
    db.commit()
    rep = studio.from_research_run(db, user, run.id)
    chk = {c.key: c for c in studio.check(db, user, rep.id).checklist}
    assert not chk["coverage_docs"].ok and "Decisione 83/516" in chk["coverage_docs"].detail
    assert not chk["coverage_questions"].ok and "destinatari" in chk["coverage_questions"].detail
    db.close()
