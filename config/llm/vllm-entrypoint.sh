#!/bin/sh
# =============================================================================
#  Hydra AIOps — lokalni vLLM (profil "localvllm")
# =============================================================================
#  Model se čita iz /models (./models/hf/ na hostu, samo čitanje), bez interneta.
#  Pozivanje alata (tool calling) je obavezno za HolmesGPT.
# =============================================================================
set -eu

if [ ! -f "${VLLM_MODEL_PATH}/config.json" ]; then
  echo "[hydra] GREŠKA: model ne postoji u ${VLLM_MODEL_PATH} (./models/hf/ na Hydra serveru)." >&2
  echo "[hydra] Preuzmite ga dok ste online: sudo ./install.sh 2 (offline paket)." >&2
  exit 1
fi

set -- vllm serve "${VLLM_MODEL_PATH}" \
  --served-model-name "${AI_LLM_MODEL}" \
  --host 0.0.0.0 --port 8000 \
  --max-model-len "${AI_MAX_CONTEXT:-131072}" \
  --enable-auto-tool-choice \
  --tool-call-parser "${VLLM_TOOL_PARSER:-qwen3_coder}" \
  --reasoning-parser "${VLLM_REASONING_PARSER:-qwen3}"

# API ključ samo ako je postavljen (secrets/llm_api_key)
if [ -s /run/secrets/llm_api_key ]; then
  VLLM_API_KEY="$(tr -d '\r\n' < /run/secrets/llm_api_key)"
  export VLLM_API_KEY
fi

# Dodatni parametri (npr. --gpu-memory-utilization 0.90 --tensor-parallel-size 2)
# shellcheck disable=SC2086
exec "$@" ${VLLM_EXTRA_ARGS:-}
