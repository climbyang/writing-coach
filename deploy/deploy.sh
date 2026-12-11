#!/usr/bin/env bash
# deploy.sh — run on the Linux server, from the checkout:
#   bash deploy/deploy.sh            # fetch → ff-only merge → uv sync → (re)install unit → restart
#   bash deploy/deploy.sh status     # service status + last log lines
# Never uses `git reset --hard`: a dirty tree aborts the deploy so nothing is lost.
# The web client is built on the development machine and committed (web/dist), so the
# server needs no Node.js.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UV="${HOME}/.local/bin/uv"
UNIT_SRC="${ROOT}/deploy/wcoach.service"
UNIT_DST="${HOME}/.config/systemd/user/wcoach.service"
BRANCH="${BRANCH:-main}"

status() {
  systemctl --user --no-pager status wcoach.service | head -12 || true
  echo "--- last log lines"
  journalctl --user -u wcoach.service -n 20 --no-pager || true
}

if [[ "${1:-}" == "status" ]]; then status; exit 0; fi

cd "${ROOT}"
git fetch origin "${BRANCH}"
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "working tree has uncommitted changes; stash them first (git stash push -m 'desc')" >&2
  git status --short >&2
  exit 1
fi
git merge --ff-only "origin/${BRANCH}"

if [[ ! -f web/dist/index.html ]]; then
  echo "web/dist is missing: run 'npm run build' in web/ on the development machine and commit it" >&2
  exit 1
fi

cd "${ROOT}/server"
"${UV}" sync --frozen --no-dev
cd "${ROOT}"
if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "created .env from template — fill in DEEPSEEK_API_KEY / TELEGRAM_BOT_TOKEN, then rerun"
fi
chmod 600 .env
if [[ ! -f config/settings.yaml ]]; then
  cp config/settings.example.yaml config/settings.yaml
  echo "created config/settings.yaml from template — set timezone, ipad_ips, server_url, chat ids, then rerun"
fi

if [[ "$(loginctl show-user "${USER}" -p Linger --value 2>/dev/null)" != "yes" ]]; then
  echo "WARNING: linger is off — the user service will not start at boot without a login." >&2
  echo "         run once: sudo loginctl enable-linger ${USER}" >&2
fi

mkdir -p "$(dirname "${UNIT_DST}")"
# The unit template is filled in with sed and systemd splits ExecStart on spaces,
# so refuse paths that would need escaping instead of writing a broken unit.
for p in "${ROOT}" "${UV}"; do
  if [[ "${p}" =~ [^A-Za-z0-9._/+-] ]]; then
    echo "ERROR: path '${p}' may only contain letters, digits and . _ / + -; move the checkout / uv to a plain path" >&2
    exit 1
  fi
done
sed -e "s#@SERVER_DIR@#${ROOT}/server#g" -e "s#@UV@#${UV}#g" "${UNIT_SRC}" > "${UNIT_DST}"
chmod 644 "${UNIT_DST}"
systemctl --user daemon-reload
systemctl --user enable wcoach.service >/dev/null
systemctl --user restart wcoach.service
restarts_before="$(systemctl --user show wcoach.service -p NRestarts --value)"
sleep 8
restarts_after="$(systemctl --user show wcoach.service -p NRestarts --value)"
if ! systemctl --user is-active --quiet wcoach.service || [[ "${restarts_after}" != "${restarts_before}" ]]; then
  echo "ERROR: wcoach.service is not staying up (restarts ${restarts_before} -> ${restarts_after})" >&2
  systemctl --user status wcoach.service --no-pager || true
  journalctl --user -u wcoach.service -n 40 --no-pager || true
  exit 1
fi
status
