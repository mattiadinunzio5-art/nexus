#!/usr/bin/env bash
# Funzioni comuni agli hook del brain. Nessuna dipendenza obbligatoria (jq facoltativo).

# Cartella del brain: $BRAIN_DIR oppure la cartella che contiene hooks/.
brain_dir() {
  if [ -n "${BRAIN_DIR:-}" ] && [ -d "$BRAIN_DIR" ]; then
    (cd "$BRAIN_DIR" && pwd)
  else
    (cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
  fi
}

# Legge un campo dal JSON dell'hook (stdin salvato in $HOOK_INPUT).
json_field() {
  local key="$1"
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$HOOK_INPUT" | jq -r --arg k "$key" '.[$k] // empty' 2>/dev/null
  else
    printf '%s' "$HOOK_INPUT" | tr -d '\n' \
      | sed -n "s/.*\"$key\"[[:space:]]*:[[:space:]]*\"\{0,1\}\([^\",}]*\)\"\{0,1\}.*/\1/p"
  fi
}

# Data di modifica (epoch) di un file, su Linux, macOS e Git Bash.
mtime() { stat -c %Y "$1" 2>/dev/null || stat -f %m "$1" 2>/dev/null || echo 0; }

# File che segna l'inizio della sessione (usato dall'hook di stop).
marker_file() {
  local tmp="${TMPDIR:-/tmp}"
  printf '%s/claude-brain-%s.start' "${tmp%/}" "${1:-nosession}"
}

# Escape JSON minimale per il messaggio dell'hook di stop.
json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | awk 'BEGIN{ORS="\\n"} {print}'
}

# timeout se disponibile (su macOS può mancare).
with_timeout() { if command -v timeout >/dev/null 2>&1; then timeout "$@"; else shift; "$@"; fi; }
