#!/bin/bash
# Add or update the web app's read-only database account on an existing volume.
set -euo pipefail
cd "$(dirname "$0")/../.."

# Use the same resolved password as a new Compose container. Keep it out of
# command-line arguments and do not print the resolved configuration.
python3 - <<'PY'
import json
import os
import subprocess

compose = ["docker", "compose"]
config = json.loads(subprocess.check_output(compose + ["config", "--format", "json"]))
password = config["services"]["mariadb"]["environment"]["WIKIREADER_PASSWORD"]
# Compose doubles dollar signs when rendering reusable configuration.
password = password.replace("$$", "$")
if not password:
    raise SystemExit("Set WIKIREADER_PASSWORD in .env first (see .env.example).")

with open("sql/init/reader_user.sh", "rb") as script:
    result = subprocess.run(
        compose + ["exec", "-T", "-e", "WIKIREADER_PASSWORD", "mariadb", "bash", "-s"],
        env={**os.environ, "WIKIREADER_PASSWORD": password},
        stdin=script,
    )
raise SystemExit(result.returncode)
PY
