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


# --- Prova di riferimento: criterio di fine ------------------------------------------------------------------------
# Un rapporto è accettabile quando (1) Analisi, Conclusioni e Abstract non contengono cifre che nessuna affermazione
# verificata riporta; (2) le lacune stanno solo nei Limiti; (3) ogni affermazione compare con una sola classe;
# (4) le frasi di discussione tra agenti non entrano nel rapporto. Il caso riproduce gli errori della seconda prova
# sul Piano Marshall (16/12/2026) con testi brevi di pubblico dominio.

def test_reference_marshall_report_meets_acceptance_criteria(client):
    import re

    from nexus.models import ResearchRun, User
    from nexus.services import studio

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    ev = [
        {"id": "E1", "kind": "passage", "label": "Foreign Assistance Act of 1948", "source": "", "ref": {"document_id": None},
         "text": "Congress authorized $5.3 billion over a one-year period. The Administrator shall receive $20,000 per annum."},
        {"id": "E2", "kind": "series", "label": "Serie: GDP per capita — Italy", "source": "Maddison", "ref": {"series_id": None},
         "text": "", "stats": {"window": {"values": [["1946-01-01", 3805.0], ["1947-01-01", 4498.0], ["1952-01-01", 5143.0]]}}},
    ]
    stated = {"type": "documented_fact", "evidence": ["E1"], "text": "Il Congresso autorizzò 5,3 miliardi di dollari per un anno."}
    twin = {"type": "to_verify", "evidence": ["E1"], "text": "La tabella CRS riporta 13.325,8 milioni di aiuti complessivi.", "note": "da controllare"}
    gap = {"type": "interpretation", "evidence": [], "text": "Restano assenti le variazioni quantitative del PIL pro capite."}
    gap2 = {"type": "interpretation", "evidence": [], "stage": "1947 — Rapporto Harriman",
            "text": "Sugli scopi della legge le fonti a disposizione non forniscono alcuna informazione."}
    run = ResearchRun(owner_id=user.id, question="Che cosa fu il Piano Marshall (1947-1952)?", mode="ai", status="approved", evidence=ev,
                      plan={}, result={
                          "claims": [stated, twin, gap, gap2,
                                     {"type": "to_verify", "evidence": ["E1"], "note": "da controllare",
                                      "text": "Nel discorso di Harvard del 5 giugno 1947 Marshall stabilì che l'iniziativa per la ripresa "
                                              "doveva partire dall'Europa stessa e che le nazioni europee dovevano raggiungere un accordo congiunto."}],
                          "abstract": "Il Piano stanziò 5,3 miliardi di dollari. Gli aiuti furono 13.325,8 milioni. "
                                      "Mancano i dati sul PIL pro capite. Le evidenze non consentono di verificare gli importi del primo anno. "
                                      "Il Piano sostenne la ripresa europea.",
                          "critiques": [{"type": "documented_fact", "evidence": ["E1"], "text": twin["text"]},
                                        {"type": "documented_fact", "evidence": ["E1"],
                                         "text": "Nel discorso di Harvard del 5 giugno 1947 Marshall propose che l'iniziativa per la ripresa "
                                                 "dovesse partire dall'Europa stessa e che le nazioni europee avrebbero dovuto raggiungere un accordo congiunto."},
                                        {"type": "interpretation", "evidence": [], "text": "Gli altri agenti hanno erroneamente dichiarato mancanti dei dati."}],
                          "limitations": []})
    db.add(run)
    db.commit()
    rep = studio.from_research_run(db, user, run.id)
    body = {s.key: s.body for s in rep.sections}
    prose = " ".join(body[k] for k in ("analysis", "conclusions", "abstract"))
    for e in ev:  # le citazioni delle fonti (titolo tra parentesi) non sono cifre del testo
        prose = prose.replace(f"({e['label']})", "")
    prose = re.sub(r"- Punti da completare o verificare: \d+, elencati nei Limiti\.", "", prose)  # rimando del motore
    allowed = {n.replace(".", "").replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", stated["text"])}
    numbers = {n.replace(".", "").replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", re.sub(r"\[@\d+[^\]]*\]", "", prose))}
    assert numbers <= allowed, numbers - allowed                                        # (1)
    assert not re.search(r"\bmanca|assent|non forniscono|non consentono", prose, re.I)  # (2)
    assert "Restano assenti" in body["limitations"]
    assert "13.325,8" not in body["counterarguments"]                                   # (3) solo nei Limiti, come da verificare
    assert "altri agenti" not in body["counterarguments"]                               # (4)
    assert "Marshall propose" not in body["counterarguments"]                           # (3) variante quasi identica
    # Gli stessi criteri li controlla NEXUS: il rapporto può risultare non pronto per altri motivi, ma non per questi.
    chk = {c.key: c for c in studio.check(db, user, rep.id).checklist}
    for key in ("criteria_figures", "criteria_gaps", "criteria_one_class", "criteria_meta"):
        assert chk[key].ok, (key, chk[key].detail)
    db.close()



def test_absence_detector_recognises_new_phrasings_and_not_facts():
    yes = ["Le fonti a disposizione non forniscono alcuna informazione sugli scopi della legge.",
           "Pertanto tali dati restano mancanti e non possono essere ricostruiti sulla base del materiale consultato.",
           "Le evidenze non consentono di verificare puntualmente gli importi autorizzati.",
           "Il materiale non dà conto delle somme effettivamente ricevute.",
           "Non è stato possibile ricostruire il totale complessivo."]
    no = ["Il Congresso non approvò l'intera somma richiesta da Truman.",
          "Senza la ripresa economica non ci sarebbe stabilità politica né pace sicura.",
          "La legge non richiede alla Cina di aderire a un programma europeo congiunto.",
          "Le spedizioni di grano dall'Europa orientale non raggiungeranno il livello prebellico.",
          "I dati del PIL mostrano una crescita del 41,6% in Italia."]
    assert all(cp.is_absence(t) for t in yes)
    assert not any(cp.is_absence(t) for t in no)


def test_report_criteria_flag_a_report_that_breaks_them(client):
    """Il controllo di NEXUS segnala i quattro criteri anche su un testo modificato a mano dopo la creazione."""
    from nexus.models import ResearchRun, User
    from nexus.services import studio

    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    fact = {"type": "documented_fact", "evidence": ["E1"],
            "text": "Il Congresso degli Stati Uniti autorizzò 5,3 miliardi di dollari per il primo anno del programma europeo di ripresa."}
    ev = [{"id": "E1", "kind": "passage", "label": "Congresso", "source": "Congresso", "ref": {"document_id": None},
           "text": "Congress authorized $5.3 billion for the first year of the European Recovery Program."}]
    run = ResearchRun(owner_id=user.id, question="Piano Marshall", mode="local", status="approved", evidence=ev, plan={},
                      result={"claims": [fact], "limitations": []})
    db.add(run)
    db.commit()
    rep = studio.from_research_run(db, user, run.id)
    for s in rep.sections:
        if s.key == "analysis":
            s.body += ("\n\nGli aiuti furono 13.325,8 milioni. Le fonti non forniscono alcuna informazione sul PIL. "
                       "Gli altri agenti hanno sbagliato.")
        if s.key == "limitations":
            s.body = ("- [Da verificare] Il Congresso degli Stati Uniti stanziò 5,3 miliardi di dollari per il primo anno "
                      "del programma europeo di ripresa.")
    db.commit()
    chk = {c.key: c for c in studio.check(db, user, rep.id).checklist}
    assert not chk["criteria_figures"].ok and "13.325,8" in chk["criteria_figures"].detail
    assert not chk["criteria_gaps"].ok and not chk["criteria_meta"].ok
    assert not chk["criteria_one_class"].ok
    db.close()


def test_one_class_keeps_the_most_prudent_copy():
    from nexus.services.studio import one_class

    claims = [{"type": "documented_fact", "text": "Nel discorso di Harvard del 5 giugno 1947 Marshall propose che l'iniziativa per la "
                                                   "ripresa dovesse partire dall'Europa stessa con un accordo congiunto delle nazioni europee."},
              {"type": "to_verify", "text": "Nel discorso di Harvard del 5 giugno 1947 Marshall stabilì che l'iniziativa per la "
                                            "ripresa doveva partire dall'Europa stessa con un accordo congiunto delle nazioni europee."},
              {"type": "documented_fact", "text": "Il Congresso autorizzò 5,3 miliardi di dollari per il primo anno del programma."}]
    assert one_class(claims) == 1
    assert [c["type"] for c in claims] == ["to_verify", "documented_fact"]


def test_ai_gap_checker_drops_contradicted_gaps_and_keeps_confirmed_ones():
    """Il controllo delle lacune legge TUTTE le evidenze (anche in inglese): «non riportano gli importi del primo anno»
    smentita da «$5.3 billion» si toglie; una lacuna vera resta, marcata come controllata."""
    import json
    from types import SimpleNamespace

    from nexus.agents.workflow import Runner

    prompts_seen = []

    class Fake:
        provider, model = "fake", "fake"

        def complete(self, system, user, max_tokens=4000):
            prompts_seen.append(user)
            return SimpleNamespace(text=json.dumps({"checks": [
                {"n": 1, "start": "Le fonti non riportano gli importi", "verdict": "contradicted", "evidence": "E1",
                 "quote": "Congress authorized $5.3 billion over a one-year period"},
                {"n": 2, "start": "Mancano i verbali delle sedute", "verdict": "confirmed"}]}))

    r = Runner.__new__(Runner)
    r.client, r.gap_notes, r.steps_log = Fake(), [], []
    r.step = lambda *a, **k: r.steps_log.append(k.get("summary"))
    ev = [{"id": "E1", "kind": "passage", "label": "CRS R45079", "text": "Congress authorized $5.3 billion over a one-year period."}]
    claims = [{"type": "missing", "text": "Le fonti non riportano gli importi autorizzati per il primo anno."},
              {"type": "missing", "text": "Mancano i verbali delle sedute dell'OECE sul riparto degli aiuti."},
              {"type": "documented_fact", "text": "Il Piano durò dal 1948 al 1952.", "evidence": ["E1"]}]
    assert r.verify_gaps(claims, ev) == (1, 0)
    assert [c["text"][:20] for c in claims] == ["Mancano i verbali de", "Il Piano durò dal 19"]
    assert claims[0].get("gap_checked") and "5.3 billion" in prompts_seen[0] and "E1" in r.gap_notes[0]


# --- Prova finale del 16/12 (War Room 41, rapporto 15): i casi reali ---------------------------------------------------

HARRIMAN = ("Con le fonti accessibili (E7, E8, E15) si può ricostruire che il Comitato Harriman del novembre 1947 esprimeva "
            "preoccupazioni sul possibile ridotto tenore di vita europeo, sull'insufficienza delle importazioni di grano e "
            "sull'incertezza della produzione agricola, ma non fornisce dati concreti sul Piano Marshall né sui finanziamenti effettivi.")
MARSHALL_TV = ("George C. Marshall propose nel discorso di Harvard del 5 giugno 1947 che l'iniziativa per la ripresa economica europea "
               "dovesse partire dall'Europa stessa attraverso un programma congiunto concordato tra le nazioni europee, stabilendo che "
               "il governo degli Stati Uniti avrebbe fornito un aiuto amichevole nella stesura del programma e un successivo supporto.")
MARSHALL_FACT = ("Nel discorso del 5 giugno 1947 all'Università di Harvard, George C. Marshall affermò che l'iniziativa per la ripresa "
                 "economica europea doveva provenire dall'Europa stessa, stabilendo che i paesi europei avrebbero dovuto raggiungere un "
                 "accordo sui requisiti della situazione e sui contributi che essi stessi avrebbero offerto, mentre il governo degli Stati "
                 "Uniti avrebbe fornito un aiuto amichevole nella stesura di un programma europeo e un successivo supporto.")
TABLE_EN = ("Tra il 3 aprile 1948 e il 30 giugno 1952, i paesi beneficiari ricevettero i seguenti importi in milioni di dollari correnti: "
            "Austria 677,8; Belgium/Luxembourg 559,3; Denmark 273,0; France 2.713,6; Greece 706,7; Iceland 29,3; Italy 1.508,8.")
TABLE_IT = ("Tra il 3 aprile 1948 e il 30 giugno 1952, i paesi beneficiari del Programma di Recupero Europeo ricevettero: Austria 677,8 "
            "milioni; Belgio-Lussemburgo 559,3 milioni; Danimarca 273,0 milioni; Francia 2.713,6 milioni; Grecia 706,7 milioni; Italia 1.508,8 milioni.")


def test_hybrid_claim_is_split_into_fact_and_gap():
    claims = [{"type": "interpretation", "evidence": ["E7"], "text": HARRIMAN}]
    assert cp.split_absence(claims) == 1
    assert claims[0]["text"].startswith("Il Comitato Harriman") and not cp.is_absence(claims[0]["text"])
    assert claims[1]["type"] == "missing" and "non fornisce dati" in claims[1]["text"].lower()


def test_real_duplicates_collapse_to_one_prudent_italian_copy():
    from nexus.services.studio import one_class

    claims = [{"type": "to_verify", "text": MARSHALL_TV}, {"type": "documented_fact", "text": MARSHALL_FACT},
              {"type": "to_verify", "text": TABLE_EN}, {"type": "to_verify", "text": TABLE_IT}]
    assert one_class(claims) == 2
    assert [c["text"][:25] for c in claims] == [MARSHALL_TV[:25], TABLE_IT[:25]]


def test_roman_numeral_title_is_not_turned_into_article():
    from nexus.agents.workflow import fix_italian

    c = [{"text": "Il Congresso approvò il Foreign Assistance Act of 1948, il cui Titolo I stabilì l'Economic Cooperation Act of 1948."}]
    fix_italian(c)
    assert "Titolo I stabilì" in c[0]["text"]


def test_ai_writer_cannot_put_gaps_in_the_analysis_even_if_the_question_asks_what_is_missing(client, monkeypatch):
    """La domanda finiva con «che cosa manca?» e il controllo della stesura la usava come testo di partenza: la stesura
    poteva elencare lacune nell'Analisi. Ora le frasi di lacuna escono dalla stesura e i quattro criteri restano rispettati."""
    from types import SimpleNamespace

    from nexus.models import ResearchRun, User
    from nexus.services import ai, studio

    class Writer:
        provider, model = "fake", "fake"

        def complete(self, system, user, max_tokens=4000):
            if "REVISORE" in system:  # la revisione dell'italiano restituisce il testo com'è
                return SimpleNamespace(text=user.split("Testo da correggere:\n", 1)[1])
            src = user.split("Testo:\n", 1)[1]
            body = re.sub(r"\[[A-Z][a-z ]+\] ", "", src)  # la prosa riprende le affermazioni senza le etichette
            return SimpleNamespace(text=body + " Mancano inoltre le informazioni sul PIL pro capite di Italia e Francia. "
                                               "Le fonti accessibili documentano esclusivamente i punti menzionati.")

    import re

    monkeypatch.setattr(ai, "client_for", lambda *a, **k: Writer())
    db = client.app.state.database.session_factory()
    user = db.query(User).order_by(User.id).first()
    harriman = {"type": "interpretation", "evidence": [], "text": "Il Comitato Harriman del novembre 1947 esprimeva preoccupazioni sul "
                                                                   "ridotto tenore di vita europeo e sull'insufficienza delle importazioni di grano.",
                "stage": "1947 — Rapporto Harriman"}
    run = ResearchRun(owner_id=user.id, mode="ai", status="approved", evidence=[], plan={},
                      question="Piano Marshall: quali importi e come variò il PIL? Che cosa si può ricostruire e che cosa manca?",
                      result={"claims": [harriman, {"type": "to_verify", "evidence": [], "text": MARSHALL_TV, "note": "da controllare"},
                                         {"type": "documented_fact", "evidence": [], "text": MARSHALL_FACT}],
                              "abstract": "Il Comitato Harriman esprimeva preoccupazioni sul tenore di vita europeo.", "limitations": []})
    db.add(run)
    db.commit()
    rep = studio.from_research_run(db, user, run.id, settings=client.app.state.settings)
    body = {s.key: s.body for s in rep.sections}
    assert "Mancano" not in body["analysis"] and "esclusivamente" not in body["analysis"]
    assert MARSHALL_FACT[:40] not in body["analysis"] + body["conclusions"]  # doppione del «da verificare» nei Limiti
    chk = {c.key: c for c in studio.check(db, user, rep.id).checklist}
    for key in ("criteria_figures", "criteria_gaps", "criteria_one_class", "criteria_meta"):
        assert chk[key].ok, (key, chk[key].detail)
    db.close()


# --- Prova del 16/12 dopo la #94 (War Room 42, rapporto 16) ------------------------------------------------------------

def test_correct_percentage_derived_from_series_values_is_not_declassed():
    from nexus.agents.workflow import _derived_only

    ev = {"E19": {"text": "NELLA FINESTRA 1946–1953: da 10.527 (1947) a 11.303 (1952)",
                  "stats": {"window": {"values": [["1947", 10527.0], ["1951", 11354.0], ["1952", 11303.0]]}}}}
    ok = {"evidence": ["E19"], "text": "Nel Regno Unito il PIL pro capite passò da 10.527 nel 1947 a 11.303 nel 1952 (+7,4%)."}
    wrong = {"evidence": ["E19"], "text": "Nel Regno Unito il PIL pro capite passò da 10.527 nel 1947 a 11.303 nel 1952 (+9,4%)."}
    reason = {"reason": "La fonte non riporta esplicitamente il calcolo della variazione tra il 1947 e il 1952 (+7,4%)."}
    assert _derived_only(reason, ok, ev) and not _derived_only(reason, wrong, ev)
    # un declassamento per un altro motivo (riga sbagliata di una tabella) resta, anche se le cifre sono nella fonte
    livestock = {"evidence": ["E19"], "text": "Il bestiame complessivo oscillò tra 10.527 e 11.354 milioni di capi."}
    assert not _derived_only({"reason": "Le cifre sono della riga Poultry, non del totale; nessun aumento complessivo."}, livestock, ev)


def test_writer_text_naming_the_claim_classes_is_rejected():
    from nexus.services.studio import _unfaithful

    src = "[Fatto documentato] Il rapporto del Comitato Harriman stimava le importazioni di grano. [@5, p. 57]"
    assert "classi" in _unfaithful(src, "Il fatto documentato riportato dal rapporto del Comitato Harriman stimava le importazioni di grano [@5, p. 57].")
    assert _unfaithful(src, "Secondo il rapporto del Comitato Harriman, le importazioni di grano erano stimate [@5, p. 57].") == ""


# --- Prova del 16/12 dopo la #95 (War Room 43, rapporto 17) ------------------------------------------------------------

def test_remaining_undocumented_is_a_gap():
    assert cp.is_absence("Tuttavia, i dettagli relativi alle proposte di Marshall e le variazioni del PIL pro capite "
                         "rimangono non documentati nei materiali a disposizione.")
    assert not cp.is_absence("Il discorso è documentato nel testo ufficiale pubblicato dal Dipartimento di Stato.")


def test_series_fact_is_judged_on_its_figures_not_on_english_label():
    from nexus.agents.guard import validate_claims

    ev = {"E17": {"kind": "series", "text": "GDP per capita — Italy",
                  "stats": {"window": {"values": [["1947", 4498.0], ["1952", 6371.0]]}}}}
    ok, _ = validate_claims([{"type": "documented_fact", "evidence": ["E17"],
                              "text": "In Italia il PIL pro capite passò da 4.498 nel 1947 a 6.371 nel 1952 (+41,6%)."}], ev)
    bad, _ = validate_claims([{"type": "documented_fact", "evidence": ["E17"],
                               "text": "In Italia il PIL pro capite passò da 4.498 nel 1947 a 6.900 nel 1952 (+53,4%)."}], ev)
    assert ok[0]["type"] == "documented_fact" and bad[0]["type"] == "interpretation"


def test_user_verified_secondary_source_is_not_left_to_verify():
    from nexus.agents.workflow import prefer_primary

    ev = [{"id": "E1", "kind": "passage", "source_class": "primary", "text": "speech"},
          {"id": "E9", "kind": "passage", "source_class": "secondary", "source_verified": True, "text": "France 2,713.6"},
          {"id": "E10", "kind": "passage", "source_class": "secondary", "text": "France 2,713.6"}]
    checked = [{"type": "documented_fact", "evidence": ["E9"], "text": "La Francia ricevette 2.713,6 milioni di dollari.", "support": "strong"}]
    unchecked = [{"type": "documented_fact", "evidence": ["E10"], "text": "La Francia ricevette 2.713,6 milioni di dollari.", "support": "strong"}]
    prefer_primary(checked, ev)
    prefer_primary(unchecked, ev)
    assert checked[0]["type"] == "documented_fact" and unchecked[0]["type"] == "to_verify"


def test_series_figures_are_not_cited_with_a_law_that_does_not_contain_them():
    from nexus.services.studio import _cite_where_figures_are

    ev = {"E2": {"kind": "passage", "text": "Foreign Assistance Act of 1948, Sec. 102 ... $20,000 per annum."},
          "E17": {"kind": "series", "stats": {"window": {"values": [["1947", 3883.0], ["1952", 7257.0]]}}}}
    c = [{"type": "documented_fact", "evidence": ["E2", "E17"], "text": "In Germania il PIL pro capite passò da 3.883 a 7.257 (+86,9%)."}]
    assert _cite_where_figures_are(c, ev) == 1 and c[0]["evidence"] == ["E17"]


# --- War Room 44: numeri all'inglese al momento del controllo -----------------------------------------------------------

def test_series_fact_with_english_number_format_is_not_declassed():
    """L'AI scrive «4,498» e «+41.6%»; il formato italiano arriva dopo. Il controllo vale con entrambe le letture."""
    from nexus.agents.guard import validate_claims

    ev = {"E19": {"kind": "series", "text": "GDP per capita — Italy",
                  "stats": {"window": {"values": [["1947", 4498], ["1952", 6371]]}}}}
    ok, _ = validate_claims([{"type": "documented_fact", "evidence": ["E19"],
                              "text": "In Italia il PIL pro capite passò da 4,498 nel 1947 a 6,371 nel 1952 (+41.6%)."}], ev)
    bad, _ = validate_claims([{"type": "documented_fact", "evidence": ["E19"],
                               "text": "In Italia il PIL pro capite passò da 4,498 nel 1947 a 6,371 nel 1952 (+45.0%)."}], ev)
    assert ok[0]["type"] == "documented_fact" and bad[0]["type"] == "interpretation"


# --- Rapporto 18 (War Room 44) ------------------------------------------------------------------------------------------

UK_CLAIM = ("Nel Regno Unito il PIL pro capite è passato da 10.527 (1947) a 11.303 nel 1952, con un movimento più ampio tra il 1947 "
      "e il 1951 da 10.527 a 11.354, pari a +7,9%; in Italia è passato da 4.498 (1947) a 6.371 (1952), con un incremento del +41,6%.")


def test_percentage_with_the_wrong_years_is_dropped_from_the_abstract():
    from nexus.services.studio import grounded_prose

    claims = [{"type": "documented_fact", "text": UK_CLAIM}]
    text, dropped = grounded_prose("Nel 1947-1952 il PIL pro capite crebbe nel Regno Unito (+7,9%). "
                                   "Nel 1947-1952 il PIL pro capite crebbe in Italia (+41,6%).", claims)
    assert "7,9" not in text and "41,6" in text and len(dropped) == 1


def test_to_verify_claim_merging_two_documented_facts_is_a_duplicate():
    from nexus.services.studio import one_class

    a = ("George C. Marshall affermò che l'iniziativa per la ripresa economica europea dovesse partire dall'Europa stessa, "
         "tramite un programma congiunto concordato tra le nazioni europee.")
    b = ("Marshall precisò che il governo degli Stati Uniti non avrebbe dovuto redigere unilateralmente un piano per la ripresa "
         "europea, limitandosi a fornire un aiuto amichevole nella stesura e un successivo supporto.")
    merged = ("Nel discorso Marshall affermò che l'iniziativa per la ripresa economica europea doveva partire dall'Europa stessa e "
              "che le nazioni europee dovevano concordare un programma congiunto, mentre il governo degli Stati Uniti non avrebbe "
              "redatto unilateralmente il piano, limitandosi a un aiuto amichevole nella stesura e al successivo supporto.")
    claims = [{"type": "documented_fact", "text": a}, {"type": "documented_fact", "text": b}, {"type": "to_verify", "text": merged}]
    one_class(claims)
    assert [c["type"] for c in claims] == ["documented_fact", "documented_fact"]


def test_gate_list_of_country_amounts_checked_row_by_row_and_short_title_countries():
    """Prova Marshall del 27/12: un elenco di importi per paese da una tabella si controlla paese per paese, e i paesi del
    titolo breve di una legge («Greek-Turkish Assistance Act of 1948») valgono per le sue cifre."""
    from nexus.agents import gate

    table = ("Austria 676.8 Belgium-Luxembourg 555.5 Denmark 271.4 France 2,706.3 Germany (Federal Republic) 1,389.0 "
             "Greece 693.9 Iceland 29.2 Ireland 146.2 Italy 1,471.0 Norway 253.5 Portugal 50.5 Sweden 107.1 Turkey 222.5")
    ev = {"E1": {"id": "E1", "kind": "passage", "text": "Cumulative allotments by country (millions of dollars). " + table}}
    ok = {"type": "documented_fact", "evidence": ["E1"],
          "text": "Stanziamenti per paese: Austria 676,8 milioni, Danimarca 271,4 milioni, Francia 2.706,3 milioni, Italia 1.471,0 milioni."}
    assert gate.check(ok, ev, []) is None
    spaced = dict(ok, text="Stanziamenti per paese: Austria 676,8; Danimarca 271,4; Francia 2\u202f706,3; Italia 1 471,0 (milioni di dollari).")
    assert gate.check(spaced, ev, []) is None
    wrong = dict(ok, text="Stanziamenti per paese: Austria 676,8 milioni, Danimarca 271,4 milioni, Francia 2.706,3 milioni, Italia 1.389,0 milioni.")
    assert gate.check(wrong, ev, []) is not None  # la cifra della Germania attribuita all'Italia
    act = {"E2": {"id": "E2", "kind": "passage", "text": (
        "Sec. 301. This title may be cited as the “Greek-Turkish Assistance Act of 1948”. Sec. 302. In addition to the amounts "
        "authorized to be appropriated under the Act of May 22, 1947, there is hereby authorized to be appropriated not to "
        "exceed $275,000,000 for the purposes of that Act.")}}
    c = {"type": "documented_fact", "evidence": ["E2"],
         "text": "La legge autorizza un importo non superiore a 275.000.000 di dollari per l'assistenza alla Grecia e alla Turchia."}
    assert gate.check(c, act, []) is None


def test_gate_country_list_from_series_is_not_a_table_row_check():
    """War Room Marshall 58 (27/12): il PIL pro capite per paese dalle serie veniva escluso dalla regola delle righe di
    tabella, e la sigla PIL non si ritrovava perché le serie non contavano."""
    from nexus.agents import gate

    ev = {f"E{i}": {"id": f"E{i}", "kind": "series", "label": f"Serie: GDP per capita — {c}",
                    "text": f"GDP per capita — {c} [international-$ in 2011 prices, freq. A]: 1947: {a}, 1952: {b}"}
          for i, (c, a, b) in enumerate((("Italy", 4498, 6371), ("France", 6596, 8869), ("Germany", 3883, 7257)), start=1)}
    c = {"type": "interpretation", "evidence": ["E1", "E2", "E3"],
         "text": "Tra il 1947 e il 1952 il PIL pro capite variò così: Italia da 4.498 a 6.371, Francia da 6.596 a 8.869, Germania da 3.883 a 7.257."}
    assert gate.check(c, ev, []) is None
