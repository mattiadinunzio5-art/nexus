# NEXUS SOCIAL 2.0 — audit tecnico dei connettori (28/12/2026)

Stato: verifica in sola lettura. Nessuna pubblicazione, nessuna modifica alle programmazioni esistenti, nessun merge. Le statistiche degli account sono private e non compaiono qui.

## 1. Matrice dei connettori

Classi: **A** utilizzato e verificato · **B** collegato ma non testato · **C** disponibile ma non collegato · **D** non necessario.

| Connettore | Classe | Cosa ho verificato oggi (sola lettura) | Limiti e note |
|---|---|---|---|
| Buffer | A | Query account/organizzazione e coda YouTube: ok | Piano gratuito: max 10 post in coda per canale. YouTube: 1 caricamento ogni 24 h. Nessun campo tag/playlist/miniatura |
| Meta Graph API (Instagram) | A | Lettura profilo, media e insights per reel (reach, views, salvataggi, condivisioni): ok | Non permette DM o commenti verso account altrui. Pubblicazione già usata dalle routine |
| GitHub (`gh api`) | A | Lettura repo e rami: ok | Solo repo `nexus` e `nexus-social`. Il ramo `social-2.0-product` non esisteva: creato da `main` |
| Google Drive | A | Ricerca file e cartelle: ok; backup del codice caricato il 26/12 | Struttura attuale: cartelle «NEXUS», «NEXUS – Giro 2 (backup)», «Nexus Video» (sola lettura per questo connettore) + file sparsi in radice. Non è un archivio operativo dei materiali creativi |
| Claude Code Remote | A | Routine e promemoria attivi | Coordinatore già in uso (produzione sabato, analisi domenica, promemoria) |
| Metricool | A (analytics) | Brand `nexus.analytic` con Instagram e TikTok collegati; metriche TikTok per video disponibili: views, reach, like, commenti, condivisioni, salvataggi, tempo medio di visione, % visione completa, origine delle visualizzazioni (For You, profilo, ricerca…) | YouTube non collegato al brand. Usare solo per analisi, non per programmare (resta Buffer) |
| Gmail | B | Accesso alla casella verificato (elenco etichette, nessun messaggio letto) | Non invia nulla senza richiesta esplicita. Non serve al flusso video |
| ElevenLabs | B | Chiave iniettata dal proxy; piano **gratuito**, 10.000 caratteri/mese, 0 usati | Confronto con Kokoro possibile a costo zero; non attivare piani a pagamento |
| Canva | B | Connesso, nessun Brand Kit configurato | Va creato dall'utente (non da questo connettore) |
| Figma | B | Connesso, piano starter, posto «View» | Posto in sola visualizzazione: non adatto a creare file senza passare a un posto di modifica (potenziale costo) |
| Picsart | B | Connesso, 5 crediti, si rinnovano il 4/1/2027 | Crediti troppo pochi per produzione regolare |
| Cardboard | B | Connesso, piano gratuito: 3 esportazioni, 40 crediti, **filigrana attiva** | La filigrana lo esclude dalla produzione pubblicata |
| Descript | B | Connesso a un drive; nessun progetto verificato | Piano e limiti non verificati; richiede upload manuale di media |
| HyperFrames (HeyGen, connettore) | B | Connesso, nessun progetto | Genera da descrizione: costi/crediti non verificati. Diverso dalla CLI locale HyperFrames (vedi sotto) |
| Stewdio | B | Connesso, nessuna skill | Uso non chiaro per il progetto |
| ElevenLabs/Higgsfield per immagini IA | C | Higgsfield non collegato | Non usare: le immagini generate non sono foto d'archivio verificabili |
| TikTok (lettura diretta) | C | Nessuna API diretta | Lettura via Metricool; programmazione via Buffer |
| YouTube Data API | C | Credenziali OAuth perse il 19/12 | Servono tag, playlist, miniature e statistiche: richiede nuovo accesso OAuth da parte dell'utente |
| Vercel | D (per i social) | Progetti `nexus` e `nexus-gda2` presenti | Ospita la demo: non modificare per esigenze social |
| Supabase | D (per i social) | Progetto `nexus` attivo | Backend dell'applicazione: non toccare |
| Lyfta | D | — | Estraneo al progetto |

## 2. Architettura tecnica aggiornata

```
Fonti ufficiali (NBER, Fed, Banca Mondiale, Eurostat, BCE, OCSE, FMI, LOC)
        │  dati e foto verificati (credito in descrizione)
        ▼
script.json ──► Kokoro (voce, gratuita, locale) ──► voce.json (battute temporizzate)
        │
        ▼
generatore HTML (HyperFrames CLI locale, GSAP) ──► lint + snapshot ──► render MP4 ──► +3 dB
        │
        ▼
repo nexus-social (video, copertine, calendari)  ◄── backup codice su Drive
        │
        ├─► Buffer ──► YouTube (1/giorno, 20:45) e TikTok
        └─► Meta Graph API ──► Instagram
Analisi: Meta insights (Instagram) + Metricool (TikTok) + Buffer (stato coda)
Coordinamento: routine Claude Code Remote
```

Punti fermi: Buffer programma TikTok e YouTube; Meta Graph pubblica su Instagram; Kokoro resta la voce; il motore video è la CLI locale HyperFrames (gratuita, già verificata fino al render).

## 3. Da mantenere
Buffer, Meta Graph API, GitHub, Google Drive (solo backup), Claude Code Remote, Kokoro, HyperFrames CLI locale, Metricool (solo analisi).

## 4. Da testare (a costo zero, uno alla volta)
- **ElevenLabs piano gratuito**: stesso testo di un Short con Kokoro e con ElevenLabs, confronto a orecchio. Max 10.000 caratteri/mese (circa 15 Short).
- **Canva**: solo se l'utente crea un Brand Kit; poi test per copertine e miniature.
- **Figma**: solo per un sistema grafico se esiste un posto di modifica gratuito; altrimenti non usare.
- **Descript**: test di trascrizione/sottotitoli su un video già pronto, solo se il piano è gratuito.
- **Metricool**: confronto con Meta insights per verificare coerenza dei numeri Instagram.

## 5. Da non utilizzare
- **Cardboard** (filigrana sul piano gratuito).
- **Picsart** (5 crediti).
- **Stewdio** e **HyperFrames/HeyGen connettore** per la produzione: non portano un vantaggio chiaro sulla CLI locale e hanno costi non verificati.
- **Higgsfield** o altre immagini generate per contenuti storici.
- Strumenti duplicati: un solo motore video, una sola voce, una sola coda.

## 6. Costi aggiuntivi (anche potenziali)
Costo attuale: zero. Possibili costi se si cambia strategia (prezzi da verificare, non assunti):
- Buffer a pagamento: più post in coda e più canali.
- ElevenLabs a pagamento: oltre 10.000 caratteri/mese.
- Cardboard a pagamento: rimozione filigrana, più esportazioni.
- Picsart: crediti aggiuntivi.
- Figma: posto di modifica.
- Metricool a pagamento: più funzioni e storico.
Nessuna sottoscrizione è stata richiesta.

## 7. Primo workflow completo — video dimostrativo di NEXUS (30–45 s)
Obiettivo: mostrare UNA funzione reale (es. Financial Intelligence → Compare series) con la sua interfaccia ricostruita in animazione.

| # | Passo | Strumento | Output | Manuale? |
|---|---|---|---|---|
| 1 | Scegliere funzione e tema; verificare dati e foto | Fonti ufficiali + LOC | tabella dati, foto «No known restrictions» | No |
| 2 | Catturare riferimenti della demo (solo per vedere testi/layout reali, mai come video) | Browser headless sulla demo pubblica | immagini di riferimento private | No |
| 3 | Scrivere `script.json` (7 battute, ≤ 45 s) | — | testo | No |
| 4 | Voce | Kokoro (`kit/voce.py`) | voce + fondo, `voce.json` | No |
| 5 | Generatore HTML (foto con camera e grana, finestra NEXUS animata, numero forte entro 0,5 s) | HyperFrames CLI | `index.html` | No |
| 6 | Lint 0 errori + snapshot di ogni scena | HyperFrames CLI | controllo visivo | Controllo visivo |
| 7 | Render + normalizzazione audio | HyperFrames CLI + ffmpeg | MP4 −21 dB | No |
| 8 | Copertina, didascalie, riga «Prova tu» con UTM | script | file e calendari | No |
| 9 | **Approvazione dell'utente** | — | via libera | **Sì** |
| 10 | Programmazione | Buffer / Meta Graph | uscita | Solo dopo l'approvazione |

Passi manuali residui: approvazione (9) e controllo visivo (6). Il passo 10 non va eseguito per questo audit.

## 8. Divergenze e rischi
- Le routine già attive (produzione del sabato, IG/TikTok, analisi) scrivono calendari e video su `main` di `nexus-social`. Non le ho modificate; se si vuole congelare `main` vanno sospese dall'utente.
- Il piano YouTube è coperto fino al 3/1; Instagram e TikTok seguono i calendari già presenti.
- Non esiste un archivio operativo dei materiali creativi su Drive: la proposta è una cartella `NEXUS Social` con sotto-cartelle `copertine`, `riferimenti`, `backup`, da creare solo con l'approvazione dell'utente.
