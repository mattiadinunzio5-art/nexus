#!/usr/bin/env bash
# Hook SessionStart: mette nel contesto di Claude la memoria utile per ripartire.
# Tutto ciò che stampa su stdout diventa contesto della sessione.
set -u
HOOK_INPUT="$(cat 2>/dev/null || true)"
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

BRAIN="$(brain_dir)"
SESSION_ID="$(json_field session_id)"
CWD="$(json_field cwd)"; CWD="${CWD:-${CLAUDE_PROJECT_DIR:-$PWD}}"
SOURCE="$(json_field source)"

# Segna l'inizio della sessione per l'hook di stop (solo all'avvio vero, non dopo /compact).
if [ "$SOURCE" != "compact" ] || [ ! -f "$(marker_file "$SESSION_ID")" ]; then
  date +%s > "$(marker_file "$SESSION_ID")" 2>/dev/null || true
fi

PROJECT_ROOT="$(git -C "$CWD" rev-parse --show-toplevel 2>/dev/null || echo "$CWD")"
PROJECT="$(basename "$PROJECT_ROOT")"

# Installazione globale (~/.claude): se il progetto ha già i suoi hook del brain, lascia fare a loro.
if [ "${BRAIN_SCOPE:-}" = "global" ] && [ -f "$PROJECT_ROOT/brain/hooks/session-start.sh" ] \
   && grep -qs "brain/hooks/session-start.sh" "$PROJECT_ROOT/.claude/settings.json"; then
  exit 0
fi
BRAIN_REPO="$(git -C "$BRAIN" rev-parse --show-toplevel 2>/dev/null || true)"

# Se il brain è un repository a parte, prendi l'ultima versione (senza mai bloccare l'avvio).
if [ -n "$BRAIN_REPO" ] && [ "$BRAIN_REPO" != "$PROJECT_ROOT" ]; then
  with_timeout 15 git -C "$BRAIN_REPO" pull -q --ff-only >/dev/null 2>&1 || true
fi

section() { printf '\n===== %s =====\n' "$1"; }

echo "🧠 BRAIN — memoria persistente di Claude ($BRAIN)"
echo "Progetto corrente: $PROJECT ($PROJECT_ROOT) · avvio: ${SOURCE:-startup} · oggi: $(date +%F)"
echo "Segui brain/PROTOCOLLO.md: riparti da «Prossimi passi», aggiorna la memoria mentre lavori e a fine lavoro."

section "STATO (brain/stato.md)"
cat "$BRAIN/stato.md" 2>/dev/null || echo "(stato.md mancante: crealo)"

section "SCHEDE DEL PROGETTO"
found=0
for f in "$BRAIN"/progetti/"$PROJECT".md "$BRAIN"/progetti/"$PROJECT"-*.md; do
  [ -f "$f" ] || continue
  found=1; printf -- '--- %s ---\n' "${f#"$BRAIN"/}"; cat "$f"; echo
done
if [ "$found" = 0 ]; then
  echo "Nessuna scheda per «$PROJECT». Creala in brain/progetti/$PROJECT.md durante questa sessione."
  echo "Progetti conosciuti: $(ls "$BRAIN/progetti" 2>/dev/null | sed 's/\.md$//' | tr '\n' ' ')"
fi

section "ULTIME VOCI DEL DIARIO"
for f in $(ls -1 "$BRAIN"/diario/*.md 2>/dev/null | sort | tail -n 2); do
  printf -- '--- %s ---\n' "${f#"$BRAIN"/}"; tail -n 40 "$f"; echo
done

if git -C "$PROJECT_ROOT" rev-parse >/dev/null 2>&1; then
  section "COMMIT RECENTI IN $PROJECT"
  git -C "$PROJECT_ROOT" log -n 10 --date=short --format='%ad %h %s' 2>/dev/null
  changes="$(git -C "$PROJECT_ROOT" status --porcelain 2>/dev/null | head -n 15)"
  [ -n "$changes" ] && { echo "Modifiche non salvate:"; echo "$changes"; }
fi

# Memoria scritta su altri branch e non ancora unita (es. PR non ancora fuse).
if [ -n "$BRAIN_REPO" ]; then
  prefix="$(git -C "$BRAIN" rev-parse --show-prefix 2>/dev/null)"; prefix="${prefix:-.}"
  with_timeout 15 git -C "$BRAIN_REPO" fetch -q origin >/dev/null 2>&1 || true
  pending=""
  for br in $(git -C "$BRAIN_REPO" for-each-ref --format='%(refname:short)' \
               --sort=-committerdate refs/remotes/origin 2>/dev/null | head -n 30); do
    case "$br" in origin/HEAD|origin) continue;; esac
    # Solo branch aggiornati negli ultimi 21 giorni.
    ct="$(git -C "$BRAIN_REPO" log -1 --format=%ct "$br" 2>/dev/null || echo 0)"
    [ $(( $(date +%s) - ct )) -gt 1814400 ] && continue
    git -C "$BRAIN_REPO" merge-base --is-ancestor "$br" HEAD 2>/dev/null && continue
    base="$(git -C "$BRAIN_REPO" merge-base HEAD "$br" 2>/dev/null)" || continue
    git -C "$BRAIN_REPO" diff --quiet "$base" "$br" -- "$prefix" 2>/dev/null && continue
    pending="$pending  - $br (leggi con: git show $br:${prefix%/}/stato.md)\n"
  done
  if [ -n "$pending" ]; then
    section "MEMORIA NON ANCORA UNITA"
    echo "Questi branch hanno aggiornamenti del brain che non sono qui (probabile PR non fusa):"
    printf '%b' "$pending"
    echo "Leggili prima di ripartire e, se ancora validi, riportali nel brain di questo branch."
  fi
fi
exit 0
