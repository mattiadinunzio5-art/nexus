---
name: salva-memoria
description: Salva nel brain ciò che è successo in questa sessione (stato, diario, preferenze, decisioni, lezioni) e fa commit. Usala quando l'utente dice "salva", "salva la memoria", "aggiorna il brain", "ricordati che…", "chiudiamo qui", "fine sessione", o prima di chiudere un lavoro lungo.
---

# Salva memoria

Il brain è in `brain/` (o in `$BRAIN_DIR`). Le regole sono in `brain/PROTOCOLLO.md`.

1. **Rileggi la conversazione** e separa:
   - fatti stabili sull'utente → `brain/io/profilo.md`
   - preferenze e correzioni sul modo di lavorare → `brain/io/metodo.md`
   - decisioni e regole del progetto → `brain/progetti/<progetto>.md` (crea la scheda se manca)
   - errori/trucchi validi ovunque → `brain/lezioni.md`
2. **Riscrivi la sezione del progetto in `brain/stato.md`**: fatto · in corso · prossimi passi
   numerati (il primo eseguibile senza fare domande) · domande aperte. Aggiorna la data in cima.
   Sposta nel diario ciò che è concluso, così `stato.md` resta corto.
3. **Aggiungi una voce in `brain/diario/<oggi>.md`** (crea il file se manca):
   `## <progetto> — <titolo>` + 5–15 righe: richiesta, cosa è stato fatto, decisioni, file, branch/PR.
4. Modifica righe esistenti invece di duplicarle; cancella ciò che non è più vero.
   Mai segreti nel brain.
5. **Commit** dei soli file del brain: `git add brain && git commit -m "Brain: <sintesi>"`,
   poi push sul branch della sessione. Se il brain è un repository a parte, commit e push lì.
6. Rispondi all'utente con 2–4 righe: cosa hai ricordato e da dove si riparte la prossima volta.

Se l'utente dice «ricordati che …», salva subito quella cosa nel file giusto (passo 1),
fai commit e conferma in una riga.
