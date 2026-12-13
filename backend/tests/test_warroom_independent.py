"""Audit Fase 2: suite indipendente sui controlli della War Room, con casi diversi dalla prova 35 (SME 1992).
Storia economica italiana e internazionale, crisi finanziarie, date ambigue, fonti discordanti, affermazioni non
verificabili, documenti in inglese e incompleti. Regola: ciò che non è supportato si segnala, non si nasconde;
nessuna correlazione presentata come causa."""

from nexus.agents import completeness as cp
from nexus.agents.workflow import check_figures, drop_contradicted_missing, flag_anachronisms


def ev(id_, text, title, cls="primary"):
    return {"id": id_, "kind": "passage", "label": f"{title}, p. 1", "doc_title": title, "text": text, "source_class": cls,
            "source": title, "ref": {"document_id": 1, "chunk_id": 1}, "injection_flag": False}


def claim(text, evidence=(), type_="documented_fact"):
    return {"text": text, "type": type_, "evidence": list(evidence), "note": ""}


BLACK_MONDAY = ev("B1", "Il 19 ottobre 1987 l'indice Dow Jones Industrial Average perse il 22,6 per cento in una sola seduta.",
                  "Relazione sul crollo di borsa del 1987")


def test_international_crisis_wrong_figure_is_flagged_not_removed():
    cl = [claim("Il 19 ottobre 1987 il Dow Jones perse il 30 per cento in una sola seduta.", ["B1"])]
    check_figures(cl, [BLACK_MONDAY])
    assert len(cl) == 1 and cl[0]["type"] == "to_verify" and cl[0]["note"]


def test_international_crisis_right_figure_stays_documented():
    cl = [claim("Il 19 ottobre 1987 il Dow Jones perse il 22,6 per cento in una sola seduta.", ["B1"])]
    check_figures(cl, [BLACK_MONDAY])
    assert cl[0]["type"] == "documented_fact"


def test_discordant_sources_keep_the_supported_figure():
    other = ev("B2", "Secondo una stima giornalistica il Dow Jones perse il 20,5 per cento il 19 ottobre 1987.",
               "Articolo di giornale", "secondary")
    cl = [claim("Il 19 ottobre 1987 il Dow Jones perse il 22,6 per cento.", ["B1", "B2"])]
    check_figures(cl, [BLACK_MONDAY, other])
    assert len(cl) == 1 and cl[0]["type"] == "documented_fact"


def test_unverifiable_claim_without_evidence_is_not_removed():
    cl = [claim("La crisi del 1907 fu causata da un singolo banchiere.", type_="to_verify")]
    check_figures(cl, [BLACK_MONDAY])
    flag_anachronisms(cl)
    assert len(cl) == 1 and cl[0]["type"] == "to_verify"


def test_anachronisms_in_international_and_italian_history():
    cl = [claim("Nel 1997 la crisi asiatica colpì le esportazioni della zona euro."),
          claim("Nel 1987 l'Unione europea discusse il crollo di borsa."),
          claim("Nel 1957 il trattato di Roma istituì la Comunità economica europea.")]
    assert flag_anachronisms(cl) == 2
    assert [c["type"] for c in cl] == ["to_verify", "to_verify", "documented_fact"]


def test_english_claims_are_flagged_for_translation():
    cl = [claim("The Federal Reserve announced it stood ready to provide liquidity to the financial system.", ["F1"]),
          claim("La Federal Reserve annunciò che avrebbe fornito liquidità al sistema finanziario.", ["F1"])]
    assert cp.flag_english(cl) == 1
    assert cl[0]["type"] == "to_verify" and "inglese" in cl[0]["note"] and cl[1]["type"] == "documented_fact"


def test_incomplete_document_keeps_its_missing_data_claim():
    incomplete = ev("I1", "Crisi della Banca Romana (1893). Cause: Conseguenze: ", "Voce enciclopedica incompleta", "secondary")
    cl = [claim("Il documento non riporta l'ammontare delle banconote emesse in eccesso dalla Banca Romana.", type_="missing"),
          claim("Lo scandalo della Banca Romana emerse nel 1893.", ["I1"])]
    drop_contradicted_missing(cl, [incomplete])
    assert any(c["type"] == "missing" for c in cl)


def test_foreign_sources_on_italian_facts_are_flagged_not_removed():
    bundesbank = ev("D1", "Die Bundesbank senkte am 14. September 1992 den Lombardsatz.", "Bundesbank Monatsbericht 1992")
    bdi = ev("I2", "Il 4 settembre 1992 il tasso di sconto fu portato al 15 per cento.", "Banca d'Italia, Bollettino economico")
    cl = [claim("Il governo italiano ammise che la svalutazione era inevitabile.", ["D1"]),
          claim("Il governo italiano dichiarò che il tasso di sconto sarebbe salito.", ["I2"])]
    assert cp.flag_misattribution(cl, [bundesbank, bdi]) == 1
    assert len(cl) == 2 and cl[0]["type"] == "to_verify" and "Germania" in cl[0]["note"]
    assert cl[1]["type"] == "documented_fact"


def test_unknown_country_is_not_guessed():
    # Una fonte senza ente riconoscibile non viene attribuita a nessun paese (nessuna attribuzione inventata).
    assert cp.source_country(ev("X", "testo", "Appunti di lezione")) == ""


def test_causal_question_on_series_gets_the_correlation_warning():
    from types import SimpleNamespace

    from nexus.agents.workflow import Runner

    series = {"id": "S1", "kind": "series", "label": "Inflazione Italia", "source": "Istat", "missing": False}
    fake = SimpleNamespace(run=SimpleNamespace(question="Perché l'inflazione salì dopo il 1973?"))
    notes = Runner._rule_checks(fake, [series, BLACK_MONDAY], {"historian": [claim("x", ["S1"])]})
    assert any("non dimostrano causalità" in n for n in notes)
    fake.run.question = "Come variò l'inflazione dopo il 1973?"
    notes = Runner._rule_checks(fake, [series, BLACK_MONDAY], {"historian": [claim("x", ["S1"])]})
    assert not any("causalità" in n for n in notes)
