#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene:
#      hydra paste
#  Redovi "# OPIS:" se prikazuju pre potvrde. Pokreće se na Hydra serveru kao root,
#  iz foldera instalacije. Komanda "hydra" je dostupna kao "$HYDRA".
# =============================================================================
# OPIS: Zabbix server (forgesre): uključi prosleđivanje tokena u Apache-u (Zabbix 7.0 i 7.2+/7.4)
# OPIS: Pita korisničko ime na Zabbix serveru (Enter = poslednje uneto), pa lozinku. Pravi rezervu; ako Apache prijavi grešku, sam vraća staro.
# OPIS: Na kraju sama proveri Zabbix (hydra test zabbix).

"$HYDRA" fix zabbix
