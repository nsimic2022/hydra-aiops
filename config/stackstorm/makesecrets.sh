#!/bin/bash
# =============================================================================
#  StackStorm — jednokratno generisanje ključa za šifrovanje datastore-a
# =============================================================================
#  Pokreće ga kontejner "st2makesecrets" (kao root) pri prvom podizanju.
#  Ključ ostaje u volume-u stackstorm_keys i nikada se ne prepisuje.
#  (prema zvaničnom st2-docker projektu, Apache 2.0)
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
