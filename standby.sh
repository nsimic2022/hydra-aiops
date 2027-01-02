#!/usr/bin/env bash
# =============================================================================
#  Hydra AIOps — a second (standby) Hydra server, switched on by hand
#
#  On the STANDBY server:
#    standby.sh setup <primary> [--yes]   become the standby of <primary>: Hydra here stops, a copy
#                                         comes every STANDBY_SYNC_MINUTES; prints the one command
#                                         to run on the primary
#    standby.sh pull                      fetch one copy now (the cron job runs this)
#    standby.sh promote [--force] [--key <file>]   the primary is gone: restore the newest copy and start
#                                         Hydra here (refused while the primary still answers)
#  On the PRIMARY server:
#    standby.sh allow <standby-ip> '<key>'   let that standby fetch copies (one SSH key, one command)
#    standby.sh serve                     what the standby's SSH key runs: a fresh copy to stdout
#  On both:
#    standby.sh status                    role, the other server, the last copy and its age
#    standby.sh off                       back to one server (removes the key, user, cron job)
#
#  How it works: the standby logs in over SSH as the user "hydra-standby" with its own key. The key
#  can only run "standby.sh serve" (forced command, from the standby's IP only, no shell, no
#  forwarding); serve makes a fresh copy with backup.sh (the same content as a backup) and sends
#  it. The standby checks every copy (backup.sh verify) and keeps the newest two. Nothing on the
#  standby runs meanwhile (no AI, no portal), so it does not send emails or read Zabbix twice.
#  Settings in .env: HYDRA_ROLE (single | primary | standby), STANDBY_PEER, STANDBY_SYNC_MINUTES.
#  The copy CONTAINS PASSWORDS: root-only folders, chmod 600, sent only over SSH.
# =============================================================================
set -Eeuo pipefail

HYDRA_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ENV_FILE="${HYDRA_DIR}/.env"
KEY_DIR="${HYDRA_STANDBY_KEY_DIR:-/etc/hydra-standby}"      # the standby's SSH key and the primary's host key
CRON_FILE="${HYDRA_STANDBY_CRON:-/etc/cron.d/hydra-standby}"
SUDOERS_FILE="${HYDRA_STANDBY_SUDOERS:-/etc/sudoers.d/hydra-standby}"
SSH_USER="hydra-standby"
LOCK_DIR="${HYDRA_STANDBY_LOCK_DIR:-/run}"   # serve and pull have their own lock (one copy at a time each)

# shellcheck source=lib/common.sh
. "${HYDRA_DIR}/lib/common.sh"
env_val() { hydra_env "${ENV_FILE}" "$1"; }
say()  { printf '%s\n' "$*" >&2; }
ok()   { printf '+ %s\n' "$*" >&2; }
warn() { printf '! %s\n' "$*" >&2; }
die()  { printf 'x %s\n' "$*" >&2; exit 1; }
dc()   { docker compose --project-directory "${HYDRA_DIR}" --env-file "${ENV_FILE}" "$@"; }
env_set() {   # env_set KEY VALUE → .env (kept by hydra update)
  if grep -q "^$1=" "${ENV_FILE}"; then sed -i "s|^$1=.*|$1=$2|" "${ENV_FILE}"; else printf '%s=%s\n' "$1" "$2" >> "${ENV_FILE}"; fi
}

[[ -f "${ENV_FILE}" ]] || die "Hydra is not installed in ${HYDRA_DIR} (.env missing)"
[[ "${EUID}" -eq 0 ]] || die "Run as root (sudo)."

BACKUP_DIR="$(env_val BACKUP_DIR)"; BACKUP_DIR="${BACKUP_DIR:-/var/backups/hydra}"
COPY_DIR="${BACKUP_DIR}/standby"
ROLE="$(env_val HYDRA_ROLE)"; ROLE="${ROLE:-single}"
PEER="$(env_val STANDBY_PEER)"
MINUTES="$(env_val STANDBY_SYNC_MINUTES)"; [[ "${MINUTES}" =~ ^[0-9]+$ && "${MINUTES}" -ge 5 && "${MINUTES}" -le 60 ]] || MINUTES=15

valid_host() { [[ "$1" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$ ]]; }
valid_ip()   { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; }
answers()    { timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2" 2>/dev/null; }   # host port: a TCP port is open
ago()        { local s=$(( $(date +%s) - $1 )); if [[ "${s}" -lt 120 ]]; then echo "${s} s"; elif [[ "${s}" -lt 7200 ]]; then echo "$((s / 60)) min"; else echo "$((s / 3600)) h"; fi; }

# A small JSON for "hydra standby status" and the portal (SETTINGS → Backups); no secrets.
write_json() {   # file state time size message
  local tmp="$1.tmp"
  mkdir -p "$(dirname "$1")"
  printf '{"role":"%s","peer":"%s","minutes":%s,"state":"%s","time":%s,"size":%s,"message":"%s"}\n' \
    "${ROLE}" "${PEER}" "${MINUTES}" "$2" "$3" "$4" "${5//\"/\'}" > "${tmp}"
  chmod 644 "${tmp}"; mv -f "${tmp}" "$1"
}
json_num() { sed -n "s/.*\"$2\":\([0-9]*\).*/\1/p" "$1" 2>/dev/null; }
json_str() { sed -n "s/.*\"$2\":\"\([^\"]*\)\".*/\1/p" "$1" 2>/dev/null; }

# -----------------------------------------------------------------------------
# PRIMARY: the standby's key runs only this. A fresh copy goes to stdout; messages go to stderr.
do_serve() {
  [[ "${ROLE}" == "primary" ]] || die "This server is not a primary (HYDRA_ROLE=${ROLE})."
  local status="${HYDRA_DIR}/runtime/backup/standby.json" out="${COPY_DIR}/standby-copy.tar.gz" size
  install -d -m 700 "${COPY_DIR}"
  exec 9>"${LOCK_DIR}/hydra-standby-serve.lock"
  flock -w 600 9 || die "Another copy is still being made."
  rm -f "${out}"
  if ! "${HYDRA_DIR}/backup.sh" standby-copy >/dev/null 2>"${COPY_DIR}/.serve.err" 9>&- || [[ ! -s "${out}" ]]; then
    write_json "${status}" failed "$(date +%s)" 0 "the copy for the standby could not be made: $(tail -n 1 "${COPY_DIR}/.serve.err" 2>/dev/null)"
    die "The copy could not be made — on the primary: hydra backup"
  fi
  size="$(stat -c %s "${out}")"
  cat "${out}"
  write_json "${status}" ok "$(date +%s)" "${size}" "sent to ${PEER}"
}

# PRIMARY: let one standby (its IP, its key) fetch copies. Nothing else is allowed with that key.
do_allow() {
  local ip="${1:-}" key="${2:-}" home auth
  valid_ip "${ip}" || die "Usage: hydra standby allow <standby-ip> '<ssh-ed25519 key>'   (setup on the standby prints this line)"
  [[ "${key}" =~ ^ssh-ed25519\ [A-Za-z0-9+/]+=*(\ [A-Za-z0-9@._-]+)?$ ]] || die "That is not the standby's key (it starts with ssh-ed25519)."
  [[ "${ROLE}" != "standby" ]] || die "This server is a standby; run allow on the primary."
  if ! id "${SSH_USER}" >/dev/null 2>&1; then
    useradd --system --create-home --shell /bin/sh --comment "Hydra standby copies" "${SSH_USER}" \
      || die "Could not create the user ${SSH_USER}"
  fi
  passwd -l "${SSH_USER}" >/dev/null 2>&1 || true              # no password login, the key only
  home="$(getent passwd "${SSH_USER}" | cut -d: -f6)"
  install -d -m 700 -o "${SSH_USER}" -g "${SSH_USER}" "${home}/.ssh"
  auth="${home}/.ssh/authorized_keys"
  printf 'restrict,from="%s",command="sudo -n %s serve" %s\n' "${ip}" "${HYDRA_DIR}/standby.sh" "${key}" > "${auth}.tmp"
  chown "${SSH_USER}:${SSH_USER}" "${auth}.tmp"; chmod 600 "${auth}.tmp"; mv -f "${auth}.tmp" "${auth}"
  printf 'Defaults:%s !requiretty\n%s ALL=(root) NOPASSWD: %s serve\n' "${SSH_USER}" "${SSH_USER}" "${HYDRA_DIR}/standby.sh" > "${SUDOERS_FILE}.tmp"
  chmod 440 "${SUDOERS_FILE}.tmp"
  if command -v visudo >/dev/null 2>&1 && ! visudo -cqf "${SUDOERS_FILE}.tmp"; then
    rm -f "${SUDOERS_FILE}.tmp"; die "The sudo rule did not pass visudo — nothing was changed in sudo"
  fi
  mv -f "${SUDOERS_FILE}.tmp" "${SUDOERS_FILE}"
  env_set HYDRA_ROLE primary; env_set STANDBY_PEER "${ip}"; ROLE=primary; PEER="${ip}"
  install -d -m 700 "${COPY_DIR}"
  ok "The standby ${ip} may fetch copies (user ${SSH_USER}, key only, the copy command only)."
  say "  The firewall must let ${ip} reach SSH (port 22) on this server."
  say "  On the standby, the first copy: hydra standby pull   (then every ${MINUTES} min by itself)"
  say "  SETTINGS → Backups shows the last copy; an email goes to MAIL_TO when none came for $((MINUTES * 2)) min."
}

# -----------------------------------------------------------------------------
# STANDBY: become the standby of <primary>.
do_setup() {
  local primary="${1:-}" yes="${2:-}" ans pub me fp
  valid_host "${primary}" || die "Usage: hydra standby setup <primary-ip-or-name>"
  [[ "${ROLE}" != "primary" ]] || die "This server is a primary. First: hydra standby off"
  local t; for t in ssh ssh-keygen ssh-keyscan; do command -v "${t}" >/dev/null || die "${t} is missing (the openssh-client package)"; done
  say "This server becomes the STANDBY of ${primary}:"
  say "  Hydra here stops (no AI, no portal, no emails) and a copy comes every ${MINUTES} min."
  say "  When ${primary} is lost: hydra standby promote   (the newest copy, Hydra starts here)."
  if [[ "${yes}" != "--yes" ]]; then
    read -r -p "Continue? [y/N] " ans || ans=""
    [[ "${ans}" =~ ^[yYdD] ]] || die "Cancelled, nothing was changed."
  fi
  install -d -m 700 "${KEY_DIR}" "${COPY_DIR}"
  [[ -f "${KEY_DIR}/id_ed25519" ]] || ssh-keygen -q -t ed25519 -N "" -C "hydra-standby@$(hostname -s)" -f "${KEY_DIR}/id_ed25519"
  ssh-keyscan -T 5 -t ed25519 "${primary}" > "${KEY_DIR}/known_hosts.tmp" 2>/dev/null || true
  [[ -s "${KEY_DIR}/known_hosts.tmp" ]] || { rm -f "${KEY_DIR}/known_hosts.tmp"; die "${primary} does not answer on SSH (port 22) — check the address and the firewall."; }
  mv -f "${KEY_DIR}/known_hosts.tmp" "${KEY_DIR}/known_hosts"; chmod 600 "${KEY_DIR}/known_hosts"
  fp="$(ssh-keygen -lf "${KEY_DIR}/known_hosts" 2>/dev/null | awk '{print $2}' | head -n 1)"
  env_set HYDRA_ROLE standby; env_set STANDBY_PEER "${primary}"; env_set STANDBY_SYNC_MINUTES "${MINUTES}"
  ROLE=standby; PEER="${primary}"
  printf '# Hydra AIOps — the copy from the primary (hydra standby)\nSHELL=/bin/bash\nPATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n*/%s * * * * root %q pull >/dev/null 2>&1\n' \
    "${MINUTES}" "${HYDRA_DIR}/standby.sh" > "${CRON_FILE}.tmp"
  chmod 644 "${CRON_FILE}.tmp"; mv -f "${CRON_FILE}.tmp" "${CRON_FILE}"
  rm -f /etc/cron.d/hydra-backup        # the nightly backup belongs to the primary; nothing runs here
  hydra_ai_interrupt "${HYDRA_DIR}" "hydra standby setup" 2>/dev/null || true
  dc down --remove-orphans >/dev/null 2>&1 || true
  ok "Hydra is stopped here; the copies come every ${MINUTES} min."
  say "  The primary's SSH host key: ${fp:-?} (compare it on the primary: ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub)"
  me="$(ip -4 route get "$(getent ahostsv4 "${primary}" | awk 'NR==1{print $1}')" 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
  pub="$(cat "${KEY_DIR}/id_ed25519.pub")"
  say ""
  say "Now run this ONE line on the primary (${primary}) — it is a public key, not a password:"
  printf "sudo hydra standby allow %s '%s'\n" "${me:-<this-server-ip>}" "${pub}"
  say ""
  say "Then here: hydra standby pull   (the first copy now; afterwards it comes by itself)"
}

# STANDBY: fetch one copy, check it, keep the newest two.
do_pull() {
  [[ "${ROLE}" == "standby" ]] || die "This server is not a standby (HYDRA_ROLE=${ROLE}). Set it up: hydra standby setup <primary>"
  local status="${COPY_DIR}/status.json" tmp="${COPY_DIR}/.incoming.tar.gz" err="${COPY_DIR}/.pull.err" size msg
  exec 9>"${LOCK_DIR}/hydra-standby-pull.lock"
  flock -n 9 || die "A copy is already being fetched."
  install -d -m 700 "${COPY_DIR}"
  rm -f "${tmp}"
  if ! ( umask 077; timeout 1800 ssh -i "${KEY_DIR}/id_ed25519" -o BatchMode=yes -o IdentitiesOnly=yes \
          -o UserKnownHostsFile="${KEY_DIR}/known_hosts" -o StrictHostKeyChecking=yes -o ConnectTimeout=10 \
          -o ServerAliveInterval=30 -o ServerAliveCountMax=4 "${SSH_USER}@${PEER}" serve > "${tmp}" 2> "${err}" 9>&- ); then
    msg="$(grep -v '^\*\*' "${err}" | tail -n 1)"
    rm -f "${tmp}"
    write_json "${status}" failed "$(date +%s)" 0 "no copy from ${PEER}: ${msg:-no answer}"
    die "No copy from ${PEER}: ${msg:-no answer} (on the primary: hydra standby status)"
  fi
  if ! "${HYDRA_DIR}/backup.sh" verify "${tmp}" >/dev/null 2>&1 9>&-; then
    rm -f "${tmp}"
    write_json "${status}" failed "$(date +%s)" 0 "the copy from ${PEER} failed its check; the previous copy is kept"
    die "The copy from ${PEER} failed its check; the previous one is kept."
  fi
  [[ -f "${COPY_DIR}/latest.tar.gz" ]] && mv -f "${COPY_DIR}/latest.tar.gz" "${COPY_DIR}/previous.tar.gz"
  chmod 600 "${tmp}"; mv -f "${tmp}" "${COPY_DIR}/latest.tar.gz"
  size="$(stat -c %s "${COPY_DIR}/latest.tar.gz")"
  write_json "${status}" ok "$(date +%s)" "${size}" "checked, usable for: hydra standby promote"
  ok "Copy from ${PEER}: $(numfmt --to=iec "${size}" 2>/dev/null || echo "${size} B"), checked."
}

# STANDBY: the primary is lost — Hydra starts here from the newest copy.
do_promote() {
  local force="" key="" copy="${COPY_DIR}/latest.tar.gz" t
  while [[ $# -gt 0 ]]; do
    case "$1" in --force) force="--force" ;; --key) key="${2:-}"; shift ;; *) die "Usage: hydra standby promote [--force] [--key <private key file>]" ;; esac
    shift
  done
  [[ "${ROLE}" == "standby" ]] || die "This server is not a standby (HYDRA_ROLE=${ROLE})."
  [[ -s "${copy}" ]] || die "No copy here yet (${copy}). hydra standby pull"
  t="$(stat -c %Y "${copy}")"
  say "The newest copy is $(ago "${t}") old ($(date -d "@${t}" '+%F %T'))."
  # Hydra on the primary answers on 443 (Traefik); a server that is up with Hydra stopped does not.
  if [[ "${force}" != "--force" ]] && answers "${PEER}" 443; then
    die "${PEER} still answers. Two Hydras at once send every email twice. Stop it there first (hydra stop), or if it is broken but up: hydra standby promote --force"
  fi
  if [[ "$(head -c 2 "${copy}" | od -An -tx1 | tr -d ' \n')" != "1f8b" && -z "${key}" ]]; then
    die "The copy is encrypted (recovery key on the primary): hydra standby promote --key <private key file>"
  fi
  local args=(restore "${copy}" --yes); [[ -n "${key}" ]] && args+=(--key "${key}")
  local rc=0; "${HYDRA_DIR}/backup.sh" "${args[@]}" || rc=$?
  case "${rc}" in
    0) ;;
    3) warn "The restore finished WITH ERRORS (see above) — Hydra runs here, check it: hydra diag quick" ;;
    *) die "The restore failed — the copy is still here: ${copy}" ;;
  esac
  rm -f "${CRON_FILE}"
  # The restored .env is the primary's: this server now runs alone, with no standby yet.
  env_set HYDRA_ROLE single; env_set STANDBY_PEER ""
  dc up -d --pull never --no-build >/dev/null 2>&1 || warn "Start reported errors — hydra status"
  ok "Hydra runs on this server now (the data of $(date -d "@${t}" '+%F %T'); alerts after it come in through the Zabbix sync)."
  say "Next:"
  say "  1. Point the Hydra names (DNS) or the shared IP to this server — Zabbix sends to that name."
  say "  2. If this server's IP is new for Zabbix: ZABBIX_SOURCE_CIDRS and the firewall (docs/install.md §17)."
  say "  3. The old primary, when it comes back: hydra stop on it first, then make it the new standby:"
  say "       hydra standby off && hydra standby setup <this-server-ip>"
  say "  4. hydra status"
}

# -----------------------------------------------------------------------------
do_status() {
  local f t state size msg
  say "Role: ${ROLE}$([[ -n "${PEER}" ]] && printf ' · the other server: %s' "${PEER}") · copy every ${MINUTES} min"
  case "${ROLE}" in
    standby) f="${COPY_DIR}/status.json" ;;
    primary) f="${HYDRA_DIR}/runtime/backup/standby.json" ;;
    *) say "One server, no standby. A second server: hydra standby setup <this-server> on it."; return 0 ;;
  esac
  [[ -f "${f}" ]] || { say "No copy yet."; return 0; }
  t="$(json_num "${f}" time)"; state="$(json_str "${f}" state)"; size="$(json_num "${f}" size)"; msg="$(json_str "${f}" message)"
  say "Last copy: ${state} $(ago "${t:-0}") ago ($(numfmt --to=iec "${size:-0}" 2>/dev/null)) — ${msg}"
  if [[ "${state}" != "ok" ]] || [[ $(( $(date +%s) - ${t:-0} )) -gt $((MINUTES * 120)) ]]; then
    warn "The standby copy is not current."; return 1
  fi
}

do_off() {
  local ans home
  [[ "${ROLE}" != "single" ]] || { say "Already one server (no standby)."; return 0; }
  read -r -p "Back to one server: remove the standby link (${ROLE}, ${PEER})? [y/N] " ans || ans=""
  [[ "${ans}" =~ ^[yYdD] ]] || die "Cancelled, nothing was changed."
  if [[ "${ROLE}" == "primary" ]]; then
    rm -f "${SUDOERS_FILE}" && ok "removed the sudo rule ${SUDOERS_FILE}"
    if id "${SSH_USER}" >/dev/null 2>&1; then
      home="$(getent passwd "${SSH_USER}" | cut -d: -f6)"
      if [[ "$(getent passwd "${SSH_USER}" | cut -d: -f5)" == "Hydra standby copies" ]]; then   # made by allow
        userdel -r "${SSH_USER}" 2>/dev/null && ok "removed the user ${SSH_USER} (${home})"
      else
        warn "the user ${SSH_USER} was not made by Hydra — left as it is"
      fi
    fi
    rm -f "${HYDRA_DIR}/runtime/backup/standby.json"
  else
    rm -f "${CRON_FILE}" && ok "removed the copy job ${CRON_FILE}"
    rm -rf "${KEY_DIR}" && ok "removed the standby key ${KEY_DIR}"
    say "  The copies stay in ${COPY_DIR} (delete them when no longer needed)."
    say "  Hydra is still stopped here; to run it as a normal server: hydra start"
  fi
  env_set HYDRA_ROLE single; env_set STANDBY_PEER ""
  ok "One server again."
}

case "${1:-status}" in
  serve)   do_serve ;;
  allow)   do_allow "${2:-}" "${3:-}" ;;
  setup)   do_setup "${2:-}" "${3:-}" ;;
  pull)    do_pull ;;
  promote) shift; do_promote "$@" ;;
  status)  do_status ;;
  off)     do_off ;;
  *)       die "Usage: hydra standby [status | setup <primary> | allow <standby-ip> '<key>' | pull | promote [--force] | off]" ;;
esac
