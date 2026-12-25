# =============================================================================
#  NetBox 4.7 — extra configuration (Hydra AIOps)
# =============================================================================
#  netbox-docker loads all .py files from /etc/netbox/config/ automatically.
#  The basic settings (database, Redis, SSO headers) are environment variables
#  in docker-compose.yml; here is only what cannot be set through env.
# =============================================================================

# -----------------------------------------------------------------------------
# Access
# -----------------------------------------------------------------------------
# No sign-in, no reading (neither on the web nor through the API).
LOGIN_REQUIRED = True

# Every signed-in user (member of Hydra-Users or Hydra-Admins in AD) may
# READ all objects. Only members of the administrators group may make changes
# (REMOTE_AUTH_SUPERUSER_GROUPS), or users an admin grants permissions to.
EXEMPT_VIEW_PERMISSIONS = ["*"]

# -----------------------------------------------------------------------------
# Behind Traefik (HTTPS ends at Traefik)
# -----------------------------------------------------------------------------
# NetBox already trusts the X-Forwarded-Proto/Host headers (built into
# settings.py), so it is enough to mark the cookies as "HTTPS only".
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# -----------------------------------------------------------------------------
# Air-gapped environment: no connections to the internet
# -----------------------------------------------------------------------------
# Turns off the new-version check and external services
RELEASE_CHECK_URL = None
CENSUS_REPORTING_ENABLED = False
ISOLATED_DEPLOYMENT = True

# -----------------------------------------------------------------------------
# Localization
# -----------------------------------------------------------------------------
TIME_ZONE = "Europe/Belgrade"

# -----------------------------------------------------------------------------
# Changes are kept for 1 year (who changed what in the topology)
# -----------------------------------------------------------------------------
CHANGELOG_RETENTION = 365
JOB_RETENTION = 90
