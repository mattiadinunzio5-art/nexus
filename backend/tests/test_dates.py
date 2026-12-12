"""Date sbagliate e fatti smentiti dalle fonti primarie (problemi 4 e 5 della War Room). Le fonti sono i passaggi veri
delle prove 33–35 (progetto 13): Ciampi, Considerazioni finali del 31 maggio 1993, e Wikipedia «Mercoledì nero»."""

import json
from types import SimpleNamespace as N

import pytest

from nexus.agents import dates as dt
from nexus.agents.workflow import Runner, check_event_dates, check_figures

CIAMPI = "Banca d'Italia, Considerazioni finali, 31 maggio 1993"
E1 = ("La mancata consapevolezza da parte di taluni governi che la crisi investiva il Sistema nel suo insieme non consentiva di "
      "cogliere quella opportunità. Il riallineamento, deciso il 13 settembre, finiva col riguardare soltanto la parità della lira; "
      "la riduzione dei tassi ufficiali tedeschi non superava il mezzo punto. Alla riapertura dei mercati riaffluivano in Italia "
      "fondi per oltre 3,5 miliardi di dollari, mentre si addensavano le pressioni sulla sterlina. I deflussi dal mercato inglese "
      "raggiungevano, nella giornata del 16 settembre e malgrado i ripetuti rialzi dei tassi di interesse, importi misurabili in "
      "decine di miliardi di dollari. Le turbolenze, seguendo le difficoltà della sterlina., si estendevano alla lira e alla peseta. "
      "La sterlina abbandonava gli Accordi di cambio; analoga decisione veniva presa per la lira, mentre si svalutava la peseta.")
E3 = ("In ottobre e ancora in novembre riaffluivano capitali non bancari, che compensavano ampiamente la riduzione delle passività "
      "sull'estero del sistema creditizio. Con l'attenuarsi delle tensioni nello SME, la quotazione si riportava intorno alle 850 "
      "lire. Dalla seconda metà di novembre la lira tornava a deprezzarsi, in un contesto europeo nuovamente turbato. Da allora, "
      "fino agli inizi di aprile, col deterioramento del clima politico in Italia, il rapporto di cambio con il marco è giunto a "
      "sfiorare quota 1.000. Successivamente la punta estrema del deprezzamento è stata riassorbita. Venerdì scorso il cambio del "
      "marco è stato di 922 lire.")
E17 = ("Nella storia dell'economia europea il mercoledì nero fu una repentina svalutazione della lira italiana e della sterlina "
       "britannica avvenuta mercoledì 16 settembre 1992 a causa di una fuga di capitali da entrambi i Paesi. Per effetto di tale "
       "svalutazione entrambe le valute dovettero temporaneamente uscire dal sistema monetario europeo (SME).")
EV = [{"id": "E1", "kind": "passage", "label": f"{CIAMPI}, p. 14", "text": E1, "source_class": "primary",
       "ref": {"document_id": 1, "chunk_id": 1}, "source": "Ciampi 1993", "injection_flag": False},
      {"id": "E3", "kind": "passage", "label": f"{CIAMPI}, p. 15", "text": E3, "source_class": "primary",
       "ref": {"document_id": 1, "chunk_id": 3}, "source": "Ciampi 1993", "injection_flag": False},
      {"id": "E17", "kind": "passage", "label": "Wikipedia it - Mercoledì nero", "text": E17, "source_class": "secondary",
       "ref": {"document_id": 2, "chunk_id": 17}, "source": "Wikipedia", "injection_flag": False}]


def events(text, kind="documented_fact", ev=("E1",)):
    claims = [{"type": kind, "text": text, "evidence": list(ev)}]
    removed = []
    check_event_dates(claims, EV, removed)
    return claims, removed


# --- Problema 5: evento giusto, giorno sbagliato -------------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [
    ("Il 13 settembre 1992 la lira fu riallineata e la sterlina abbandonava gli Accordi di cambio; analoga decisione veniva "
     "presa per la lira.", "documented_fact"),  # prova 33: due eventi nella stessa frase
    ("La lira ha sospeso la sua partecipazione agli Accordi di cambio del Sistema Monetario Europeo il 13 settembre 1992, "
     "decidendo il riallineamento solo sulla parità della lira.", "to_verify"),  # prova 35: evento prima della data, già «da verificare»
    ("La lira abbandonò gli Accordi di cambio il 13 settembre 1992, nello stesso giorno della sterlina.", "documented_fact"),  # prova 31
    ("Il 13 settembre la lira uscì dallo SME.", "interpretation"),
    ("Il 13 settembre 1992 l'Italia lasciò fluttuare la lira.", "documented_fact"),
])
def test_exit_dated_13_september_is_removed(text, kind):
    claims, removed = events(text, kind)
    assert claims == [] and len(removed) == 1
    assert "13 settembre" in removed[0] and "riallineamento" in removed[0]


@pytest.mark.parametrize("text", [
    "Il riallineamento, deciso il 13 settembre 1992, riguardò soltanto la parità della lira.",
    "Il 13 settembre 1992 la lira fu svalutata nell'ambito di un riallineamento.",
    "Dopo il riallineamento del 13 settembre, la lira abbandonò gli Accordi di cambio pochi giorni dopo.",  # spostamento di tempo
    "Il 13 settembre fu deciso il riallineamento; successivamente la lira uscì dagli Accordi di cambio.",
    "La lira non uscì dagli Accordi il 13 settembre, quando fu deciso il riallineamento.",  # negazione
    "Il 16 settembre 1992 la sterlina e la lira abbandonarono gli Accordi di cambio.",  # nessuna fonte lega il 16 ad altro
    "La lira abbandonò gli Accordi di cambio nel settembre 1992.",  # nessun giorno: nessun giudizio
])
def test_correct_or_undecidable_dates_are_kept(text):
    claims, removed = events(text)
    assert claims and claims[0]["type"] == "documented_fact" and not removed


def test_secondary_only_contradiction_is_to_verify_not_removed():
    ev = [{"id": "W", "kind": "passage", "source_class": "secondary", "label": "Wikipedia",
           "text": "Il 14 settembre la lira fu svalutata del 7 per cento. Il 17 settembre la lira uscì dagli Accordi di cambio."},
          {"id": "P", "kind": "passage", "source_class": "primary", "label": "Relazione", "text": "Nel 1992 il cambio fu instabile."}]
    claims = [{"type": "documented_fact", "text": "Il 14 settembre la lira uscì dagli Accordi di cambio.", "evidence": ["W"]}]
    removed = []
    assert check_event_dates(claims, ev, removed) == 1
    assert claims[0]["type"] == "to_verify" and "Data da controllare" in claims[0]["note"] and not removed


def test_event_pairs_assign_each_event_to_its_date():
    pairs = dt.event_pairs("Il riallineamento del 13 settembre riguardò la lira; il 16 settembre la sterlina abbandonò gli Accordi.")
    assert set(pairs) == {(13, "settembre", "riallineamento"), (16, "settembre", "uscita")}


# --- Problema 4: cifra giusta, mese sbagliato ----------------------------------------------------------------------

def figures(text, kind="documented_fact", ev=("E3",)):
    claims = [{"type": kind, "text": text, "evidence": list(ev)}]
    removed = []
    check_figures(claims, EV, removed)
    return claims, removed


@pytest.mark.parametrize("text,kind", [
    ("Dalla seconda metà di novembre la lira tornò a deprezzarsi fino a quasi 1.000 lire per marco a metà novembre 1992.",
     "documented_fact"),  # prova 33
    ("Il cambio raggiunse quasi 1.000 lire per marco entro la seconda metà di novembre 1992.", "documented_fact"),  # prova 34
    ("Il 5 aprile 1993 il cambio era di 922 lire per marco.", "to_verify"),  # prova 34: «venerdì scorso» è fine maggio
])
def test_figure_with_month_contradicted_by_primary_is_removed(text, kind):
    claims, removed = figures(text, kind)
    assert claims == [] and len(removed) == 1


def test_removed_note_names_the_source_month():
    _, removed = figures("Il 5 aprile 1993 il cambio era di 922 lire per marco.")
    assert "maggio 1993" in removed[0] and "aprile 1993" in removed[0]


@pytest.mark.parametrize("text", [
    "Fino agli inizi di aprile 1993 il cambio con il marco arrivò a sfiorare quota 1.000 lire.",
    "Il cambio sfiorò le 1.000 lire per marco ad aprile.",
    "Il cambio sfiorò le 1.000 lire per marco.",  # senza mese: nessun giudizio
    "A fine maggio 1993 il cambio era di 922 lire per marco.",
])
def test_correct_figure_months_are_kept(text):
    claims, removed = figures(text)
    assert claims[0]["type"] == "documented_fact" and not removed, claims[0].get("note")


def test_source_month_is_the_one_of_its_own_clause():
    from nexus.agents.workflow import _figures, _source_month

    pos = next(p for v, p in _figures(E3) if v == 1000)
    assert _source_month(E3, pos) == "04"  # «aprile» è lontano dalla cifra ma nella stessa frase


def test_secondary_month_contradiction_stays_to_verify():
    ev = [{"id": "W", "kind": "passage", "source_class": "secondary", "label": "Wikipedia",
           "text": "A dicembre 1992 il cambio era a 870 lire per marco."}]
    claims = [{"type": "documented_fact", "text": "A ottobre 1992 il cambio era a 870 lire per marco.", "evidence": ["W"]}]
    removed = []
    assert check_figures(claims, ev, removed) == 1 and claims[0]["type"] == "to_verify" and not removed


# --- «Venerdì scorso» --------------------------------------------------------------------------------------------

def test_relative_date_resolved_from_document_date():
    claims = [{"type": "documented_fact", "evidence": ["E3"],
               "text": "Entro i primi di aprile 1993 il cambio era salito quasi a 1 000 lire per marco, per poi stabilizzarsi "
                       "a circa 922 lire per marco (venerdì scorso)."}]  # prova 35
    assert dt.resolve_relative_dates(claims, EV) == 1
    assert "(venerdì 28 maggio 1993)" in claims[0]["text"] and "31 maggio 1993" in claims[0]["note"]
    removed = []
    check_figures(claims, EV, removed)
    assert claims and claims[0]["type"] == "documented_fact" and not removed


def test_relative_date_not_resolvable_is_left_with_a_note():
    ev = [{"id": "X", "kind": "passage", "label": "Articolo senza data", "text": "Il mese scorso il cambio era a 900 lire."}]
    claims = [{"type": "documented_fact", "text": "Il mese scorso il cambio era a 900 lire.", "evidence": ["X"]}]
    assert dt.resolve_relative_dates(claims, ev) == 0
    assert claims[0]["text"] == "Il mese scorso il cambio era a 900 lire." and "non si ricava" in claims[0]["note"]
    claims = [{"type": "documented_fact", "text": "Ieri il cambio era a 900 lire.", "evidence": ["E9"]}]
    assert dt.resolve_relative_dates(claims, ev) == 0 and claims[0]["text"].startswith("Ieri")  # la fonte citata non lo dice


# --- Flusso completo ---------------------------------------------------------------------------------------------

class Verifier:
    def complete(self, system, user, max_tokens=4000):
        return N(text=json.dumps({"checks": [{"n": i, "verdict": "supported", "reason": "", "fixed_text": ""} for i in range(1, 8)]}))


def test_full_war_room_review_removes_contradicted_dates_and_keeps_correct_ones():
    r = Runner.__new__(Runner)
    r.client, r.steps = Verifier(), []
    r.step = lambda *a, **k: r.steps.append(k)
    r.run = N(question="Quando e perché la lira uscì dagli Accordi di cambio nel 1992?", options={})
    r._project_scope = lambda: None
    bad = [
        {"type": "documented_fact", "evidence": ["E1"],
         "text": "Il 13 settembre 1992 la lira fu riallineata e la sterlina abbandonava gli Accordi di cambio; analoga decisione "
                 "veniva presa per la lira."},
        {"type": "to_verify", "evidence": ["E1"], "note": "Verificatore: data da controllare.",
         "text": "La lira ha sospeso la sua partecipazione agli Accordi di cambio il 13 settembre 1992, decidendo il "
                 "riallineamento solo sulla parità della lira."},
        {"type": "documented_fact", "evidence": ["E3"],
         "text": "Il cambio raggiunse quasi 1.000 lire per marco entro la seconda metà di novembre 1992."},
    ]
    good = [
        {"type": "documented_fact", "evidence": ["E1"],
         "text": "Il riallineamento, deciso il 13 settembre 1992, riguardò soltanto la parità della lira."},
        {"type": "documented_fact", "evidence": ["E3"],
         "text": "Fino agli inizi di aprile 1993 il cambio con il marco arrivò a sfiorare quota 1.000 lire."},
        {"type": "documented_fact", "evidence": ["E3"], "text": "Il cambio scese poi a 922 lire per marco (venerdì scorso)."},
    ]
    result = {"claims": [dict(c) for c in bad + good]}
    r.review_result(result, EV, {})
    texts = [c["text"] for c in result["claims"]]
    assert not any(t.startswith(b["text"][:30]) for t in texts for b in bad)
    # le tre giuste restano; in più il fatto chiave del 16 settembre, citato alla lettera da Ciampi (problema 6)
    assert [c["type"] for c in result["claims"]] == ["documented_fact"] * 4
    assert "venerdì 28 maggio 1993" in result["claims"][2]["text"]
    assert "analoga decisione veniva presa per la lira" in result["claims"][3]["text"]
    note = next(n for n in result["review"] if "tolte perché le fonti primarie" in n)
    assert note.startswith("3 affermazioni") and "13 settembre" in note and "aprile" in note
