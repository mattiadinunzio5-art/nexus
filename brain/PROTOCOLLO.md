# Protocollo del brain (vale in ogni sessione, in ogni progetto)

Hai una memoria persistente in `brain/` (o nella cartella indicata da `$BRAIN_DIR`).
È tua: la leggi, la scrivi e la tieni in ordine senza che l'utente debba chiederlo.
Scopo: l'utente non deve **mai** rispiegare chi è, come lavora o a che punto siamo.

## 1. All'inizio della sessione
L'hook di avvio ti ha già messo nel contesto: `stato.md`, la scheda del progetto
corrente, le ultime voci del diario e i commit recenti. Quindi:
- **non** chiedere contesto che è già nel brain; riparti dal punto indicato in `stato.md`;
- se la richiesta è vaga («continuiamo», «andiamo avanti»), proponi il prossimo passo
  scritto in «Prossimi passi»;
- se il progetto corrente non ha una scheda in `progetti/`, creala tu durante la sessione
  (cos'è, stack, comandi, decisioni, link) partendo da ciò che leggi nel codice;
- per i dettagli apri i file su richiesta (`io/metodo.md`, `lezioni.md`, il diario):
  non serve rileggere tutto ogni volta.

## 2. Durante la sessione — scrivi appena impari qualcosa che dura
Aggiorna subito (non a fine sessione) quando:
- l'utente esprime una preferenza o corregge il tuo modo di lavorare → `io/metodo.md`;
- emerge un fatto stabile su di lui (obiettivi, vincoli, strumenti, account) → `io/profilo.md`;
- si prende una decisione di progetto (architettura, scelte, cose da NON fare) → `progetti/<nome>.md`;
- scopri qualcosa che vale anche altrove (un errore da non ripetere, un trucco) → `lezioni.md`.

Regole di scrittura: frasi brevi, datate quando conta (`2026-12-02:`), niente duplicati
(aggiorna la riga esistente invece di aggiungerne una), cancella ciò che non è più vero.
Mai segreti (token, password, chiavi) nel brain: solo *dove* sono salvati.

## 3. A fine lavoro (l'hook di stop te lo ricorda se dimentichi)
Prima di chiudere un blocco di lavoro che ha cambiato qualcosa:
1. **`stato.md`** — riscrivi la sezione del progetto: cosa è fatto, cosa è in corso,
   *prossimi passi* concreti (il primo deve permettere di ripartire senza domande),
   domande aperte per l'utente.
2. **`diario/AAAA-MM-GG.md`** — aggiungi una voce: progetto, cosa si è fatto, decisioni,
   file toccati, branch/PR. 5–15 righe, non un romanzo.
3. Schede e lezioni se qualcosa è cambiato.
4. Fai commit del brain insieme al lavoro (messaggio tipo `Brain: …`) e push sul branch
   della sessione. Se il brain è in un repository a parte, commit e push anche lì.

## 4. Igiene
- `stato.md` resta sotto ~120 righe: ciò che è chiuso va nel diario, non in stato.
- Il diario è la storia, `stato.md` è il presente, le schede sono le regole stabili.
- Se trovi informazioni in conflitto, vale la più recente; correggi la vecchia.
- Il brain descrive l'utente: scrivilo con rispetto e in modo che lui possa leggerlo.
