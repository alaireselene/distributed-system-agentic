#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
remote=opsadmin@iris
ssh=(ssh -o BatchMode=yes -o ConnectTimeout=10 "$remote")
incoming=$("${ssh[@]}" 'mktemp -d /tmp/mi4304-identity.XXXXXXXX')
if [[ ! $incoming =~ ^/tmp/mi4304-identity\.[[:alnum:]]{8}$ ]]; then
    printf 'Unexpected staging path\n' >&2
    exit 1
fi

tar --exclude='__pycache__' -czf - agent_auth requirements.txt deploy/mi4304-identity.service |
    "${ssh[@]}" "tar -xzf - -C '$incoming'"

"${ssh[@]}" "bash -s -- '$incoming'" <<'REMOTE'
set -euo pipefail
umask 077
incoming=$1
root=/opt/mi4304-identity
state=/var/lib/mi4304-identity
unit=mi4304-identity.service
issuer=https://identity.truongson.dev
trap 'rm -rf -- "$incoming"' EXIT

sudo -n install -d -m 0750 -o opsadmin -g "$(id -gn)" "$root" "$root/releases"
sudo -n install -d -m 0700 -o opsadmin -g "$(id -gn)" "$state"
release=$(mktemp -d "$root/releases/$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX")
cp -R -- "$incoming/agent_auth" "$incoming/requirements.txt" "$release/"
python3 -m venv "$release/.venv"
"$release/.venv/bin/python" -m pip install -q -r "$release/requirements.txt"

if [[ ! -e "$state/identity.sqlite3" ]]; then
    (cd "$release"; .venv/bin/python -m agent_auth.service --db "$state/identity.sqlite3" init)
fi

printf 'AGENT_AUTH_ISSUER=%s\n' "$issuer" > "$incoming/identity.env"
sudo -n install -m 0644 "$incoming/identity.env" /etc/mi4304-identity.env
sudo -n install -m 0644 "$incoming/deploy/$unit" "/etc/systemd/system/$unit"
sudo -n systemctl daemon-reload

previous=$(readlink "$root/current" || true)
point_to() {
    ln -s "$1" "$root/.current-$$"
    mv -Tf "$root/.current-$$" "$root/current"
}

point_to "$release"
if sudo -n systemctl restart "$unit"; then
    for attempt in {1..12}; do
        if curl --max-time 2 -fsS http://127.0.0.1:8011/healthz >/dev/null 2>&1 &&
           curl --max-time 2 -fsS http://127.0.0.1:8011/.well-known/oauth-authorization-server |
               grep -Fq "\"issuer\":\"$issuer\""; then
            sudo -n systemctl enable "$unit"
            printf 'Identity ready on IRIS loopback (%s)\n' "$release"
            exit 0
        fi
        sleep 1
    done
fi

if [[ -n $previous ]]; then
    point_to "$previous"
    sudo -n systemctl restart "$unit"
else
    sudo -n systemctl stop "$unit"
    rm -- "$root/current"
fi
printf 'Identity failed its loopback smoke check\n' >&2
exit 1
REMOTE
