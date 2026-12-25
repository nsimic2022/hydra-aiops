#!/bin/bash
# =============================================================================
#  StackStorm — one-time generation of the datastore encryption key
# =============================================================================
#  Run by the "st2makesecrets" container (as root) on the first start.
#  The key stays in the stackstorm_keys volume and is never overwritten.
#  (based on the official st2-docker project, Apache 2.0)
# =============================================================================
set -euo pipefail

KEYPATH=/etc/st2/keys/datastore_key.json
if [[ ! -f "${KEYPATH}" ]]; then
  echo "[hydra] Generating ${KEYPATH}"
  st2-generate-symmetric-crypto-key --key-path "${KEYPATH}"
  chown -R st2:st2 /etc/st2/keys
  chmod -R 750 /etc/st2/keys
else
  echo "[hydra] ${KEYPATH} already exists — skipping"
fi
