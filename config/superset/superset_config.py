# =============================================================================
#  Apache Superset 6.1 — konfiguracija (Hydra AIOps)
# =============================================================================
#  - Tajne se čitaju iz Docker Secrets (/run/secrets/...), ne iz .env.
#  - Prijava: korisnik stiže iz Authelia zaglavlja "Remote-User" preko
#    Traefik-a (AUTH_REMOTE_USER). Superset nije dostupan mimo Traefik-a.
#  - Metapodaci: PostgreSQL; keš: Redis (baze 2 i 3).
# =============================================================================
import os

from flask_appbuilder.security.manager import AUTH_REMOTE_USER


def _read_secret(name: str) -> str:
    """Učitava tajnu iz /run/secrets/<name> (bez prelaza u novi red)."""
    path = f"/run/secrets/{name}"
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError as exc:
        raise RuntimeError(f"Hydra: nedostaje Docker secret {path}") from exc


# -----------------------------------------------------------------------------
# Osnovno
# -----------------------------------------------------------------------------
SECRET_KEY = _read_secret("superset_secret_key")

_PG_HOST = os.environ.get("PG_HOST", "postgres")
_PG_PORT = os.environ.get("PG_PORT", "5432")
# Lozinke iz install.sh su heksadecimalne — bezbedne u URI-ju bez kodiranja
SQLALCHEMY_DATABASE_URI = (
    f"postgresql+psycopg2://superset:{_read_secret('pg_superset_password')}"
    f"@{_PG_HOST}:{_PG_PORT}/superset"
)

# Iza Traefik-a (X-Forwarded-* zaglavlja)
ENABLE_PROXY_FIX = True
PROXY_FIX_CONFIG = {"x_for": 1, "x_proto": 1, "x_host": 1, "x_port": 1, "x_prefix": 1}

SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Air-gapped: bez telemetrije i spoljnih resursa
SCARF_ANALYTICS = False
FEATURE_FLAGS = {
    "DASHBOARD_RBAC": True,
}

# -----------------------------------------------------------------------------
# SSO preko Authelia (Remote-User zaglavlje)
# -----------------------------------------------------------------------------
AUTH_TYPE = AUTH_REMOTE_USER
# Novi korisnik se automatski kreira pri prvoj prijavi sa ulogom "Gamma"
# (pregled dashboard-a). Admin uloge dodeljuje administrator u Superset-u.
AUTH_USER_REGISTRATION = True
AUTH_USER_REGISTRATION_ROLE = "Gamma"


class RemoteUserMiddleware:
    """
    Prebacuje zaglavlje Remote-User (HTTP_REMOTE_USER u WSGI okruženju),
    koje postavlja Traefik nakon Authelia provere, u REMOTE_USER koji
    Flask-AppBuilder koristi za AUTH_REMOTE_USER.

    Traefik middleware "strip-identity-headers" briše ovo zaglavlje iz
    zahteva klijenta, pa ga može postaviti samo Authelia.
    """

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        user = environ.pop("HTTP_REMOTE_USER", None)
        if user:
            environ["REMOTE_USER"] = user
        return self.app(environ, start_response)


ADDITIONAL_MIDDLEWARE = [RemoteUserMiddleware]

# Superset 6 ima sopstvenu (React) stranu za prijavu na /login koja NE čita
# REMOTE_USER — korisnik iz Authelia-e bi uvek završio na formi za lozinku.
# Isključujemo je, pa /login obrađuje Flask-AppBuilder AuthRemoteUserView:
# pročita REMOTE_USER, prijavi (ili napravi) korisnika i vrati ga na stranu.
from superset.security import SupersetSecurityManager  # noqa: E402


class HydraSecurityManager(SupersetSecurityManager):
    register_superset_auth_view = False


CUSTOM_SECURITY_MANAGER = HydraSecurityManager

# Superset 6 očekuje ove ključeve u konfiguraciji (inače KeyError → HTTP 500).
# reCAPTCHA se ne koristi (air-gapped, prijava preko Authelia-e).
RECAPTCHA_PUBLIC_KEY = ""
RECAPTCHA_PRIVATE_KEY = ""

# -----------------------------------------------------------------------------
# Keš (Redis)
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
# Upiti
# -----------------------------------------------------------------------------
# ClickHouse nad HDD-om: dozvoli duže upite, ali ograniči broj redova u SQL Lab-u
SQLLAB_TIMEOUT = 300
SUPERSET_WEBSERVER_TIMEOUT = 300
SQL_MAX_ROW = 100000
DISPLAY_MAX_ROW = 10000
