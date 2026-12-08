"""Coda persistente delle ricerche della War Room, nel database (nessun servizio esterno).

Ogni ricerca è una riga di `research_runs` con stato, tentativi, battito del worker e checkpoint delle fasi.
- Presa in carico atomica (UPDATE condizionato): la stessa ricerca non può essere eseguita due volte.
- Battito (`heartbeat_at`) a ogni passo: una ricerca «in esecuzione» senza battito da LEASE secondi è orfana
  (server riavviato o caduto) e viene ripresa dall'ultima fase completata.
- Errori temporanei: nuovo tentativo dopo un'attesa crescente, fino a MAX_ATTEMPTS.
- Tempo massimo complessivo: oltre RUN_TIMEOUT la ricerca è chiusa con un errore esplicito.
- Il worker gira in un thread a parte: le richieste HTTP non aspettano le ricerche.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..core.logging import logger
from ..database.base import utcnow
from ..database.session import Database
from ..models import ResearchRun

LEASE_SECONDS = 120
MAX_ATTEMPTS = 3
RUN_TIMEOUT = timedelta(minutes=90)  # con l'AI gratuita una ricerca può fare molte pause per i limiti del fornitore
BACKOFF_SECONDS = (0, 30, 120)


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


def _claimable(now: datetime):
    stale = now - timedelta(seconds=LEASE_SECONDS)
    return or_(
        and_(ResearchRun.status == "queued", or_(ResearchRun.next_attempt_at.is_(None), ResearchRun.next_attempt_at <= now)),
        and_(ResearchRun.status == "running", or_(ResearchRun.heartbeat_at.is_(None), ResearchRun.heartbeat_at < stale)),
    )


def claim(db: Session, run_id: int | None = None) -> ResearchRun | None:
    """Prende in carico una ricerca (quella indicata o la più vecchia in attesa); None se non ce n'è o è già presa."""
    now = utcnow()
    ids = [run_id] if run_id is not None else list(
        db.scalars(select(ResearchRun.id).where(_claimable(now)).order_by(ResearchRun.id).limit(5)))
    for rid in ids:
        res = db.execute(update(ResearchRun).where(ResearchRun.id == rid, _claimable(now))
                         .values(status="running", heartbeat_at=now, attempts=ResearchRun.attempts + 1)
                         .execution_options(synchronize_session=False))
        db.commit()
        if res.rowcount == 1:
            run = db.get(ResearchRun, rid)
            db.refresh(run)
            return run
    return None


def _fail(db: Session, run: ResearchRun, message: str) -> None:
    run.status, run.error, run.finished_at = "failed", message[:2000], utcnow()
    db.commit()


def process(database: Database, settings: Settings, run_id: int | None = None) -> bool:
    """Esegue una ricerca presa dalla coda. Vero se ne ha trovata una."""
    try:
        return _process(database, settings, run_id)
    finally:
        release_memory()


def _mem_note(run) -> str:
    mem = (run.checkpoint or {}).get("mem") or {}
    if not mem:
        return ""
    last = list(mem)[-1]
    return f" (ultima fase registrata: {last}, memoria {mem[last]} MB)"


def release_memory() -> None:
    """Dopo ogni ricerca: libera gli oggetti e restituisce al sistema la memoria libera (glibc la tratterrebbe).

    Sul piano gratuito (512 MB) la memoria trattenuta da una ricerca si somma a quella della successiva fino al riavvio."""
    import ctypes
    import gc

    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):  # non Linux/glibc: basta gc
        pass


def _process(database: Database, settings: Settings, run_id: int | None = None) -> bool:
    from ..agents import llm, workflow
    from ..models import User
    from . import activity, ai, notifications

    with database.session_factory() as db:
        run = claim(db, run_id)
        if run is None:
            return False
        if run.created_at and utcnow() - _aware(run.created_at) > RUN_TIMEOUT:
            _fail(db, run, f"Tempo massimo superato ({int(RUN_TIMEOUT.total_seconds() // 60)} minuti): la ricerca è stata chiusa. "
                           "I passaggi completati restano visibili; puoi avviarla di nuovo.")
            return True
        if run.attempts > MAX_ATTEMPTS:
            _fail(db, run, f"Ricerca non completata dopo {MAX_ATTEMPTS} tentativi. Ultimo problema: {run.error or 'interruzione del server' + _mem_note(run)}")
            return True
        resumed = bool(run.checkpoint)
        run.started_at = run.started_at or utcnow()
        db.commit()
        user = db.get(User, run.owner_id)
        try:
            client = ai.client_for(db, user, settings) if run.mode == "ai" else None
        except llm.ProviderError as exc:
            _fail(db, run, str(exc))
            return True
        if resumed:
            logger.info("Ripresa della ricerca #%s dalla fase %s (tentativo %s)", run.id, list(run.checkpoint), run.attempts)
        try:
            workflow.execute(db, run, user, settings, client)
        except workflow.RateLimited as exc:
            run = db.get(ResearchRun, run.id)
            wait = int(min(max(exc.retry_after or 30, 10), 300))
            run.attempts = max(0, run.attempts - 1)  # una pausa per i limiti non è un tentativo fallito
            run.status, run.next_attempt_at = "queued", utcnow() + timedelta(seconds=wait)
            run.error = f"In pausa per il limite di richieste del fornitore AI: riprende tra {wait} secondi."
            cp = dict(run.checkpoint or {})
            cp["pauses"] = int(cp.get("pauses", 0)) + 1
            run.checkpoint = cp
            db.commit()
            logger.info("Ricerca #%s in pausa per %ss (limite del fornitore AI)", run.id, wait)
            return True
        except workflow.RetryableError as exc:
            run = db.get(ResearchRun, run.id)
            if run.attempts >= MAX_ATTEMPTS:
                _fail(db, run, f"Ricerca non completata dopo {MAX_ATTEMPTS} tentativi: {exc}")
            else:
                wait = BACKOFF_SECONDS[min(run.attempts, len(BACKOFF_SECONDS) - 1)]
                run.status, run.next_attempt_at = "queued", utcnow() + timedelta(seconds=wait)
                run.error = f"Tentativo {run.attempts} non riuscito ({exc}): nuovo tentativo tra {wait} secondi."
                db.commit()
                logger.warning("Ricerca #%s: errore temporaneo, nuovo tentativo tra %ss: %s", run.id, wait, exc)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.exception("Errore imprevisto nella ricerca #%s", run.id)
            db.rollback()
            _fail(db, db.get(ResearchRun, run.id), f"Errore durante la ricerca: {exc}")
            return True
        activity.record(db, user=None, actor="ai" if run.mode == "ai" else "system", action="research.finish",
                        entity_type="research_run", entity_id=run.id,
                        summary=f"Ricerca #{run.id} terminata: {run.status}" + (" (ripresa dopo un'interruzione)" if resumed else ""))
        if run.status == "awaiting_approval":
            notifications.create(db, user, f"Ricerca #{run.id} pronta per l'approvazione", run.question[:200])
        else:
            notifications.create(db, user, f"Ricerca #{run.id} non riuscita", (run.error or "")[:300], level="error")
        db.commit()
        return True


def requeue_interrupted(db: Session) -> int:
    """All'avvio: le ricerche rimaste «in esecuzione» erano del processo precedente; tornano in coda per riprendere."""
    res = db.execute(update(ResearchRun).where(ResearchRun.status == "running")
                     .values(status="queued", next_attempt_at=None, heartbeat_at=None).execution_options(synchronize_session=False))
    db.commit()
    return res.rowcount or 0


class Worker:
    """Thread che svuota la coda; uno per processo."""

    def __init__(self, database: Database, settings: Settings, interval: float = 3.0):
        self.database, self.settings, self.interval = database, settings, interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="nexus-research-queue", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                while not self._stop.is_set() and process(self.database, self.settings):
                    pass
            except Exception:  # noqa: BLE001 - il worker non deve mai fermarsi
                logger.exception("Errore nel worker della coda delle ricerche")
            try:
                self._periodic()
            except Exception:  # noqa: BLE001
                logger.exception("Errore nel controllo periodico di integrità dei file")
            self._stop.wait(self.interval)

    def _periodic(self) -> None:
        """Controllo di integrità dei file ogni `integrity_interval_hours` ore (registrato in system_checks)."""
        from . import filesafety

        with self.database.session_factory() as db:
            if filesafety.due(db, self.settings):
                filesafety.run_check(db, self.settings, "scheduled")


# --- Worker in un processo separato ---------------------------------------------------------------------------------


def _lower_priority() -> None:
    """Il figlio cede la CPU all'API (nice) e, se la memoria finisce, è lui il primo a essere fermato dal sistema
    (oom_score_adj): l'API resta su e il supervisore lo riavvia."""
    import os

    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("800")
    except OSError:
        pass


def worker_main() -> None:
    """Punto d'ingresso del processo della coda: legge le impostazioni dall'ambiente e svuota la coda per sempre."""
    from ..core.config import get_settings
    from ..core.logging import configure_logging

    _lower_priority()
    settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(settings.database_url)
    logger.info("Processo della coda delle ricerche avviato (pid %s)", __import__("os").getpid())
    Worker(database, settings)._loop()


class ProcessWorker:
    """Supervisore nel processo dell'API: avvia il processo della coda e lo riavvia se si ferma (es. memoria esaurita)."""

    def __init__(self, check_every: float = 10.0):
        self.check_every = check_every
        self._proc = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.restarts = 0

    def _spawn(self) -> None:
        import gc
        import multiprocessing as mp

        # «fork»: il figlio condivide con l'API le librerie già caricate (circa 230 MB), invece di ricaricarle: sul piano
        # da 512 MB due copie non ci starebbero. gc.freeze evita che il garbage collector tocchi (e quindi copi) le
        # pagine condivise. Il figlio apre la sua connessione al database (worker_main), senza usare quelle dell'API.
        gc.collect()
        gc.freeze()
        self._proc = mp.get_context("fork").Process(target=worker_main, name="nexus-research-worker", daemon=True)
        self._proc.start()
        gc.unfreeze()

    def start(self) -> None:
        self._spawn()
        self._thread = threading.Thread(target=self._watch, name="nexus-worker-supervisor", daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        while not self._stop.wait(self.check_every):
            if self._proc is not None and not self._proc.is_alive():
                self.restarts += 1
                logger.warning("Processo della coda fermo (codice %s): lo riavvio (%s)", self._proc.exitcode, self.restarts)
                self._spawn()

    def alive(self) -> bool:
        return bool(self._proc and self._proc.is_alive())

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._proc is not None and self._proc.is_alive():
            self._proc.terminate()
            self._proc.join(timeout)
