# =============================================================================
#  Rundeck — ACL za Hydra AIOps (OPCIONI modul, profil "rundeck")
# =============================================================================
#  ŠABLON: install.sh zamenjuje __HYDRA_ADMINS_GROUP__ i __HYDRA_USERS_GROUP__
#  (AD grupe iz .env) i upisuje gotov fajl u runtime/rundeck/hydra.aclpolicy.
#
#  Prijava ide preko Authelia SSO-a: Rundeck dobija korisnika i AD grupe kroz
#  zaglavlja Remote-User / Remote-Groups (preauthenticated režim).
#
#  Model "dugme uz odobrenje":
#    - Administratori (__HYDRA_ADMINS_GROUP__) prave i menjaju job-ove (runbook-ove)
#    - L2/L3 (__HYDRA_USERS_GROUP__) vide i POKREĆU postojeće job-ove,
#      ali ne mogu da ih menjaju, brišu ni da izvršavaju proizvoljne (ad-hoc) komande
#    - Svako pokretanje se beleži (ko, kada, sa kojim parametrima)
# =============================================================================

description: Hydra administratori — pun pristup projektima
context:
  project: '.*'
for:
  resource:
    - allow: '*'
  adhoc:
    - allow: '*'
  job:
    - allow: '*'
  node:
    - allow: '*'
  runner:
    - allow: '*'
by:
  group: '__HYDRA_ADMINS_GROUP__'

---

description: Hydra administratori — upravljanje aplikacijom
context:
  application: 'rundeck'
for:
  resource:
    - allow: '*'
  project:
    - allow: '*'
  project_acl:
    - allow: '*'
  storage:
    - allow: '*'
  system_acl:
    - allow: '*'
by:
  group: '__HYDRA_ADMINS_GROUP__'

---

description: L2/L3 inženjeri — pregled i pokretanje postojećih job-ova
context:
  project: '.*'
for:
  resource:
    - equals:
        kind: job
      allow: [read]
    - equals:
        kind: node
      allow: [read, refresh]
    - equals:
        kind: event
      allow: [read]
  job:
    - allow: [read, view, run, kill]
  node:
    - allow: [read, run]
  adhoc:
    - deny: '*'
by:
  group: '__HYDRA_USERS_GROUP__'

---

description: L2/L3 inženjeri — vidljivost projekata
context:
  application: 'rundeck'
for:
  project:
    - allow: [read]
  storage:
    - deny: '*'
by:
  group: '__HYDRA_USERS_GROUP__'
