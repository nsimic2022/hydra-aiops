#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene:
#      hydra paste
#  Redovi "# OPIS:" se prikazuju pre potvrde. Pokreće se na Hydra serveru kao root,
#  iz foldera instalacije. Komanda "hydra" je dostupna kao "$HYDRA".
# =============================================================================
# OPIS: Zabbix server (forgesre): uključi CGIPassAuth u Apache-u, da token stiže do Zabbix-a
# OPIS: Traži root lozinku Zabbix servera. Pravi rezervu fajla i proverava Apache pre reload-a.
# OPIS: Na kraju sama proveri Zabbix (hydra test zabbix).

"$HYDRA" fix zabbix
