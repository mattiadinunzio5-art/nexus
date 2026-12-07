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
