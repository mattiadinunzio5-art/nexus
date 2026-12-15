# Intervento tecnico: quattro aree prioritarie

Stato del lavoro sul branch `codex/mattia-lavoro`. Nessuna modifica è stata applicata a `main`; la migrazione Supabase è proposta nel repository ma non è stata eseguita su alcun database remoto. Nessun deploy.

| Area | Modifiche | Test | Stato reale |
| --- | --- | --- | --- |
| Supabase | Migrazione 0022 revoca i privilegi pubblici sulle tabelle, sequenze e funzioni; privilegi predefiniti limitati per gli oggetti creati dal ruolo della migrazione. Passaggi dashboard e query di controllo sotto. | Test SQLite; test PostgreSQL solo se è configurato `NEXUS_TEST_PG`. Non è stata interrogata la dashboard. | PARZIALMENTE RISOLTO |
| Fonti e licenze | Ogni osservazione restituita conserva serie, identificativo, fonte, URL e stato della licenza; le evidenze economiche e documentali della War Room riportano provenienza e stato. Le note utente e gli upload personali restano non verificati e ammessi negli archivi privati. | Regressioni su upload personale, metadati di licenza, isolamento e War Room. | PARZIALMENTE RISOLTO |
| AI e costi | Lock DB tra processi sulle prenotazioni; contatori giornalieri per richieste, token, errori, spesa stimata e costo riservato. Budget in euro configurabili per utente e piattaforma. L'AI condivisa si blocca se manca una tariffa esatta per uno dei modelli raggiungibili. | Test del tetto complessivo, prenotazione costi, modello senza tariffa e ultimo slot concorrente; suite frontend e backend elencate nella consegna PR. | PARZIALMENTE RISOLTO |
| Asset social | Inventario e procedura di migrazione preparata; nessun originale spostato, cancellato o rinominato. I calendari Instagram/TikTok contengono URL raw GitHub legati a commit e i materiali sono serviti anche da percorsi pubblici del sito/app. | Verifica statica dei riferimenti e build del sito/app; nessuna migrazione remota senza destinazione disponibile. | PARZIALMENTE RISOLTO |

## 1. Supabase

Il dato più recente presente nel repository è il controllo in sola lettura del 13/12/2026 in [`SICUREZZA.md`](SICUREZZA.md): 39 tabelle `public` con RLS attiva e senza policy, nessun accesso di riga ai ruoli `anon`/`authenticated`, bucket privati senza policy e backend collegato direttamente al database. Quel controllo segnalava ancora privilegi `TRUNCATE`, `REFERENCES`, `TRIGGER` e Leaked Password Protection disattivata. Il dato non è stato riconfermato sul progetto remoto il 14/12/2026.

La migrazione `0022_public_roles` è idempotente e non fa nulla su SQLite. Su PostgreSQL revoca i privilegi di `anon` e `authenticated` su tabelle, sequenze e funzioni esistenti, e i privilegi predefiniti per i futuri oggetti del ruolo che esegue la migrazione. Revoca anche l'esecuzione delle funzioni a `PUBLIC`, coerentemente con l'architettura server-only descritta in `SICUREZZA.md`. Il downgrade è intenzionalmente vuoto: non ripristina permessi ampi senza conoscere i grant originari.

Prima di applicarla all'ambiente Supabase, l'operatore deve confermare che il backend usa una connessione DB proprietaria degli oggetti e che nessun client browser usa RPC nel schema `public`. La migrazione non è stata eseguita. La modifica di Leaked Password Protection richiede accesso dashboard: aprire il progetto Supabase → Authentication → Password security / Passwords → abilitare **Leaked password protection** e salvare. La disponibilità dipende dal piano del progetto; vedere la [documentazione Supabase sulla sicurezza delle password](https://supabase.com/docs/guides/auth/password-security).

Query di verifica da eseguire in SQL Editor prima e dopo la migrazione:

```sql
-- Grant correnti su tabelle e viste nello schema API public
select table_name, grantee, privilege_type
from information_schema.role_table_grants
where table_schema = 'public' and grantee in ('anon', 'authenticated')
order by table_name, grantee, privilege_type;

-- Stato RLS e policy effettive
select c.relname as table_name, c.relrowsecurity as rls_enabled, c.relforcerowsecurity as rls_forced,
       count(p.policyname) as policy_count
from pg_class c join pg_namespace n on n.oid = c.relnamespace
left join pg_policies p on p.schemaname = n.nspname and p.tablename = c.relname
where n.nspname = 'public' and c.relkind in ('r', 'p')
group by c.relname, c.relrowsecurity, c.relforcerowsecurity order by c.relname;

-- Privilegi EXECUTE espliciti o ereditati via PUBLIC su funzioni public
select p.oid::regprocedure as function_name, grantee.rolname as grantee,
       privilege.privilege_type
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
cross join lateral aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) privilege
left join pg_roles grantee on grantee.oid = privilege.grantee
where n.nspname = 'public' and privilege.privilege_type = 'EXECUTE'
  and (privilege.grantee = 0 or grantee.rolname in ('anon', 'authenticated'))
order by 1, 2;
```

Verificare inoltre gli oggetti futuri: `ALTER DEFAULT PRIVILEGES` vale solo per il ruolo che la esegue. Se esistono altri owner che creano oggetti nello schema, eseguire per ciascuno i tre comandi `ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA public REVOKE ...` della migrazione. Non aggiungere policy `USING (true)`. RLS non sostituisce i grant SQL; controllarli entrambi.

## 2. Fonti e licenze

Lo schema `SeriesOut` già espone `license_id` e `license_status`; il dettaglio di ogni osservazione e le risposte delle analisi ora portano anche l'identificativo della serie e i dati di fonte/licenza necessari a mantenere il legame se vengono estratti o trasformati. La War Room include ID esterno, connettore, URL, data di acquisizione, ID della licenza e stato nel record di evidenza. Le evidenze documentali derivano dallo stato della licenza del documento; `user_declared`, `not_declared` e `restricted` non vengono promossi a `verified`.

Le serie CSV e i documenti personali restano importabili negli archivi privati senza una licenza dichiarata. La Biblioteca condivisa conserva i controlli già presenti sulle licenze registrate e sulla redistribuzione. Le osservazioni ereditano la provenienza tramite la serie padre; non esiste una licenza separata per singolo punto quando il connettore fornisce un'unica serie.

## 3. AI e costi

La configurazione tariffaria è un JSON di tariffe esplicite per modello, espresso in euro per milione di token, per esempio come forma (senza importi precompilati):

```json
NEXUS_AI_TOKEN_PRICES_EUR_PER_1M={"<model-id>": {"input": <eur-per-million>, "output": <eur-per-million>}}
```

Inserire solo tariffe verificate dall'amministratore sulle condizioni del provider. Non sono incluse tariffe predefinite, tassi di cambio o prezzi presunti. L'endpoint `/api/agents/ai/platform` accetta budget giornaliero totale e per utente, entrambi impostabili insieme o lasciati vuoti. L'AI condivisa viene bloccata se manca una tariffa esatta per ciascun modello raggiungibile, anche quando i budget sono disattivati: così i consumi non vengono presentati come spesa verificata senza una tariffa configurata. Questa configurazione va completata prima di abilitare l'AI condivisa.

Prima dell'invio viene prenotato un costo conservativo basato sui byte UTF-8 del prompt, un margine fisso di framing e fino a 16.000 token di output; il lock del record utente e dell'amministratore protegge la prenotazione sia su SQLite che su PostgreSQL. Alla risposta vengono registrati i token dichiarati dal provider e la spesa stimata; in caso di errore il conteggio richiesta/errore viene salvato e il costo riservato resta conteggiato prudenzialmente. L'amministratore vede i consumi aggregati; gli utenti vedono solo il proprio consumo.

La spesa resta una stima applicativa: il dato del provider, le tariffe e l'eventuale fatturazione effettiva non sono verificati da NEXUS. Gli endpoint personali con chiavi proprie non sono addebitati alla piattaforma e non sono soggetti ai budget condivisi. Restano attivi i limiti richieste/token esistenti per l'AI condivisa. La prenotazione usa un margine conservativo di input e output, ma eventuali fee non-token del provider non sono modellate.

## 4. Asset social

La ricognizione ha trovato 173 file (circa 165 MiB) in `social/reels`, 43 file (circa 577 MiB) in `social/youtube`, 2 file (circa 8,6 MiB) in `website/public/video` e 6 file (circa 23,9 MiB) in `frontend/public/lessons`. I calendari di Instagram e TikTok riferiscono i reel tramite percorsi GitHub raw con commit fissato. I file in `website/public` e `frontend/public` sono serviti da URL del sito/app. Quindi spostarli ora cambierebbe riferimenti pubblici o richiederebbe una fase di compatibilità.

Procedura di migrazione proposta quando è disponibile un archivio/storage esterno autorizzato:

1. Esportare un manifest con percorso, dimensione e SHA-256 per tutti i media attuali e conservarlo nell'archivio editoriale.
2. Copiare gli originali nello storage esterno senza modificare i file nel repository; confrontare dimensioni e SHA-256 prima/dopo.
3. Configurare il CDN/storage con URL stabili e cache; non inventare URL, bucket o credenziali nel repository.
4. Aggiornare calendari e riferimenti web/app con una mappa da URL storico a nuovo URL; mantenere redirect o proxy sui percorsi pubblici esistenti.
5. Pubblicare la nuova configurazione solo dopo aver verificato gli URL su Instagram, TikTok, YouTube, app e sito; conservare gli originali fino alla verifica completa.

Questo repository non contiene una destinazione esterna né credenziali per lo storage. Nessun originale è stato modificato.

## Test e consegna

### Verifiche eseguite

| Verifica | Esito |
| --- | --- |
| Suite backend completa su SQLite (`pytest -q --tb=short`) | PASS |
| Test mirati AI, licenze, finanza e provenienza | PASS |
| Frontend Vitest | PASS — 25 file, 75 test |
| Frontend typecheck e build Vite | PASS — chunk principale 1,2 MB minificato (avviso di dimensione) |
| Sito Vitest | PASS — 1 file, 15 test |
| Sito typecheck e build Vite | PASS — sitemap/canonical omessi perché `SITE_URL` non è impostato |
| PostgreSQL: migrazione, isolamento/permessi, backup e ripristino | NON VERIFICABILE — `NEXUS_TEST_PG`, Docker e `psql` non disponibili nell'ambiente |
| Dashboard Supabase, RLS/grant live e Leaked Password Protection | NON VERIFICABILE — accesso remoto non disponibile; seguire i passaggi sopra |

### Configurazioni e procedure manuali

* Prima di abilitare l'AI condivisa, configurare `NEXUS_AI_TOKEN_PRICES_EUR_PER_1M` con tariffe in EUR verificate dall'amministratore per ogni modello/fallback che il provider può usare; impostare insieme i budget giornalieri utente e piattaforma nell'area Sistema. Senza copertura tariffaria completa le chiamate condivise sono bloccate.
* Sulla dashboard Supabase abilitare Leaked Password Protection come indicato nella sezione 1.
* Prima di applicare `0022`, verificare i grant, confermare che il backend usa una connessione proprietaria degli oggetti e registrare i grant correnti per un eventuale ripristino manuale. Verificare anche eventuali client browser che usano RPC; la migrazione revoca i grant dei ruoli pubblici e l'esecuzione delle funzioni a `PUBLIC`.
* PostgreSQL va testato con un ambiente dedicato prima dell'applicazione Supabase, includendo fixture di isolamento tra due account, ispezione dei grant e un ciclo `pg_dump`/restore.
* I media restano nel repository fino a quando l'operatore non fornisce storage editoriale/CDN autorizzato e URL stabili; seguire la procedura della sezione 4.

### Differenze architetturali e rischi residui

* Nessuna nuova tabella o dipendenza applicativa: lo schema usa le preferenze esistenti per contatori e configurazione AI; le tariffe arrivano da `Settings`; provenienza e licenza sono aggiunte alle risposte/evidenze esistenti. La migrazione 0022 è PostgreSQL-only e SQLite no-op.
* Le credenziali proprie dei provider AI restano fuori dal budget condiviso NEXUS perché la fatturazione è diretta al proprietario della chiave. Non sono introdotti pagamenti o abbonamenti.
* Il costo AI è una stima per token; fee non-token del provider e fattura esterna non sono riconciliate. Errori provider con costo incerto conservano la riserva a fini prudenziali.
* Il downgrade della migrazione Supabase è vuoto intenzionalmente: i grant esatti vanno ripristinati manualmente da una registrazione precedente.
* La verifica legale delle fonti già registrate non copre ogni singolo elemento di fonte. Gli upload personali restano non verificati e ammessi negli archivi privati.
* Nessuna destinazione multimediale esterna è configurata; migrare ora romperebbe riferimenti GitHub raw o URL statici.

Il branch non è stato unito né distribuito. La verifica live Supabase, l'abilitazione password e la migrazione dei media non sono dichiarate risolte dal solo codice.

Aggiornamento 15/12/2026: `social/`, `scripts/instagram` e `scripts/tiktok` sono stati spostati nel repository pubblico `mattiadinunzio5-art/nexus-social`; calendari e attività di pubblicazione puntano ai link raw del nuovo repository. I link raw già usati, fissati a un commit di questo repository, restano validi perché la cronologia non è stata riscritta.
