# =============================================================================
#  Apache Superset 6.1 + ClickHouse drajver (Hydra AIOps)
# =============================================================================
#  The official "lean" image has no drivers for ClickHouse or PostgreSQL.
#  "pip install" is not possible in an air-gapped environment, so this image is built by
#  install.sh (option 1) while the Hydra server is still online, and packed into the
#  offline bundle together with the other images.
# =============================================================================
ARG SUPERSET_BASE_IMAGE=docker.io/apache/superset:6.1.0
FROM ${SUPERSET_BASE_IMAGE}

USER root

# Superset 6.x uses the virtual environment /app/.venv and "uv" to install packages.
#   clickhouse-connect  — ClickHouse driver (URI scheme clickhousedb://)
#   psycopg2-binary     — PostgreSQL for Superset metadata
RUN uv pip install --python /app/.venv/bin/python --no-cache \
        "clickhouse-connect>=0.8,<1.0" \
        "psycopg2-binary>=2.9,<3.0" \
 && /app/.venv/bin/python -c "import clickhouse_connect, psycopg2; print('Hydra: drajveri OK')"

USER superset
