# =============================================================================
#  Apache Superset 6.1 — konfiguracija (Hydra AIOps)
# =============================================================================
#  - Secrets are read from Docker Secrets (/run/secrets/...), not from .env.
#  - Sign-in: the user comes from the Authelia header "Remote-User" through
#    Traefik (AUTH_REMOTE_USER). Superset cannot be reached except through Traefik.
#  - Metadata: PostgreSQL; cache: Redis (databases 2 and 3).
# =============================================================================
import os

from flask_appbuilder.security.manager import AUTH_REMOTE_USER


def _read_secret(name: str) -> str:
    """Reads a secret from /run/secrets/<name> (without the trailing newline)."""
    path = f"/run/secrets/{name}"
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError as exc:
        raise RuntimeError(f"Hydra: nedostaje Docker secret {path}") from exc


# -----------------------------------------------------------------------------
# Basics
# -----------------------------------------------------------------------------
SECRET_KEY = _read_secret("superset_secret_key")

_PG_HOST = os.environ.get("PG_HOST", "postgres")
_PG_PORT = os.environ.get("PG_PORT", "5432")
# Passwords from install.sh are hexadecimal — safe in a URI without encoding
SQLALCHEMY_DATABASE_URI = (
    f"postgresql+psycopg2://superset:{_read_secret('pg_superset_password')}"
    f"@{_PG_HOST}:{_PG_PORT}/superset"
)

# Behind Traefik (X-Forwarded-* headers)
ENABLE_PROXY_FIX = True
PROXY_FIX_CONFIG = {"x_for": 1, "x_proto": 1, "x_host": 1, "x_port": 1, "x_prefix": 1}

SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Air-gapped: no telemetry and no external resources
SCARF_ANALYTICS = False
FEATURE_FLAGS = {
    "DASHBOARD_RBAC": True,
}

# -----------------------------------------------------------------------------
# SSO through Authelia (Remote-User header)
# -----------------------------------------------------------------------------
AUTH_TYPE = AUTH_REMOTE_USER
# A new user is created automatically at the first sign-in with the role "Gamma"
# (view dashboards). Admin roles are granted by an administrator in Superset.
AUTH_USER_REGISTRATION = True
AUTH_USER_REGISTRATION_ROLE = "Gamma"


class RemoteUserMiddleware:
    """
    Moves the Remote-User header (HTTP_REMOTE_USER in the WSGI environment),
    which Traefik sets after the Authelia check, into REMOTE_USER, which
    Flask-AppBuilder uses for AUTH_REMOTE_USER.

    The Traefik middleware "strip-identity-headers" removes this header from
    client requests, so only Authelia can set it.
    """

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        user = environ.pop("HTTP_REMOTE_USER", None)
        if user:
            environ["REMOTE_USER"] = user
        return self.app(environ, start_response)


ADDITIONAL_MIDDLEWARE = [RemoteUserMiddleware]

# Superset 6 has its own (React) sign-in page at /login that does NOT read
# REMOTE_USER — a user from Authelia would always end up at the password form.
# It is turned off, so /login is handled by Flask-AppBuilder AuthRemoteUserView:
# it reads REMOTE_USER, signs the user in (or creates them) and sends them back.
from superset.security import SupersetSecurityManager  # noqa: E402


class HydraSecurityManager(SupersetSecurityManager):
    register_superset_auth_view = False


CUSTOM_SECURITY_MANAGER = HydraSecurityManager

# Superset 6 expects these keys in the configuration (otherwise KeyError → HTTP 500).
# reCAPTCHA is not used (air-gapped, sign-in through Authelia).
RECAPTCHA_PUBLIC_KEY = ""
RECAPTCHA_PRIVATE_KEY = ""

# -----------------------------------------------------------------------------
# Cache (Redis)
# -----------------------------------------------------------------------------
_REDIS_PASSWORD = _read_secret("redis_password")
_REDIS_BASE = {
    "CACHE_TYPE": "RedisCache",
    "CACHE_REDIS_HOST": "redis",
    "CACHE_REDIS_PORT": 6379,
    "CACHE_REDIS_PASSWORD": _REDIS_PASSWORD,
}
CACHE_CONFIG = {**_REDIS_BASE, "CACHE_DEFAULT_TIMEOUT": 300,
                "CACHE_KEY_PREFIX": "superset_meta_", "CACHE_REDIS_DB": 2}
DATA_CACHE_CONFIG = {**_REDIS_BASE, "CACHE_DEFAULT_TIMEOUT": 600,
                     "CACHE_KEY_PREFIX": "superset_data_", "CACHE_REDIS_DB": 3}
FILTER_STATE_CACHE_CONFIG = {**_REDIS_BASE, "CACHE_DEFAULT_TIMEOUT": 86400,
                             "CACHE_KEY_PREFIX": "superset_filter_", "CACHE_REDIS_DB": 3}
EXPLORE_FORM_DATA_CACHE_CONFIG = {**_REDIS_BASE, "CACHE_DEFAULT_TIMEOUT": 86400,
                                  "CACHE_KEY_PREFIX": "superset_explore_", "CACHE_REDIS_DB": 3}

# -----------------------------------------------------------------------------
# Queries
# -----------------------------------------------------------------------------
# ClickHouse on an HDD: allow longer queries, but limit the number of rows in SQL Lab
SQLLAB_TIMEOUT = 300
SUPERSET_WEBSERVER_TIMEOUT = 300
SQL_MAX_ROW = 100000
DISPLAY_MAX_ROW = 10000
