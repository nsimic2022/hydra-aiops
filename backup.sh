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
#  The archive CONTAINS PASSWORDS: it is chmod 600 in a root-only folder.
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

write_status() {   # small JSON for the portal Settings page (no secrets, no paths of secrets)
  local state="$1" file="${2:-}" size="${3:-0}" msg="${4:-}" count
  count="$(find "${BACKUP_DIR}" -maxdepth 1 -name 'hydra-backup-*.tar.gz' 2>/dev/null | wc -l)"
  mkdir -p "${STATUS_DIR}"
  printf '{"state":"%s","time":%s,"file":"%s","size":%s,"count":%s,"keep":%s,"dir":"%s","daily":"%s","message":"%s"}\n' \
    "${state}" "$(date +%s)" "${file}" "${size}" "${count}" "${BACKUP_KEEP}" "${BACKUP_DIR}" \
    "$(env_val BACKUP_DAILY)" "${msg//\"/\'}" > "${STATUS_DIR}/status.json.tmp"
  chmod 644 "${STATUS_DIR}/status.json.tmp"
  mv -f "${STATUS_DIR}/status.json.tmp" "${STATUS_DIR}/status.json"
}

# -----------------------------------------------------------------------------
do_backup() {
  local stamp name out size skipped=()
  local dir="${BACKUP_DIR}"
  stamp="$(date +%Y%m%d-%H%M%S)"
  name="hydra-backup-${stamp}.tar.gz"
  if [[ "${STANDBY_COPY}" -eq 1 ]]; then dir="${BACKUP_DIR}/standby"; name="standby-copy.tar.gz"; fi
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
    for t in "${tables[@]}"; do
      if ch_client --query "SELECT * FROM hydra.${t} FORMAT Native" | gzip > "${work}/clickhouse/${t}.native.gz"; then :
      else rm -f "${work}/clickhouse/${t}.native.gz"; skipped+=("ClickHouse table ${t}"); fi
    done
    ok "ClickHouse: ${tables[*]}"
  elif [[ "$(env_val CLICKHOUSE_MODE)" == "external" ]]; then
    skipped+=("ClickHouse is on the Storage server — backed up there")
  fi

  # 6) Manifest and one archive
  {
    printf 'created=%s\nhydra_version=%s\nhost=%s\n' "$(date -u +%FT%TZ)" \
      "$(git -C "${HYDRA_DIR}" -c safe.directory="${HYDRA_DIR}" rev-parse --short HEAD 2>/dev/null || echo '-')" "$(hostname)"
    printf 'skipped=%s\n' "${skipped[*]:-}"
  } > "${work}/MANIFEST"
  out="${dir}/${name}"
  ( umask 077; tar -C "${work}" -czf "${out}.tmp" . ) || die "Could not write ${out}"
  mv -f "${out}.tmp" "${out}"
  chmod 600 "${out}"
  size="$(stat -c %s "${out}")"

  local s; for s in "${skipped[@]}"; do warn "skipped: ${s}"; done
  # 7) read it back once: a backup nobody can restore is no backup
  if ! ( do_verify "${out}" ) >/dev/null 2>&1; then
    [[ "${STANDBY_COPY}" -eq 1 ]] || write_status failed "${name}" "${size}" "the backup failed its check — run: hydra backup verify"
    die "The new backup failed its check: hydra backup verify ${name}  (older backups were kept)"
  fi
  # 8) only after a good new backup: keep the newest BACKUP_KEEP (a failing backup never pushes good ones out)
  if [[ "${BACKUP_KEEP}" -gt 0 && "${STANDBY_COPY}" -eq 0 ]]; then
    find "${BACKUP_DIR}" -maxdepth 1 -name 'hydra-backup-*.tar.gz' -printf '%T@ %p\n' | sort -rn \
      | tail -n +"$((BACKUP_KEEP + 1))" | cut -d' ' -f2- | xargs -r rm -f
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
  local file="${1:-}" vw bad=0 age p
  if [[ -z "${file}" ]]; then
    file="$(find "${BACKUP_DIR}" -maxdepth 1 -name 'hydra-backup-*.tar.gz' -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n 1 | cut -d' ' -f2-)"
    [[ -n "${file}" ]] || die "No backup in ${BACKUP_DIR} — make one: hydra backup"
  fi
  [[ -f "${file}" ]] || file="${BACKUP_DIR}/${file}"
  [[ -f "${file}" ]] || die "No such backup: ${file}   (list: hydra backup list)"
  say "Checking ${file} …"
  gzip -t "${file}" 2>/dev/null || { warn "the archive is damaged (gzip)"; return 1; }
  vw="$(mktemp -d)"
  # shellcheck disable=SC2064  # the folder name is fixed now
  trap "rm -rf '${vw}'" RETURN
  tar -C "${vw}" -xzf "${file}" || { warn "the archive cannot be unpacked"; return 1; }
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
  local file="${1:-}" ans
  [[ -n "${file}" ]] || die "Usage: hydra restore <file>   (list: hydra backup list)"
  [[ -f "${file}" ]] || file="${BACKUP_DIR}/${file}"
  [[ -f "${file}" ]] || die "Not found: ${file}"
  work="$(mktemp -d)"; trap 'rm -rf "${work:-}"' EXIT
  tar -C "${work}" -xzf "${file}" || die "The archive is damaged: ${file}"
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
    gunzip -c "${work}/postgres.sql.gz" | dc exec -T postgres psql -q -U postgres -d postgres -v ON_ERROR_STOP=0 >/dev/null \
      || warn "PostgreSQL restore reported errors — check: hydra logs postgres"
    ok "PostgreSQL"
  fi

  if [[ -d "${work}/clickhouse" ]] && [[ "$(env_val CLICKHOUSE_MODE)" == "local" ]]; then
    dc up -d --pull never --no-build clickhouse >/dev/null
    local t; for _ in $(seq 1 60); do ch_client --query "SELECT 1" >/dev/null 2>&1 && break; sleep 2; done
    for t in "${work}"/clickhouse/*.native.gz; do
      [[ -f "${t}" ]] || continue
      t="$(basename "${t}" .native.gz)"
      ch_client --query "TRUNCATE TABLE IF EXISTS hydra.${t}" \
        && gunzip -c "${work}/clickhouse/${t}.native.gz" | ch_client --query "INSERT INTO hydra.${t} FORMAT Native" \
        || warn "ClickHouse table ${t} was not restored"
    done
    ok "ClickHouse"
  fi

  say "Starting Hydra …"
  dc up -d --pull never --no-build >/dev/null || warn "Start reported errors — hydra status"
  ok "Restore finished. Check: hydra diag quick"
}

do_list() {
  say "Backups in ${BACKUP_DIR} (newest first; kept: ${BACKUP_KEEP}):"
  find "${BACKUP_DIR}" -maxdepth 1 -name 'hydra-backup-*.tar.gz' -printf '%TY-%Tm-%Td %TH:%TM  %10s B  %f\n' 2>/dev/null | sort -r || true
}

case "${1:-backup}" in
  backup)  [[ "${2:-}" == "--quiet" ]] && QUIET=1
           if ! ( do_backup ); then write_status failed "" 0 "backup failed — run: hydra backup"; exit 1; fi ;;
  restore) [[ "${3:-}" == "--yes" ]] && ASSUME_YES=1
           do_restore "${2:-}" ;;
  standby-copy) QUIET=1; STANDBY_COPY=1; ( do_backup ) >&2 ;;
  list)    do_list ;;
  verify)  do_verify "${2:-}" ;;
  *)       die "Usage: backup.sh backup|restore <file> [--yes]|list|verify [file]|standby-copy" ;;
esac
