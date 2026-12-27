"""Ask the Archive sulle tabelle con una cifra per riga e sulle serie fuori tema (prova Marshall, 27/12)."""

from __future__ import annotations

from nexus.research.answer import Passage
from nexus.services.research import _row_lines, table_row_claims

CRS = ("The Marshall Plan: Design, Accomplishments, and Significance Congressional Research Service R45079 · VERSION 3 · "
       "UPDATED 9 Table 2. European Recovery Program Recipients: April 3, 1948, to June 30, 1952 (in current $ millions) "
       "Country Current Dollars Austria 677.8 Belgium/Luxembourg 559.3 Denmark 273.0 France 2,713.6 Greece 706.7 "
       "Iceland 29.3 Ireland 147.5 Italy 1,508.8 Netherlands 1,083.5 Norway 255.3 Portugal 51.2 Sweden 107.3 "
       "Turkey 225.1 United Kingdom 3,189.8 West Germany 1,390.6 Regional 407.0 TOTAL 13,325.8 Source: U.S. Agency for "
       "International Development.")
TITLE = "The Marshall Plan: Design, Accomplishments, and Significance (CRS R45079)"


def _p(text=CRS, title=TITLE):
    return Passage(1, 15, title, 13, "p. 13", text, 0.1, False, "CRS R45079")


def test_single_value_rows_are_table_rows_only_in_a_table():
    assert "Italy 1,508.8" in _row_lines(CRS)
    # Una frase con un nome e un numero non è una tabella.
    assert _row_lines("Marshall parlò a Harvard davanti a 1500 persone.") == []


def test_ask_answers_from_the_table_row_with_its_caption_and_unit():
    rows = table_row_claims("Quanto ricevette l'Italia dal Piano Marshall?", [_p()])
    assert len(rows) == 1
    t = rows[0]["text"]
    assert t.endswith("Italy 1,508.8") and "(in current $ millions)" in t and "Table 2." in t
    assert rows[0]["type"] == "documented_fact" and rows[0]["evidence"] == [1]
    west = table_row_claims("Quanto ricevette la Germania occidentale dal Piano Marshall?", [_p()])
    assert [r["text"].split(": ")[-1] for r in west] == ["West Germany 1,390.6"]
    # Le date della didascalia non sono righe.
    assert not any("April 3" in r["text"].split(": ")[-1] for r in table_row_claims("Che cosa accadde ad aprile 1948 nel Piano Marshall?", [_p()]))


def test_no_table_no_row_claims():
    assert table_row_claims("Quanto ricevette l'Italia dal Piano Marshall?",
                            [_p("Italy received about 12% of the Marshall Plan aid, according to USAID.")]) == []


def test_project_series_only_when_the_question_is_about_them(client):
    from nexus.models import Observation, Series, User
    from nexus.services.research import series_context

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    s = Series(owner_id=user.id, name="GDP per capita — Italy", category="gdp", country="Italy", connector="upload",
               source_series_id="gdp-it", source_label="Maddison", unit="international-$ in 2011 prices", frequency="A", params={})
    s.observations = [Observation(date=f"{y}-01-01", value=v) for y, v in ((1, 1407.0), (1947, 4498.0), (1952, 6371.0))]
    db.add(s)
    db.commit()
    pid = client.post("/api/projects", json={"title": "M", "research_question": "?"}).json()["id"]
    client.post(f"/api/projects/{pid}/items", json={"item_type": "series", "item_id": s.id})
    assert series_context(db, user, pid, "Quanto ricevette l'Italia dal Piano Marshall?") == []
    t = series_context(db, user, pid, "Come variò il PIL pro capite dell'Italia tra il 1947 e il 1952?")
    assert t and "4,498" in t[0]["text"].replace(".", ",") or "4498" in t[0]["text"]
    db.close()


def test_ask_prefers_the_table_over_notes_that_repeat_the_title(client, monkeypatch):
    """Nel rapporto CRS le note e la bibliografia ripetono «Marshall Plan» con anni e pagine: la ricerca delle righe di
    tabella sceglieva quelle e il limite dei passaggi letti tagliava fuori la tabella 2 (prova Marshall in produzione, 27/12)."""
    from nexus.services import research

    monkeypatch.setattr(research, "MAX_ROW_SCAN", 5)  # come in produzione: più passaggi del limite, tabella in fondo
    notes = "\n\n".join(
        f"{n} The Marshall Plan: a Handbook of the Economic Cooperation Administration. Washington, ECA, 1950, p. {n * 7}. "
        f"See also Marshall Plan Commemorative Section, 1997, Vol {n}, Number 3. " * 3 for n in range(1, 41))
    d = client.post("/api/documents", files={"file": ("crs.txt", (notes + "\n\n" + CRS).encode())},
                    data={"title": TITLE, "category": "source_material"}).json()
    r = client.post("/api/research/ask", json={"question": "Quanto ricevette l'Italia dal Piano Marshall?", "document_ids": [d["id"]]},
                    headers={"X-Nexus-Client": "web"}).json()
    assert r["claims"][0]["text"].endswith("Italy 1,508.8"), [c["text"][:80] for c in r["claims"]]
