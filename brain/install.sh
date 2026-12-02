#!/usr/bin/env bash
# Installa il brain sul tuo computer per TUTTI i progetti (non solo NEXUS).
#   bash brain/install.sh            installa / aggiorna
#   bash brain/install.sh --remove   rimuove (i file del brain restano dove sono)
#
# Cosa fa:
#  - ~/.claude/CLAUDE.md: aggiunge un blocco che importa protocollo, profilo e metodo;
#  - ~/.claude/settings.json: aggiunge gli hook di avvio e di stop (con BRAIN_DIR);
#  - ~/.claude/skills/salva-memoria: la skill /salva-memoria.
# Il brain resta in questa cartella: tienila in un repository git per averla su ogni PC.
set -euo pipefail

BRAIN="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_HOME="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
MD="$CLAUDE_HOME/CLAUDE.md"
SETTINGS="$CLAUDE_HOME/settings.json"
SKILL_SRC="$BRAIN/../.claude/skills/salva-memoria"
[ -d "$BRAIN/skills/salva-memoria" ] && SKILL_SRC="$BRAIN/skills/salva-memoria"
BEGIN="<!-- brain:inizio -->"; END="<!-- brain:fine -->"
REMOVE=0; [ "${1:-}" = "--remove" ] && REMOVE=1

PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Serve Python 3 per modificare settings.json." >&2; exit 1; }
mkdir -p "$CLAUDE_HOME"

# 1) CLAUDE.md globale: sostituisce sempre il blocco tra i marcatori.
touch "$MD"
"$PY" - "$MD" "$BEGIN" "$END" "$BRAIN" "$REMOVE" <<'EOF'
import sys, re
path, begin, end, brain, remove = sys.argv[1:6]
text = open(path, encoding="utf-8").read()
text = re.sub(re.escape(begin) + r".*?" + re.escape(end) + r"\n?", "", text, flags=re.S).lstrip("\n")
if remove != "1":
    block = (f"{begin}\n# Brain personale (memoria persistente in {brain})\n"
             f"@{brain}/PROTOCOLLO.md\n@{brain}/io/profilo.md\n@{brain}/io/metodo.md\n{end}\n")
    text = block + ("\n" + text if text.strip() else "")
open(path, "w", encoding="utf-8").write(text)
EOF

# 2) Hook in settings.json (preserva tutto il resto).
"$PY" - "$SETTINGS" "$BRAIN" "$REMOVE" <<'EOF'
import sys, json, os
path, brain, remove = sys.argv[1:4]
data = {}
if os.path.exists(path) and os.path.getsize(path) > 0:
    data = json.load(open(path, encoding="utf-8"))
hooks = data.setdefault("hooks", {})
def cmd(script):
    return f'BRAIN_SCOPE=global BRAIN_DIR="{brain}" bash "{brain}/hooks/{script}"'
for event, script, timeout in [("SessionStart", "session-start.sh", 60), ("Stop", "stop-check.sh", 30)]:
    groups = [g for g in hooks.get(event, [])
              if not any("BRAIN_SCOPE=global" in h.get("command", "") for h in g.get("hooks", []))]
    if remove != "1":
        groups.append({"hooks": [{"type": "command", "command": cmd(script), "timeout": timeout}]})
    if groups: hooks[event] = groups
    else: hooks.pop(event, None)
if not hooks: data.pop("hooks")
json.dump(data, open(path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
open(path, "a").write("\n")
EOF

# 3) Skill /salva-memoria.
rm -rf "$CLAUDE_HOME/skills/salva-memoria"
if [ "$REMOVE" = 0 ] && [ -d "$SKILL_SRC" ]; then
  mkdir -p "$CLAUDE_HOME/skills" && cp -R "$SKILL_SRC" "$CLAUDE_HOME/skills/salva-memoria"
fi
chmod +x "$BRAIN"/hooks/*.sh 2>/dev/null || true

if [ "$REMOVE" = 1 ]; then
  echo "Brain rimosso da $CLAUDE_HOME (i file in $BRAIN sono intatti)."
else
  echo "Brain installato: $BRAIN"
  echo "Apri Claude Code in qualsiasi progetto: all'avvio ricorderà chi sei e da dove ripartire."
fi
