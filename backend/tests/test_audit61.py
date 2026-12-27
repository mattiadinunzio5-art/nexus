"""Correzioni dell'audit del 07/12/2026: estrazione, tabelle, serie nella finestra della domanda, fonti primarie,
Time Machine per progetto, serie a gradini, stesura AI con motivazione, Studio."""

from types import SimpleNamespace as N

import pandas as pd


def test_listy_chunks_are_skipped_and_long_documents_sampled_everywhere():
    from nexus.services.assist import _listy, _pick_chunks

    nav = "Crisi della bolla dei tulipani\nPrima rivoluzione industriale\nGrande depressione\nCrash di Wall Street\nGhana banking crisis\n"
    prose = "Il riallineamento, deciso il 13 settembre 1992, finiva col riguardare soltanto la parità della lira nello SME. " * 6
    assert _listy(nav) and not _listy(prose)
    chunks = [N(ordinal=i, text=(nav if i % 5 == 0 else prose)) for i in range(120)]
    picked = _pick_chunks(chunks, 20000)
    assert all(not _listy(c.text) for c in picked)
    assert min(c.ordinal for c in picked) < 20 and max(c.ordinal for c in picked) > 100  # anche la fine del documento


def test_event_checks_year_duplicates_and_truncated_titles():
    from nexus.services.assist import _TRUNC, _same_event, _year_supported

    txt = "Nella notte del 16 settembre 1992 la lira uscì dagli accordi di cambio. Poi la disoccupazione aumentò."
    assert _year_supported(1992, "la lira uscì dagli accordi di cambio", txt)
    assert not _year_supported(1990, "Poi la disoccupazione aumentò.", txt)
    a = {"title": "Firma del Trattato di Amicizia, Commercio e Navigazione", "start_year": 1948, "quote": "x"}
    b = {"title": "Firma del Trattato di Amicizia tra Italia e USA", "start_year": 1948, "quote": "y"}
    c = {"title": "Brexit stock market crash", "start_year": 2016, "quote": "z"}
    assert _same_event(a, b) and not _same_event(a, c)
    assert _TRUNC.search("Legge per l'infanzia del 194") and not _TRUNC.search("Accordo del 1948")


def test_conflict_needs_specific_shared_words():
    from nexus.services.assist import _GENERIC, _norm
    import re

    def words(t):
        return {w for w in re.findall(r"\w+", _norm(t)) if len(w) > 3 and not w.isdigit()} - _GENERIC

    assert not (words("Brexit stock market crash (2016)") & words("2020 stock market crash"))


def test_table_rows_found_for_missing_amount(client):
    from nexus.models import User
    from nexus.services import research

    table = ("Tabella 3. Aiuti del Piano Marshall per paese (milioni di dollari)\n"
             "Paese Sovvenzioni Prestiti Totale\nFrancia 2 488 182 2 670\nItalia* 594 405 205 1 204\nGermania 1 078 0 1 078\n")
    prose = "Il programma di ricostruzione europea fu annunciato nel 1947 e terminò nel 1952. " * 10
    d = client.post("/api/documents", files={"file": ("m.txt", (prose + "\n\n" + table).encode())},
                    data={"title": "Piano Marshall, statistiche", "category": "source_material"}).json()
    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    rows = research.expand_rows(db, user, "Quanto ricevette l'Italia dal Piano Marshall?", [], [d["id"]], 3)
    assert rows and any("594 405" in p.text for p in rows)
    db.close()


def test_related_terms_expand_search():
    from nexus.research.crosslang import expand_terms

    out = expand_terms(["destinatari"])
    assert "giovani" in out and "donne" in out


def test_series_window_values_and_rounding():
    from nexus.agents.workflow import fmt_num, question_window

    assert question_window("La crisi della lira del 1992: prima e dopo") == (1991, 1993)
    assert fmt_num(5.18333333) == "5.183" and fmt_num(858.08234) == "858.1"


def test_secondary_only_specific_fact_becomes_to_verify_and_primary_first():
    from nexus.agents.workflow import dedupe_claims, prefer_primary

    ev = [{"id": "E1", "kind": "passage", "source_class": "secondary"}, {"id": "E2", "kind": "passage", "source_class": "primary"}]
    claims = [{"type": "documented_fact", "text": "La lira uscì dallo SME il 16 settembre 1992.", "evidence": ["E1"]},
              {"type": "documented_fact", "text": "Il riallineamento riguardò la lira.", "evidence": ["E1", "E2"]},
              {"type": "documented_fact", "text": "Il riallineamento riguardò soltanto la lira.", "evidence": ["E2"]}]
    assert prefer_primary(claims, ev) == 1 and claims[0]["type"] == "to_verify"
    assert claims[1]["evidence"] == ["E2", "E1"]
    assert dedupe_claims(claims) == 1 and len(claims) == 2


def test_source_classification_beyond_eurlex():
    from nexus.services.studio import classify_evidence

    assert classify_evidence(N(source_type="other", title="Foreign Relations of the United States, 1948, vol. III")) == "primary"
    assert classify_evidence(N(source_type="other", title="Banca d'Italia, Relazione annuale 1992")) == "primary"
    assert classify_evidence(N(source_type="web", title="Mercoledì nero", url="https://it.wikipedia.org/wiki/Mercoled%C3%AC_nero")) == "secondary"
    assert classify_evidence(N(source_type="web", title="Trattato di Roma", url="https://it.wikipedia.org/wiki/Trattati_di_Roma")) == "secondary"


def test_step_series_changes_are_not_all_anomalies():
    from nexus.finance.analytics import anomalies

    vals = [12.0] * 10 + [13.75] * 3 + [15.0] * 3 + [14.0] * 4 + [13.0] * 4 + [12.0] * 6 + [11.0] * 5 + [10.0] * 5
    s = pd.Series(vals, index=pd.date_range("1990-01-01", periods=len(vals), freq="MS"))
    assert anomalies(s, freq="M") == []


def test_unfaithful_explains_why():
    from nexus.services.studio import _unfaithful

    why = _unfaithful("Il Fondo fu istituito nel 1957 [@5].", "Il Fondo fu istituito nel 1958 e riformato più volte negli anni successivi.")
    assert "[@5]" in why and "1958" in why


def test_short_cuts_on_word_boundary():
    from nexus.services.studio import _short

    assert _short("Regolamento (CEE) n. 2052/88 del Consiglio del 24 giugno 1988 relativo alle missioni dei Fondi", 60).endswith("…")
    assert "198…" not in _short("Regolamento (CEE) n. 2052/88 del Consiglio del 24 giugno 1988", 58)


def test_timeline_indicators_filtered_by_project_and_no_fake_publication(client):
    from datetime import datetime, timezone

    from nexus.models import Observation, Series, User

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    ids = []
    for name in ("Cambio lira/marco", "PIL Francia"):
        x = Series(owner_id=user.id, name=name, category="fx", country="Italy", connector="upload", source_series_id=name,
                   source_label="Prova", unit="ITL", frequency="M", params={}, source_last_updated="",
                   retrieved_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
        x.observations = [Observation(date="1992-08-01", value=759.7), Observation(date="1992-12-01", value=894.0)]
        db.add(x)
        db.flush()
        ids.append(x.id)
    db.commit()
    pid = client.post("/api/projects", json={"title": "Lira 1992", "research_question": "?"}).json()["id"]
    assert client.post(f"/api/projects/{pid}/items", json={"item_type": "series", "item_id": ids[0]}).status_code == 201
    t = client.get(f"/api/history/timeline?as_of_year=1992&project_id={pid}").json()
    names = [i["name"] for i in t["indicators"]]
    assert names == ["Cambio lira/marco"]
    assert t["indicators"][0]["availability"] == "unknown" and "2026" not in str(t["indicators"][0]["published"])
    db.close()


def test_ask_with_project_uses_series_window(client):
    from nexus.models import Observation, Series, User

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    x = Series(owner_id=user.id, name="Cambio lira/marco mensile", category="fx", country="Italy", connector="upload",
               source_series_id="lm", source_label="Banca d'Italia", unit="ITL per DEM", frequency="M", params={})
    x.observations = [Observation(date=f"1992-{m:02d}-01", value=v) for m, v in ((8, 759.7), (9, 806.9), (10, 882.0), (12, 894.0))]
    db.add(x)
    db.commit()
    pid = client.post("/api/projects", json={"title": "Lira", "research_question": "?"}).json()["id"]
    client.post(f"/api/projects/{pid}/items", json={"item_type": "series", "item_id": x.id})
    r = client.post("/api/research/ask", json={"question": "Quanto si svalutò la lira nel 1992?", "project_id": pid}).json()
    assert any("759.7" in c["text"] and "894" in c["text"] for c in r["claims"])
    db.close()


def test_method_not_allowed_says_which_method(client):
    r = client.post("/api/history/timeline")
    assert r.status_code == 405 and "GET" in r.json()["error"]["message"]


def test_printed_page_offset_detected():
    from nexus.research.extract import printed_offset

    pages = [(i, f"Testo della pagina con dati del 1948.\nAltre righe\n{136 + i}") for i in range(1, 7)]
    assert printed_offset(pages) == 136
    assert printed_offset([(1, "Tabella 3\ntesto"), (2, "solo testo")]) == 0


def test_editing_pages_keeps_verification(client):
    s = client.post("/api/sources", json={"title": "Hansard 1984"}).json()
    client.post(f"/api/sources/{s['id']}/verify", json={"method": "user", "note": "Controllata sull'originale"})
    e = client.put(f"/api/sources/{s['id']}", json={"title": "Hansard 1984", "pages": "col. 12-14"}).json()
    assert e["verification_status"] == "verified_user" and e["evidence_class"] == "primary"
    e = client.put(f"/api/sources/{s['id']}", json={"title": "Hansard 1985", "pages": "col. 12-14"}).json()
    assert e["verification_status"] == "unverified" and "title" in e["verification_note"]


def test_upload_creates_source_and_apply_proposals(client):
    from nexus.models import User
    from nexus.services.assist import apply_proposals

    pid = client.post("/api/projects", json={"title": "Marshall", "research_question": "?"}).json()["id"]
    d = client.post("/api/documents", files={"file": ("a.txt", "Accordo di cooperazione economica tra Italia e Stati Uniti, firmato il 28 giugno 1948.".encode())},
                    data={"title": "Accordo Italia-USA (1948)", "category": "source_material", "project_id": str(pid), "create_source": "true"}).json()
    assert d["source_id"]
    s = client.get(f"/api/sources/{d['source_id']}").json()
    assert s["year"] == 1948 and s["evidence_class"] == "primary"
    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    out = {"events": [{"title": "Firma dell'Accordo di cooperazione Italia–USA", "start_year": 1948, "start_month": 6, "start_day": 28,
                       "end_year": None, "countries": ["Italia"], "description": "", "quote": "firmato il 28 giugno 1948", "locator": "§ 1"}],
           "entities": [{"name": "Stati Uniti", "entity_type": "state", "quote": "Stati Uniti", "locator": "§ 1"}],
           "relations": [{"source": "Stati Uniti", "target": "Firma dell'Accordo di cooperazione Italia–USA", "relation_type": "involved_in",
                          "quote": "Stati Uniti", "locator": "§ 1"}]}
    r = apply_proposals(db, user, d["id"], out)
    assert r["added"] == {"events": 1, "entities": 1, "relations": 1}, r
    ev = client.get(f"/api/history/timeline?as_of_year=1948&project_id={pid}").json()["events"]
    assert ev and ev[0]["date_label"] and ev[0]["sources"]
    db.close()


def test_figure_conflicts_and_same_fact():
    from nexus.discovery.connections import _same_fact
    from nexus.services.studio import figure_conflicts

    assert figure_conflicts("Il piano valse oltre 12,7 miliardi di dollari; altrove poco più di 14 miliardi di dollari. All'Italia 1,2 miliardi di dollari.")
    assert not figure_conflicts("Il piano valse 13 miliardi di dollari, di cui 1,2 miliardi di dollari all'Italia.")
    a = N(start_year=1947, start_month=6, start_day=5, title="Discorso di Marshall a Harvard")
    b = N(start_year=1947, start_month=6, start_day=5, title="Annuncio del Piano Marshall")
    assert _same_fact(a, b) and not _same_fact(a, N(start_year=1947, start_month=7, start_day=12, title="Conferenza di Parigi"))


def test_lab_saves_project_and_roman_articles_and_missing_field_message(client):
    from nexus.research.extract import extract_text_file

    pid = client.post("/api/projects", json={"title": "Lab", "research_question": "?"}).json()["id"]
    r = client.post("/api/lab/simulations/inflation", json={"amount": 100, "nominal_rate": 0.02, "years": 5, "inflation_levels": [0.02, 0.05], "project_id": pid})
    assert r.status_code in (200, 201), r.text
    assert r.json()["project_id"] == pid
    txt = "Preambolo dell'accordo.\n" + "".join(f"Article {n}\nTesto dell'articolo {n}.\n" for n in ("I", "II", "III", "IV"))
    locs = [s.locator for s in extract_text_file(txt.encode()).sections]
    assert "art. IV" in locs and "art. I" in locs
    m = client.post("/api/projects", json={"name": "X"}).json()["error"]["message"]
    assert "«title»" in m


def test_day_month_quote_takes_year_from_passage_and_series_change(client):
    from nexus.services.assist import _chunk_score, _year_supported

    txt = "Nel 1992 le tensioni crebbero. " + "Testo di contesto sulle riserve valutarie e sui mercati. " * 8 + \
          "Il riallineamento, deciso il 13 settembre, finiva col riguardare soltanto la parità della lira."
    assert _year_supported(1992, "Il riallineamento, deciso il 13 settembre", txt)
    assert _chunk_score(txt) > _chunk_score("Nel 1992 le tensioni crebbero. " * 10)
    r = client.post("/api/research/ask", json={"question": "x"})  # endpoint vivo
    assert r.status_code in (200, 422)


def test_series_context_reports_change_and_maximum(client):
    from nexus.models import Observation, Series, User
    from nexus.services.research import series_context

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    x = Series(owner_id=user.id, name="Lira/marco", category="fx", country="Italy", connector="upload", source_series_id="lm2",
               source_label="Banca d'Italia", unit="ITL", frequency="M", params={})
    x.observations = [Observation(date=f"1992-{m:02d}-01", value=v) for m, v in ((7, 757.7), (8, 759.7), (12, 894.0))]
    db.add(x)
    db.commit()
    pid = client.post("/api/projects", json={"title": "L", "research_question": "?"}).json()["id"]
    client.post(f"/api/projects/{pid}/items", json={"item_type": "series", "item_id": x.id})
    t = series_context(db, user, pid, "Quanto si svalutò la lira nel 1992?")[0]["text"]
    assert "Massimo 894 (1992-12)" in t and "+18.0%" in t
    db.close()


def test_ai_shrinks_prompt_on_413_and_stage_steps_do_not_hit_limit():
    from types import SimpleNamespace

    from nexus.agents import llm
    from nexus.agents.workflow import Runner

    class Fake:
        def __init__(self):
            self.sizes = []

        def complete(self, system, user, max_tokens=4000):
            self.sizes.append(len(user))
            if len(user) >= 500:
                raise llm.ProviderError("Testo troppo lungo per il fornitore AI (HTTP 413): va diviso in parti più piccole.", retryable=False)
            return SimpleNamespace(text='{"claims": []}')

    r = Runner.__new__(Runner)
    r.client = Fake()
    data, _ = r.ai("skeptic", lambda k: "x" * int(1000 * k))
    assert data == {"claims": []} and r.client.sizes == [1000, 500, 250]

    class Run:
        steps: list = []
        heartbeat_at = None

    r.run, r.settings, r.ordinal, r.stage_steps = Run(), SimpleNamespace(max_agent_steps=3), 0, 0
    r.db = SimpleNamespace(commit=lambda: None)
    for i in range(8):
        r.step("historian", status="executed", executor="ai", summary="t", output={"stage": f"s{i}"})
    r.step("economist", status="executed", executor="ai", summary="e")
    assert r.ordinal == 9


def test_window_sample_keeps_question_year_complete():
    from nexus.agents.workflow import window_sample

    vals = [(f"{y}-{m:02d}", float(y * 100 + m)) for y in (1991, 1992, 1993) for m in range(1, 13)]
    vals += [(f"1994-{m:02d}", 0.0) for m in range(1, 13)]
    shown = window_sample(vals, (1991, 1994))
    months_92_93 = [d for d, _ in shown if d[:4] in ("1992", "1993")]
    assert len(months_92_93) == 24 and len(shown) <= 36


def test_figure_conflict_explained_in_paragraph_is_not_a_conflict():
    from nexus.services.studio import figure_conflicts

    t = "Il piano valeva 12,7 miliardi di dollari.\nAltre fonti parlano di 14 miliardi di dollari."
    assert figure_conflicts(t)
    t2 = t + "\nLa differenza tra 12,7 e 14 miliardi di dollari dipende dal fatto che la seconda cifra include i prestiti."
    assert figure_conflicts(t2) == []


def test_isbn_and_page_lookup_without_doi(client, monkeypatch):
    import httpx

    from nexus.research import citations

    def handler(req):
        if "openlibrary" in str(req.url):
            return httpx.Response(200, json={"title": "La lira e lo SME", "publish_date": "1994", "publishers": ["Il Mulino"]})
        return httpx.Response(200, headers={"content-type": "text/html"},
                              html="<title>Relazione annuale 1992</title><p>Banca d'Italia, Relazione annuale sul 1992, maggio 1993.</p>")

    c = httpx.Client(transport=httpx.MockTransport(handler))
    assert citations.isbn_lookup("978-88-15-00000-0", client=c).metadata["year"] == 1994
    assert citations.page_lookup("http://localhost/x", client=c).status == "not_found"  # niente rete interna
    monkeypatch.setattr(citations, "_public_host", lambda h: True)
    monkeypatch.setattr(citations, "page_lookup", lambda url: citations.RegistryResult(
        "found", "ok", {"registry": "Pagina originale (URL)", "registry_url": url, "title": "Relazione annuale 1992",
                        "titles": ["Relazione annuale 1992"], "text": "Banca d'Italia, Relazione annuale sul 1992, maggio 1993."}))
    s = client.post("/api/sources", json={"source_type": "document", "title": "Relazione annuale sul 1992", "year": 1993,
                                          "authors": ["Banca d'Italia"], "url": "https://www.bancaditalia.it/relazione-1992"}).json()
    v = client.post(f"/api/sources/{s['id']}/verify", json={"method": "registry", "note": ""}).json()
    assert v["verification_status"] == "verified_registry", v


def test_document_table_becomes_series(client):
    from nexus.services.doc_tables import parse_number, tables_in_text

    assert parse_number("1.239,1") == 1239.1 and parse_number("806,9") == 806.9 and parse_number("1.239") == 1239
    txt = ("Tavola 3. Cambio lira/marco e tasso di sconto. 1992-07 757,7 13,75 1992-08 759,7 13,75 1992-09 806,9 15,00 "
           "1992-10 882,0 15,00 1992-11 859,5 14,00 1992-12 894,0 13,00 Fonte: Banca d'Italia. Anni 1990 1991 1992 1993.")
    t = tables_in_text(txt)
    assert len(t) == 1 and t[0][2] == ("1992-09", [806.9, 15.0]) and len(t[0]) == 6
    d = client.post("/api/documents", files={"file": ("t.txt", txt.encode())},
                    data={"title": "Bollettino 1993", "category": "source_material"}).json()
    tabs = client.get(f"/api/documents/{d['id']}/tables").json()
    assert tabs and tabs[0]["columns"] == 2
    s = client.post(f"/api/documents/{d['id']}/tables/0/series", json={"column": 0, "name": "Lire per marco", "unit": "lire", "category": "fx"})
    assert s.status_code == 201, s.text
    out = s.json()
    assert "Bollettino 1993" in out["source_label"] and out["import_warnings"]


def test_check_figures_flags_wrong_currency_and_month_and_drops_contradicted_missing():
    from nexus.agents.workflow import check_figures, drop_contradicted_missing, largest_move

    ev = [{"id": "E1", "kind": "passage", "text": "Il cambio scese a 850 lire per marco dopo il 1992; il tasso fu portato al 13,75% a luglio."},
          {"id": "E2", "kind": "series", "text": "x", "stats": {"window": {"values": [["1992-07-01", 13.75], ["1992-08-01", 13.25]]}}}]
    claims = [{"type": "documented_fact", "text": "La lira arrivò a 850 lire per dollaro.", "evidence": ["E1"]},
              {"type": "documented_fact", "text": "A lug-1992 il tasso era 13,25 %.", "evidence": ["E2"]},
              {"type": "documented_fact", "text": "A luglio 1992 il tasso era 13,75%.", "evidence": ["E2"]},
              {"type": "documented_fact", "text": "Gli impegni di risanamento del governo Amato nel 1993 furono approvati.", "evidence": ["E1"]},
              {"type": "missing", "text": "Gli impegni di risanamento del governo Amato nel 1993 non compaiono nei documenti.", "evidence": []}]
    assert check_figures(claims, ev) == 2
    assert claims[0]["type"] == "to_verify" and "marco" in claims[0]["note"]
    assert claims[1]["type"] == "to_verify" and "1992-08" in claims[1]["note"] and claims[2]["type"] == "documented_fact"
    assert drop_contradicted_missing(claims) == 1 and all(c["type"] != "missing" for c in claims)
    vals = [("1992-07", 757.7), ("1992-08", 759.7), ("1992-09", 806.9), ("1992-10", 882.0), ("1992-12", 894.0), ("1992-11", 859.5)]
    assert "+18.0%" in largest_move(vals) and "(1992-07)" in largest_move(vals) and "6 mesi" in largest_move(vals)


def test_project_graph_includes_entities_extracted_from_project_documents(client):
    p = client.post("/api/projects", json={"title": "Lira"}).json()
    d = client.post("/api/documents", files={"file": ("a.txt", b"La Bundesbank e la Banca d'Italia nel 1992.\n" * 3)},
                    data={"title": "Doc", "category": "source_material", "project_id": str(p["id"])}).json()
    a = client.post("/api/graph/entities", json={"name": "Bundesbank", "entity_type": "organization", "document_id": d["id"]}).json()
    b = client.post("/api/graph/entities", json={"name": "Banca d'Italia", "entity_type": "organization", "document_id": d["id"]}).json()
    client.post("/api/graph/relations", json={"source_entity_id": a["id"], "target_entity_id": b["id"], "relation_type": "related_to",
                                              "provenance": "user_hypothesis"})
    g = client.get("/api/graph", params={"project_id": p["id"]}).json()
    assert len(g["nodes"]) == 2 and len(g["edges"]) == 1


def test_bare_month_space_thousands_italian_and_off_topic_missing():
    from nexus.agents.workflow import check_figures, drop_contradicted_missing, fix_italian

    ev = [{"id": "E1", "kind": "passage", "text": "Fino agli inizi di aprile si avvicinò a 1.000 lire per marco."},
          {"id": "E2", "kind": "series", "label": "Serie: Cambio lira marco", "text": "x"}]
    cl = [{"type": "interpretation", "text": "Arrivò a quasi 1 000 lire per marco a novembre.", "evidence": ["E1"]},
          {"type": "documented_fact", "text": "Nel ottobre 1992 la lira cadde.", "evidence": []},
          {"type": "missing", "text": "I dati sul movimento del cambio lira-marco non sono presenti.", "evidence": []},
          {"type": "missing", "text": "Nessun documento della tappa riguarda la crisi del 1992.", "stage": "1988", "evidence": []},
          {"type": "missing", "text": "Mancano i verbali del Comitato dei governatori.", "evidence": []}]
    assert check_figures(cl, ev) == 1 and "aprile" in cl[0]["note"]
    fix_italian(cl)
    assert cl[1]["text"].startswith("Nell'ottobre")
    assert drop_contradicted_missing(cl, ev) == 2 and cl[-1]["text"].startswith("Mancano i verbali")


def test_failed_steps_do_not_consume_step_limit_and_413_reduces_tokens():
    from types import SimpleNamespace

    from nexus.agents import llm
    from nexus.agents.workflow import Runner

    class Fake:
        tokens: list = []

        def complete(self, system, user, max_tokens=4000):
            self.tokens.append(max_tokens)
            if max_tokens > 4000:
                raise llm.ProviderError("Testo troppo lungo per il fornitore AI (HTTP 413): va diviso in parti più piccole.", retryable=False)
            return SimpleNamespace(text='{"claims": []}')

    r = Runner.__new__(Runner)
    r.client = Fake()
    r.ai("synthesizer", lambda k: "x" * int(100 * k), max_tokens=8000)
    assert r.client.tokens == [8000, 4000]

    class Run:
        steps: list = []
        heartbeat_at = None

    r.run, r.settings, r.ordinal, r.stage_steps = Run(), SimpleNamespace(max_agent_steps=2), 0, 0
    r.db = SimpleNamespace(commit=lambda: None)
    for _ in range(5):
        r.step("synthesizer", status="failed", executor="ai", summary="413")
    r.step("planner", status="executed", executor="ai", summary="ok")
    r.step("skeptic", status="executed", executor="ai", summary="ok")


def test_pound_value_attributed_to_lira_is_flagged_and_italian_fixes():
    from nexus.agents.workflow import check_figures, drop_contradicted_missing, fix_italian

    ev = [{"id": "E1", "kind": "passage", "label": "Hansard", "source": "UK Parliament",
           "text": "The pound was held at DM 2,95 within the ERM before sterling left."},
          {"id": "E2", "kind": "passage", "label": "Considerazioni finali", "source": "Banca d'Italia", "text": "Ciampi."},
          {"id": "E3", "kind": "passage", "label": "Tavola", "source": "Banca d'Italia", "text": "Marco 752"}]
    cl = [{"type": "documented_fact", "text": "Il cambio della lira nello SME era intorno a DM 2,95 per lira.", "evidence": ["E1"]},
          {"type": "documented_fact", "text": "La lira era a 752 lire per marco.", "evidence": ["E3"]},
          {"type": "documented_fact", "text": "I specifici impegni e la devalorizzazione.", "evidence": []},
          {"type": "missing", "text": "Mancano fonti primarie italiane (comunicati della Banca d'Italia).", "evidence": []}]
    assert check_figures(cl, ev) == 1 and cl[0]["type"] == "to_verify" and cl[1]["type"] == "documented_fact"
    fix_italian(cl)
    assert cl[2]["text"] == "Gli specifici impegni e la svalutazione."
    assert drop_contradicted_missing(cl, ev) == 1


def test_verifier_flags_unsupported_and_fixes_italian_keeping_figures():
    import json as _json
    from types import SimpleNamespace

    from nexus.agents.workflow import Runner, check_figures

    class Fake:
        def complete(self, system, user, max_tokens=4000):
            return SimpleNamespace(text=_json.dumps({"checks": [
                {"n": 1, "verdict": "unsupported", "reason": "Il 13 settembre è il riallineamento; la sospensione è del 17.", "fixed_text": ""},
                {"n": 2, "verdict": "supported", "reason": "", "fixed_text": "L'Italia e il Regno Unito abbandonarono lo SME nel 1992."},
                {"n": 3, "verdict": "supported", "reason": "", "fixed_text": "Il cambio arrivò a 900 lire."}]}))

    r = Runner.__new__(Runner)
    r.client, r.steps = Fake(), []
    r.step = lambda *a, **k: r.steps.append(k)
    ev = [{"id": "E1", "kind": "passage", "label": "Ciampi", "text": "Il 13 settembre la lira fu riallineata; il 17 sospese gli accordi."}]
    claims = [{"type": "documented_fact", "text": "La lira sospese gli accordi il 13 settembre 1992.", "evidence": ["E1"]},
              {"type": "documented_fact", "text": "L'Italia, assieme al Regno Unito, abbandonarono lo SME nel 1992.", "evidence": ["E1"]},
              {"type": "documented_fact", "text": "Il cambio arrivò a 1000 lire.", "evidence": ["E1"]}]
    assert r.verify(claims, ev) == 1
    assert claims[0]["type"] == "to_verify" and "17" in claims[0]["note"]
    assert claims[1]["text"].startswith("L'Italia e il Regno Unito") and claims[2]["text"] == "Il cambio arrivò a 1000 lire."
    # niente falso allarme quando la frase nomina il mese giusto o un periodo
    ser = [{"id": "E2", "kind": "series", "text": "x", "stats": {"window": {"values": [["1991-01-01", 760.0], ["1994-12-01", 1039.1]]}}}]
    c = [{"type": "documented_fact", "text": "Da gennaio 1991 a 1039,1 lire a dicembre 1994.", "evidence": ["E2"]}]
    assert check_figures(c, ser) == 0


def test_dates_are_not_figures_and_any_passage_can_confirm_a_value():
    from nexus.agents.workflow import check_figures

    ev = [{"id": "E1", "kind": "passage", "text": "Regolamento del 24 giugno 1988."},
          {"id": "E2", "kind": "series", "text": "x", "stats": {"window": {"values": [["1993-10-01", 8.0], ["1993-12-01", 8.5]]}}},
          {"id": "E3", "kind": "passage", "text": "A dicembre 1993 il tasso di sconto era all'8 per cento."}]
    c = [{"type": "documented_fact", "text": "Il regolamento è del 24 giugno 1988.", "evidence": ["E1"]},
         {"type": "documented_fact", "text": "Il tasso era all'8 a dicembre 1993.", "evidence": ["E2"]}]
    assert check_figures(c, ev) == 0


def test_verifier_check_is_attached_to_the_right_claim():
    from nexus.agents.workflow import _match_check

    batch = [{"text": "Le privatizzazioni resero 7 mila miliardi nel 1993."},
             {"text": "Il cambio arrivò a quasi 1 000 lire per marco a novembre."}]
    assert _match_check(batch, {"n": 2, "start": "Le privatizzazioni resero 7 mila"}) is batch[0]
    assert _match_check(batch, {"n": 2, "start": "Il cambio arrivò a quasi"}) is batch[1]
    assert _match_check(batch, {"n": 1, "start": "Una frase del tutto diversa qui"}) is None


def test_verifier_sees_the_figures_and_absence_claims_are_checked():
    from nexus.agents.workflow import _absence_disproved, _excerpt, drop_contradicted_missing

    text = "Premessa generica. " * 80 + "Le privatizzazioni dovranno rendere 7 000 miliardi nel 1993, 15 000 nel 1994 e 12 000 nel 1995."
    claim = {"text": "Privatizzazioni per 7 000, 15 000 e 12 000 miliardi.", "evidence": ["E16"]}
    assert "15 000" in _excerpt(text, claim["text"], 700)
    ev = {"E16": {"text": text}}
    assert _absence_disproved({"reason": "E16 non contiene le cifre"}, claim, ev)
    assert not _absence_disproved({"reason": "nesso causale non sostenuto"}, claim, ev)
    claims = [{"type": "documented_fact", "text": "Il prestito comunitario del 1993 fu di 8 000 milioni di ECU con deficit al 9,3% e 7,3%."},
              {"type": "missing", "text": "Gli impegni specifici assunti dall'Italia con il prestito comunitario non sono descritti."}]
    assert drop_contradicted_missing(claims) == 1


def test_event_dates_anachronisms_and_loan_gaps():
    from nexus.agents.workflow import check_event_dates, drop_contradicted_missing, flag_anachronisms

    ev = [{"id": "E1", "kind": "passage", "text": "Il 13 settembre 1992 fu deciso il riallineamento della lira. "
           "Il 17 settembre l'Italia sospese la partecipazione della lira agli accordi di cambio."}]
    bad = {"type": "documented_fact", "text": "Il 13 settembre 1992 la lira è stata esclusa dagli accordi di cambio dello SME.", "evidence": ["E1"]}
    ok = {"type": "documented_fact", "text": "Il 13 settembre 1992 fu deciso il riallineamento della lira.", "evidence": ["E1"]}
    assert check_event_dates([bad, ok], ev) == 1 and bad["type"] == "to_verify" and ok["type"] == "documented_fact"
    old = {"type": "interpretation", "text": "Le svalutazioni nella zona euro del 1992 colpirono la lira."}
    assert flag_anachronisms([old]) == 1
    claims = [{"type": "documented_fact", "text": "Con il prestito della Comunità del 1993 l'Italia si impegnò a ridurre il fabbisogno al 9,3% e 7,3%."},
              {"type": "missing", "text": "Gli impegni specifici assunti nell'ambito del prestito comunitario non sono riportati."}]
    assert drop_contradicted_missing(claims) == 1


def test_loan_gap_dropped_with_one_figure_and_excerpt_keeps_keywords():
    from nexus.agents.workflow import _excerpt, drop_contradicted_missing

    claims = [{"type": "documented_fact", "text": "La Comunità europea ha accordato alla Repubblica italiana un prestito di 8 000 milioni di ECU."},
              {"type": "missing", "text": "Mancano dettagli sugli impegni presi dall'Italia con il prestito comunitario del 1993."}]
    assert drop_contradicted_missing(claims) == 1
    text = "Articolo 1: prestito per sostenere la bilancia dei pagamenti. " + "testo neutro. " * 120 + "Decisione 93/67 del 18 gennaio 1993."
    ex = _excerpt(text, "La Decisione 93/67 del 18 gennaio 1993 sostiene la bilancia dei pagamenti.", 600)
    assert "bilancia" in ex and "93/67" in ex


def test_quantity_mismatch_and_secondary_ranking():
    from nexus.agents.workflow import check_figures, prefer_primary

    ev = [{"id": "E4", "kind": "passage", "text": "Il fabbisogno del settore statale dovrà scendere al 9,3 per cento del PIL nel 1993."}]
    c = {"type": "documented_fact", "text": "Obiettivi di deficit primario pari al 9,3% del PIL nel 1993.", "evidence": ["E4"]}
    assert check_figures([c], ev) == 1 and "fabbisogno" in c["note"]
    ev2 = [{"id": "E1", "kind": "passage", "text": "Ciampi", "source_class": "primary"},
           {"id": "E9", "kind": "passage", "text": "Wikipedia", "source_class": "secondary"}]
    r = {"type": "documented_fact", "text": "L'Italia fu la seconda a lasciare il meccanismo, subito dopo la Spagna.", "evidence": ["E9"]}
    assert prefer_primary([r], ev2) == 1


def test_meta_claims_dropped_and_devalutare_fixed():
    from nexus.agents.workflow import drop_meta_claims, fix_italian

    claims = [{"type": "to_verify", "text": "L'enciclopedia Wikipedia in inglese menziona la lira italiana nella voce sul Mercoledì Nero."},
              {"type": "to_verify", "text": "La tappa tratta principalmente la crisi della sterlina britannica."},
              {"type": "documented_fact", "text": "La lira fu costretta a devalutare nel settembre 1992."}]
    assert drop_meta_claims(claims) == 2
    fix_italian(claims)
    assert "svalutare" in claims[0]["text"]


def test_figure_month_is_its_own_and_more_meta():
    from nexus.agents.workflow import _own_month, _figures, drop_meta_claims, flag_anachronisms

    t = "Il tasso scese al 10,5% nel maggio 1993 e all'8% alla fine del 1993."
    pos8 = [p for v, p in _figures(t) if v == 8][0]
    assert _own_month(t, pos8) is None
    claims = [{"type": "interpretation", "text": "Il dibattito parlamentare britannico del 24 settembre 1992 discute la svalutazione della lira."},
              {"type": "interpretation", "text": "Viene evidenziato che la svalutazione si inserisce in un contesto volatile."},
              {"type": "interpretation", "text": "Le evidenze della tappa accennano a una svalutazione della lira nel 1992."}]
    assert drop_meta_claims(claims) == 3
    assert flag_anachronisms([{"type": "interpretation", "text": "Nel gennaio 1993 l'Unione europea impose regole rigide."}]) == 1


def test_quantity_in_own_clause_ue_acronym_and_fixes():
    from nexus.agents.workflow import check_figures, drop_meta_claims, fix_italian, flag_anachronisms

    ev = [{"id": "E4", "kind": "passage", "text": "Contenere la crescita di M2 tra il 5 e il 7 per cento; l'inflazione al 5 per cento."}]
    c = {"type": "documented_fact", "text": "Il programma mirava a stabilizzare il debito pubblico, contenere la crescita di M2 tra il 5% e il 7% nel 1993.",
         "evidence": ["E4"]}
    assert check_figures([c], ev) == 0
    assert flag_anachronisms([{"type": "interpretation", "text": "Nel 1988 l'UE aveva già definito un meccanismo."}]) == 1
    assert drop_meta_claims([{"type": "to_verify", "text": "L'evidenza secondaria tratta principalmente del contesto del 1979."}]) == 1
    x = [{"text": "L'uscita dall'EMC sarebbe stata una riallineamento generale."}]
    fix_italian(x)
    assert "SME" in x[0]["text"] and "un riallineamento" in x[0]["text"]


def test_precise_gaps_survive():
    from nexus.agents.workflow import drop_contradicted_missing

    claims = [{"type": "documented_fact", "text": "Il prestito comunitario del 1993 fu di 8 000 milioni di ECU erogati all'Italia."},
              {"type": "missing", "text": "Mancano i dati sull'erogazione effettiva delle tranche del prestito comunitario all'Italia."}]
    assert drop_contradicted_missing(claims) == 0


def test_secondary_order_claim_dropped():
    from nexus.agents.workflow import prefer_primary

    ev = [{"id": "E1", "kind": "passage", "text": "Ciampi", "source_class": "primary"},
          {"id": "E17", "kind": "passage", "text": "Wikipedia", "source_class": "secondary"}]
    claims = [{"type": "to_verify", "text": "Anche la Spagna svalutò prima di Italia e Regno Unito.", "evidence": ["E17"]},
              {"type": "documented_fact", "text": "La lira sospese la partecipazione agli accordi.", "evidence": ["E1"]}]
    assert prefer_primary(claims, ev) == 1 and len(claims) == 1


def test_relative_date_weak_facts_and_italian():
    from nexus.agents.workflow import check_figures, fix_italian, prefer_primary

    ev = [{"id": "E3", "kind": "passage", "label": "Banca d'Italia, Considerazioni finali, 31 maggio 1993",
           "text": "Il cambio è rimasto vicino a 1.000 lire fino ad aprile; venerdì scorso era a 922 lire per marco."}]
    c = {"type": "documented_fact", "text": "Il cambio si stabilizzò a 922 lire per marco verso la fine di aprile 1993.", "evidence": ["E3"]}
    assert check_figures([c], ev) == 1
    w = {"type": "documented_fact", "support": "weak", "text": "Tensioni in Europa.", "evidence": ["E3"]}
    prefer_primary([w], ev)
    assert w["type"] == "to_verify"
    x = [{"text": "Uscire dal Meccanismo di Cambio (SME), cambio lira‑marca a 759.7, DM 2,95 per lo sterlina, regolamento 1969/88."}]
    fix_italian(x)
    t = x[0]["text"]
    assert "759,7" in t and "lira-marco" in t and "per la sterlina" in t and "1969/88" in t and "(AEC)" in t


def test_final_round_checks():
    from nexus.agents.workflow import check_event_dates, check_figures, missing_from_frequency

    ev = [{"id": "E1", "kind": "passage", "text": "La riduzione dei tassi tedeschi non superava il mezzo punto, 0,5 punti."}]
    c = {"type": "interpretation", "text": "La Germania ridusse i tassi di poco più di 0,5 punti.", "evidence": ["E1"]}
    assert check_figures([c], ev) == 1
    ev2 = [{"id": "E1", "kind": "passage", "text": "Il 13 settembre 1992 fu deciso il riallineamento della lira. "
            "Il 17 settembre l'Italia sospese la partecipazione della lira agli accordi di cambio."}]
    claims = [{"type": "documented_fact", "text": "Il 13 settembre 1992 la lira lasciò gli accordi di cambio.", "evidence": ["E1"]}]
    assert check_event_dates(claims, ev2) == 1 and claims == []
    s = [{"id": "E30", "kind": "series", "label": "Cambio lira/marco",
          "stats": {"window": {"values": [["1992-07-01", 760], ["1992-08-01", 765], ["1992-09-01", 800], ["1992-10-01", 850]]}}}]
    cl = [{"type": "interpretation", "text": "Non si riscontrano dati mancanti di rilievo."}]
    assert missing_from_frequency(cl, s, "Che cosa manca per ricostruire la crisi?") == 1
    assert len(cl) == 1 and cl[0]["type"] == "missing" and "mensili" in cl[0]["text"]
    # Su più anni (prova Marshall, 26/12) la lacuna dei dati giornalieri sarebbe fuori tema.
    s2 = [{"id": "E9", "kind": "series", "label": "PIL pro capite Italia",
           "stats": {"window": {"values": [["1947-01-01", 1], ["1948-01-01", 2], ["1949-01-01", 3], ["1950-01-01", 4]]}}}]
    cl2 = []
    assert missing_from_frequency(cl2, s2, "Come variò il PIL pro capite tra il 1947 e il 1952? Che cosa manca?") == 0
    assert cl2 == []
