"""Pruebas del instalador zero-touch (install.sh) con entorno simulado.

No toca PostgreSQL, systemd ni la red: usa stubs en PATH y un HOME temporal.
Cubre el flujo completo y la idempotencia (puerto, .env, claves no gestionadas).
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install.sh"


def _write_exec(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _make_fixture_repo(root: Path) -> Path:
    repo = root / "fixture_repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    (repo / "requirements.txt").write_text("# test\n", encoding="utf-8")
    (repo / "scripts" / "setup_database.sql").write_text(
        "ALTER DATABASE hipocampo_db OWNER TO __DB_USER__;\n", encoding="utf-8"
    )
    for name in ("migrate_trade_knowledge.py", "setup_client_configs.py", "run_maintenance.py"):
        (repo / "scripts" / name).write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    for name in (
        "hipocampo-maintenance.service",
        "hipocampo-review.service",
    ):
        (repo / "scripts" / name).write_text(
            "[Service]\nExecStart=%h/.local/share/hipocampo/.venv/bin/python3 %h/scripts/run_maintenance.py\n",
            encoding="utf-8",
        )
    for name in ("hipocampo-maintenance.timer", "hipocampo-review.timer"):
        (repo / "scripts" / name).write_text("[Timer]\nOnCalendar=Sun *-*-* 03:00:00\n", encoding="utf-8")
    return repo


def _make_stubs(root: Path, fixture_repo: Path, log_dir: Path) -> Path:
    stubs = root / "stubs"
    stubs.mkdir(exist_ok=True)
    py = sys.executable

    _write_exec(
        stubs / "python3",
        f"""#!/usr/bin/env bash
if [[ "${{1:-}}" == "-m" && "${{2:-}}" == "venv" ]]; then
    d="${{3:?}}"; mkdir -p "$d/bin"
    printf '#!/usr/bin/env bash\\nexit 0\\n' > "$d/bin/python"; chmod +x "$d/bin/python"
    printf '#!/usr/bin/env bash\\nexit 0\\n' > "$d/bin/pip"; chmod +x "$d/bin/pip"
    exit 0
fi
exec "{py}" "$@"
""",
    )

    _write_exec(
        stubs / "sudo",
        """#!/usr/bin/env bash
while [[ "${1:-}" == -* ]]; do
    case "$1" in
        -u) shift 2 ;;
        -n) shift ;;
        *) shift ;;
    esac
done
exec "$@"
""",
    )

    _write_exec(stubs / "apt-get", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "sleep", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "loginctl", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "journalctl", "#!/usr/bin/env bash\nexit 0\n")

    _write_exec(
        stubs / "systemctl",
        f"""#!/usr/bin/env bash
echo "systemctl $*" >> "{log_dir}/systemctl.log"
exit 0
""",
    )

    _write_exec(
        stubs / "ss",
        """#!/usr/bin/env bash
if [[ -n "${FAKE_BUSY_PORT:-}" ]]; then
    echo "LISTEN 0 128 127.0.0.1:${FAKE_BUSY_PORT} 0.0.0.0:*"
fi
exit 0
""",
    )

    _write_exec(
        stubs / "git",
        f"""#!/usr/bin/env bash
echo "git $*" >> "{log_dir}/git.log"
if [[ "${{1:-}}" == "clone" ]]; then
    dest="${{@: -1}}"
    mkdir -p "$dest/.git"
    cp -a "{fixture_repo}/." "$dest/"
    exit 0
fi
exit 0
""",
    )

    _write_exec(
        stubs / "curl",
        """#!/usr/bin/env bash
if [[ "$*" == *"/api/save"* ]]; then
    echo '{"ok": true, "id": 999}'
elif [[ "$*" == *"/api/search"* ]]; then
    echo '{"ok": true, "results": "1. TEST-INSTALL instalación exitosa"}'
else
    echo '{"ok": true, "output": "Health: OK"}'
fi
exit 0
""",
    )

    _write_exec(
        stubs / "psql",
        f"""#!/usr/bin/env bash
echo "psql $*" >> "{log_dir}/psql_args.log"
if [[ "$*" == *"--version"* ]]; then echo "psql (PostgreSQL) 16.9"; exit 0; fi
if [[ "$*" == *"pg_available_extensions"* ]]; then echo 1; exit 0; fi
if [[ "$*" == *"pg_database"* ]]; then
    if [[ -f "{log_dir}/db_exists" ]]; then echo 1; fi
    exit 0
fi
if [[ "$*" == *"CREATE DATABASE"* ]]; then touch "{log_dir}/db_exists"; exit 0; fi
if [[ "$*" == *"-f"* ]]; then
    prev=""
    for a in "$@"; do
        if [[ "$prev" == "-f" && -f "$a" ]]; then
            cp "$a" "{log_dir}/setup_applied.sql"
        fi
        prev="$a"
    done
    exit 0
fi
if [[ ! -t 0 ]]; then cat >> "{log_dir}/psql_stdin.log"; fi
exit 0
""",
    )
    return stubs


def _run_installer(tmp_path: Path, extra_args: list[str], extra_env: dict[str, str] | None = None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=tmp_path))
    log_dir = run_dir / "log"
    log_dir.mkdir()
    fixture = _make_fixture_repo(tmp_path)
    stubs = _make_stubs(run_dir, fixture, log_dir)
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(home),
            "STUB_LOG": str(log_dir),
            "PATH": f"{stubs}:{env.get('PATH', '/usr/bin:/bin')}",
        }
    )
    if extra_env:
        env.update(extra_env)
    install_dir = tmp_path / "inst"
    proc = subprocess.run(
        [
            "bash",
            str(INSTALL_SH),
            "--unattended",
            "--no-clients",
            "--no-timer",
            "--no-ollama",
            "--install-dir",
            str(install_dir),
            *extra_args,
        ],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
    )
    return proc, install_dir, home, log_dir


def test_fresh_install_and_idempotent_rerun(tmp_path):
    proc, install_dir, home, log_dir = _run_installer(tmp_path, [])
    assert proc.returncode == 0, proc.stdout + proc.stderr

    env_file = install_dir / ".env"
    assert env_file.is_file()
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    env_text = env_file.read_text(encoding="utf-8")
    assert "DB_NAME=hipocampo_db" in env_text
    assert "DB_USER=hipocampo_user" in env_text
    assert "DB_HOST=localhost" in env_text
    assert "ENV_PATH=" in env_text
    password = next(line.split("=", 1)[1] for line in env_text.splitlines() if line.startswith("DB_PASSWORD="))
    assert len(password) == 24

    # Rol: psql recibe las variables -v y usa \gexec (no interpola dentro de DO $$)
    psql_args = (log_dir / "psql_args.log").read_text(encoding="utf-8")
    assert "-v DB_USER=hipocampo_user" in psql_args
    assert f"-v DB_PASSWORD={password}" in psql_args
    psql_stdin = (log_dir / "psql_stdin.log").read_text(encoding="utf-8")
    assert "\\gexec" in psql_stdin
    assert "DO $$" not in psql_stdin
    assert "CREATE ROLE %I" in psql_stdin

    # DDL aplicado con el placeholder sustituido
    applied = (log_dir / "setup_applied.sql").read_text(encoding="utf-8")
    assert "__DB_USER__" not in applied
    assert "OWNER TO hipocampo_user" in applied

    # Unidad systemd con puerto por defecto y sin timers (--no-timer)
    unit_dir = home / ".config" / "systemd" / "user"
    unit = (unit_dir / "hipocampo-mcp.service").read_text(encoding="utf-8")
    assert "--http 8001" in unit
    assert not (unit_dir / "hipocampo-maintenance.timer").exists()
    assert not (unit_dir / "hipocampo-review.timer").exists()

    # Segunda corrida: simular .env personalizado y puerto 8001 ocupado por el servicio activo
    env_file.write_text(
        env_text.replace(
            "EMBED_BASE_URL=http://127.0.0.1:11434/v1", "EMBED_BASE_URL=https://api.example.test/v1"
        ).replace("EMBED_MODEL=qwen3-embedding:0.6b", "EMBED_MODEL=custom-embed")
        + "CUSTOM_SETTING=keepme\n",
        encoding="utf-8",
    )
    proc2, _, _, log_dir2 = _run_installer(tmp_path, [], extra_env={"FAKE_BUSY_PORT": "8001"})
    assert proc2.returncode == 0, proc2.stdout + proc2.stderr
    env_text2 = env_file.read_text(encoding="utf-8")
    assert "DB_PASSWORD=" + password in env_text2
    assert "EMBED_BASE_URL=https://api.example.test/v1" in env_text2
    assert "EMBED_MODEL=custom-embed" in env_text2
    assert "CUSTOM_SETTING=keepme" in env_text2
    unit2 = (unit_dir / "hipocampo-mcp.service").read_text(encoding="utf-8")
    assert "--http 8001" in unit2
    assert "--http 8002" not in proc2.stdout


def test_embed_api_saves_api_key(tmp_path):
    proc, install_dir, _, _ = _run_installer(tmp_path, ["--embed-api"], extra_env={"NVIDIA_API_KEY": "nvapi-test-key"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    env_text = (install_dir / ".env").read_text(encoding="utf-8")
    assert "EMBED_BASE_URL=https://integrate.api.nvidia.com/v1" in env_text
    assert "EMBED_MODEL=qwen3-embedding" in env_text
    assert "NVIDIA_API_KEY=nvapi-test-key" in env_text
    assert "nvapi-test-key" not in proc.stdout  # no debe imprimir la clave
