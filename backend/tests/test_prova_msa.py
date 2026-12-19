"""Prova MSA / Offshore Procurement (17/12): richieste oltre il limite del fornitore (413) per economista, scettico e
sintetizzatore; cifre attribuite al programma sbagliato o con l'unità sbagliata; il dato chiave sull'OSP omesso."""

import json

import httpx
import pytest

from nexus.agents import completeness as cp
from nexus.agents import llm

Q = ("Quale fu l'impatto del programma di Offshore Procurement della Mutual Security Agency sulle imprese di Italia, "
     "Francia, Germania occidentale e Regno Unito nei primi anni Cinquanta?")

# Un pezzo di NSC 135 (FRUS 1952-1954, v01p1 d162) con la tabella delle spese per la difesa e la frase sull'OSP.
D162 = ("Table 3\nDefense Expenditures of NATO Countries\n(Millions of dollars)\nCountry FY 1950 FY 1951 FY 1952 FY 1953\n"
        "France 1,500 2,000 3,000 3,500\nUnited Kingdom 2,665 3,865 4,007 4,007\nTotal 6,232 8,829 9,140 9,416\n\n"
        "Off-shore procurement. These two countries [France and Italy] together received about two-thirds of the total of "
        "$450 million \"regular\" off-shore procurement contracts placed by the U.S. in Europe during fiscal 1952. In addition "
        "French contracts for matériel in the amount of about $180 million were placed. The program will continue.")
D507 = ("An amount of $500 million is to be made available to French Government from funds voted by Congress for fiscal "
        "year 1952 under Mutual Security Act. The French accepted the offer.")
D270 = "The total requirement for Title I (Europe) in fiscal year 1954 was estimated at $1,561 million."
EV = [{"id": "E1", "kind": "passage", "label": "FRUS 1952-1954, v01p1 d162", "source": "history.state.gov", "text": D162},
      {"id": "E2", "kind": "passage", "label": "FRUS 1952-1954, v06p2 d507", "source": "history.state.gov", "text": D507},
      {"id": "E3", "kind": "passage", "label": "FRUS 1952-1954, v06p1 d270", "source": "history.state.gov", "text": D270}]


def _client(handler):
    c = llm.OpenAICompatibleClient("http://x/v1", "k", "m", client=httpx.Client(transport=httpx.MockTransport(handler)))
    c.sleep = lambda s: None
    return c


def _ok(text='{"claims": []}', finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": finish}], "usage": {}})


def test_413_with_request_limit_retries_with_fewer_response_tokens():
    sent = []

    def handler(req):
        body = json.loads(req.content)
        sent.append(body["max_tokens"])
        if len(sent) == 1:
            return httpx.Response(413, json={"error": {"message": "Request too large for model `openai/gpt-oss-120b` on tokens "
                                                                  "per minute (TPM): Limit 8000, Requested 9234, please reduce your message size."}})
        return _ok()

    c = _client(handler)
    res = c.complete("s", "u" * 100, 4000)
    assert res.text == '{"claims": []}' and c.request_limit == 8000
    assert sent == [4000, 8000 - (9234 - 4000) - 100] and "8000 token per richiesta" in " ".join(res.notes)


def test_truncated_answer_never_asks_more_than_the_request_limit():
    sent = []

    def handler(req):
        sent.append(json.loads(req.content)["max_tokens"])
        return _ok("{", finish="length")

    c = _client(handler)
    c.request_limit = 8000
    with pytest.raises(llm.ProviderError) as exc:
        c.complete("s", "x" * 18000, 4000)  # ~6.000 token di domanda: la risposta ha poco spazio e non può crescere
    assert exc.value.too_long and llm.is_too_long(exc.value) and len(sent) == 1 and sent[0] < 2000
    # Senza spazio nemmeno per il minimo: nessuna richiesta, si chiede subito di dividere il testo.
    with pytest.raises(llm.ProviderError, match="413"):
        c.complete("s", "x" * 22000, 4000)
    assert len(sent) == 1


def test_runner_shrinks_prompt_when_answer_does_not_fit_and_json_retry_keeps_scale():
    from types import SimpleNamespace

    from nexus.agents.workflow import Runner

    class Fake:
        def __init__(self):
            self.calls = []

        def complete(self, system, user, max_tokens=4000):
            self.calls.append((len(user), max_tokens))
            if len(user) > 400:
                raise llm.ProviderError(llm.TOO_LONG + " La risposta non ci sta nel limite della richiesta.", too_long=True)
            if "SOLO con un oggetto JSON" not in user:
                return SimpleNamespace(text="non è json")
            return SimpleNamespace(text='{"claims": []}')

    r = Runner.__new__(Runner)
    r.client = Fake()
    data, _ = r.ai("synthesizer", lambda k: "x" * int(1000 * k), max_tokens=8000)
    # La seconda richiesta («solo JSON») resta alla scala ridotta: prima chiedeva di nuovo 8.000 token e tornava il 413.
    assert data == {"claims": []} and r.client.calls[-2:] == [(250, 2000), (250 + len("\n\nRispondi SOLO con un oggetto JSON completo e valido."), 2000)]


def test_analyst_evidence_goes_in_parts_and_prompts_list_claims_compactly():
    from nexus.agents.workflow import Runner, claim_lines

    r = Runner.__new__(Runner)
    ev = [{"id": f"E{i}", "kind": "passage", "label": f"FRUS doc {i}", "source": "history.state.gov", "text": "x" * 2000}
          for i in range(32)]
    parts = r.batches(ev, 800)
    assert len(parts) > 1 and sum(len(p) for p in parts) == 32
    assert all(len(r.evidence_block(p, chars=800)) <= Runner.ANALYST_CHARS for p in parts)
    groups = {"historian": [{"type": "documented_fact", "text": "Fatto " + "a" * 300, "evidence": ["E1"], "support": "strong",
                             "coverage": 0.9, "note": "nota lunga " * 20}] * 50}
    lines = claim_lines(groups, 2000)
    assert lines.startswith("- [historian] documented_fact: Fatto") and "[E1]" in lines and "nota lunga" not in lines
    assert len(lines) < 2100 and "affermazioni non mostrate" in lines
    assert Runner.cited_evidence(ev, [{"evidence": ["E3"]}]) == [ev[3]]


def test_unit_is_corrected_on_the_source_and_right_conversions_are_kept():
    claims = [{"type": "documented_fact", "evidence": ["E3"],
               "text": "Il fabbisogno totale per il Titolo I (Europa) nell'esercizio 1954 era di 1.561 miliardi di dollari."},
              {"type": "documented_fact", "evidence": ["E3"],
               "text": "Il fabbisogno per il Titolo I nell'esercizio 1954 era di 1,561 miliardi di dollari."},
              {"type": "documented_fact", "evidence": ["E2"], "text": "Alla Francia andavano 500 milioni di dollari nel 1952."}]
    assert cp.fix_units(claims, EV) == 1
    assert "1.561 milioni di dollari" in claims[0]["text"] and "miliardi → milioni" in claims[0]["note"]
    assert "1,561 miliardi" in claims[1]["text"] and "500 milioni" in claims[2]["text"]


def test_figure_attributed_to_offshore_procurement_from_another_table_or_sentence_is_flagged():
    claims = [
        {"type": "documented_fact", "evidence": ["E1"],
         "text": "Il programma di Offshore Procurement finanziò per il Regno Unito contratti pari a 2 665 milioni di dollari nel "
                 "FY 1950, 3 865 milioni nel FY 1951, 4 007 milioni nel FY 1952 e 4 007 milioni nel FY 1953."},
        {"type": "documented_fact", "evidence": ["E2"],
         "text": "Il programma di acquisti offshore destinava 500 milioni di dollari al governo francese per l'anno fiscale 1952."},
        {"type": "documented_fact", "evidence": ["E1"],
         "text": "Francia e Italia ricevettero circa due terzi dei 450 milioni di dollari di contratti di Offshore Procurement "
                 "assegnati in Europa nell'esercizio 1952."},
        {"type": "documented_fact", "evidence": ["E1"], "text": "Le spese per la difesa del Regno Unito furono di 2.665 milioni nel 1950."},
    ]
    assert cp.flag_label_mismatch(claims, EV, Q) == 2
    assert claims[0]["type"] == "to_verify" and "Defense Expenditures of NATO Countries" in claims[0]["note"]
    assert claims[1]["type"] == "to_verify" and "French Government" in claims[1]["note"]
    assert claims[2]["type"] == claims[3]["type"] == "documented_fact"
    assert cp.table_caption(D162, claims[3]["text"]) == "Defense Expenditures of NATO Countries"
    assert cp.table_caption(D507, claims[1]["text"]) == ""


def test_key_phrases_take_the_acronym_the_sources_use():
    forms = cp.key_phrases(Q, EV)
    osp = next(f for f in forms if "offshore procurement" in f)
    assert {"osp", "offshore", "procurement"} <= osp
    assert all("regno unito" not in f for f in forms)


def test_missed_offshore_figures_are_found_once_and_not_when_reported():
    missed = cp.missed_key_sentences(EV, Q, [{"text": "Il programma OSP iniziò nel 1952."}])
    assert len(missed) == 1 and missed[0][0] == "E1"
    assert "two-thirds of the total of $450 million" in missed[0][1] and "$180 million" in missed[0][1]
    assert cp.missed_key_sentences(EV, Q, [{"text": "Circa due terzi dei 450 milioni di Offshore Procurement andarono a Francia e Italia."}]) == []
    # La stessa cifra senza il tema non conta come riportata: la frase della fonte resta da trasformare in affermazione.
    assert len(cp.missed_key_sentences(EV, Q, [{"text": "Circa due terzi dei 450 milioni andarono a Francia e Italia."}])) == 1


def test_minesweepers_translation():
    claims = [{"type": "documented_fact", "text": "Contratti per droni di scavo (minesweepers) in Italia."}]
    cp.apply_glossary(claims)
    assert claims[0]["text"] == "Contratti per dragamine in Italia."


def test_missed_figures_become_claims_kept_in_the_report():
    from types import SimpleNamespace

    from nexus.agents.workflow import Runner

    seen = []

    class Fake:
        def complete(self, system, user, max_tokens=4000):
            seen.append(user)
            return SimpleNamespace(text=json.dumps({"claims": [{"type": "documented_fact", "evidence": ["E1"], "text":
                "Francia e Italia ricevettero insieme circa due terzi dei 450 milioni di dollari di contratti «regolari» di "
                "off-shore procurement assegnati dagli Stati Uniti in Europa nell'esercizio 1952."}]}))

    r = Runner.__new__(Runner)
    r.client, r.run, steps = Fake(), SimpleNamespace(question=Q), []
    r.step = lambda agent, **kw: steps.append((agent, kw["status"]))
    got = r._cover_missed(Q, EV, {"historian": [], "economist": []})
    assert len(got) == 1 and got[0]["stage"] == "Dati chiave delle fonti" and "$450 million" in seen[0]
    assert steps == [("historian", "executed")]
    assert r._cover_missed(Q, EV, {"historian": got}) == [] and len(seen) == 1  # già riportato: nessuna richiesta


# --- Seconda prova (War Room 47) ------------------------------------------------------------------------------------

def test_text_too_long_for_primary_goes_to_backup_and_back_to_caller_if_too_long_there():
    from types import SimpleNamespace

    class Primary:
        provider, model = "groq", "big"

        def complete(self, system, user, max_tokens=4000):
            raise llm.ProviderError(llm.TOO_LONG, too_long=True)

    class Backup:
        provider, model = "gemini", "flash"

        def __init__(self, fail=False):
            self.fail, self.calls = fail, 0

        def complete(self, system, user, max_tokens=4000):
            self.calls += 1
            if self.fail:
                raise llm.ProviderError("Testo troppo lungo per il fornitore AI (HTTP 413).", too_long=True)
            return SimpleNamespace(text="{}", notes=[], model="flash")

    res = llm.FallbackClient(Primary(), Backup()).complete("s", "u")
    assert res.text == "{}" and "troppo lungo per il fornitore principale" in res.notes[0]
    b = Backup(fail=True)
    with pytest.raises(llm.ProviderError) as exc:
        llm.FallbackClient(Primary(), b).complete("s", "u")
    assert b.calls == 1 and llm.is_too_long(exc.value)  # chi chiama accorcia il testo e riprova


def test_short_heads_for_skeptic_and_synthesis():
    from nexus.agents.workflow import Runner

    r = Runner.__new__(Runner)
    e = {"id": "E1", "kind": "passage", "label": "FRUS 1952–1954, vol. VI, parte 2, doc. 507: telegramma " + "x" * 200,
         "source": "Office of the Historian, history.state.gov — licenza pubblico dominio (dichiarata) " + "y" * 200, "text": "t" * 900}
    full, short = r.evidence_block([e], chars=450), r.evidence_block([e], chars=450, short=True)
    assert "history.state.gov" in full and "history.state.gov" not in short and len(short) < len(full) - 250


def test_table_unit_from_header_and_program_names_in_interpretations():
    claims = [{"type": "documented_fact", "evidence": ["E1"], "text": "Nel FY 1952 la Francia spese 3.000 miliardi di dollari."},
              {"type": "interpretation", "evidence": ["E1"],
               "text": "Nel FY 1952 la Francia aveva un piano paese di 3.000 milioni di dollari nell'ambito del Mutual Security Program."},
              {"type": "interpretation", "evidence": ["E1"],
               "text": "L'impatto dell'OFFSHORE PROCUREMENT fu significativo: 3.000 milioni andarono alla meccanica pesante."}]
    ev = [dict(EV[0], text=EV[0]["text"] + "\nThe Mutual Security Program continued.")]
    assert cp.fix_units(claims, ev) == 1 and "3.000 milioni di dollari" in claims[0]["text"]
    assert cp.flag_label_mismatch(claims, ev, Q) == 2
    assert claims[1]["type"] == claims[2]["type"] == "to_verify" and "Defense Expenditures" in claims[1]["note"]


def test_figure_for_other_american_republics_and_statute_title_not_flagged():
    law = ("Sec. 401. There is hereby authorized to be appropriated to the President for the fiscal year 1952 not to exceed "
           "$38,150,000 for military assistance to the other American Republics. Sec. 101. There is hereby authorized to be "
           "appropriated for the fiscal year 1952 not to exceed $5,028,000,000 for military assistance in Europe.")
    ev = [{"id": "L1", "kind": "passage", "label": "Mutual Security Act of 1951", "doc_title": "Mutual Security Act of 1951", "text": law}]
    claims = [{"type": "documented_fact", "evidence": ["L1"], "text": "Il titolo IV stanziava 38.150.000 $ per l'assistenza militare."},
              {"type": "documented_fact", "evidence": ["L1"],
               "text": "Il Mutual Security Act autorizzava 38.150.000 $ per l'assistenza militare alle altre Repubbliche americane."},
              {"type": "documented_fact", "evidence": ["L1"], "text": "Il Mutual Security Act autorizzava 5.028.000.000 $ per l'Europa."}]
    assert cp.flag_region_scope(claims, ev) == 1 and claims[0]["type"] == "to_verify"
    assert "altre Repubbliche americane" in claims[0]["note"]
    assert cp.flag_label_mismatch(claims, ev, Q) == 0  # il nome della legge è il titolo del documento citato


def test_same_figures_twice_keeps_the_stronger_and_edc_is_not_euratom():
    claims = [{"type": "to_verify", "evidence": ["E1"], "text": "Gli impegni per la Francia ammontavano a 684 milioni di dollari."},
              {"type": "documented_fact", "evidence": ["E1", "E2"], "text": "Per la Francia gli impegni ammontavano a 684 milioni di dollari."},
              {"type": "documented_fact", "evidence": ["E3"], "text": "La Germania ricevette 684 milioni per altri scopi del tutto diversi."}]
    assert cp.dedupe_by_figures(claims) == 1 and len(claims) == 2
    assert claims[0]["type"] == "documented_fact" and claims[0]["evidence"] == ["E1", "E2"]
    g = [{"type": "interpretation", "text": "Fino alla definizione del dibattito sull'Euratom (EDC)."}]
    cp.apply_glossary(g)
    assert g[0]["text"] == "Fino alla definizione del dibattito sulla Comunità europea di difesa (CED)."


def test_research_brings_the_passage_with_the_offshore_figures(client):
    from .factories import upload

    filler = "\n\n".join(f"Section {i}. The Mutual Security Agency reviewed the general situation of the alliance and the "
                         f"political outlook of member governments in meeting number {i}, without new decisions." for i in range(60))
    text = filler + "\n\n" + D162.split("\n\n")[1] + "\n\n" + filler.replace("Section", "Part")
    d = upload(client, "nsc135.txt", text.encode()).json()
    run = client.post("/api/research/runs", json={"question": Q, "document_ids": [d["id"]]}).json()
    ev = client.get(f"/api/research/runs/{run['id']}").json().get("evidence") or run.get("evidence") or []
    assert any("$450 million" in e.get("text", "") for e in ev)


# --- Terza prova (War Room 48) ------------------------------------------------------------------------------------

def test_dollar_figure_is_not_read_as_francs_from_the_next_sentence():
    from nexus.agents.workflow import check_figures

    src = ("By June 1952 off-shore procurement contracts totalled $684 million. The French budget provided 150 billion francs "
           "for the forces in Indochina.")
    ev = [{"id": "S1", "kind": "passage", "label": "Survey of Current Business", "text": src}]
    cl = [{"type": "documented_fact", "evidence": ["S1"], "text": "A giugno 1952 i contratti OSP ammontavano a 684 milioni di dollari."}]
    check_figures(cl, ev)
    assert cl[0]["type"] == "documented_fact"


def test_stage_year_comes_from_the_document_date_not_the_volume_range():
    from nexus.agents.workflow import Runner

    ev = [{"id": "E1", "kind": "passage", "label": "FRUS 1952–1954, vol. VI, parte 1, doc. 292, p. 1", "ref": {"document_id": 1},
           "doc_title": "FRUS 1952–1954, vol. VI, parte 1, doc. 292: riunione sul programma", "text": "Washington, April 6, 1954. Present: ..."},
          {"id": "E2", "kind": "passage", "label": "Mutual Security Act of 1951, p. 1", "ref": {"document_id": 2},
           "doc_title": "Mutual Security Act of 1951", "text": "An Act to maintain the security..."}]
    years = {st["title"][:4]: st["year"] for st in Runner.stages(ev)}
    assert years == {"FRUS": 1954, "Mutu": 1951}


def test_missing_country_amounts_are_declared_when_the_question_asks_what_sources_cannot_establish():
    q = Q.replace("?", ": importi dei contratti per paese e che cosa le fonti non permettono di stabilire?")
    claims = [{"type": "documented_fact", "evidence": ["E1"], "text": "Francia e Italia ricevettero circa due terzi dei 450 milioni di dollari."}]
    assert cp.add_country_gaps(claims, EV, q) == 2
    gaps = [c["text"] for c in claims if c["type"] == "missing"]
    assert gaps == ["Le fonti raccolte non indicano importi di Offshore Procurement per Germania occidentale.",
                    "Le fonti raccolte non indicano importi di Offshore Procurement per Regno Unito."]
    assert cp.add_country_gaps(claims, EV, q) == 0


def test_empty_counterarguments_say_why_and_part_of_total_is_not_a_conflict():
    from types import SimpleNamespace as N

    from nexus.services.studio import _no_critiques, figure_conflicts

    assert "non ha sollevato obiezioni" in _no_critiques(N(steps=[N(agent="skeptic", status="executed")]))
    assert "non eseguita" in _no_critiques(N(steps=[]))
    assert figure_conflicts("A giugno 1952 i contratti erano 684 milioni di dollari, di cui circa 600 milioni di dollari con fondi MSA.") == []


def test_european_defence_community_in_italian():
    g = [{"type": "interpretation", "text": "La European Defence Community (EDC) non fu ratificata."}]
    cp.apply_glossary(g)
    assert g[0]["text"] == "La Comunità europea di difesa (CED) non fu ratificata."


D507B = ("An amount of $500 million is to be made available to French Government from funds voted by Congress for fiscal year "
         "1952 under Mutual Security Act, as follows: (A) $170 million economic aid; (B) $100 million for the budget; "
         "(C) $30 million for raw materials; (D) $200 million for off-shore purchase of military equipment for Indochina. "
         "The French accepted the offer.")


def test_breakdown_with_offshore_item_is_brought_in_and_reassigned_figure_is_flagged():
    ev = EV + [{"id": "E4", "kind": "passage", "label": "FRUS d507", "text": D507B}]
    wrong = {"type": "documented_fact", "evidence": ["E4"],
             "text": "Gli Stati Uniti decisero di erogare alla Francia un finanziamento di 200 milioni di dollari per sostenere la bilancia dei pagamenti."}
    missed = cp.missed_key_sentences(ev, Q, [wrong, {"text": "Due terzi dei 450 milioni di Offshore Procurement a Francia e Italia."}])
    assert any(eid == "E4" and "(A) $170 million" in s and "(D) $200 million" in s for eid, s in missed)
    assert cp.flag_topic_reassigned([wrong], ev, Q) == 1 and wrong["type"] == "to_verify" and "offshore procurement" in wrong["note"]
    ok = {"type": "documented_fact", "evidence": ["E4"], "text": "Dei 500 milioni, 200 erano per acquisti off-shore di armi per l'Indocina."}
    aid = {"type": "documented_fact", "evidence": ["E4"], "text": "170 milioni erano aiuto economico alla Francia."}
    assert cp.flag_topic_reassigned([ok, aid], ev, Q) == 0


def test_off_topic_claims_go_to_the_relevance_judge_and_are_removed():
    from types import SimpleNamespace

    from nexus.agents.workflow import Runner

    claims = [{"type": "documented_fact", "evidence": [], "text": "Il personale della Mutual Security Agency doveva essere almeno del 10% inferiore, con retribuzioni fino al grado 15."},
              {"type": "documented_fact", "evidence": [], "text": "Francia e Italia ricevettero due terzi dei contratti di Offshore Procurement."}]
    assert cp.off_topic_candidates(claims, Q, EV) == [claims[0]]

    class Fake:
        def complete(self, system, user, max_tokens=4000):
            assert "personale" in user and "Francia e Italia" not in user
            return SimpleNamespace(text='{"checks": [{"n": 1, "on_topic": false, "reason": "personale"}]}')

    r = Runner.__new__(Runner)
    r.client, r.run = Fake(), SimpleNamespace(question=Q)
    r.step = lambda *a, **k: None
    assert len(r.check_relevance(claims, EV)) == 1 and [c["text"][:6] for c in claims] == ["Franci"]


def test_hyphenated_topic_and_these_contracts_are_not_flagged():
    scb = ("Half of the offshore-procurement contracts—which reached a total of $684 million by the end of June 1952—were placed "
           "in France, with Italy and the United Kingdom receiving the next largest amounts. About $600 million of these contracts "
           "is being financed from funds appropriated for the 1952 mutual-security program.")
    ev = EV + [{"id": "S1", "kind": "passage", "label": "Survey of Current Business", "text": scb}]
    claims = [{"type": "documented_fact", "evidence": ["S1"], "text": "Il totale dei contratti di offshore procurement ammontava a 684 milioni di dollari entro il 30 giugno 1952."},
              {"type": "documented_fact", "evidence": ["S1"], "text": "Circa 600 milioni dei contratti di offshore procurement erano finanziati con fondi del programma del 1952."}]
    assert cp.flag_label_mismatch(claims, ev, Q) == 0


# --- Quarta prova (War Room 50) -------------------------------------------------------------------------------------

def test_in_addition_figure_presented_as_part_is_flagged():
    claims = [{"type": "documented_fact", "evidence": ["E1"],
               "text": "Di questi contratti regolari, la Francia ne ricevette circa 180 milioni di dollari come «impegno di Lisbona»."},
              {"type": "documented_fact", "evidence": ["E1"],
               "text": "In più ai 450 milioni, la Francia ottenne contratti per circa 180 milioni di dollari."}]
    assert cp.flag_addition_as_part(claims, EV) == 1 and claims[0]["type"] == "to_verify" and "in più" in claims[0]["note"]
    assert claims[1]["type"] == "documented_fact"


def test_action_following_a_later_decision_is_an_anachronism():
    claims = [{"type": "documented_fact", "evidence": [],
               "text": "Il 27 luglio 1954 il Dipartimento della Difesa inviò istruzioni in linea con la decisione del Consiglio del 25 settembre 1954."},
              {"type": "documented_fact", "evidence": [],
               "text": "Il 30 settembre 1954 il Dipartimento della Difesa agì in linea con la decisione del 25 settembre 1954."}]
    assert cp.flag_date_order(claims) == 1 and claims[0]["type"] == "to_verify" and claims[1]["type"] == "documented_fact"


def test_second_figure_of_another_country_is_flagged():
    d270 = ("Title I (Europe) requirements for fiscal year 1954: United Kingdom $400 million, of which $150 million is a contingency "
            "for the pay-as-you-go of British forces in Germany. France $150 million off-shore procurement for Indochina equipment. "
            "Italy $35 million for Southern Italy.")
    ev = [{"id": "T1", "kind": "passage", "label": "d270", "text": d270}]
    claims = [{"type": "interpretation", "evidence": ["T1"],
               "text": "Per la Francia erano previsti 150 milioni di dollari di acquisti offshore e ulteriori 150 milioni di dollari di contingenza."},
              {"type": "documented_fact", "evidence": ["T1"], "text": "Per la Francia erano previsti 150 milioni di dollari di acquisti offshore."}]
    assert cp.flag_country_figures(claims, ev) == 1 and claims[0]["type"] == "to_verify" and "Regno Unito" in claims[0]["note"]


def test_dollars_are_matched_with_the_dollar_occurrence_not_a_franc_one():
    from nexus.agents.workflow import check_figures

    src = "The French budget set aside 35 billion francs. Italy: $35 million for Southern Italy."
    ev = [{"id": "T1", "kind": "passage", "label": "d270", "text": src}]
    cl = [{"type": "documented_fact", "evidence": ["T1"], "text": "Per l'Italia meridionale erano previsti 35 milioni di dollari."}]
    check_figures(cl, ev)
    assert cl[0]["type"] == "documented_fact"


def test_sectors_not_in_the_sources_are_flagged():
    claims = [{"type": "interpretation", "evidence": ["E1"],
               "text": "I contratti andarono soprattutto alla costruzione di aeromobili, veicoli blindati, armi e munizioni."}]
    assert cp.flag_unsourced_sectors(claims, EV) == 1 and "aeromobili" in claims[0]["note"]
    ok = [{"type": "interpretation", "evidence": ["E4"], "text": "Una parte andò ad armi per l'Indocina."}]
    ev = EV + [{"id": "E4", "kind": "passage", "label": "d507", "text": D507B.replace("military equipment", "arms and equipment")}]
    assert cp.flag_unsourced_sectors(ok, ev) == 0


def test_amount_gap_is_not_dropped_by_a_quote_without_amounts():
    erhard = [{"id": "E25", "kind": "passage", "text": "Mr. Nolting said there had as yet been no offshore procurement contracts placed in Germany for FY 54."}]
    gap = "Le fonti non permettono di stabilire l'ammontare dei contratti di Offshore Procurement per anno e per paese."
    assert not cp.gap_really_disproved(gap, "there had as yet been no offshore procurement contracts placed in Germany", erhard)
    assert not cp.gap_really_disproved(gap, "contracts of $500 million were placed", erhard)  # citazione non presente nella fonte
    assert cp.gap_really_disproved(gap, "two-thirds of the total of $450 million", EV[:1])


# --- Quinta prova (War Room 51) -------------------------------------------------------------------------------------

def test_the_three_countries_are_not_france_italy_germany_and_no_earmarking():
    greek = ("…restrict military effectiveness to the maintenance of internal order. Cumulative deliveries to the three countries "
             "against FY 1950–52 programs amounted to $320 million—36% of the total programmed amount. The admission of Greece "
             "and Turkey into NATO…")
    edc = "The Title includes $200 million for the European Defence Community, without any earmarking as to the ultimate recipient of these funds."
    ev = [{"id": "G1", "kind": "passage", "text": greek}, {"id": "C1", "kind": "passage", "text": edc}]
    claims = [{"type": "documented_fact", "evidence": ["G1"],
               "text": "Le consegne cumulative ai tre paesi (Francia, Italia e Germania occidentale) ammontarono a 320 milioni di dollari."},
              {"type": "interpretation", "evidence": ["C1"],
               "text": "Il titolo includeva 200 milioni di dollari per la CED, in pratica destinati alla Germania Ovest."},
              {"type": "documented_fact", "evidence": ["E1"], "text": "Francia e Italia ricevettero circa due terzi dei 450 milioni di dollari."}]
    assert cp.flag_country_referents(claims, ev + EV) == 2
    assert claims[0]["type"] == claims[1]["type"] == "to_verify" and claims[2]["type"] == "documented_fact"


def test_quoted_term_of_another_country_and_acronym_typo():
    d270 = ("United Kingdom: $400 million, of which $150 million is a \"contingency\" for British forces in Germany. "
            "France: the remaining $150 million, plus the $150 million originally assumed, for off-shore procurement. "
            "Instructions were sent to USCINCEUR.")
    ev = [{"id": "T1", "kind": "passage", "text": d270}]
    claims = [{"type": "documented_fact", "evidence": ["T1"],
               "text": "Per la Francia erano previsti 150 milioni di dollari di offshore procurement e altri 150 milioni di «contingency»."},
              {"type": "documented_fact", "evidence": ["T1"], "text": "Per il Regno Unito 150 milioni erano una «contingency»."},
              {"type": "documented_fact", "evidence": ["T1"], "text": "Le istruzioni furono inviate a USCONCEUR."}]
    assert cp.flag_quoted_terms(claims, ev) == 1 and claims[0]["type"] == "to_verify" and claims[1]["type"] == "documented_fact"
    assert cp.fix_acronyms(claims, ev) == 1 and "USCINCEUR" in claims[2]["text"]


def test_failed_speculation_is_dropped_and_self_contradicting_verifier_is_ignored():
    claims = [{"type": "to_verify", "text": "È plausibile che una parte dei 38.150.000 $ sia stata usata per contratti con imprese italiane."},
              {"type": "to_verify", "text": "I 684 milioni comprendevano contratti in Francia."}]
    assert len(cp.drop_failed_speculation(claims)) == 1 and len(claims) == 1
    assert cp.verifier_contradicts_itself("La fonte specifica che gli articoli sarebbero stati acquistati in Italia, non negli Stati Uniti.",
                                          "Tra 100 e 150 milioni di articoli sarebbero stati quasi certamente acquistati in Italia.")
    assert not cp.verifier_contradicts_itself("La fonte dice in Italia, non in Francia.", "Gli articoli furono acquistati in Francia.")


# --- Sesta prova (War Room 52) --------------------------------------------------------------------------------------

D270T = ("FY 1954 Title I (Europe) Program Requirements ( in million dollars ) United Kingdom 400 United Kingdom Contingency * 150 "
         "European Defense Community 200 France (procurement for Indo-China) 150 France Contingency † 150 Southern Italy 35")


def test_france_is_not_francs_and_france_contingency_is_in_the_table():
    from nexus.agents.workflow import _currencies, check_figures

    assert _currencies("France (procurement for Indo-China) 150 France Contingency") == set()
    assert _currencies("150 billion francs") == {"franco"} and _currencies("March 1952") == set()
    ev = [{"id": "T1", "kind": "passage", "label": "d270", "text": D270T}]
    cl = [{"type": "documented_fact", "evidence": ["T1"], "text": "Per l'Italia meridionale erano previsti 35 milioni di dollari."},
          {"type": "interpretation", "evidence": ["T1"], "text": "Per la Francia 150 milioni di acquisti per l'Indocina più 150 milioni di «contingency»."}]
    check_figures(cl, ev)
    assert cl[0]["type"] == "documented_fact"
    assert cp.flag_quoted_terms(cl, ev) == 0 and cp.flag_country_figures(cl, ev) == 0


def test_quoted_terms_are_compared_without_quotes_hyphens_and_translations():
    src = ("…about two-thirds of the total of $450 million “regular” off-shore procurement contracts… so-called “Lisbon commitment” "
           "type… full “pay as you go” for U.K. forces.")
    ev = [{"id": "S1", "kind": "passage", "text": src}]
    claims = [{"type": "documented_fact", "evidence": ["S1"], "text": "Contratti offshore «regolari» per 450 milioni di dollari."},
              {"type": "documented_fact", "evidence": ["S1"], "text": "Contratti del tipo «Lisbon commitment», cioè «impegno di Lisbona»."},
              {"type": "documented_fact", "evidence": ["S1"], "text": "Il «pay‑as‑you‑go» delle forze britanniche."}]
    assert cp.flag_quoted_terms(claims, ev) == 0


def test_defense_expenditure_table_described_as_war_production_and_decision_dated_later():
    ev = EV + [{"id": "N1", "kind": "passage",
                "text": "NSC 5433/1, approved September 25, 1954, directed a slowdown of aid to France. On July 27, 1954 the Department "
                        "of Defense sent instructions to USCINCEUR."}]
    claims = [{"type": "documented_fact", "evidence": ["E1"],
               "text": "Il rapporto riporta per il Regno Unito valori di produzione bellica di 2 665, 3 865 e 4 007."},
              {"type": "documented_fact", "evidence": ["E1"], "text": "Le spese per la difesa del Regno Unito furono di 2 665 milioni."},
              {"type": "documented_fact", "evidence": ["N1"],
               "text": "Il 27 luglio 1954 il Dipartimento della Difesa, a seguito della politica del NSC, inviò istruzioni a USCINCEUR."}]
    assert cp.flag_table_title_mismatch(claims, ev) == 1 and claims[0]["type"] == "to_verify" and claims[1]["type"] == "documented_fact"
    assert cp.flag_source_date_order(claims, ev) == 1 and claims[2]["type"] == "to_verify"


def test_motor_torpedo_boats_and_october_november():
    g = [{"type": "documented_fact", "text": "Dragamine e motosbarcatori, negli otto‑novembre 1954."}]
    cp.apply_glossary(g)
    assert g[0]["text"] == "Dragamine e motosiluranti, negli ottobre-novembre 1954."


# --- Cancello finale di allineamento (dopo la War Room 53) ------------------------------------------------------------

D162P = ("Both in France and Italy, “politico-economic” considerations resulted in major delays. These two countries together "
         "received about two-thirds of the total of $450 million “regular” off-shore procurement contracts placed by the U.S. in "
         "Europe during fiscal 1952. In addition French contracts for matériel in the amount of about $180 million were taken on "
         "under the so-called “Lisbon commitment” type of off-shore procurement.")
GREEK = ("…restrict military effectiveness to the maintenance of internal order. Cumulative deliveries to the three countries "
         "against FY 1950–52 programs amounted to $320 million—36% of the total programmed amount. The admission of Greece and Turkey…")
STASSEN = "Mr. Stassen asked how much ammunition is in the $400 million; Mr. Voorhees replied only about $13 million."
NSC = ("On July 27, 1954 the Department of Defense sent instructions to USCINCEUR to suspend all proposed awards. "
       "Later, NSC 5433/1 of September 25, 1954 directed a slowdown of aid to France.")


def test_final_gate_keeps_what_is_in_one_place_and_drops_the_rest():
    from nexus.agents import gate

    ev = [{"id": "P1", "kind": "passage", "text": D162P}, {"id": "G1", "kind": "passage", "text": GREEK},
          {"id": "S1", "kind": "passage", "text": STASSEN}, {"id": "N1", "kind": "passage", "text": NSC}]
    good = [
        "Nel FY 1952 Francia e Italia ricevettero insieme circa due terzi dei 450 milioni di dollari di contratti OSP «regolari», cioè circa 300 milioni.",
        "In più, la Francia ebbe contratti per circa 180 milioni di dollari del tipo «Lisbon commitment».",
        "Dei 400 milioni di dollari, solo circa 13 milioni erano per munizioni.",
        "Il 27 luglio 1954 il Dipartimento della Difesa sospese i contratti proposti, con istruzioni a USCINCEUR.",
    ]
    bad = [
        ("Le consegne a Francia, Italia e Germania occidentale ammontarono a 320 milioni di dollari.", "G1"),
        ("Il 27 luglio 1954, a seguito della direttiva NSC 5433/1, il Dipartimento sospese i contratti.", "N1"),
        ("These two countries received two-thirds of the $450 million regular contracts placed in Europe.", "P1"),
        ("È plausibile che i 180 milioni siano andati alla cantieristica francese.", "P1"),
    ]
    claims = [{"type": "documented_fact", "text": t, "evidence": [e]} for t, e in zip(good, ["P1", "P1", "S1", "N1"])]
    claims += [{"type": "documented_fact", "text": t, "evidence": [e]} for t, e in bad]
    claims += [{"type": "to_verify", "text": "Una cifra da controllare: 999 milioni.", "evidence": ["P1"]},
               {"type": "missing", "text": "Le fonti non indicano importi OSP per il Regno Unito.", "evidence": []}]
    result = {"claims": claims}
    excluded = gate.apply(result, ev, Q)
    kept = [c["text"] for c in result["claims"]]
    assert kept == good + ["Le fonti non indicano importi OSP per il Regno Unito."]
    assert len(excluded) == 5 and all(x["reason"] for x in excluded)
    assert "paese Francia" in excluded[0]["reason"] and "data 27/7/1954" in excluded[1]["reason"]


def test_program_names_are_fixed_on_the_sources():
    claims = [{"type": "documented_fact", "text": "Il Mutua Security Act del 1951 autorizzò i fondi."}]
    ev = [{"id": "L1", "kind": "passage", "text": "An Act to maintain the security of the United States, the Mutual Security Act of 1951."}]
    assert cp.fix_program_names(claims, ev) == 1 and claims[0]["text"].startswith("Il Mutual Security Act")


def test_gate_accepts_computed_fraction_fiscal_years_dates_without_year_and_document_acronyms():
    from nexus.agents import gate

    ev = [{"id": "P1", "kind": "passage", "text": D162P},
          {"id": "G2", "kind": "passage", "text": "Mr. Nolting said there had as yet been no offshore procurement contracts placed in Germany for FY 54."},
          {"id": "M1", "kind": "passage", "doc_title": "FRUS 1952–1954, doc. 292: riunione sull'OSP, 6 aprile 1954",
           "text": "Washington, April 6, 1954. Mr. Stassen said $300 million could be lost if not obligated by June 30."}]
    claims = [{"type": "documented_fact", "evidence": ["P1"],
               "text": "Due terzi dei contratti offshore regolari del FY 1952, cioè circa 300 milioni di dollari, andarono a Francia e Italia."},
              {"type": "documented_fact", "evidence": ["G2"], "text": "Nel FY 54 non erano ancora stati stipulati contratti di Offshore Procurement in Germania."},
              {"type": "documented_fact", "evidence": ["M1"],
               "text": "Stassen avvertì che si rischiava di perdere 300 milioni di dollari di fondi OSP se non impegnati entro il 30 giugno 1954."}]
    result = {"claims": [dict(c) for c in claims]}
    assert gate.apply(result, ev, Q) == [] and len(result["claims"]) == 3


# --- Rapporto 20 (War Room 55) ----------------------------------------------------------------------------------------

def test_report_prose_drops_invented_causal_links_and_weak_interpretations():
    from nexus.services.studio import grounded_prose

    claims = [{"type": "documented_fact", "text": "L'ambasciatore Dillon raccomandò di ritardare i contratti OSP in Francia.", "evidence": ["E1"]},
              {"type": "documented_fact", "text": "Il National Security Council stabilì di rallentare gli aiuti alla Francia.", "evidence": ["E2"]},
              {"type": "interpretation", "text": "Prima del 1952 le commesse erano regolate da accordi bilaterali e finanziamenti interni.", "evidence": ["E3"]}]
    text = ("In seguito alle indicazioni dell'ambasciatore Dillon, il National Security Council stabilì di rallentare gli aiuti alla Francia. "
            "In base alle fonti, prima del 1952 le commesse erano regolate da accordi bilaterali e finanziamenti interni dei singoli Stati. "
            "Il National Security Council stabilì di rallentare gli aiuti alla Francia.")
    kept, dropped = grounded_prose(text, claims)
    assert kept == "Il National Security Council stabilì di rallentare gli aiuti alla Francia." and len(dropped) == 2


def test_report_declares_country_and_firm_gaps_when_the_question_asks():
    from types import SimpleNamespace as N

    from nexus.services.studio import _question_gaps

    q = Q.replace("?", ": importi per paese, imprese coinvolte e che cosa le fonti non permettono di stabilire?")
    run = N(question=q, evidence=EV)
    claims = [{"type": "documented_fact", "evidence": ["E1"], "text": "Francia e Italia ricevettero due terzi dei 450 milioni di dollari di Offshore Procurement."},
              {"type": "documented_fact", "evidence": ["E3"], "text": "Per il Regno Unito era prevista una contingenza di 150 milioni di dollari."}]
    gaps = [g["text"] for g in _question_gaps(run, claims)]
    assert "Le fonti raccolte non indicano importi di Offshore Procurement per Regno Unito." in gaps
    assert "Le fonti raccolte non nominano le singole imprese che ricevettero i contratti." in gaps
    assert _question_gaps(run, claims + [{"type": "missing", "text": "x"}]) == []


def test_report_claims_drop_weak_interpretations_wrong_part_relations_and_fix_gnp():
    from types import SimpleNamespace as N

    from nexus.services.studio import _report_claims

    d162 = ("During the second half of fiscal 1952 the U.S. placed over $600 million of off-shore procurement contracts in the NATO area. "
            "Of the regular contracts, $450 million were placed in Europe during fiscal 1952.")
    gnp = "Italy's Gross National Product would rise by about 1 per cent with $300 million of off-shore procurement."
    ev = [{"id": "A1", "kind": "passage", "text": d162}, {"id": "B1", "kind": "passage", "text": gnp}]
    run = N(question=Q, evidence=ev)
    claims = [{"type": "interpretation", "support": "weak", "evidence": ["A1"], "text": "Prima del 1952 le commesse erano regolate da accordi bilaterali."},
              {"type": "documented_fact", "support": "strong", "evidence": ["A1"],
               "text": "Oltre 600 milioni di dollari di contratti offshore; di questi, i contratti regolari in Europa furono 450 milioni."},
              {"type": "documented_fact", "support": "strong", "evidence": ["B1"],
               "text": "Con 300 milioni di dollari di offshore procurement il Prodotto Interno Lordo dell'Italia sarebbe cresciuto di circa l'1 per cento."}]
    out = _report_claims(claims, run)
    assert len(out) == 1 and "prodotto nazionale lordo (PNL)" in out[0]["text"]


def test_ai_rewrite_cannot_drop_figures_or_add_links_judgements_and_names():
    from nexus.services.studio import _unfaithful

    src = ("- Francia e Italia ricevettero due terzi dei 450 milioni di dollari [@5]. - In più la Francia ebbe 180 milioni di dollari "
           "del tipo «Lisbon commitment» [@5]. - L'ambasciatore Dillon raccomandò di ritardare i contratti [@6].")
    good = ("Francia e Italia ricevettero due terzi dei 450 milioni di dollari [@5]; in più la Francia ebbe 180 milioni di dollari "
            "del tipo «Lisbon commitment» [@5]. L'ambasciatore Dillon raccomandò di ritardare i contratti [@6].")
    assert _unfaithful(src, good) == ""
    assert "cifre omesse: 180" in _unfaithful(src, good.replace("; in più la Francia ebbe 180 milioni di dollari del tipo «Lisbon commitment» [@5]", ""))
    assert "nessi causali" in _unfaithful(src, good.replace("L'ambasciatore", "Di conseguenza l'ambasciatore"))
    assert "giudizi" in _unfaithful(src, good.replace("ricevettero", "ebbero un ruolo predominante e ricevettero"))
    assert "nomi" in _unfaithful(src, good.replace("raccomandò", "raccomandò al National Security Council"))


def test_country_gap_needs_country_amount_and_topic_in_the_same_clause_and_twins_keep_more_figures():
    from nexus.services.studio import one_class

    e6 = ("The additional amount consists of (a) $150 million for U.K. to cover the contingency of full “pay as you go” for U.K. "
          "forces in Germany, and (b) $150 million for France to take into account the omission of off-shore procurement.")
    q = Q.replace("?", ": importi per paese e che cosa le fonti non permettono di stabilire?")
    ev = EV + [{"id": "E6", "kind": "passage", "text": e6}]
    claims = [{"type": "documented_fact", "evidence": ["E6"],
               "text": "L'importo aggiuntivo comprendeva 150 milioni per il Regno Unito per la contingenza e 150 milioni di offshore procurement per la Francia."}]
    cp.add_country_gaps(claims, ev, q)
    gaps = [c["text"] for c in claims if c["type"] == "missing"]
    assert any("Regno Unito" in g for g in gaps) and any("Germania" in g for g in gaps) and not any("Francia" in g for g in gaps)
    a = {"type": "documented_fact", "text": "Francia e Italia ricevettero circa due terzi dei 450 milioni di dollari di contratti regolari nel 1952."}
    b = {"type": "documented_fact", "text": "Francia e Italia ricevettero circa due terzi dei 450 milioni di dollari di contratti regolari nel 1952; in più 180 milioni."}
    out = [a, b]
    one_class(out)
    assert len(out) == 1 and "180" in out[0]["text"]


def test_uk_amount_in_an_osp_meeting_removes_the_gap_but_aid_to_germany_does_not():
    q = Q.replace("?", ": importi per paese e che cosa le fonti non permettono di stabilire?")
    ev = [{"id": "M1", "kind": "passage", "doc_title": "Riunione sull'offshore procurement (OSP)",
           "text": "Mr. Stassen asked about OSP. Contracts are being made with the British for $112 million in Plan K."},
          {"id": "A1", "kind": "passage", "text": "Off-shore procurement grew. Austria, Germany, and the Netherlands received mutual-security aid of $100 million to $200 million each."}]
    claims = [{"type": "documented_fact", "evidence": ["M1"], "text": "Francia: 150 milioni di dollari di offshore procurement."}]
    cp.add_country_gaps(claims, ev, q)
    gaps = [c["text"] for c in claims if c["type"] == "missing"]
    assert not any("Regno Unito" in g for g in gaps) and any("Germania" in g for g in gaps)


def test_explanation_on_the_next_line_resolves_a_figure_conflict():
    from nexus.services.studio import figure_conflicts

    assert figure_conflicts("I contratti raggiungono 684 milioni di dollari.\nCirca 600 milioni di dollari dei contratti sono finanziati con fondi del 1952.") == []
    assert figure_conflicts("Il piano valse oltre 12,7 miliardi di dollari; altrove poco più di 14 miliardi di dollari.")
