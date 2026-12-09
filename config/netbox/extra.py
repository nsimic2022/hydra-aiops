# =============================================================================
#  NetBox 4.7 — dodatna konfiguracija (Hydra AIOps)
# =============================================================================
#  netbox-docker automatski učitava sve .py fajlove iz /etc/netbox/config/.
#  Osnovna podešavanja (baza, Redis, SSO zaglavlja) su u promenljivim
#  okruženja u docker-compose.yml; ovde je samo ono što ne može kroz env.
# =============================================================================

# -----------------------------------------------------------------------------
# Pristup
# -----------------------------------------------------------------------------
# Bez prijave nema ni čitanja (ni preko web-a ni preko API-ja).
LOGIN_REQUIRED = True

# Svaki prijavljeni korisnik (član Hydra-Users ili Hydra-Admins u AD-u) može
# da ČITA sve objekte. Izmene smeju samo članovi grupe administratora
# (REMOTE_AUTH_SUPERUSER_GROUPS) ili korisnici kojima admin dodeli dozvole.
EXEMPT_VIEW_PERMISSIONS = ["*"]

# -----------------------------------------------------------------------------
# Iza Traefik-a (HTTPS se završava na Traefik-u)
# -----------------------------------------------------------------------------
# NetBox već sam veruje X-Forwarded-Proto/Host zaglavljima (ugrađeno u
# settings.py), pa je dovoljno označiti kolačiće kao "samo HTTPS".
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# -----------------------------------------------------------------------------
# Air-gapped okruženje: bez izlaska na internet
# -----------------------------------------------------------------------------
# Isključuje proveru novih verzija i spoljne servise
RELEASE_CHECK_URL = None
CENSUS_REPORTING_ENABLED = False
ISOLATED_DEPLOYMENT = True

# -----------------------------------------------------------------------------
# Lokalizacija
# -----------------------------------------------------------------------------
TIME_ZONE = "Europe/Belgrade"

# -----------------------------------------------------------------------------
# Promene se čuvaju 1 godinu (ko je šta menjao u topologiji)
# -----------------------------------------------------------------------------
CHANGELOG_RETENTION = 365
JOB_RETENTION = 90
