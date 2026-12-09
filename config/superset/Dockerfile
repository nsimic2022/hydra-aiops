# =============================================================================
#  Apache Superset 6.1 + ClickHouse drajver (Hydra AIOps)
# =============================================================================
#  Zvanična "lean" slika ne sadrži drajvere za ClickHouse ni PostgreSQL.
#  U air-gapped okruženju "pip install" nije moguć, zato ovu sliku pravi
#  install.sh (Opcija 1) dok je Hydra server još online, i pakuje je u
#  offline paket zajedno sa ostalim slikama.
# =============================================================================
ARG SUPERSET_BASE_IMAGE=docker.io/apache/superset:6.1.0
FROM ${SUPERSET_BASE_IMAGE}

USER root

# Superset 6.x koristi virtuelno okruženje /app/.venv i "uv" za instalaciju paketa.
#   clickhouse-connect  — ClickHouse drajver (URI šema clickhousedb://)
#   psycopg2-binary     — PostgreSQL za Superset metapodatke
RUN uv pip install --python /app/.venv/bin/python --no-cache \
        "clickhouse-connect>=0.8,<1.0" \
        "psycopg2-binary>=2.9,<3.0" \
 && /app/.venv/bin/python -c "import clickhouse_connect, psycopg2; print('Hydra: drajveri OK')"

USER superset
