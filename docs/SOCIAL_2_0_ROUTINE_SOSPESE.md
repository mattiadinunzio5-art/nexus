# NEXUS Social 2.0 — routine sospese (28/12/2026)

Autorizzazione dell'utente: sospendere le routine di produzione che scrivono su `main` di `nexus-social`. Nessun file, video, calendario o post programmato è stato modificato o cancellato.

## Sospese
| Routine | ID | Pianificazione originale | Prossima uscita se riattivata |
|---|---|---|---|
| Produzione settimanale YouTube NEXUS | `trig_011F5BBuLczrBYprv8YHBinP` | sabato 15:13 (Europe/Rome) | sabato 2/1/2027, 15:13 |

| Analisi settimanale social NEXUS | `trig_018zKbwC3qk9gKxe1a5uVVcg` | domenica 20:41 | domenica 3/1/2027, 20:41 |
| Riscrittura cronologia NEXUS (video social) | `trig_019XdkPJGd3M5rgXZUgSV5dF` | promemoria singolo, 30/12/2026 14:17 UTC | 30/12 14:17 UTC (data passata se riattivato dopo) |

Il testo (prompt) e il calendario della routine sono rimasti invariati: è stato cambiato solo lo stato «attiva» → «disattivata».

## Come riattivarla
**Attenzione:** la riscrittura della cronologia esegue un push forzato su tutti i rami di `nexus`, `main` compreso, e riscrive anche `social-2.0-product`: riattivarla solo con approvazione esplicita e dopo aver preservato il ramo.

Chiedere in chat «riattiva la produzione settimanale» (o l'analisi settimanale) (verrà eseguito `update_trigger` con `enabled: true` sull'ID sopra) oppure riattivarla dalle impostazioni delle attività programmate. Nessun'altra modifica è necessaria. Alla riattivazione riprende dal sabato successivo; non recupera i sabati saltati.

## Rimaste attive (non scrivono su `main` di `nexus-social`)
| Routine | ID | Cosa fa | Perché resta attiva |
|---|---|---|---|
| Instagram – reel 12:30 | `trig_011SQcJMNFZUwxGm1KS8ApX5` | pubblica il reel in calendario (solo lettura del repo) | è una pubblicazione già in coda |
| Instagram – reel 19:00 | `trig_01DKDz69VHyNBan7ozv6VzQD` | idem | idem |
| TikTok – rifornisci coda Buffer | `trig_01ENfuxsgjJVg7qvz4pMq9BA` | programma su Buffer dal calendario (solo lettura) | è una pubblicazione già in coda |
| Giro unico del mattino, Revisione settimanale, promemoria, Caso del mese | vari | dashboard, email, sito | non coinvolte |

## Backup su Drive (28/12)
Il backup faceva parte della produzione settimanale (passo 5), quindi si è fermato con la sospensione. Ora è una routine separata, `trig_01T1NcVcRJ8LtRmYhLYsxBot` (domenica 22:37), che carica un nuovo file datato senza cancellare né sovrascrivere nulla, salta se il contenuto non è cambiato (impronta salvata sul file) e non carica se la cartella privata manca o se trova segreti. Ultimo backup di prova verificato: `NEXUS privato - backup codice 2026-12-28.tgz` (impronta identica dopo il download).

## Rischi aperti
1. (risolto il 28/12: analisi settimanale sospesa)
2. (risolto il 28/12: riscrittura cronologia sospesa)
3. **Copertura dei contenuti**: senza la produzione del sabato, YouTube ha video fino al 3/1, Instagram e TikTok fino al 3/1 (calendari). Dal 4/1 non uscirà nulla di nuovo.
4. Il backup del codice privato su Drive ora è una routine separata (vedi sopra).
5. Senza l'analisi domenicale non c'è più lettura periodica dei risultati social.
