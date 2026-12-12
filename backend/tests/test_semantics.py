"""Verifica semantica delle cifre (problemi 1–3 della War Room): grandezza e segno, direzione dei flussi, limiti.
Le fonti sono i passaggi veri delle prove 33 e 34 (progetto 13, crisi della lira del 1992)."""

import json
from types import SimpleNamespace as N

import pytest

from nexus.agents import semantics as sem
from nexus.agents.workflow import Runner, check_figures, _figures

# Testi originali delle evidenze delle prove 33/34
DECISIONE = ("Gli obiettivi in fatto di disavanzo sono fissati in termini d'importi assoluti nei valori sopraindicati che, in base "
             "alle più recenti proiezioni macroeconomiche effettuate dalle autorità italiane, rappresentano: - per il fabbisogno del "
             "settore statale: rispettivamente 9,3 %, 7,3 % e 4,7 % del PIL nel 1993, 1994 e 1995; - per l'eccedenza primaria: "
             "rispettivamente 3,1 %, 4,5 % e 6,4 % del PIL nel 1993, 1994 e 1995; La corrispondente evoluzione del rapporto debito "
             "lordo del settore statale/PIL comporta valori del 110,6 %, del 112,5 % e del 112,4 % rispettivamente alla fine del "
             "1993, del 1994 e del 1995.")
CIAMPI_P18 = ("Per il settore statale l'avanzo primario dovrà essere di conseguenza non inferiore a 37.000 miliardi, a fronte di "
              "8.000 nel 1992; il disavanzo complessivo, pari a 163.000 miliardi nello scorso anno, sarà contenuto entro 155.000.")
CIAMPI_P14 = ("Il riallineamento, deciso il 13 settembre, finiva col riguardare soltanto la parità della lira. Alla riapertura dei "
              "mercati riaffluivano in Italia fondi per oltre 3,5 miliardi di dollari, mentre si addensavano le pressioni sulla "
              "sterlina. I deflussi dal mercato inglese raggiungevano, nella giornata del 16 settembre, importi misurabili in decine "
              "di miliardi di dollari.")
EV = [{"id": "E18", "kind": "passage", "label": "Decisione 93/67/CEE, preambolo", "text": DECISIONE,
       "ref": {"document_id": 1, "chunk_id": 18}, "source": "primaria", "injection_flag": False},
      {"id": "E10", "kind": "passage", "label": "Banca d'Italia, Considerazioni finali, 31 maggio 1993, p. 18", "text": CIAMPI_P18,
       "ref": {"document_id": 2, "chunk_id": 10}, "source": "primaria", "injection_flag": False},
      {"id": "E1", "kind": "passage", "label": "Banca d'Italia, Considerazioni finali, 31 maggio 1993, p. 14", "text": CIAMPI_P14,
       "ref": {"document_id": 2, "chunk_id": 1}, "source": "primaria", "injection_flag": False}]


def judge(text: str, eid: str, kind: str = "documented_fact") -> dict:
    c = {"type": kind, "text": text, "evidence": [eid]}
    check_figures([c], EV)
    return c


def q(text: str, value_index: int = 0, title: str = ""):
    figs = [p for _, p in _figures(text)]
    r = sem.quantity_at(text, figs[value_index], figs, title)
    return r[0] if r else None


# --- A. Grandezze economiche ---------------------------------------------------------------------------------------

def test_labels_at_head_of_list_and_synonyms():
    assert [q(DECISIONE, i) for i in range(9)] == ["fabbisogno"] * 3 + ["avanzo primario"] * 3 + ["debito"] * 3
    assert q("Obiettivi di deficit primario al 3,1 % nel 1993, 4,5 % nel 1994 e 6,4 % nel 1995.", 2) == "disavanzo primario"
    assert q("Il surplus primario raggiunse il 2 % del PIL.") == "avanzo primario"
    assert q("Un saldo primario positivo del 2 %.") == "saldo primario"
    assert q("Le stime indicano 3,1 % di avanzo primario e 9,3 % di fabbisogno.", 0) == "avanzo primario"
    assert q("Le stime indicano 3,1 % di avanzo primario e 9,3 % di fabbisogno.", 1) == "fabbisogno"
    assert q("Valori: 3,1 % nel 1993.", title="Tavola 2 — Avanzo primario in % del PIL") == "avanzo primario"
    assert q("Il cambio arrivò a 900 lire.") is None


@pytest.mark.parametrize("text", [
    "Il programma triennale fissò gli obiettivi di deficit primario al 3,1 % del PIL nel 1993, 4,5 % nel 1994 e 6,4 % nel 1995.",  # prova 34
    "Il disavanzo primario doveva essere pari al 3,1 % del PIL nel 1993.",
    "Era previsto un deficit primario del 3,1 %, del 4,5 % e del 6,4 % del PIL.",
    "L'Italia si impegnava per il triennio, come indicato nel programma presentato alla Comunità, a obiettivi di passivo primario "
    "rispettivamente del 3,1 %, 4,5 % e 6,4 % del PIL.",
])
def test_surplus_turned_into_deficit_is_rejected(text):
    c = judge(text, "E18")
    assert c["type"] == "to_verify" and "segno invertito" in c["note"]


def test_borrowing_requirement_called_primary_deficit_is_rejected():  # prova 33
    c = judge("Il programma triennale fissò gli obiettivi di disavanzo primario rispettivamente al 9,3 %, 7,3 % e 4,7 % del PIL "
              "e le eccedenze primarie al 3,1 %, 4,5 % e 6,4 % del PIL.", "E18")
    assert c["type"] == "to_verify" and "grandezza diversa" in c["note"] and "fabbisogno" in c["note"]
    assert "3.1" not in c["note"]  # le eccedenze primarie erano giuste


@pytest.mark.parametrize("text", [
    "Il programma fissò il fabbisogno del settore statale al 9,3 %, 7,3 % e 4,7 % del PIL e l'avanzo primario al 3,1 %, 4,5 % e 6,4 %.",
    "Gli obiettivi di eccedenza primaria erano del 3,1 % nel 1993, 4,5 % nel 1994 e 6,4 % nel 1995.",
    "Il programma prevedeva un rapporto debito/PIL del 110,6 % nel 1993 e del 112,5 % nel 1994.",
    "Si fissarono obiettivi in fatto di disavanzo: fabbisogno al 9,3 % del PIL nel 1993.",
])
def test_correct_quantities_are_accepted(text):
    assert judge(text, "E18")["type"] == "documented_fact"


def test_generic_label_and_unknown_meaning_do_not_raise_alarms():
    # «obiettivi in fatto di disavanzo» (generico) non contraddice il fabbisogno; senza etichetta non si giudica
    assert judge("Gli obiettivi in fatto di disavanzo prevedevano il 9,3 % del PIL nel 1993.", "E18")["type"] == "documented_fact"
    assert judge("Il programma indicava il 3,1 %, il 4,5 % e il 6,4 % del PIL.", "E18")["type"] == "documented_fact"


def test_same_figure_with_two_meanings_in_source_is_not_a_false_alarm():
    ev = [{"id": "X", "kind": "passage", "label": "", "text": "Il fabbisogno fu pari al 2 % del PIL. L'avanzo primario fu pari al 2 % del PIL."}]
    c = {"type": "documented_fact", "text": "L'avanzo primario fu del 2 % del PIL.", "evidence": ["X"]}
    assert check_figures([c], ev) == 0


# --- B. Direzione dei flussi ---------------------------------------------------------------------------------------

def test_inflow_told_as_outflow_and_internal_contradiction():  # prova 34
    c = judge("L'uscita della lira dagli Accordi di cambio fu favorita da consistenti deflussi di capitali "
              "(oltre 3,5 miliardi di dollari di afflussi) e dalla percezione che la riduzione dei tassi fosse insufficiente.",
              "E1", "interpretation")
    assert c["type"] == "to_verify" and "Significato incerto" in c["note"] and "afflussi e deflussi" in c["note"]
    c = judge("Dopo il riallineamento si registrarono deflussi per oltre 3,5 miliardi di dollari.", "E1")
    assert c["type"] == "to_verify" and "nella fonte è afflussi, non deflussi" in c["note"]
    c = judge("Dopo il riallineamento ci fu una fuga di capitali di oltre 3,5 miliardi di dollari.", "E1")
    assert c["type"] == "to_verify"


@pytest.mark.parametrize("text", [
    "Alla riapertura dei mercati rientrarono in Italia oltre 3,5 miliardi di dollari.",
    "Dopo il riallineamento si ebbero afflussi di capitali per oltre 3,5 miliardi di dollari.",
    "Dopo i deflussi di settembre, alla riapertura riaffluirono in Italia oltre 3,5 miliardi di dollari.",  # deflussi in un'altra proposizione
    "Alla riapertura dei mercati l'Italia ricevette oltre 3,5 miliardi di dollari.",  # nessuna direzione: nessun giudizio
])
def test_correct_flows_are_accepted(text):
    assert judge(text, "E1")["type"] == "documented_fact"


def test_directions_axes_and_negation():
    d = sem.directions
    assert d("le entrate per 12.400 miliardi") == {"bilancio": {"entrate"}}
    assert d("le uscite per 12.400 miliardi") == {"bilancio": {"uscite"}}
    assert d("il debito aumentò al") == {"variazione": {"aumento"}}
    assert d("il debito calò al") == {"variazione": {"diminuzione"}}
    assert d("la lira si svalutò del") == {"valore": {"deprezzamento"}}
    assert d("il marco si apprezzò del") == {"valore": {"apprezzamento"}}
    assert d("il debito non aumentò oltre il") == {}  # negato: non vuol dire «calò», nessuna interpretazione
    assert d("il calcolo del") == {}


@pytest.mark.parametrize("claim,src,bad", [
    ("Il debito aumentò al 112,5 % del PIL.", "Il debito salì al 112,5 % del PIL.", False),
    ("Il debito diminuì al 112,5 % del PIL.", "Il debito salì al 112,5 % del PIL.", True),
    ("Le entrate furono di 7.000 miliardi.", "Le entrate nette furono di 7.000 miliardi.", False),
    ("Le uscite furono di 7.000 miliardi.", "Le entrate nette furono di 7.000 miliardi.", True),
    ("La lira si svalutò del 7 %.", "La lira si deprezzò del 7 %.", False),
    ("La lira si rivalutò del 7 %.", "La lira si deprezzò del 7 %.", True),
    ("Il marco si apprezzò del 7 % sulla lira.", "La lira si svalutò del 7 % sul marco.", False),  # valute diverse: non si confronta
])
def test_direction_against_source(claim, src, bad):
    ev = [{"id": "S", "kind": "passage", "label": "", "text": src}]
    c = {"type": "documented_fact", "text": claim, "evidence": ["S"]}
    assert (check_figures([c], ev) == 1) is bad


# --- C. Limiti -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [
    ("non inferiore a 37.000", "min"), ("non meno di 37.000", "min"), ("pari almeno a 37.000", "min"),
    ("almeno 37.000", "min"), ("oltre 3,5", "min"), ("poco più di 0,5", "min"), ("at least 37,000", "min"),
    ("non superiore a 37.000", "max"), ("non oltre 37.000", "max"), ("al massimo 37.000", "max"), ("non più di 37.000", "max"),
    ("al più 37.000", "max"), ("entro 155.000", "max"), ("non superava il mezzo punto, 0,5", "max"), ("inferiore a 37.000", "max"),
    ("37.000", None), ("circa 37.000", None), ("entro il 1995 al 4,7", None),
])
def test_bounds(text, kind):
    pos = _figures(text)[-1][1]
    assert sem.bound_at(text, pos) == kind


def test_lower_bound_regression_prova_33():
    ok = judge("Il Governo varò provvedimenti miranti a un avanzo primario di almeno 37.000 miliardi di lire e a contenere il "
               "disavanzo complessivo entro 155.000 miliardi nel 1993.", "E10")
    assert ok["type"] == "documented_fact", ok.get("note")
    for t in ["L'avanzo primario non doveva superare i 37.000 miliardi.", "Un avanzo primario al massimo di 37.000 miliardi.",
              "Un avanzo primario non superiore a 37.000 miliardi."]:
        c = judge(t, "E10")
        assert c["type"] == "to_verify" and "«almeno»" in c["note"], t
    assert judge("Il disavanzo complessivo sarebbe stato di almeno 155.000 miliardi.", "E10")["type"] == "to_verify"
    assert judge("Un avanzo primario non inferiore a 37.000 miliardi.", "E10")["type"] == "documented_fact"
    assert judge("Un avanzo primario di 37.000 miliardi.", "E10")["type"] == "documented_fact"  # senza limite: nessuna inversione


# --- Flusso completo della War Room --------------------------------------------------------------------------------

class Verifier:
    """Verificatore AI che non si accorge degli errori e prova anche a «correggere» avanzo in disavanzo."""

    def complete(self, system, user, max_tokens=4000):
        return N(text=json.dumps({"checks": [
            {"n": i, "verdict": "supported", "reason": "", "fixed_text": ""} for i in range(1, 7)] + [
            {"n": 3, "verdict": "supported", "reason": "",
             "fixed_text": "Gli obiettivi di disavanzo primario erano del 3,1 % nel 1993, 4,5 % nel 1994 e 6,4 % nel 1995."}]}))


def test_full_war_room_review_catches_inversions_and_keeps_correct_facts():
    r = Runner.__new__(Runner)
    r.client, r.steps = Verifier(), []
    r.step = lambda *a, **k: r.steps.append(k)
    r.run = N(question="Come si svolse la crisi della lira del 1992?", options={})
    r._project_scope = lambda: None
    claims = [
        {"type": "documented_fact", "evidence": ["E18"],  # prova 34
         "text": "Il programma triennale di riassetto fissò gli obiettivi di deficit primario al 3,1 % del PIL nel 1993, 4,5 % nel 1994 "
                 "e 6,4 % nel 1995, e prevedeva un rapporto debito pubblico/PIL del 110,6 % nel 1993."},
        {"type": "interpretation", "evidence": ["E1"],  # prova 34
         "text": "L'uscita della lira fu favorita da consistenti deflussi di capitali (oltre 3,5 miliardi di dollari di afflussi)."},
        {"type": "documented_fact", "evidence": ["E18"],  # corretta: il verificatore prova a invertirla
         "text": "Gli obiettivi di avanzo primario erano del 3,1 % nel 1993, 4,5 % nel 1994 e 6,4 % nel 1995."},
        {"type": "documented_fact", "evidence": ["E10"],  # prova 33: corretta, prima segnalata per errore
         "text": "Il Governo mirava a un avanzo primario di almeno 37.000 miliardi di lire e a contenere il disavanzo complessivo "
                 "entro 155.000 miliardi."},
        {"type": "documented_fact", "evidence": ["E1"],
         "text": "Alla riapertura dei mercati rientrarono in Italia oltre 3,5 miliardi di dollari."},
        {"type": "documented_fact", "evidence": ["E18"],
         "text": "Il fabbisogno del settore statale doveva scendere al 9,3 % del PIL nel 1993."},
    ]
    result = {"claims": [dict(c) for c in claims]}
    r.review_result(result, EV, {})
    out = {c["text"][:40]: c for c in result["claims"]}
    types = [out[c["text"][:40]]["type"] for c in claims]
    assert types == ["to_verify", "to_verify", "documented_fact", "documented_fact", "documented_fact", "documented_fact"]
    assert out[claims[2]["text"][:40]]["text"] == claims[2]["text"]  # la riscrittura che invertiva il segno è stata rifiutata
    assert any("cifre che non corrispondono" in n for n in result.get("review", [])), r.steps[-1]
    for c in result["claims"]:  # cifre, date e unità mai modificate
        orig = next(o for o in claims if o["text"][:40] == c["text"][:40])
        assert _figures(c["text"]) == _figures(orig["text"])
