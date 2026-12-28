# NEXUS Social 2.0 — routine sospese (28/12/2026)

Autorizzazione dell'utente: sospendere le routine di produzione che scrivono su `main` di `nexus-social`. Nessun file, video, calendario o post programmato è stato modificato o cancellato.

## Sospesa
| Routine | ID | Pianificazione originale | Prossima uscita se riattivata |
|---|---|---|---|
| Produzione settimanale YouTube NEXUS | `trig_011F5BBuLczrBYprv8YHBinP` | sabato 15:13 (Europe/Rome) | sabato 2/1/2027, 15:13 |

Il testo (prompt) e il calendario della routine sono rimasti invariati: è stato cambiato solo lo stato «attiva» → «disattivata».

## Come riattivarla
Chiedere in chat «riattiva la produzione settimanale» (verrà eseguito `update_trigger` con `enabled: true` sull'ID sopra) oppure riattivarla dalle impostazioni delle attività programmate. Nessun'altra modifica è necessaria. Alla riattivazione riprende dal sabato successivo; non recupera i sabati saltati.

## Rimaste attive (non scrivono su `main` di `nexus-social`)
| Routine | ID | Cosa fa | Perché resta attiva |
|---|---|---|---|
| Instagram – reel 12:30 | `trig_011SQcJMNFZUwxGm1KS8ApX5` | pubblica il reel in calendario (solo lettura del repo) | è una pubblicazione già in coda |
| Instagram – reel 19:00 | `trig_01DKDz69VHyNBan7ozv6VzQD` | idem | idem |
| TikTok – rifornisci coda Buffer | `trig_01ENfuxsgjJVg7qvz4pMq9BA` | programma su Buffer dal calendario (solo lettura) | è una pubblicazione già in coda |
| Giro unico del mattino, Revisione settimanale, promemoria, Caso del mese | vari | dashboard, email, sito | non coinvolte |

## Rischi aperti
1. **Analisi settimanale social** (`trig_018zKbwC3qk9gKxe1a5uVVcg`, domenica 20:41): al punto 4 può fare commit e push su `main` di `nexus-social` (spostare orari o anticipare video) se un orario rende +30%. Non l'ho modificata (non coinvolta dalla sospensione); il rischio è basso perché le soglie non sono state raggiunte, ma resta. Decisione richiesta all'utente.
2. **Riscrittura cronologia NEXUS (video social)** (`trig_019XdkPJGd3M5rgXZUgSV5dF`, promemoria del 30/12): riscrive la storia del repo `nexus` con push forzato di tutti i rami, `main` compreso. Non è una routine di produzione e non l'ho toccata, ma incide su `main` di `nexus` e sul ramo `social-2.0-product`. Decisione richiesta all'utente prima del 30/12.
3. **Copertura dei contenuti**: senza la produzione del sabato, YouTube ha video fino al 3/1, Instagram e TikTok fino al 3/1 (calendari). Dal 4/1 non uscirà nulla di nuovo.
4. Il backup del codice privato su Drive non si aggiorna più in automatico (era un passo della produzione).
5. Le analisi domenicali continuano, ma non ci sono nuovi video da confrontare dopo il 3/1.
