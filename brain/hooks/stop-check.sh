#!/usr/bin/env bash
# Hook Stop: se in questa sessione c'è lavoro più recente dell'ultimo aggiornamento del brain,
# chiede a Claude di aggiornare la memoria prima di fermarsi. Al massimo una volta per turno.
set -u
HOOK_INPUT="$(cat 2>/dev/null || true)"
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

[ "$(json_field stop_hook_active)" = "true" ] && exit 0

BRAIN="$(brain_dir)"
SESSION_ID="$(json_field session_id)"
CWD="$(json_field cwd)"; CWD="${CWD:-${CLAUDE_PROJECT_DIR:-$PWD}}"
MARKER="$(marker_file "$SESSION_ID")"
[ -f "$MARKER" ] || exit 0
START="$(cat "$MARKER" 2>/dev/null || echo 0)"

ROOT="$(git -C "$CWD" rev-parse --show-toplevel 2>/dev/null)" || exit 0

# Installazione globale (~/.claude): se il progetto ha già i suoi hook del brain, lascia fare a loro.
if [ "${BRAIN_SCOPE:-}" = "global" ] && [ -f "$ROOT/brain/hooks/stop-check.sh" ] \
   && grep -qs "brain/hooks/stop-check.sh" "$ROOT/.claude/settings.json"; then
  exit 0
fi
BRAIN_REL=""
case "$BRAIN/" in "$ROOT"/*) BRAIN_REL="${BRAIN#"$ROOT"/}";; esac

work_t=0; brain_t=0
bump() { [ "${2:-0}" -gt "${!1}" ] 2>/dev/null && printf -v "$1" '%s' "$2"; }

# Modifiche non ancora committate.
while IFS= read -r line; do
  f="${line:3}"; f="${f#\"}"; f="${f%\"}"; f="${f##* -> }"
  [ -e "$ROOT/$f" ] || continue
  t="$(mtime "$ROOT/$f")"
  if [ -n "$BRAIN_REL" ] && [ "${f#"$BRAIN_REL"/}" != "$f" ]; then bump brain_t "$t"
  else bump work_t "$t"; fi
done < <(git -C "$ROOT" status --porcelain --untracked-files=all 2>/dev/null)

# Commit fatti durante la sessione.
if [ -n "$BRAIN_REL" ]; then
  bump work_t "$(git -C "$ROOT" log -1 --since="@$START" --format=%ct -- . ":(exclude)$BRAIN_REL" 2>/dev/null)"
  bump brain_t "$(git -C "$ROOT" log -1 --since="@$START" --format=%ct -- "$BRAIN_REL" 2>/dev/null)"
else
  bump work_t "$(git -C "$ROOT" log -1 --since="@$START" --format=%ct 2>/dev/null)"
fi

# File del brain toccati (anche se il brain è in un'altra cartella o repository).
for f in "$BRAIN"/stato.md "$BRAIN"/diario/*.md "$BRAIN"/progetti/*.md "$BRAIN"/io/*.md "$BRAIN"/lezioni.md; do
  [ -f "$f" ] && bump brain_t "$(mtime "$f")"
done

# Nessun lavoro in questa sessione, oppure brain aggiornato dopo (o quasi insieme a) il lavoro.
[ "$work_t" -le "$START" ] && exit 0
[ "$brain_t" -ge "$START" ] && [ $(( work_t - brain_t )) -le 600 ] && exit 0

MSG="Memoria del brain non aggiornata dopo il lavoro di questa sessione. Prima di fermarti segui brain/PROTOCOLLO.md §3: riscrivi la sezione del progetto in brain/stato.md (fatto, in corso, prossimi passi), aggiungi una voce in brain/diario/$(date +%F).md, aggiorna schede/metodo/lezioni se è cambiato qualcosa, poi fai commit e push del brain. Se il lavoro era banale e non c'è nulla da ricordare, aggiorna solo la riga «Ultimo aggiornamento» di stato.md."
printf '{"decision":"block","reason":"%s"}\n' "$(json_escape "$MSG")"
exit 0
