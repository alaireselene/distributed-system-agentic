#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
repo_dir=$(dirname -- "$script_dir")
cd -- "$repo_dir"

if [[ ${1:-} == --run-role ]]; then
  if [[ -f /.flatpak-info ]]; then
    exec flatpak-spawn --host /usr/bin/bash "$script_dir/demo-kwi.sh" "$@"
  fi
  role=$2
  run_dir=$3
  shift 3
  if [[ $role != resource ]]; then
    set -a
    source "$run_dir/$role.env"
    set +a
    rm -- "$run_dir/$role.env"
    rmdir -- "$run_dir" 2>/dev/null || true
  fi
  exec .venv/bin/python -m agent_auth.present "$role" "$@"
fi

if [[ ! -x .venv/bin/python ]]; then
  printf 'Chưa có .venv. Xem mục 1 trong docs/agent-setup.md để cài thư viện.\n' >&2
  exit 1
fi

if command -v kwi >/dev/null; then
  terminal=(kwi)
elif command -v flatpak >/dev/null && flatpak info org.kde.kwi >/dev/null 2>&1; then
  terminal=(flatpak run org.kde.kwi)
else
  printf 'Cần cài Kwi để mở ba cửa sổ demo.\n' >&2
  exit 1
fi

umask 077
run_dir=$(mktemp -d "$repo_dir/.venv/kwi-launch.XXXXXX")
if ! ports=$(.venv/bin/python - "$run_dir" <<'PY'
from contextlib import ExitStack
from pathlib import Path
import secrets
import socket
import sys

from agent_auth.local import IDENTITY_PORT, LOOPBACK, TASK_PORT

ports = []
with ExitStack() as stack:
    for preferred in (IDENTITY_PORT, TASK_PORT):
        probe = stack.enter_context(socket.socket())
        try:
            probe.bind((LOOPBACK, preferred))
        except OSError:
            probe.bind((LOOPBACK, 0))
        ports.append(probe.getsockname()[1])

env = "".join(
    f"AGENT_AUTH_{agent}_SECRET={secrets.token_urlsafe(32)}\n"
    for agent in ("STUDENT", "INSTRUCTOR")
)
for role in ("identity", "client"):
    Path(sys.argv[1], f"{role}.env").write_text(env)
print(*ports)
PY
); then
  rm -f -- "$run_dir/identity.env" "$run_dir/client.env"
  rmdir -- "$run_dir"
  exit 1
fi
read -r identity_port resource_port <<< "$ports"

for role in identity resource client; do
  case "$role" in
    identity) title='02 · Identity Server' ;;
    resource) title='03 · Resource Server' ;;
    client) title='01 · Client' ;;
  esac
  "${terminal[@]}" --hold --workdir "$repo_dir" --tab-title "$title" \
    --execute /usr/bin/bash "$script_dir/demo-kwi.sh" --run-role "$role" "$run_dir" \
    --identity-port "$identity_port" --resource-port "$resource_port" &
done
