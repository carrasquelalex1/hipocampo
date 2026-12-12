#!/bin/sh
# Lanzador del ciclo glinfático: elige un intérprete con dotenv + psycopg2.
# Portable: usa el install-dir del propio script y evita depender de rutas fijas.
set -eu

DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$DIR/.." && pwd)

# Config canónica por instalación. Prioridad: ENV_PATH explícito →
# install-dir del usuario → entorno de desarrollo → .env del propio árbol.
if [ -z "${ENV_PATH:-}" ]; then
    for E in "$HOME/.local/share/hipocampo/.env" "$HOME/.hipocampo/.env" "$ROOT/.env"; do
        if [ -f "$E" ]; then
            ENV_PATH="$E"
            break
        fi
    done
fi
: "${ENV_PATH:=$ROOT/.env}"
export ENV_PATH

for PY in "$ROOT/.venv/bin/python3" \
          "$HOME/.local/share/hipocampo/.venv/bin/python3" \
          "$HOME/.hipocampo/venv/bin/python3" \
          "$HOME/.gemini/mcp_venv/bin/python3" \
          /usr/bin/python3; do
    if [ -x "$PY" ] && "$PY" -c "import dotenv, psycopg2" >/dev/null 2>&1; then
        exec "$PY" "$DIR/hipocampo_glymphatic.py" "$@"
    fi
done

echo "❌ Ciclo glinfático: ningún intérprete tiene dotenv + psycopg2" >&2
exit 1
