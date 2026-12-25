# =============================================================================
#  Rundeck — ACL for Hydra AIOps (OPTIONAL module, profile "rundeck")
# =============================================================================
#  TEMPLATE: install.sh replaces __HYDRA_ADMINS_GROUP__ and __HYDRA_USERS_GROUP__
#  (AD groups from .env) and writes the finished file to runtime/rundeck/hydra.aclpolicy.
#
#  Sign-in goes through Authelia SSO: Rundeck gets the user and the AD groups from the
#  Remote-User / Remote-Groups headers (preauthenticated mode).
#
#  Model "button with approval":
#    - Administrators (__HYDRA_ADMINS_GROUP__) create and change jobs (runbooks)
#    - L2/L3 (__HYDRA_USERS_GROUP__) see and RUN existing jobs,
#      but cannot change or delete them or run arbitrary (ad-hoc) commands
#    - Every run is recorded (who, when, with which parameters)
# =============================================================================

description: Hydra administrators — full access to projects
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

description: Hydra administrators — application management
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

description: L2/L3 engineers — view and run existing jobs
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

description: L2/L3 engineers — project visibility
context:
  application: 'rundeck'
for:
  project:
    - allow: [read]
  storage:
    - deny: '*'
by:
  group: '__HYDRA_USERS_GROUP__'
