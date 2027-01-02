#!/usr/bin/env bash
# =============================================================================
#  Hydra AIOps — backup and restore
#
#    backup.sh backup [--quiet]     make a backup now
#    backup.sh restore <file>       restore a backup (stops Hydra for a few minutes)
#    backup.sh verify [file]        check a backup can be restored (read-only; the newest by default)
#    backup.sh list                 list backups
#    backup.sh standby-copy         one fresh copy for the standby server (standby.sh serve; not rotated, no status card)
#
#  Called by "hydra backup", automatically before every "hydra update", and every
#  night when BACKUP_DAILY=true. Settings in .env:
#    BACKUP_DIR=/var/backups/hydra      where backups are kept (root only, chmod 700)
#    BACKUP_KEEP=7                      how many newest backups are kept
#    BACKUP_DAILY=true                  nightly backup at 02:17 (/etc/cron.d/hydra-backup)
#    BACKUP_CLICKHOUSE_LOGS=false       also the hydra.logs table (can be many GB)
#
#  What is in a backup:
#    - .env, secrets/, certs/, runtime/        (passwords, keys, certificates)
#    - PostgreSQL (local): NetBox, Authelia (2FA phones), Superset
#    - small Docker volumes (NetBox media, Authelia)
#    - local ClickHouse: AI reports, alert history, ratings, inventory, memory vectors,
#      dismissals, log statistics (logs only if asked)
#  The archive CONTAINS PASSWORDS: it is chmod 600 in a root-only folder. With a recovery key
#  (hydra backup key new | set <public key>) every backup and standby copy is also ENCRYPTED to it
#  (OpenPGP, gpg): a copied backup is then useless without the private key, which is kept OFF the server.
#  Copy it to a second (offline) place regularly — a backup on the same disk does
#  not survive the loss of that disk.
# =============================================================================
set -Eeuo pipefail

HYDRA_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
ENV_FILE="${HYDRA_DIR}/.env"
STATUS_DIR="${HYDRA_DIR}/runtime/backup"
QUIET=0
STANDBY_COPY=0   # 1 = the copy for the standby server: BACKUP_DIR/standby, one file, the backup card is not touched
ASSUME_YES=0     # restore --yes (hydra standby promote): no question
KEY_FILE=""      # restore / verify --key <private key>: for an encrypted backup
# The recovery PUBLIC key (audit P4-13). Outside the Hydra folder on purpose: not in the backup, not in git.
RECIPIENT="${HYDRA_BACKUP_RECIPIENT:-/etc/hydra/backup-recipient.asc}"

# shellcheck source=lib/common.sh
. "${HYDRA_DIR}/lib/common.sh"
env_val() { hydra_env "${ENV_FILE}" "$1"; }
say()  { [[ "${QUIET}" -eq 1 ]] || printf '%s\n' "$*"; }
ok()   { [[ "${QUIET}" -eq 1 ]] || printf '+ %s\n' "$*"; }
warn() { printf '! %s\n' "$*" >&2; }
die()  { printf 'x %s\n' "$*" >&2; exit 1; }
dc()   { docker compose --project-directory "${HYDRA_DIR}" --env-file "${ENV_FILE}" "$@"; }
running() { [[ -n "$(dc ps -q --status running "$1" 2>/dev/null)" ]]; }

[[ -f "${ENV_FILE}" ]] || die "Hydra is not installed in ${HYDRA_DIR} (.env missing)"
[[ "${EUID}" -eq 0 ]] || die "Run as root (sudo)."

BACKUP_DIR="$(env_val BACKUP_DIR)"; BACKUP_DIR="${BACKUP_DIR:-/var/backups/hydra}"
BACKUP_KEEP="$(env_val BACKUP_KEEP)"; [[ "${BACKUP_KEEP}" =~ ^[0-9]+$ ]] || BACKUP_KEEP=7
PROJECT="$(env_val COMPOSE_PROJECT_NAME)"; PROJECT="${PROJECT:-hydra-aiops}"
# Small volumes with application state (databases are dumped separately)
VOLUMES=(authelia_data netbox_media netbox_reports netbox_scripts)
# Everything Hydra keeps that is not the raw logs: reports, alert history, ratings, log sources,
# the inventory (RVTools / CSV), the vectors of the semantic memory, dismissals, and the Drain3
# log kinds (only without logs: when the logs are restored, the view rebuilds the kinds from them).
CH_TABLES=(ai_reports alert_events ai_ratings log_sources inventory inventory_imports case_vectors incident_dismissals)

helper_image() {   # an image that is always loaded (offline too) and has tar
  local img
  img="$(grep -E '^PORTAL_IMAGE=' "${HYDRA_DIR}/versions.env" 2>/dev/null | cut -d= -f2-)"
  printf '%s' "${img:-docker.io/library/python:3.13-alpine}"
}

ch_client() {   # clickhouse-client in the local ClickHouse container, admin password from the secret
  # shellcheck disable=SC2016  # $(cat ...) runs inside the container
  dc exec -T clickhouse sh -c 'umask 077; f=$(mktemp); printf "<clickhouse><password>%s</password></clickhouse>" "$(cat /run/secrets/ch_admin_password)" > "$f"; clickhouse-client --config-file "$f" "$@"; rc=$?; rm -f "$f"; exit $rc' sh "$@"
}

# --- encryption (gpg; a temporary keyring every time, nothing is left in root's keyring) ----------------------
backups() {   # the backups in BACKUP_DIR, newest first: "<mtime> <path>"
  find "${BACKUP_DIR}" -maxdepth 1 \( -name 'hydra-backup-*.tar.gz' -o -name 'hydra-backup-*.tar.gz.gpg' \) \
    -printf '%T@ %p\n' 2>/dev/null | sort -rn
}
is_plain() { [[ "$(head -c 2 "$1" | od -An -tx1 | tr -d ' \n')" == "1f8b" ]]; }   # gzip, i.e. not encrypted
encrypt_to() {   # encrypt_to <plain> <out>: to the recovery public key
  local h; h="$(mktemp -d)"
  gpg --homedir "${h}" --batch --yes --no-tty --quiet --trust-model always --recipient-file "${RECIPIENT}" \
      --output "$2" --encrypt "$1" 2>/dev/null
  local rc=$?; rm -rf "${h}"; return "${rc}"
}
encrypted_for_us() {   # is <file> an OpenPGP message for the recovery key? (no private key needed)
  local h want got; h="$(mktemp -d)"
  if [[ ! -s "${RECIPIENT}" ]]; then   # a standby server has no recovery key: an OpenPGP message at all
    gpg --homedir "${h}" --batch --list-packets "$1" 2>&1 | grep -q "pubkey enc packet"; local rc=$?; rm -rf "${h}"; return "${rc}"
  fi
  want="$(gpg --homedir "${h}" --batch --with-colons --import-options show-only --import "${RECIPIENT}" 2>/dev/null \
          | awk -F: '$1=="sub"||$1=="pub"{print $5}')"
  got="$(gpg --homedir "${h}" --batch --list-packets "$1" 2>&1 | sed -n 's/.*pubkey enc packet: .* keyid \([0-9A-F]*\).*/\1/p')"
  rm -rf "${h}"
  [[ -n "${got}" ]] && grep -qx "${got}" <<< "${want}"
}
decrypt_to() {   # decrypt_to <encrypted> <out>: with KEY_FILE (asks its passphrase, or HYDRA_BACKUP_KEY_PASSPHRASE)
  [[ -n "${KEY_FILE}" && -f "${KEY_FILE}" ]] || die "This backup is encrypted: add --key <private key file> (hydra backup key)"
  local h pass="${HYDRA_BACKUP_KEY_PASSPHRASE-}"
  if [[ -z "${HYDRA_BACKUP_KEY_PASSPHRASE+x}" ]]; then read -r -s -p "Passphrase of the recovery key: " pass; echo >&2; fi
  h="$(mktemp -d)"
  gpg --homedir "${h}" --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --import "${KEY_FILE}" 3<<< "${pass}" 2>/dev/null \
    && gpg --homedir "${h}" --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --output "$2" --decrypt "$1" 3<<< "${pass}" 2>/dev/null
  local rc=$?; rm -rf "${h}"; pass=""
  [[ "${rc}" -eq 0 ]] || die "Could not decrypt (wrong key or passphrase?)"
}

write_status() {   # small JSON for the portal Settings page (no secrets, no paths of secrets)
  local state="$1" file="${2:-}" size="${3:-0}" msg="${4:-}" count
  count="$(backups | wc -l)"
  mkdir -p "${STATUS_DIR}"
  printf '{"state":"%s","time":%s,"file":"%s","size":%s,"count":%s,"keep":%s,"dir":"%s","daily":"%s","message":"%s"}\n' \
    "${state}" "$(date +%s)" "${file}" "${size}" "${count}" "${BACKUP_KEEP}" "${BACKUP_DIR}" \
    "$(env_val BACKUP_DAILY)" "${msg//\"/\'}" > "${STATUS_DIR}/status.json.tmp"
  chmod 644 "${STATUS_DIR}/status.json.tmp"
  mv -f "${STATUS_DIR}/status.json.tmp" "${STATUS_DIR}/status.json"
}

# -----------------------------------------------------------------------------
do_backup() {
  local stamp name out size skipped=() failed=() ch_expected=""
  local dir="${BACKUP_DIR}"
  stamp="$(date +%Y%m%d-%H%M%S)"
  name="hydra-backup-${stamp}.tar.gz"
  local enc=0; [[ -s "${RECIPIENT}" ]] && enc=1
  [[ "${enc}" -eq 1 ]] && name="${name}.gpg"
  if [[ "${STANDBY_COPY}" -eq 1 ]]; then dir="${BACKUP_DIR}/standby"; name="standby-copy.tar.gz"; fi
  [[ "${enc}" -eq 0 ]] || command -v gpg >/dev/null 2>&1 || die "gpg is missing (apt install gnupg) — backups are set to be encrypted"
  install -d -m 700 "${BACKUP_DIR}" "${dir}"
  work="$(mktemp -d "${dir}/.work-XXXXXX")"   # global on purpose: used by the EXIT trap
  # do_backup always runs in a subshell, so this EXIT trap only cleans up its own folder
  trap 'rm -rf "${work:-}"' EXIT
  say "Hydra backup → ${dir}/${name}"

  # 1) Files: settings, passwords, certificates, generated configuration
  local f files=()
  for f in .env secrets certs runtime .zabbix_ssh_user; do [[ -e "${HYDRA_DIR}/${f}" ]] && files+=("${f}"); done
  tar -C "${HYDRA_DIR}" -czf "${work}/files.tar.gz" "${files[@]}" \
    || die "Could not save .env/secrets/certs/runtime"
  ok "settings, passwords, certificates"

  # 2) PostgreSQL (local container): all databases in one dump
  if running postgres; then
    dc exec -T postgres pg_dumpall -U postgres --clean --if-exists | gzip > "${work}/postgres.sql.gz" \
      || die "PostgreSQL dump failed — docker compose logs postgres"
    ok "PostgreSQL (NetBox, Authelia, Superset)"
  elif [[ "$(env_val PG_HOST)" != "postgres" && -n "$(env_val PG_HOST)" ]]; then
    skipped+=("PostgreSQL is external ($(env_val PG_HOST)) — backed up by its DBA")
  else
    skipped+=("PostgreSQL is not running")
  fi

  # 3) Small Docker volumes
  local v full have=()
  for v in "${VOLUMES[@]}"; do
    full="${PROJECT}_${v}"
    docker volume inspect "${full}" >/dev/null 2>&1 && have+=("${v}")
  done
  if [[ "${#have[@]}" -gt 0 ]]; then
    local mounts=()
    for v in "${have[@]}"; do mounts+=(-v "${PROJECT}_${v}:/vol/${v}:ro"); done
    docker run --rm --network none "${mounts[@]}" -v "${work}:/out" "$(helper_image)" \
      tar -C /vol -czf /out/volumes.tar.gz "${have[@]}" \
      || die "Could not save Docker volumes"
    ok "application data: ${have[*]}"
  fi

  # 5) Local ClickHouse: small tables (logs only when asked — they can be very large)
  if running clickhouse; then
    local t tables=("${CH_TABLES[@]}")
    if [[ "$(env_val BACKUP_CLICKHOUSE_LOGS)" == "true" ]]; then tables+=(logs); else tables+=(log_patterns_hourly); fi
    mkdir -p "${work}/clickhouse"
    local done_t=()
    for t in "${tables[@]}"; do
      if ch_client --query "SELECT * FROM hydra.${t} FORMAT Native" | gzip > "${work}/clickhouse/${t}.native.gz"; then
        done_t+=("${t}")
      else
        rm -f "${work}/clickhouse/${t}.native.gz"; failed+=("ClickHouse table ${t}")
      fi
    done
    ch_expected="${tables[*]}"
    ok "ClickHouse: ${done_t[*]:-none}"
  elif [[ "$(env_val CLICKHOUSE_MODE)" == "external" ]]; then
    skipped+=("ClickHouse is on the Storage server — backed up there")
  fi

  # 6) Manifest and one archive
  {
    printf 'created=%s\nhydra_version=%s\nhost=%s\n' "$(date -u +%FT%TZ)" \
      "$(git -C "${HYDRA_DIR}" -c safe.directory="${HYDRA_DIR}" rev-parse --short HEAD 2>/dev/null || echo '-')" "$(hostname)"
    printf 'skipped=%s\n' "${skipped[*]:-}"
    printf 'failed=%s\n' "${failed[*]:-}"
    printf 'ch_tables=%s\n' "${ch_expected}"      # verify checks that each of these is in the archive
  } > "${work}/MANIFEST"
  out="${dir}/${name}"
  local plain="${dir}/.plain-${stamp}.tar.gz"
  ( umask 077; tar -C "${work}" --exclude "./$(basename "${plain}")" -czf "${plain}" . ) || die "Could not write ${out}"
  trap 'rm -rf "${work:-}" "${plain:-}"' EXIT

  local s; for s in "${skipped[@]}"; do warn "skipped: ${s}"; done
  # 7) read it back once (before it is encrypted): a backup nobody can restore is no backup
  if ! ( do_verify "${plain}" ) >/dev/null 2>&1; then
    [[ "${STANDBY_COPY}" -eq 1 ]] || write_status failed "${name}" "$(stat -c %s "${plain}")" "the backup failed its check — run: hydra backup verify"
    die "The new backup failed its check (older backups were kept)"
  fi
  if [[ "${enc}" -eq 1 ]]; then
    ( umask 077; encrypt_to "${plain}" "${out}.tmp" ) || die "Could not encrypt the backup (hydra backup key)"
    encrypted_for_us "${out}.tmp" || die "The encrypted backup is not for the recovery key — nothing was kept"
    rm -f "${plain}"
  else
    mv -f "${plain}" "${out}.tmp"
  fi
  mv -f "${out}.tmp" "${out}"
  chmod 600 "${out}"
  size="$(stat -c %s "${out}")"
  [[ "${enc}" -eq 1 ]] && ok "encrypted to the recovery key (the private key is needed to restore)"
  # 8) only after a good new backup: keep the newest BACKUP_KEEP (a failing backup never pushes good ones out)
  if [[ "${BACKUP_KEEP}" -gt 0 && "${STANDBY_COPY}" -eq 0 ]]; then
    backups | tail -n +"$((BACKUP_KEEP + 1))" | cut -d' ' -f2- | xargs -r rm -f
  fi
  # 9) a part that should have been saved and was not (audit P4-12): the backup is kept, but called partial
  if [[ "${#failed[@]}" -gt 0 ]]; then
    local f; for f in "${failed[@]}"; do warn "NOT saved: ${f}"; done
    [[ "${STANDBY_COPY}" -eq 1 ]] || write_status partial "${name}" "${size}" "PARTIAL — not saved: ${failed[*]}"
    die "The backup is PARTIAL (kept as ${name}): not saved: ${failed[*]}"
  fi
  [[ "${STANDBY_COPY}" -eq 1 ]] && return 0
  write_status ok "${name}" "${size}" "${skipped[*]:-}"
  ok "Backup ready: ${out} ($(numfmt --to=iec "${size}" 2>/dev/null || echo "${size} B"))"
  say "  Copy it to a second place, e.g.: scp ${out} user@backup-host:"
}

# -----------------------------------------------------------------------------
# hydra backup verify [file]: is the backup usable for a restore? Read-only: every archive inside is
# read through (gzip -t), the parts a restore needs are there (.env, secrets, certificates, the
# PostgreSQL dump), and how old it is. Runs by itself after every backup.
do_verify() {
  local file="${1:-}" vw bad=0 age p file_plain=""
  if [[ -z "${file}" ]]; then
    file="$(backups | head -n 1 | cut -d' ' -f2-)"
    [[ -n "${file}" ]] || die "No backup in ${BACKUP_DIR} — make one: hydra backup"
  fi
  [[ -f "${file}" ]] || file="${BACKUP_DIR}/${file}"
  [[ -f "${file}" ]] || die "No such backup: ${file}   (list: hydra backup list)"
  say "Checking ${file} …"
  vw="$(mktemp -d)"
  # shellcheck disable=SC2064  # the folder name is fixed now
  trap "rm -rf '${vw}'" RETURN
  if ! is_plain "${file}"; then
    # encrypted: without the private key only the envelope can be checked (the content was checked when it was made)
    if [[ -z "${KEY_FILE}" ]]; then
      if encrypted_for_us "${file}"; then
        ok "encrypted to the recovery key; its content was checked when it was made"
        say "  Full check: hydra backup verify $(basename "${file}") --key <private key file>"
        return 0
      fi
      warn "not a gzip archive, and not encrypted to this server's recovery key"; return 1
    fi
    ( umask 077; decrypt_to "${file}" "${vw}/.plain.tar.gz" ) || return 1
    file_plain="${vw}/.plain.tar.gz"
  fi
  local src="${file_plain:-${file}}"
  gzip -t "${src}" 2>/dev/null || { warn "the archive is damaged (gzip)"; return 1; }
  tar -C "${vw}" --exclude ./.plain.tar.gz -xzf "${src}" || { warn "the archive cannot be unpacked"; return 1; }
  [[ -s "${vw}/MANIFEST" ]] && ok "made $(grep -m1 '^created=' "${vw}/MANIFEST" | cut -d= -f2), Hydra $(grep -m1 '^hydra_version=' "${vw}/MANIFEST" | cut -d= -f2)" \
    || { warn "MANIFEST is missing"; bad=1; }
  while IFS= read -r p; do
    gzip -t "${p}" 2>/dev/null || { warn "damaged inside: ${p#"${vw}/"}"; bad=1; }
  done < <(find "${vw}" -name '*.gz' -type f)
  if tar -tzf "${vw}/files.tar.gz" 2>/dev/null | grep -qE '^(\./)?\.env$' \
     && tar -tzf "${vw}/files.tar.gz" 2>/dev/null | grep -qE '^(\./)?secrets/'; then
    ok "settings and passwords (.env, secrets/, certificates)"
  else
    warn ".env or secrets/ is missing in files.tar.gz"; bad=1
  fi
  if [[ -f "${vw}/postgres.sql.gz" ]]; then
    if zcat "${vw}/postgres.sql.gz" | head -c 4096 | grep -q "PostgreSQL database cluster dump"; then
      ok "PostgreSQL dump ($(numfmt --to=iec "$(stat -c %s "${vw}/postgres.sql.gz")" 2>/dev/null))"
    else
      warn "the PostgreSQL dump does not look like pg_dumpall output"; bad=1
    fi
  elif grep -q "PostgreSQL is external" "${vw}/MANIFEST" 2>/dev/null; then
    say "  PostgreSQL is external — its DBA backs it up"
  else
    warn "no PostgreSQL dump"; bad=1
  fi
  [[ -f "${vw}/volumes.tar.gz" ]] && ok "application data (Docker volumes)"
  [[ -d "${vw}/clickhouse" ]] && ok "ClickHouse: $(find "${vw}/clickhouse" -name '*.native.gz' | wc -l) table(s)"
  # every table the backup meant to save must be in it (audit P4-12)
  local want t
  want="$(sed -n 's/^ch_tables=//p' "${vw}/MANIFEST" 2>/dev/null)"
  for t in ${want}; do
    [[ -s "${vw}/clickhouse/${t}.native.gz" ]] || { warn "ClickHouse table ${t} is missing in this backup"; bad=1; }
  done
  if grep -q '^failed=.' "${vw}/MANIFEST" 2>/dev/null; then
    warn "this backup is PARTIAL: $(sed -n 's/^failed=//p' "${vw}/MANIFEST")"; bad=1
  fi
  age=$(( ($(date +%s) - $(stat -c %Y "${file}")) / 3600 ))
  if [[ "${age}" -gt 26 ]]; then warn "this backup is ${age} h old (BACKUP_DAILY makes one every night)"; else ok "${age} h old"; fi
  if [[ "${bad}" -eq 0 ]]; then
    ok "Usable for a restore: hydra restore $(basename "${file}")"
  else
    warn "NOT usable as it is — make a new one: hydra backup"
  fi
  return "${bad}"
}

# -----------------------------------------------------------------------------
do_restore() {
  local file="${1:-}" ans restore_errors=()
  [[ -n "${file}" ]] || die "Usage: hydra restore <file>   (list: hydra backup list)"
  [[ -f "${file}" ]] || file="${BACKUP_DIR}/${file}"
  [[ -f "${file}" ]] || die "Not found: ${file}"
  work="$(mktemp -d)"; trap 'rm -rf "${work:-}"' EXIT
  local src="${file}"
  if ! is_plain "${file}"; then
    ( umask 077; decrypt_to "${file}" "${work}/.plain.tar.gz" ) || die "Nothing was changed."
    src="${work}/.plain.tar.gz"
  fi
  tar -C "${work}" -xzf "${src}" || die "The archive is damaged: ${file}"
  rm -f "${work}/.plain.tar.gz"
  [[ -f "${work}/files.tar.gz" ]] || die "Not a Hydra backup: ${file}"
  say "Backup: ${file}"; sed 's/^/  /' "${work}/MANIFEST" 2>/dev/null || true
  say ""
  say "Restore replaces the current settings, passwords and databases with the ones from the backup."
  say "A backup of the CURRENT state is made first. Hydra stops for a few minutes."
  if [[ "${ASSUME_YES}" -eq 1 ]]; then ans=y; else read -r -p "Restore? [y/N] " ans || ans=""; fi
  [[ "${ans}" =~ ^[yYdD] ]] || die "Cancelled, nothing was changed."

  ( do_backup ) || warn "Backup of the current state failed — continuing"

  say "Stopping Hydra …"
  dc down --remove-orphans >/dev/null 2>&1 || true
  tar -C "${HYDRA_DIR}" -xzf "${work}/files.tar.gz" || die "Could not restore files"
  chmod 700 "${HYDRA_DIR}/secrets"; find "${HYDRA_DIR}/secrets" -maxdepth 1 -type f -exec chmod 644 {} +
  chmod 600 "${ENV_FILE}"
  ok "settings, passwords, certificates"

  if [[ -f "${work}/volumes.tar.gz" ]]; then
    local v mounts=() names
    names="$(tar -tzf "${work}/volumes.tar.gz" | cut -d/ -f1 | sort -u | grep -v '^\.$' || true)"
    for v in ${names}; do
      docker volume create "${PROJECT}_${v}" >/dev/null
      mounts+=(-v "${PROJECT}_${v}:/vol/${v}")
    done
    # shellcheck disable=SC2016
    docker run --rm --network none "${mounts[@]}" -v "${work}:/in:ro" "$(helper_image)" \
      sh -c 'for d in /vol/*; do find "$d" -mindepth 1 -delete; done; tar -C /vol -xzf /in/volumes.tar.gz' \
      || die "Could not restore Docker volumes"
    ok "application data"
  fi

  if [[ -f "${work}/postgres.sql.gz" ]]; then
    dc up -d --pull never --no-build postgres >/dev/null
    for _ in $(seq 1 60); do dc exec -T postgres pg_isready -q -U postgres && break; sleep 2; done
    # pg_dumpall output always meets roles that exist already ("already exists"): those are not errors here;
    # any other ERROR is counted and makes the restore "finished WITH ERRORS" (audit P4-12)
    local pg_err="${work}/.psql.err" n_err
    gunzip -c "${work}/postgres.sql.gz" | dc exec -T postgres psql -q -U postgres -d postgres -v ON_ERROR_STOP=0 \
      >/dev/null 2>"${pg_err}" || true
    n_err="$(grep 'ERROR:' "${pg_err}" | grep -vc 'already exists' || true)"
    if [[ "${n_err}" -gt 0 ]]; then
      warn "PostgreSQL: ${n_err} error(s), e.g.: $(grep 'ERROR:' "${pg_err}" | grep -v 'already exists' | head -n 1)"
      restore_errors+=("PostgreSQL (${n_err} errors)")
    else
      ok "PostgreSQL"
    fi
  fi

  if [[ -d "${work}/clickhouse" ]] && [[ "$(env_val CLICKHOUSE_MODE)" == "local" ]]; then
    dc up -d --pull never --no-build clickhouse >/dev/null
    local t; for _ in $(seq 1 60); do ch_client --query "SELECT 1" >/dev/null 2>&1 && break; sleep 2; done
    for t in "${work}"/clickhouse/*.native.gz; do
      [[ -f "${t}" ]] || continue
      t="$(basename "${t}" .native.gz)"
      # load into a copy first, then swap: a failed INSERT leaves the current table as it was (audit P4-12)
      if ch_client --query "DROP TABLE IF EXISTS hydra.${t}__restore" \
         && ch_client --query "CREATE TABLE hydra.${t}__restore AS hydra.${t}" \
         && gunzip -c "${work}/clickhouse/${t}.native.gz" | ch_client --query "INSERT INTO hydra.${t}__restore FORMAT Native" \
         && ch_client --query "EXCHANGE TABLES hydra.${t}__restore AND hydra.${t}"; then
        ch_client --query "DROP TABLE IF EXISTS hydra.${t}__restore" >/dev/null 2>&1 || true
      else
        ch_client --query "DROP TABLE IF EXISTS hydra.${t}__restore" >/dev/null 2>&1 || true
        warn "ClickHouse table ${t} was not restored (the current one was kept)"; restore_errors+=("ClickHouse ${t}")
      fi
    done
    [[ " ${restore_errors[*]:-} " == *"ClickHouse"* ]] || ok "ClickHouse"
  fi

  say "Starting Hydra …"
  dc up -d --pull never --no-build >/dev/null || warn "Start reported errors — hydra status"
  if [[ "${#restore_errors[@]}" -gt 0 ]]; then
    warn "Restore finished WITH ERRORS: ${restore_errors[*]}. Check: hydra diag quick, hydra logs postgres / clickhouse"
    return 3                                   # 3 = restored and started, but with errors (1 = nothing restored)
  fi
  ok "Restore finished. Check: hydra diag quick"
}

do_list() {
  say "Backups in ${BACKUP_DIR} (newest first; kept: ${BACKUP_KEEP}):"
  find "${BACKUP_DIR}" -maxdepth 1 \( -name 'hydra-backup-*.tar.gz' -o -name 'hydra-backup-*.tar.gz.gpg' \) \
    -printf '%TY-%Tm-%Td %TH:%TM  %10s B  %f\n' 2>/dev/null | sort -r || true
  if [[ -s "${RECIPIENT}" ]]; then say "  (.gpg = encrypted to the recovery key: hydra restore <file> --key <private key file>)"; fi
}

case "${1:-backup}" in
  backup)  [[ "${2:-}" == "--quiet" ]] && QUIET=1
           if ! ( do_backup ); then write_status failed "" 0 "backup failed — run: hydra backup"; exit 1; fi ;;
  restore) f="${2:-}"; shift 2 || true
           while [[ $# -gt 0 ]]; do
             case "$1" in --yes) ASSUME_YES=1 ;; --key) KEY_FILE="${2:-}"; shift ;; esac; shift
           done
           do_restore "${f}" ;;
  standby-copy) QUIET=1; STANDBY_COPY=1; ( do_backup ) >&2 ;;
  list)    do_list ;;
  verify)  f="${2:-}"; [[ "${f}" == "--key" ]] && f=""
           [[ "${2:-}" == "--key" ]] && KEY_FILE="${3:-}"; [[ "${3:-}" == "--key" ]] && KEY_FILE="${4:-}"
           do_verify "${f}" ;;
  *)       die "Usage: backup.sh backup|restore <file> [--yes] [--key <private key>]|list|verify [file] [--key <private key>]|standby-copy" ;;
esac
