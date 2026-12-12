"""Completezza e attribuzione del rapporto della War Room (problemi 6–12). Le fonti sono i passaggi veri della prova 35
(progetto 13): Ciampi, Considerazioni finali del 31 maggio 1993; Decisione 93/67/CEE; Hansard del 24 settembre 1992."""

import pytest

from nexus.agents import completeness as cp
from nexus.agents.workflow import _words, flag_anachronisms, prefer_primary

from .test_dates import E1
from .test_dates import EV as DATE_EV

QUESTION = ("Perché la lira uscì dagli Accordi di cambio dello SME nel settembre 1992, come si mossero il cambio con il marco e i "
            "tassi ufficiali prima e dopo, e quali impegni prese l'Italia con il prestito comunitario del 1993? Che cosa si può "
            "ricostruire con le fonti accessibili e che cosa manca?")
DECISIONE = "Decisione 93-67-CEE prestito all'Italia (1993)"
DEC_SRC = ("Consiglio delle Comunità europee. (1993). Decisione del Consiglio, del 18 gennaio 1993, riguardante un prestito "
           "comunitario a favore della Repubblica italiana (93/67/CEE). Gazzetta ufficiale delle Comunità europee.")
E5 = ("considerando che il governo italiano intende tornare a partecipare agli accordi di cambio del sistema monetario europeo; "
      "che affinché una rinnovata partecipazione a tali accordi risulti sostenibile occorre attuare un programma che realizzi "
      "ulteriori progressi nella lotta all'inflazione e nel miglioramento della struttura della finanza pubblica.")
E16 = ("Gli obiettivi in fatto di disavanzo sono fissati in termini d'importi assoluti nei valori sopraindicati che, in base alle più "
       "recenti proiezioni macroeconomiche effettuate dalle autorità italiane, rappresentano: - per il fabbisogno del settore statale: "
       "rispettivamente 9,3 %, 7,3 % e 4,7 % del PIL nel 1993, 1994 e 1995; - per l'eccedenza primaria: rispettivamente 3,1 %, 4,5 % e "
       "6,4 % del PIL nel 1993, 1994 e 1995; La corrispondente evoluzione del rapporto debito lordo del settore statale/PIL comporta "
       "valori del 110,6 %, del 112,5 % e del 112,4 % rispettivamente alla fine del 1993, del 1994 e del 1995. 4. Il programma di "
       "privatizzazione di attività patrimoniali dello Stato, che le autorità italiane intendono perseguire, mira a consentire di "
       "iscrivere nella contabilità relativa al settore statale entrate nette per 7 000 Mrd di LIT nel 1993, 15 000 Mrd di LIT nel "
       "1994 e 12 000 Mrd di LIT nel 1995.")
E10 = ("Articolo 7 1. Le operazioni di assunzione di prestiti e le corrispondenti operazioni di erogazione, di cui all'articolo 1, "
       "vengono eseguite con la stessa data di valuta e non devono implicare per la Comunità né trasformazione di scadenza, né rischio "
       "di cambio o di tasso di interesse, né qualsiasi altro rischio commerciale.")
E11 = ("We would have given up after less than two years … and we were back to our bad old ways. The Chancellor then went on to "
       "attack a policy of leaving the exchange rate mechanism and setting interest rates according to domestic monetary targets.")
E29 = ("Svalutazione della lira e della sterlina (1992). Avvenne una repentina svalutazione della lira italiana e della sterlina "
       "britannica a causa di una fuga di capitali. Cause:  Implicazioni economiche: ")


def p(id_, text, title, cls="primary", source=""):
    return {"id": id_, "kind": "passage", "label": f"{title}, p. 1", "doc_title": title, "text": text, "source_class": cls,
            "source": source or title, "ref": {"document_id": 1, "chunk_id": 1}, "injection_flag": False}


EV = DATE_EV + [
    p("E5", E5, DECISIONE, source=DEC_SRC), p("E16", E16, DECISIONE, source=DEC_SRC),
    p("E10", E10, "Regolamento CEE 1969-88 sostegno bilance dei pagamenti (1988)", source="Consiglio delle Comunità europee. (1988)."),
    p("E11", E11, "Hansard Commons 24-9-1992 Economic Policy", source="House of Commons. (1992). Economic Policy. HC Deb 24 September 1992."),
    {"id": "E29", "kind": "event", "label": "Evento: Svalutazione della lira e della sterlina", "text": E29, "ref": {"event_id": 1},
     "source": "Archivio storico NEXUS — attendibilità non verificata", "injection_flag": False},
    {"id": "E30", "kind": "series", "label": "Serie: Cambio lira/marco tedesco, media mensile 1987–1996 (lire per 1 DEM)",
     "text": "1992-08: 759,7", "ref": {"series_id": 1}, "source": "Banca d'Italia", "injection_flag": False},
]

# Le affermazioni della prova 35 sugli impegni: fabbisogno ed eccedenza c'erano, debito e privatizzazioni no.
RUN35_FACTS = [
    {"type": "documented_fact", "evidence": ["E16"], "text": "Gli obiettivi di bilancio fissati per il 1993‑1995 prevedono disavanzi del "
     "settore statale pari al 9,3 % (1993), 7,3 % (1994) e 4,7 % (1995) del PIL, con rispettive eccedenze primarie del "
     "3,1 %, 4,5 % e 6,4 % del PIL."},
    {"type": "documented_fact", "evidence": ["E5"], "text": "Il governo italiano intende tornare a partecipare agli accordi di cambio del "
     "Sistema Monetario Europeo (SME) e tale rientro è considerato sostenibile solo se vengono attuati un programma di lotta "
     "all'inflazione e di miglioramento della finanza pubblica."},
    {"type": "to_verify", "evidence": ["E17"], "text": "La lira uscì dal Sistema Monetario Europeo il 16 settembre 1992."},
]


def fresh(claims):
    return [dict(c, evidence=list(c["evidence"])) for c in claims]


# --- Problema 6: il 16 settembre dalla fonte primaria -----------------------------------------------------------------

def test_exit_of_the_lira_from_primary_source_is_added_when_missing():
    claims = fresh(RUN35_FACTS)
    added = cp.add_primary_key_facts(claims, EV, QUESTION)
    quotes = [c for c in claims if c.get("note", "").startswith("Fatto chiave")]
    assert added >= 1
    exit_q = next(c for c in quotes if "analoga decisione veniva presa per la lira" in c["text"])
    assert exit_q["type"] == "documented_fact" and exit_q["evidence"] == ["E1"]
    assert "16 settembre" in exit_q["text"] and exit_q["text"].startswith("Secondo Banca d'Italia, Considerazioni finali")


def test_exit_already_reported_as_fact_is_not_added_twice():
    claims = fresh(RUN35_FACTS) + [{"type": "documented_fact", "evidence": ["E1"],
                                    "text": "Il 16 settembre 1992 la lira sospese la partecipazione agli Accordi di cambio."}]
    cp.add_primary_key_facts(claims, EV, QUESTION)
    assert not any("analoga decisione" in c["text"] for c in claims)


def test_exit_is_not_tied_to_a_date_across_a_shift_marker():
    text = ("Il riallineamento fu deciso il 13 settembre. Pochi giorni dopo la lira abbandonava gli Accordi di cambio.")
    pairs = [p for _, ps in cp._dated_events(text) for p in ps]
    assert (13, "settembre", "uscita") not in pairs


def test_no_primary_sources_no_additions():
    ev = [dict(e, source_class="secondary") for e in EV if e["kind"] == "passage"]
    claims = fresh(RUN35_FACTS)
    assert cp.add_primary_key_facts(claims, ev, QUESTION) == 0


# --- Problema 9: le cifre degli impegni ------------------------------------------------------------------------------

def test_commitments_with_missing_figures_are_quoted_literally():
    claims = fresh(RUN35_FACTS)
    cp.add_primary_key_facts(claims, EV, QUESTION)
    texts = " ".join(c["text"] for c in claims if c.get("note", "").startswith("Impegni"))
    assert "110,6 %" in texts and "112,4 %" in texts  # debito: mancava nella prova 35
    assert "7 000 Mrd di LIT nel 1993, 15 000 Mrd di LIT nel 1994 e 12 000 Mrd di LIT nel 1995" in texts  # alla lettera


def test_commitments_already_reported_are_not_repeated():
    claims = fresh(RUN35_FACTS) + [
        {"type": "documented_fact", "evidence": ["E16"], "text": "Il debito lordo del settore statale/PIL: 110,6 %, 112,5 % e 112,4 %; "
         "privatizzazioni per 7.000, 15.000 e 12.000 miliardi di lire nel 1993, 1994 e 1995."}]
    assert cp.add_primary_key_facts(claims, EV, "Quali impegni prese l'Italia con il prestito?") == 0


def test_question_without_commitments_adds_no_figures():
    claims = fresh(RUN35_FACTS)
    cp.add_primary_key_facts(claims, EV, "Quanto valeva il cambio della lira?")
    assert not any(c.get("note", "").startswith("Impegni") for c in claims)


# --- Problema 7: chi parla --------------------------------------------------------------------------------------------

def test_source_country():
    by = {e["id"]: cp.source_country(e) for e in EV}
    assert by["E11"] == "Regno Unito" and by["E1"] == "Italia" and by["E16"] == "Comunità europea" and by["E17"] == ""


@pytest.mark.parametrize("text", [
    "Il Governo ammise che l'ingresso nella ERM avvenne «al momento sbagliato, al tasso sbagliato e per ragioni interamente sbagliate».",
    "Il governo italiano intendeva adeguare i tassi di interesse per rendere la lira più competitiva.",
])
def test_words_of_a_british_debate_attributed_to_the_italian_government(text):
    claims = [{"type": "documented_fact", "text": text, "evidence": ["E11"]}]
    assert cp.flag_misattribution(claims, EV) == 1
    assert claims[0]["type"] == "to_verify" and "Regno Unito" in claims[0]["note"]


@pytest.mark.parametrize("text,ev", [
    ("Il governo italiano intende tornare a partecipare agli accordi di cambio del sistema monetario europeo.", ["E5"]),  # atto CEE
    ("Il governo britannico ammise che l'ingresso nell'AEC era avvenuto al tasso sbagliato.", ["E11"]),  # dice già chi
    ("Il governo ammise le difficoltà della lira.", ["E1", "E11"]),  # c'è anche una fonte italiana
    ("Nel dibattito alla Camera dei Comuni si criticò l'ingresso nell'AEC.", ["E11"]),  # nessuna attribuzione
])
def test_correct_attributions_are_kept(text, ev):
    claims = [{"type": "documented_fact", "text": text, "evidence": ev}]
    assert cp.flag_misattribution(claims, EV) == 0 and claims[0]["type"] == "documented_fact"


# --- Problema 8: dati mancanti ----------------------------------------------------------------------------------------

def test_false_gap_on_exchange_rate_values_is_dropped_when_the_series_is_there():
    claims = [{"type": "missing", "evidence": [], "text": "I valori numerici precisi del tasso di cambio prima e dopo la crisi non sono riportati."},
              {"type": "missing", "evidence": [], "text": "Mancano i valori giornalieri del tasso di cambio: non sono riportati."}]
    assert cp.drop_false_series_gaps(claims, EV) == 1
    assert "giornalieri" in claims[0]["text"]


def test_loan_disbursement_gap_added_when_no_source_mentions_it():
    claims = []
    assert cp.add_evidence_gaps(claims, EV) == 1  # «operazioni di erogazione» del regolamento non è il versamento
    assert claims[0]["type"] == "missing" and "erogazione effettiva" in claims[0]["text"]
    assert cp.add_evidence_gaps(claims, EV) == 0  # non due volte
    paid = EV + [p("E40", "La prima tranche del prestito fu versata nel marzo 1993.", "Relazione")]
    assert cp.add_evidence_gaps([], paid) == 0


# --- Problema 10: lingua e sigle --------------------------------------------------------------------------------------

def test_english_sentences_are_recognised_and_flagged():
    en = "In September 1992 the United Kingdom suspended its membership of the exchange rate mechanism."
    assert cp.is_english(en) and not cp.is_english(RUN35_FACTS[0]["text"]) and not cp.is_english("Il Regno Unito uscì dall'AEC.")
    claims = [{"type": "documented_fact", "text": en, "evidence": ["E11"]}]
    assert cp.flag_english(claims) == 1 and claims[0]["type"] == "to_verify"


@pytest.mark.parametrize("before,after", [
    ("La lira uscì dalla ERM nel 1992.", "La lira uscì dagli AEC nel 1992."),
    ("Il ritorno nella ERM era previsto.", "Il ritorno negli AEC era previsto."),
    ("La crisi dell'SME e la parità lira/mark.", "La crisi dello SME e la parità lira/marco."),
    ("Ci fu una forte deprezzamento della lira.", "Ci fu un forte deprezzamento della lira."),
    ("la contenimento della dinamica salariale", "il contenimento della dinamica salariale"),
])
def test_glossary(before, after):
    claims = [{"type": "interpretation", "text": before}]
    cp.apply_glossary(claims)
    assert claims[0]["text"] == after


# --- Problema 11: fonti senza classificazione ------------------------------------------------------------------------

def test_fact_resting_only_on_a_timeline_event_becomes_to_verify():
    claims = [{"type": "documented_fact", "support": "strong", "evidence": ["E29"],
               "text": "Nel settembre 1992 si verificò una repentina svalutazione della lira italiana a causa di una fuga di capitali."},
              {"type": "documented_fact", "support": "strong", "evidence": ["E30"], "text": "Il cambio era 759,7 lire per marco nell'agosto 1992."},
              {"type": "documented_fact", "support": "strong", "evidence": ["E1", "E29"], "text": "Il 13 settembre fu deciso il riallineamento."}]
    prefer_primary(claims, EV)
    assert [c["type"] for c in claims] == ["to_verify", "documented_fact", "documented_fact"]


# --- Falso allarme: il trattato sull'Unione europea ------------------------------------------------------------------

def test_treaty_name_is_not_an_anachronism():
    ok = [{"type": "interpretation", "text": "Il programma anticipava l'articolo 104 del trattato sull'Unione europea firmato nel febbraio 1992."}]
    bad = [{"type": "documented_fact", "text": "Nel settembre 1992 l'Unione europea decise il riallineamento."}]
    assert flag_anachronisms(ok) == 0 and ok[0]["type"] == "interpretation"
    assert flag_anachronisms(bad) == 1


# --- Problema 12: ipotesi che ripetono fatti -------------------------------------------------------------------------

def test_hypothesis_repeating_a_fact_is_dropped():
    fact = "Tra inizio giugno e metà settembre 1992 gli interventi a sostegno della lira ammontarono a 48 miliardi di dollari."
    claims = [{"type": "documented_fact", "text": fact}, {"type": "hypothesis", "text": "Forse tra inizio giugno e metà settembre 1992 gli "
              "interventi a sostegno della lira ammontarono a 48 miliardi di dollari."},
              {"type": "hypothesis", "text": "Gli interventi potrebbero aver ridotto le riserve sotto la soglia di sicurezza."}]
    assert cp.drop_repeated_hypotheses(claims, _words) == 1 and len(claims) == 2


def test_e1_is_the_real_passage():
    assert "analoga decisione veniva presa per la lira" in E1
