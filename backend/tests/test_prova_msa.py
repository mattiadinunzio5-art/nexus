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
    assert cp.missed_key_sentences(EV, Q, [{"text": "Circa due terzi dei 450 milioni andarono a Francia e Italia."}]) == []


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
