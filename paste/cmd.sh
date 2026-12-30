#!/usr/bin/env bash
# =============================================================================
#  hydra paste — prepared commands from git; the user only runs them
# =============================================================================
# DESC: Read-only check: why the Zammad admin cannot sign in. Asks Zammad itself whether the
# DESC: account admin@<domain> exists, is active, is locked by failed attempts, and whether the
# DESC: password in secrets/zammad_admin_password is the one Zammad has. Never shows a password.
# DESC: Changes nothing.

set -uo pipefail
hydra="$(readlink -f "${HYDRA:-/opt/hydra-aiops/hydra}")"
dir="$(dirname "${hydra}")"
cd "${dir}" || exit 1
envv() { grep -E "^$1=" .env 2>/dev/null | tail -n 1 | cut -d= -f2-; }
domain="$(envv HYDRA_DOMAIN)"

echo "== 1. Hydra version and the password file"
echo "  git: $(git log --oneline -1 2>/dev/null)"
grep -q "cmd_zammad" hydra && echo "  hydra zammad admin: available" || echo "  hydra zammad admin: NOT available yet → hydra update"
f=secrets/zammad_admin_password
if [[ -s "${f}" ]]; then
  echo "  ${f}: $(tr -d '\n' < "${f}" | wc -c) characters, changed $(date -r "${f}" '+%Y-%m-%d %H:%M')"
else
  echo "  ${f}: EMPTY or missing"
fi

echo "== 2. What Zammad says about admin@${domain} (about a minute)"
timeout -k 5 240 docker compose run --rm --no-deps -T --entrypoint bash zammad-hydra-setup \
  /hydra/zammad/entrypoint.sh bundle exec rails r '
    email = "admin@#{ENV.fetch("HYDRA_DOMAIN")}"
    u = User.find_by(email: email)
    if u.nil?
      puts "  account #{email}: DOES NOT EXIST"
      puts "  admins that exist: #{User.joins(:roles).where(roles: { name: "Admin" }).pluck(:email).join(", ")}"
    else
      pw = File.read("/run/secrets/zammad_admin_password").strip rescue ""
      max = Setting.get("password_max_login_failed").to_i
      puts "  account #{email}: exists, login name \"#{u.login}\""
      puts "  active: #{u.active}"
      puts "  failed sign-ins: #{u.login_failed} (locked above #{max})"
      puts "  password in secrets/ matches the account: #{PasswordHash.verified?(u.password, pw) ? "YES" : "NO"}"
      puts "  roles: #{u.roles.pluck(:name).join(", ")}"
    end' </dev/null 2>&1 | grep -E '^  ' || echo "  (Zammad did not answer — is it running? hydra ps)"

echo "== 3. Starter settings log (last run)"
timeout -k 5 30 docker compose logs --no-color --tail 40 zammad-hydra-setup </dev/null 2>/dev/null \
  | grep -E '\[hydra-setup\]' | tail -n 14 | cut -c1-200 | sed 's/^/  /'
