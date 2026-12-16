"""Difetti emersi dalla prova sul Piano Marshall (16/12/2026): ogni test riproduce il caso reale."""

from nexus.agents import completeness as cp
from nexus.agents.guard import validate_claims
from nexus.agents.workflow import check_figures
from nexus.services.studio import _it_num

UK = {"id": "E20", "kind": "series", "label": "GDP per capita – United Kingdom", "text": "",
      "stats": {"window": {"values": [["1947-01-01", 10527.0], ["1948-01-01", 10800.0], ["1949-01-01", 11088.0],
                                      ["1950-01-01", 11061.0], ["1951-01-01", 11354.0], ["1952-01-01", 11303.0]]}}}


def test_series_value_of_a_year_not_named_in_the_claim_is_flagged():
    c = [{"type": "documented_fact", "evidence": ["E20"],
          "text": "Il PIL pro capite nel Regno Unito è passato da 10527 nel 1947 a 11090 (o 11354 nel 1951)."}]
    assert check_figures(c, [UK]) == 1
    assert c[0]["type"] == "to_verify" and "1949" in c[0]["note"]


def test_series_values_with_their_own_years_stay_documented():
    c = [{"type": "documented_fact", "evidence": ["E20"],
          "text": "Il PIL pro capite nel Regno Unito è passato da 10527 nel 1947 a 11354 nel 1951."}]
    assert check_figures(c, [UK]) == 0
    assert c[0]["type"] == "documented_fact"


def test_gaps_contradicted_by_evidence_become_to_verify():
    ev = [{"id": "E20", "kind": "series", "label": "GDP per capita – Germany"},
          {"id": "E3", "kind": "passage", "text": "Congress authorized $5.3 billion over a one-year period. Table 2: United Kingdom "
                                                  "$3,297 million; France $2,296 million; Italy $1,204 million; Germany $1,448 million."}]
    claims = [
        {"type": "missing", "text": "Le fonti consultate non contengono informazioni sui trasferimenti ricevuti dai singoli paesi "
                                    "né sui dati relativi all'evoluzione del PIL pro capite."},
        {"type": "missing", "text": "Le fonti non riportano gli importi autorizzati e stanziati per il primo anno."},
        {"type": "missing", "text": "Mancano i verbali delle sedute dell'OECE."},
    ]
    assert cp.flag_false_gaps(claims, ev) == 2
    assert [c["type"] for c in claims] == ["to_verify", "to_verify", "missing"]
    assert "serie del PIL" in claims[0]["note"] and "E3" in claims[1]["note"]


def test_italian_decimals_and_us_congress():
    assert cp.italian_decimals("+41.6% e 2.713.6 dollari, 5.3 miliardi") == "+41,6% e 2.713,6 dollari, 5,3 miliardi"
    assert cp.italian_decimals("nel 1948 erano 2.713 e la versione 3.12") == "nel 1948 erano 2.713 e la versione 3.12"
    claims = [{"text": "Il Parlamento degli Stati Uniti approvò il Foreign Assistance Act."},
              {"text": "Il Parlamento italiano approvò la legge."}]
    cp.apply_glossary(claims)
    assert claims[0]["text"].startswith("Il Congresso") and claims[1]["text"].startswith("Il Parlamento")


def test_studio_table_numbers_in_italian_format():
    assert [_it_num(v) for v in (36220.4, 41.6, 2713.6, 0.5)] == ["36.220", "41,6", "2.714", "0,5"]


def test_faithful_italian_paraphrase_of_english_source_stays_a_fact():
    ev = {"E1": {"text": "It is logical that the United States should do whatever it is able to do to assist in the return of "
                         "normal economic health in the world, without which there can be no political stability and no assured peace."}}
    claims, _ = validate_claims([{"type": "documented_fact", "evidence": ["E1"],
                                  "text": "Marshall affermò che gli Stati Uniti dovevano fare quanto possibile per aiutare il ritorno "
                                          "della salute economica nel mondo, senza la quale non ci sarebbe stabilità politica né pace sicura."}], ev)
    assert claims[0]["type"] == "documented_fact"
