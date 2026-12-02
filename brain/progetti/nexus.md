# Progetto: NEXUS (piattaforma)

Repository `mattiadinunzio5-art/nexus`. Historical & Financial Intelligence Platform.
Panoramica completa in `README.md`; architettura in `docs/ARCHITECTURE.md`; idee future in `docs/ROADMAP.md`.

## Stack e comandi
- Backend: Python ≥3.11, FastAPI, Alembic (`backend/`). Frontend app: Vite + TS (`frontend/`).
  Sito vetrina: Vite (`website/`, versione EN + `/it`).
- `scripts/setup.sh` (installazione), `scripts/dev.sh` (backend :8000, frontend :5173),
  `scripts/test.sh` (test). Python sempre tramite `scripts/py.sh`.
- CI: `.github/workflows/tests.yml` (backend SQLite + PostgreSQL, app, sito).
- Online: Render (API, si addormenta dopo 15 min) + Supabase + Vercel — vedi `docs/ONLINE.md`.

## Moduli
A Historical Intelligence · B Financial Intelligence · C Time Machine · D Knowledge Graph ·
E Research War Room · F Economic Laboratory · G Research Studio · H Business.
Più: Biblioteca NEXUS (dati aperti), Discovery Intelligence, bibliografia con verifica Crossref.

## Decisioni in vigore
- Pagamenti futuri con Paddle, non Stripe.
- Modello AI predefinito per il provider Anthropic: quello più recente disponibile.
- Discovery: anomalie e problemi cronologici filtrati sul periodo della domanda (PR #45, #46).
- Crossref: un titolo di capitolo con «(Autore) pagina» non è una discordanza (PR #47).
