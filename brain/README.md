# 🧠 Brain — la memoria di Claude Code

Un sistema che ricorda **chi sei, come lavori e cosa stiamo costruendo**, da una sessione
all'altra e da un progetto all'altro. Claude lo legge all'avvio, lo aggiorna da solo mentre
lavora e a fine lavoro, e la volta dopo riparte dal punto giusto.

## Come funziona

```
avvio sessione ──► hook session-start ──► Claude riceve: stato + scheda progetto + diario + commit
       │
 durante il lavoro ──► Claude scrive subito preferenze, decisioni, lezioni (PROTOCOLLO §2)
       │
 fine lavoro ──► hook stop: «hai lavorato ma non hai aggiornato la memoria» ──► Claude aggiorna
       │                                                                        stato + diario
       └──► commit + push del brain ──► la sessione successiva riparte da qui
```

| File | Cosa contiene | Quando cambia |
|---|---|---|
| `PROTOCOLLO.md` | Le regole che Claude segue con la memoria | Raramente |
| `io/profilo.md` | Chi sei: ruolo, obiettivi, vincoli, strumenti | Quando emerge un fatto stabile |
| `io/metodo.md` | Come lavori: lingua, stile, cosa fare e non fare | A ogni tua correzione |
| `progetti/<nome>.md` | Scheda di ogni progetto: stack, comandi, decisioni | Quando si decide qualcosa |
| `stato.md` | **Il presente**: a che punto siamo e i prossimi passi | A fine di ogni lavoro |
| `diario/AAAA-MM-GG.md` | La storia: cosa si è fatto in ogni sessione | A fine di ogni lavoro |
| `lezioni.md` | Errori da non ripetere, trucchi validi ovunque | Quando si impara qualcosa |
| `hooks/` | Script di avvio e di stop | — |

`CLAUDE.md` alla radice del repository importa protocollo, profilo e metodo; gli hook sono
registrati in `.claude/settings.json`.

## Cosa puoi dire a Claude
- «**continuiamo**» → riparte dal primo dei prossimi passi in `stato.md`.
- «**ricordati che** …» → lo salva subito nel file giusto.
- «**salva**» / `/salva-memoria` → aggiorna stato, diario e schede e fa commit.
- «cosa sai di me?» → legge il brain e te lo riassume; correggilo quando sbaglia.

## Usarlo in tutti i progetti

**Sul tuo computer** (una volta sola, da Git Bash/terminale nella cartella di NEXUS):
```bash
bash brain/install.sh
```
Da quel momento ogni progetto aperto con Claude Code carica il brain e ci scrive.
Per toglierlo: `bash brain/install.sh --remove`.

**Nelle sessioni cloud** (claude.ai/code) il computer è nuovo ogni volta: il brain arriva solo
se è dentro un repository della sessione. Oggi vive in `nexus`, quindi funziona nelle sessioni
su NEXUS. Per averlo anche negli altri progetti cloud conviene spostarlo in un **repository
privato dedicato** (es. `brain`) e aggiungerlo alle sessioni: gli script funzionano uguali,
basta che `BRAIN_DIR` punti alla sua cartella.

## Memoria e branch
Ogni sessione aggiorna il brain sul proprio branch. Finché la PR non è unita a `main`, la
sessione successiva non vedrebbe quegli aggiornamenti: per questo l'hook di avvio segnala i
branch con memoria «non ancora unita», e Claude li legge prima di ripartire.

## Privacy
Il brain contiene informazioni su di te: tienilo in un repository **privato**. Mai token,
password o chiavi: solo *dove* sono salvati.
