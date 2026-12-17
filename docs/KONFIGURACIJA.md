# Hydra AIOps — referenca konfiguracije

Ovaj dokument opisuje **gde se šta podešava** posle instalacije: sve promenljive,
tajne, profile i podešavanja svake komponente. Za instalaciju korak po korak
pogledajte **[INSTALACIJA.md](INSTALACIJA.md)**.

> **Zlatno pravilo:** sve što pitaju Opcija 1 i Opcija 4 menjajte **ponovnim
> pokretanjem tih opcija**, a ne ručnom izmenom fajlova. Skripta tada ponovo
> generiše šablone (`runtime/`, `out/`) i restartuje samo potrebne kontejnere.
> Ručno menjajte samo ono što je ovde označeno kao **ručno**.

---

## Sadržaj

1. [Raspored fajlova](#1-raspored-fajlova)
2. [`.env` — sve promenljive](#2-env--sve-promenljive)
3. [`versions.env` — verzije slika](#3-versionsenv--verzije-slika)
4. [`secrets/` — sve tajne](#4-secrets--sve-tajne)
5. [Compose profili i opcioni moduli](#5-compose-profili-i-opcioni-moduli)
6. [Mreže i portovi](#6-mreže-i-portovi)
7. [Traefik (ulaz, TLS)](#7-traefik-ulaz-tls)
8. [Authelia (SSO, AD, 2FA)](#8-authelia-sso-ad-2fa)
9. [Keep (alarmi, workflow-i, email)](#9-keep-alarmi-workflow-i-email)
10. [HolmesGPT (AI istraga)](#10-holmesgpt-ai-istraga)
11. [Vector (logovi)](#11-vector-logovi)
12. [ClickHouse (arhiva)](#12-clickhouse-arhiva)
13. [NetBox](#13-netbox)
14. [Superset (izveštaji)](#14-superset-izveštaji)
15. [Portal](#portal)
16. [Rundeck](#16-rundeck)
17. [StackStorm](#17-stackstorm)
18. [PostgreSQL i Redis](#18-postgresql-i-redis)
19. [Šta zahteva restart](#19-šta-zahteva-restart)
20. [Rešavanje problema](#20-rešavanje-problema)

---

## 1. Raspored fajlova

```
hydra/                      (podrazumevano /opt/hydra)
├── install.sh              # TUI: opcije 1–4
├── docker-compose.yml      # svi servisi, mreže, tajne, profili
├── versions.env            # fiksne verzije slika (ručno, pa Opcija 1 i Opcija 2)
├── .env                    # podešavanja (piše Opcija 1; bez lozinki)
├── .env.example            # primer sa objašnjenjima
├── secrets/                # tajne (chmod 700 / fajlovi 644) — NIKAD u git
├── certs/
│   ├── hydra.crt, hydra.key  # wildcard sertifikat za *.HYDRA_DOMAIN
│   ├── ca/                   # Hydra CA (ako ju je napravila skripta)
│   └── trusted/              # CA kojima Hydra veruje (AD, Zabbix, NetBox)
├── config/                 # izvorna podešavanja i šabloni (u git-u)
│   ├── traefik/  authelia/  portal/  keep/  holmes/  vector/
│   ├── clickhouse/  netbox/  superset/  postgres/  zabbix/
│   ├── rundeck/  stackstorm/  llm/
├── runtime/                # generisano iz šablona (Opcija 1) — ne menjati ručno
│   ├── keep/workflows/  rundeck/hydra.aclpolicy  stackstorm/htpasswd
├── out/                    # SQL za druge servere (sadrži lozinke!)
│   ├── clickhouse_init.sql  postgres_external_init.sql
├── offline-bundle/         # Docker slike (Opcija 2)
├── models/                 # modeli lokalnog LLM-a: hf/ (vLLM), ollama/ (Ollama)
├── tools/                  # gum TUI binarni fajlovi
└── docs/                   # dokumentacija i dijagrami
```

`.gitignore` isključuje `.env`, sadržaj `secrets/` i `certs/`, `runtime/`, `out/`,
pakete u `offline-bundle/`, `tools/` i `models/`.

---

## 2. `.env` — sve promenljive

Piše ga Opcija 1, a pri ponovnom pokretanju nudi postojeće vrednosti. U `.env`
**nema lozinki**: one su u `secrets/`.

### Opšte
| Promenljiva | Primer | Koristi | Opis |
|---|---|---|---|
| `COMPOSE_PROJECT_NAME` | `hydra-aiops` | Compose | prefiks kontejnera i volume-a (ne menjati: ne zavisi od imena foldera, pa `hydra move` ne gubi podatke) |
| `TZ` | `Europe/Belgrade` | svi | vremenska zona |
| `HYDRA_DOMAIN` | `hydra.firma.lan` | Traefik, Authelia, portal, Keep | bazni domen; poddomeni ispod |
| `HYDRA_SERVER_IP` | `10.10.20.12` | ClickHouse SQL | nalozi `hydra_ro`/`hydra_writer` dozvoljeni samo sa ove IP |

### LLM (AI server ili lokalni kontejner)
| Promenljiva | Primer | Opis |
|---|---|---|
| `AI_MODE` | `external` / `local` | zaseban AI server ili kontejner na Hydra serveru |
| `AI_ENGINE` | `vllm` / `ollama` | koji server modela |
| `AI_LLM_BASE_URL` | `http://10.10.20.11:8000/v1` | OpenAI-kompatibilni API. Lokalno: `http://llm:8000/v1` (vLLM) ili `http://llm:11434/v1` (Ollama) |
| `AI_LLM_MODEL` | `Qwen/Qwen3.6-35B-A3B` | tačan `id` iz `/v1/models`; kod zasebnog servera bira se sa liste koju server vrati |
| `AI_MAX_CONTEXT` | `131072` | max tokena konteksta (vLLM: ≤ `--max-model-len`; lokalni Ollama: `OLLAMA_CONTEXT_LENGTH`) |
| `AI_MAX_OUTPUT` | `16384` | max tokena odgovora |
| `VLLM_HF_REPO` | `Qwen/Qwen3.6-35B-A3B` | lokalni vLLM: Hugging Face ime modela |
| `VLLM_MODEL_DIR` | `Qwen3.6-35B-A3B` | lokalni vLLM: folder u `models/hf/` |
| `VLLM_TOOL_PARSER` / `VLLM_REASONING_PARSER` | `qwen3_coder` / `qwen3` | lokalni vLLM: menjati samo uz drugu porodicu modela |
| `VLLM_EXTRA_ARGS` | `--gpu-memory-utilization 0.90` | lokalni vLLM: dodatni parametri (npr. `--tensor-parallel-size 2`) |
| `OLLAMA_MODEL` | `qwen3.5:4b` | lokalni Ollama: mali model (~3,4 GB, sa pozivanjem alata) u `models/ollama/` |
| `OLLAMA_GPU` | `true` / `false` | lokalni Ollama: GPU ili samo CPU |

### ClickHouse (Storage server ili lokalni kontejner)
| Promenljiva | Primer | Opis |
|---|---|---|
| `CLICKHOUSE_MODE` | `external` / `local` | Storage server ili kontejner na Hydra serveru |
| `CLICKHOUSE_HOST` | `10.10.20.13` | Storage server; lokalno uvek `clickhouse` |
| `CLICKHOUSE_HTTP_PORT` | `8123` | HTTP interfejs |
| `CLICKHOUSE_DATA_DIR` | prazno ili `/data/clickhouse` | lokalno: folder za podatke (prazno = Docker volume `clickhouse_data`) |
| `HYDRA_LOCAL` | `clickhouse,vllm` | šta radi lokalno umesto na zasebnom serveru (popunjava Opcija 1) |

### Zabbix
| Promenljiva | Primer | Opis |
|---|---|---|
| `ZABBIX_WEB_URL` | `https://zabbix.firma.lan` | link u portalu i emailu |
| `ZABBIX_API_URL` | `https://zabbix.firma.lan/api_jsonrpc.php` | pun API endpoint |
| `ZABBIX_ORIGIN` | `https://zabbix.firma.lan` | šema+host (HolmesGPT HTTP whitelist) |
| `ZABBIX_API_PATH` | `/api_jsonrpc.php` | putanja (HolmesGPT HTTP whitelist) |
| `ZABBIX_VERIFY_SSL` | `true` | provera TLS sertifikata Zabbix-a |
| `ZABBIX_SOURCE_CIDRS` | `10.10.20.5/32,10.10.30.0/28` | samo ove adrese smeju da pošalju webhook |

### Email
| Promenljiva | Primer | Opis |
|---|---|---|
| `SMTP_HOST` / `SMTP_PORT` | `smtp.firma.lan` / `587` | SMTP relay |
| `SMTP_ENCRYPTION` | `TLS` / `SSL` / `None` | TLS = STARTTLS |
| `SMTP_USER` | prazno | prazno = relay bez prijave |
| `MAIL_FROM` | `hydra-aiops@firma.lan` | pošiljalac |
| `MAIL_TO` | `noc-l2@firma.lan,noc-l3@firma.lan` | primaoci AI izveštaja (zarezom odvojeni) |

### Active Directory
| Promenljiva | Primer | Opis |
|---|---|---|
| `LDAP_URL` | `ldaps://dc01.firma.lan:636` | domain controller |
| `LDAP_TLS_SERVER_NAME` | `dc01.firma.lan` | ime za proveru sertifikata |
| `LDAP_TLS_SKIP_VERIFY` | `false` | `true` samo privremeno, za test |
| `LDAP_BASE_DN` | `DC=firma,DC=lan` | |
| `LDAP_BIND_USER` | `CN=svc-hydra,OU=…` | servisni nalog |
| `LDAP_USERS_GROUP` | `Hydra-Users` | pristup Hydri |
| `LDAP_ADMINS_GROUP` | `Hydra-Admins` | administratori (NetBox superuser, StackStorm, Rundeck admin) |
| `HYDRA_ADMIN_USER` | `pera.peric` | prvi Superset admin |

### NetBox
| Promenljiva | Primer | Opis |
|---|---|---|
| `NETBOX_MODE` | `local` / `external` | lokalni kontejner ili postojeći NetBox |
| `NETBOX_URL` | `http://netbox:8080` ili `https://netbox.firma.lan` | API adresa koju koristi HolmesGPT |
| `NETBOX_WEB_URL` | `https://netbox.firma.lan` | link u portalu (external) |
| `NETBOX_VERIFY_SSL` | `true` | provera TLS-a spoljnog NetBox-a |

### Moduli, baze, Kubernetes
| Promenljiva | Primer | Opis |
|---|---|---|
| `HYDRA_MODULES` | `rundeck,stackstorm` | uključeni opcioni moduli (rute, portal) |
| `COMPOSE_PROFILES` | `localdb,localnetbox,rundeck` | koji Compose profili se pokreću (vidi §5) |
| `PG_HOST` / `PG_PORT` | `postgres` / `5432` | `postgres` = kontejner; inače adresa DB servera |
| `K8S_ENABLED` | `true` / `false` | HolmesGPT Kubernetes alati (zahteva `secrets/kubeconfig`) |

---

### SIEM i izvori logova (opciono)

| Promenljiva | Podrazumevano | Opis |
|---|---|---|
| `SIEM_ENABLED` | `false` | `true` = Vector šalje kopiju **svih** logova (pre filtera šuma) spoljnom SIEM-u |
| `SIEM_ENDPOINT` | — | `host:port` SIEM prijemnika (npr. `siem.firma.lan:6514`); pogrešan format → SIEM se preskače, Vector radi |
| `SIEM_PROTOCOL` | `tls` | `tls` (preporuka) ili `tcp` (samo u zatvorenoj mreži) |
| `SIEM_CA_FILE` | — | ime CA fajla u `certs/trusted/` (prazno = sistemski CA) |
| `SILENT_LOG_MINUTES` | `60` | uređaj koji je redovno slao logove (bar 6 od 24 h), a ćuti ovoliko minuta → *Log Source Alert* u INCIDENTS; `0` = isključeno |

### Docker mreže

| Promenljiva | Podrazumevano | Opis |
|---|---|---|
| `HYDRA_DOCKER_NET` | `192.168.252` | prva tri okteta jedne **slobodne /24** u firmi. Iz nje: `.0/26` hydra_edge, `.64/27` hydra_internal, `.96/27` hydra_automation, `.128/27` hydra_data, `.160/27` docker0, `.192/26` ostale Docker mreže (`/etc/docker/daemon.json`). Bez ovoga Docker uzima 172.17–172.31 i mašine iz tih opsega u firmi postaju nedostupne sa Hydre. Promena → `hydra update` (kratko zaustavljanje, podaci ostaju). |

Format prema SIEM-u: jedan JSON objekat po redu (`timestamp`, `host`, `source_ip`, `app`,
`facility`, `severity`, `severity_name`, `message`, `source_type`). Splunk (TCP/TLS input,
`_json`), Wazuh/OpenSearch, QRadar (JSON DSM) i Graylog (Raw/JSON TCP) ga primaju bez
dodatnih alata. SIEM izlaz ima sopstveni disk bafer (512 MB); kada se napuni, najnovije
kopije se odbacuju — glavni tok (ClickHouse) nikada ne čeka na SIEM.

## 3. `versions.env` — verzije slika

Sve verzije su fiksne (bez `latest`). Menja se **ručno**, posle čega slede
Opcija 1 (preuzima nove slike dok ste online) i Opcija 2 (novi offline paket).

| Promenljiva | Vrednost | Napomena |
|---|---|---|
| `TRAEFIK_IMAGE` | `traefik:v3.8.1` | |
| `AUTHELIA_IMAGE` | `authelia/authelia:4.39.28` | |
| `PORTAL_IMAGE` | `python:3.13-alpine` | portal koristi samo standardnu biblioteku |
| `KEEP_API_IMAGE` / `KEEP_UI_IMAGE` | `…keep-api:0.55.0` / `…keep-ui:0.55.0` | |
| `HOLMES_IMAGE` | `robustadev/holmes:0.49.0` | |
| `NETBOX_IMAGE` | `netboxcommunity/netbox:v4.7-5.1.2` | |
| `SUPERSET_BASE_IMAGE` / `SUPERSET_IMAGE` | `apache/superset:6.1.0` / `hydra-aiops/superset:6.1.0-clickhouse` | druga se gradi lokalno |
| `VECTOR_IMAGE` | `timberio/vector:0.63.0-debian` | |
| `POSTGRES_IMAGE` | `postgres:16-alpine` | |
| `REDIS_IMAGE` | `redis:7.2-alpine` | 7.2 namerno: BSD licenca |
| `ST2_IMAGE_PREFIX` / `ST2_VERSION` | `docker.io/stackstorm/` / `3.9.0` | samo x86_64 |
| `ST2_MONGO_IMAGE` / `ST2_RABBITMQ_IMAGE` | `mongo:7.0` / `rabbitmq:3.13-alpine` | |
| `RUNDECK_IMAGE` | `rundeck/rundeck:5.20.1` | |
| `CLICKHOUSE_IMAGE` | `clickhouse/clickhouse-server:26.8` | samo lokalni ClickHouse |
| `VLLM_IMAGE` | `vllm/vllm-openai:v0.32.0` | samo lokalni vLLM (~10 GB, x86_64 + NVIDIA) |
| `OLLAMA_IMAGE` | `ollama/ollama:0.40.19` | samo lokalni Ollama |

> Pre nadogradnje pročitajte release notes. Najosetljiviji su Keep i HolmesGPT:
> menjaju se nazivi API-ja i formati konfiguracije.

---

## 4. `secrets/` — sve tajne

- Folder `secrets/` ima prava `700` (samo root na hostu), fajlovi `644`. Ulazi se
  samo kroz zaključan folder, a kontejneri sa ne-root korisnikom mogu da pročitaju
  tajnu koja im je dodeljena.
- Kontejner vidi **samo** tajne navedene kod njega, kao `/run/secrets/<ime>`.
- Nijedna tajna nije u `.env`, u slikama ni u logovima.

### Generiše ih skripta (Opcija 1, ako ne postoje)
| Tajna | Koristi | Napomena |
|---|---|---|
| `pg_superuser_password` | postgres | samo kod lokalnog PostgreSQL-a |
| `pg_netbox_password`, `pg_keep_password`, `pg_superset_password`, `pg_authelia_password`, `pg_rundeck_password` | odgovarajuća aplikacija | po jedan DB nalog po aplikaciji |
| `redis_password` | redis, netbox, superset, authelia | |
| `netbox_secret_key`, `netbox_api_token_pepper` | netbox | ne menjati: pepper menja sve postojeće v2 tokene |
| `superset_secret_key` | superset | ne menjati: šifruje lozinke izvora podataka |
| `keep_nextauth_secret` | keep-ui, keep-api | |
| `keep_zabbix_api_key` | keep-api, Zabbix media type | ključ u parametru `keepApiKey` |
| `holmes_api_key` | holmes, portal, Keep workflow, diag | HolmesGPT odgovara samo uz ovaj ključ (`X-API-Key`); generiše se sam |
| `st2_rabbitmq_password`, `st2_redis_password` | st2-rabbitmq, st2-redis, svi st2 servisi | interni RabbitMQ (korisnik `hydra`, bez `guest`) i Redis za StackStorm; upisuju se u `runtime/stackstorm/st2.docker.conf` |
| `authelia_jwt_secret`, `authelia_session_secret`, `authelia_storage_encryption_key` | authelia | promena ključa za skladište briše TOTP registracije |
| `ch_ro_password` | holmes, superset, portal | ClickHouse `hydra_ro` |
| `ch_writer_password` | vector | ClickHouse `hydra_writer` |
| `st2_admin_password` | — | ulazi samo kao heš u `runtime/stackstorm/htpasswd` |
| `authelia_local_admin_password` | authelia (samo heš u `runtime/authelia/users.yml`) | lokalni admin dok AD nije povezan |
| `ch_admin_password` | clickhouse (lokalni) | administrator `default` lokalnog ClickHouse-a; koristi ga samo install.sh za šemu |

### Unosi ih korisnik
| Tajna | Gde se unosi | Koristi |
|---|---|---|
| `zabbix_api_token` | Opcija 1 | holmes, portal |
| `ldap_bind_password` | Opcija 1 | authelia |
| `smtp_password` | Opcija 1 (ako postoji SMTP korisnik) | keep-api |
| `llm_api_key` | Opcija 1 (može prazno) | holmes, portal |
| `kubeconfig` | Opcija 1 (putanja do fajla) | holmes |
| `netbox_ro_token` | Opcija 4 | holmes, portal |

### Rotacija lozinke
- **Uneta tajna** (token, AD lozinka): ponovo pokrenite Opciju 1 ili 4. Za ručnu
  izmenu: `printf '%s' 'NOVA' | sudo tee secrets/<ime> >/dev/null`, pa
  `sudo docker compose up -d --force-recreate <servis>`.
- **Generisana DB lozinka:** obrišite fajl, pokrenite Opciju 1 (napravi novu i nove
  SQL skripte), pa promenite lozinku i u bazi:
  - lokalni PostgreSQL: `ALTER ROLE … PASSWORD …` kroz `docker compose exec postgres psql -U postgres`;
  - ClickHouse: ponovo pokrenite `out/clickhouse_init.sql` (sadrži `ALTER USER`).

---

## 5. Compose profili i opcioni moduli

| Profil | Uključuje | Kada |
|---|---|---|
| *(bez profila)* | traefik, authelia, portal, keep-api, keep-ui, holmes, superset(-init), vector, redis | uvek |
| `localdb` | postgres | PostgreSQL u kontejneru |
| `localnetbox` | netbox, netbox-worker | NetBox u kontejneru |
| `rundeck` | rundeck | modul Rundeck |
| `stackstorm` | st2* (13 kontejnera), st2-mongo, st2-rabbitmq, st2-redis | modul StackStorm |
| `localch` | clickhouse | ClickHouse na Hydra serveru |
| `localvllm` | vllm | LLM na Hydra serveru, vLLM + NVIDIA GPU |
| `localollama` | ollama | LLM na Hydra serveru, Ollama + NVIDIA GPU |
| `localollamacpu` | ollama-cpu | LLM na Hydra serveru, Ollama bez GPU-a |

Od tri LLM profila uključen je najviše jedan. Svi su na mreži `hydra_data` pod
istim imenom `llm`, pa HolmesGPT i portal ne zavise od izbora.

`COMPOSE_PROFILES` u `.env` određuje koji profili se pokreću, pa obične
`docker compose up -d/ps/logs` komande rade bez `--profile`.

**Uključivanje ili isključivanje modula ili lokalnih komponenti:** pokrenite Opciju 1
i promenite izbor. Ako ste online, slike koje nedostaju preuzmu se same. Bez
interneta, slike moraju biti u offline paketu (proverite `offline-bundle/modules.txt`
i `local.txt`), pa paket napravite na mašini sa internetom (Opcija 2).
Isključen modul se zaustavlja (`docker compose up -d --remove-orphans`), a njegovi
volume-i ostaju dok ih ne obrišete.

---

## 6. Mreže i portovi

| Mreža | Tip | Ko je u njoj |
|---|---|---|
| `hydra_edge` | bridge (izlaz dozvoljen) | Traefik i svi servisi koji pričaju sa spoljnim serverima |
| `hydra_internal` | **internal** (bez izlaza) | PostgreSQL, Redis i aplikacije koje ih koriste |
| `hydra_automation` | **internal** | StackStorm MongoDB, RabbitMQ, Redis i st2 servisi |
| `hydra_data` | **internal** | lokalni ClickHouse i lokalni LLM (`llm`) + Vector, HolmesGPT, Superset, portal |

Portovi otvoreni na Hydra serveru:

| Port | Servis | Ko pristupa |
|---|---|---|
| 80/tcp | Traefik | samo preusmerenje na 443 |
| 443/tcp | Traefik | korisnici, Zabbix (webhook) |
| 514/udp, 514/tcp | Vector | mrežna oprema, serveri (syslog) |
| 8687/tcp | Vector | aplikacije (JSON logovi preko HTTP-a) |

Portovi 8688/8689 (Vector) su dostupni samo unutar Docker mreže (Keep → Vector).
Lokalni ClickHouse (8123) i lokalni LLM (8000 / 11434) **nemaju objavljen port**:
dostupni su samo kontejnerima na mreži `hydra_data`, koja nema izlaz van hosta.

---

## 7. Traefik (ulaz, TLS)

Fajlovi: `config/traefik/traefik.yml` (statički) i `config/traefik/dynamic.yml`
(rute, Go šablon). Traefik **nema pristup Docker socket-u**: rute su opisane fajlom.

| Ruta | Servis | Zaštita |
|---|---|---|
| `portal.HYDRA_DOMAIN` | portal:8080 | Authelia |
| `auth.HYDRA_DOMAIN` | authelia | — (stranica za prijavu) |
| `keep.HYDRA_DOMAIN` | keep-ui | Authelia |
| `keep-api.HYDRA_DOMAIN` + `POST /alerts/event/zabbix` | keep-api | **ipAllowList** `ZABBIX_SOURCE_CIDRS` + API ključ |
| `superset.HYDRA_DOMAIN` | superset | Authelia |
| `netbox.HYDRA_DOMAIN` | netbox (samo `NETBOX_MODE=local`) | Authelia |
| `rundeck.HYDRA_DOMAIN` | rundeck:4440 (ako je modul uključen) | Authelia |
| `st2.HYDRA_DOMAIN` | st2web:80 (ako je modul uključen) | Authelia, samo admini |

Zajednički middleware:
- `strip-identity-headers` briše `Remote-User`/`Remote-Groups` koje bi poslao klijent,
  tako da te zaglavlja postavlja samo Authelia;
- sigurnosna zaglavlja (HSTS, nosniff, CSP `frame-ancestors` samo za sopstveni domen i portal).

**Novi sertifikat:** zamenite `certs/hydra.crt` / `certs/hydra.key`, pa
`sudo docker compose restart traefik`.

---

## 8. Authelia (SSO, AD, 2FA)

Fajl: `config/authelia/configuration.yml` (šablon: vrednosti iz okruženja preko
`{{ env "…" }}`, a tajne preko `AUTHELIA_*_FILE`).

- **Backend:** LDAP sa `implementation: activedirectory`. Korisnik se prijavljuje
  sAMAccountName-om, a grupe se čitaju iz `memberOf`. Lozinka servisnog naloga se
  čita pri pokretanju iz `/run/secrets/ldap_bind_password` (`{{ secret … }}` u šablonu).
- **Bez AD-a:** ako je `LDAP_URL` prazan ili AD lozinka nije uneta, Authelia koristi
  fajl `runtime/authelia/users.yml` sa jednim lokalnim administratorom
  (`HYDRA_ADMIN_USER`, podrazumevano `admin`; član obe grupe). Lozinka je u
  `secrets/authelia_local_admin_password` (prikazuje je Opcija 4), a u fajlu je samo
  njen SHA-512 crypt heš. Kada unesete AD (Opcija 1), koristi se samo AD.
- **Pravila pristupa** (`access_control`, podrazumevano `deny`):
  - svi Hydra domeni → `Hydra-Users` i `Hydra-Admins`;
  - `rundeck.` → obe grupe (prava unutar Rundeck-a određuje ACL, §16);
  - `st2.` → **samo** `Hydra-Admins`.
- **Sesija:** kolačić za `HYDRA_DOMAIN`, pa jedna prijava važi za sve alate.
- **Prenos identiteta:** posle prijave Authelia šalje aplikacijama `Remote-User`,
  `Remote-Groups`, `Remote-Email`. Keep, NetBox, Superset i Rundeck na osnovu
  toga prijavljuju korisnika bez druge lozinke.

### Uključivanje 2FA (TOTP) — ručno
1. U `access_control` promenite `policy: 'one_factor'` u `'two_factor'`.
2. Zamenite `notifier: filesystem` SMTP notifier-om (primer je zakomentarisan u
   fajlu). Preko njega korisnici dobijaju link za registraciju TOTP aplikacije.
3. `sudo docker compose restart authelia`.

Sa `filesystem` notifier-om poruke završavaju u kontejneru:
`docker compose exec authelia cat /config/notification.txt`.

---

## 9. Keep (alarmi, workflow-i, email)

| Šta | Gde |
|---|---|
| Izvori workflow-a (šabloni) | `config/keep/workflows/*.yaml` |
| Generisani workflow-i (učitava Keep) | `runtime/keep/workflows/` |
| Provajderi (SMTP, Zabbix webhook) | `KEEP_PROVIDERS` u `docker-compose.yml`, lozinke iz `secrets/` |
| Prijava korisnika | `AUTH_TYPE=OAUTH2PROXY` (Authelia zaglavlja) |

### Workflow-i
| ID | Okidač | Šta radi |
|---|---|---|
| `hydra-ai-incident-triage` | Zabbix alarm, `firing`, Zabbix **High** ili **Disaster** (Keep ih interno zove `high`/`critical`) | HolmesGPT `POST /api/chat` → email L2/L3 → izveštaj u ClickHouse (preko Vector-a 8688). Ako ne uspe, šalje email „AI analiza NIJE uspela“ |
| `hydra-alert-events-archive` | svaki Zabbix alarm (i oporavak) | stanje alarma u `hydra.alert_events` (preko Vector-a 8689), osnova za MTTR |

### Česte izmene
- **Primaoci, pošiljalac:** `MAIL_TO`, `MAIL_FROM` preko Opcije 1.
- **Koji alarmi idu na AI** (ručno): CEL filter u
  `config/keep/workflows/ai_incident_triage.yaml`:
  ```yaml
  cel: 'source.contains("zabbix") && status == "firing" && (severity == "critical" || severity == "high")'
  ```
  Npr. dodajte `|| severity == "warning"` ili `&& !name.contains("test")`.
  Zatim Opcija 1 (ponovo generiše `runtime/`) ili `sudo docker compose restart keep-api`
  ako ste menjali direktno u `runtime/`.
- **Tekst emaila** (ručno): sekcija `actions → email-l2-l3` u istom fajlu. Slobodan
  tekst iz alarma koristi trostruke zagrade `{{{ … }}}` (bez HTML escape-a).
- **Paralelne istrage:** `KEEP_MAX_WORKFLOW_WORKERS` (podrazumevano 4) u `docker-compose.yml`.
  Više od broja koji vLLM može da opsluži samo produžava odgovore.

> Keep workflow ne sme da stavi lozinke u HTTP zaglavlja. Zato izveštaji idu u
> ClickHouse preko Vector-a, koji jedini zna `hydra_writer` lozinku.

---

## 10. HolmesGPT (AI istraga)

| Fajl | Sadržaj |
|---|---|
| `config/holmes/config.yaml` | `max_steps`, putanje do alata i skill-ova, uključeni/isključeni ugrađeni alati |
| `config/holmes/custom_toolsets.yaml` | Hydra alati: `zabbix`, `netbox`, `hydra-clickhouse` |
| `config/holmes/skills/<ime>/SKILL.md` | postupci (runbook-ovi) koje AI prati |
| `config/holmes/holmes-entrypoint.sh` | čita tajne iz `/run/secrets` u promenljive za alate |

Model i limiti dolaze iz `.env`: `MODEL=openai/${AI_LLM_MODEL}`,
`OPENAI_API_BASE=${AI_LLM_BASE_URL}`, `OVERRIDE_MAX_CONTENT_SIZE=${AI_MAX_CONTEXT}`,
`OVERRIDE_MAX_OUTPUT_TOKEN=${AI_MAX_OUTPUT}`.

### Read-only garancije
| Alat | Ograničenje |
|---|---|
| Zabbix | HTTP whitelist: samo `POST` na `ZABBIX_API_PATH`. Zabbix uloga dozvoljava samo `*.get` |
| NetBox | HTTP whitelist: samo `GET` na `/api/…`. Token bez prava upisa |
| ClickHouse | `hydra_ro` sa `readonly = 2 CONST`, limiti vremena i memorije zaključani |
| Kubernetes | ClusterRole `view` (bez Secret-a) |
| `bash`, `internet` | isključeni u `config.yaml` |

### Dodavanje novog postupka (skill) — ručno
1. `config/holmes/skills/<ime>/SKILL.md`, po uzoru na `l2-network-triage`: zaglavlje
   sa `name` i `description` (kada se koristi), pa koraci, upiti i format zaključka.
2. `sudo docker compose restart holmes`.

### LLM: AI server ili lokalni kontejner
HolmesGPT uvek koristi OpenAI-kompatibilni API (`/v1`), pa mu je svejedno da li je iza
njega vLLM ili Ollama, na AI serveru ili lokalno.

| Varijanta | Gde je model | Napomene |
|---|---|---|
| AI server, vLLM | na AI serveru | vLLM mora imati `--enable-auto-tool-choice --tool-call-parser qwen3_coder --reasoning-parser qwen3` |
| AI server, Ollama | na AI serveru | `OLLAMA_CONTEXT_LENGTH` ≥ `AI_MAX_CONTEXT`, `OLLAMA_HOST=0.0.0.0`; model sa oznakom „tools“ |
| Lokalni vLLM | `models/hf/<VLLM_MODEL_DIR>/` (samo čitanje) | `config/llm/vllm-entrypoint.sh` slaže parametre; `HF_HUB_OFFLINE=1`; API ključ iz `secrets/llm_api_key` ako postoji |
| Lokalni Ollama | `models/ollama/` | podrazumevano `qwen3.5:4b` (~3,4 GB); kontekst 16384 na CPU-u / 32768 na GPU-u, `AI_MAX_OUTPUT=4096`; `OLLAMA_CONTEXT_LENGTH=${AI_MAX_CONTEXT}`, `OLLAMA_KEEP_ALIVE=-1`, `OLLAMA_NUM_PARALLEL` 1 na CPU-u / 4 na GPU-u (svaki paralelni zahtev rezerviše ceo kontekst u RAM-u) |

**Promena modela lokalnog LLM-a:** dok ste online pokrenite Opciju 1 i unesite novo
ime (model se preuzme pre pokretanja), ili ga preuzmite Opcijom 2. Za model druge
porodice (ne Qwen) kod vLLM-a podesite i `VLLM_TOOL_PARSER` / `VLLM_REASONING_PARSER`
u `.env` (vidi vLLM dokumentaciju za taj model).

**Više GPU kartica (lokalni vLLM):** `VLLM_EXTRA_ARGS=--tensor-parallel-size 2` u `.env`,
pa `sudo docker compose up -d vllm`.

### Česte izmene
- **Dužina istrage:** `max_steps` u `config.yaml` (podrazumevano 30).
- **Veći kontekst:** `AI_MAX_CONTEXT` (Opcija 1), najviše koliko model i server podržavaju.
- **Kubernetes:** `K8S_ENABLED` + `secrets/kubeconfig` (Opcija 1).

---

## 11. Vector (logovi)

Fajl: `config/vector/vector.toml`.

| Izvor | Adresa | Format |
|---|---|---|
| `syslog_udp` / `syslog_tcp` | `0.0.0.0:514` | RFC3164/RFC5424 |
| `http_logs` | `0.0.0.0:8687` | JSON (`host`, `severity`, `message`, …) |
| `keep_ai_reports` | `:8688` (interno) | JSON iz Keep workflow-a |
| `keep_alert_events` | `:8689` (interno) | JSON iz Keep workflow-a |

- **Filter šuma** (`drop_noise`): zadržava severity 0–5 (emerg … notice), a odbacuje
  info i debug. Za info logove promenite uslov u `<= 6` (ručno, pa
  `sudo docker compose restart vector`).
- **Upis u paketima:** logovi na svakih 10 s ili 5000 događaja; AI izveštaji na 2 s.
  Bafer čuva podatke ako ClickHouse privremeno nije dostupan.
- **Tajne:** `[secret.hydra]` backend čita iz `/run/hydra-vector` (tmpfs), koji
  puni `vector-entrypoint.sh`. Promenljive okruženja nisu uključene u konfiguraciju.

Primer slanja JSON loga:

```bash
curl -X POST http://hydra.firma.lan:8687/ -H 'Content-Type: application/json' \
  -d '{"host":"app01","app":"billing","severity":"err","message":"DB timeout"}'
```

---

## 12. ClickHouse (arhiva)

Izvor: `config/clickhouse/init_schema.sql` → generisano `out/clickhouse_init.sql`.

| Tabela / pogled | Čuva se | Sadržaj |
|---|---|---|
| `hydra.logs` | 90 dana | syslog i JSON logovi: `timestamp`, `host`, `source_ip`, `app`, `severity`, `message` … |
| `hydra.ai_reports` | 2 godine | AI izveštaji: alarm, host, `ai_analysis`, model, `ai_tool_calls` (trag: koje je alate/upite AI pozvao), primaoci, `engineer_rating` |
| `hydra.alert_events` | 2 godine | svaka promena stanja Zabbix alarma; `severity` (Keep nivo) i `zabbix_severity` (originalni Zabbix nivo — Keep spaja Average i Warning) |
| `hydra.log_sources` | 30 dana | aktivnost izvora logova po minuti (pre filtera šuma) — za *Log Source Alert* |
| `hydra.v_incident_mttr` | — | trajanje incidenta (problem → oporavak) |
| `hydra.v_daily_alerts` | — | broj alarma po danu i ozbiljnosti |
| `hydra.v_daily_log_volume` | — | broj logova po danu i hostu |

| Nalog | Prava | Profil |
|---|---|---|
| `hydra_writer` | samo INSERT u Hydra tabele (bez DELETE/ALTER), samo sa `HYDRA_SERVER_IP` | async insert, 4 GB memorije |
| `hydra_ro` | SELECT nad `hydra.*`, samo sa `HYDRA_SERVER_IP` | `readonly = 2 CONST`, 120 s / 8 GB / 500 000 redova |

### Lokalni kontejner (`CLICKHOUSE_MODE=local`, profil `localch`)
- Kontejner `clickhouse` je samo na mreži `hydra_data` (bez izlaza, bez objavljenog porta).
- Administrator je `default`, sa lozinkom iz `secrets/ch_admin_password`. Koristi ga
  samo install.sh: posle pokretanja sam primenjuje `out/clickhouse_init.sql`.
- Nalozi `hydra_ro` i `hydra_writer` imaju `HOST ANY` umesto IP adrese, jer im se
  pristupa samo sa izolovane mreže.
- Podaci: Docker volume `clickhouse_data` ili folder iz `CLICKHOUSE_DATA_DIR`
  (preporuka: veliki disk). Podešavanja servera: `config/clickhouse/local-server.xml`.
- Upiti iz komandne linije:
  ```bash
  sudo docker compose exec clickhouse clickhouse-client \
    --password "$(sudo cat secrets/ch_admin_password)" --query "SELECT count() FROM hydra.logs"
  ```
- **Prelazak sa lokalnog na Storage server:** pripremite Storage server (INSTALACIJA §3),
  prebacite podatke (npr. `BACKUP`/`RESTORE` ili `INSERT … SELECT FROM remote(…)`), pa
  Opcija 1 → „Zaseban Storage server“.

**Promena roka čuvanja** (na Storage serveru ili u lokalnom kontejneru):

```sql
ALTER TABLE hydra.logs MODIFY TTL toDateTime(timestamp) + INTERVAL 180 DAY DELETE;
```

Izmenite i `config/clickhouse/init_schema.sql`, da nova instalacija ima isti rok.
Particije su dnevne (logovi) i mesečne (izveštaji), a `ttl_only_drop_parts` briše
cele particije, što je jeftino i za HDD.

---

## 13. NetBox

### Lokalni (`NETBOX_MODE=local`, profil `localnetbox`)
- Prijava preko Authelia zaglavlja (`REMOTE_AUTH_*`). Korisnik se pravi sam pri
  prvoj prijavi, a grupe se sinhronizuju iz AD-a.
- Članovi `LDAP_ADMINS_GROUP` postaju **superuser i staff**. Ostali dobijaju nalog
  bez dozvola, koje admin dodeljuje kroz *Admin → Permissions*.
- Dodatna podešavanja: `config/netbox/extra.py` (ručno, pa
  `sudo docker compose restart netbox netbox-worker`).

### Postojeći (`NETBOX_MODE=external`)
- Hydra ga samo čita: HolmesGPT tokenom iz `secrets/netbox_ro_token`, a portal
  proverava `/api/status/`.
- Ruta `netbox.` se ne pravi. Portal vodi na `NETBOX_WEB_URL`.

**Prelazak lokalni ↔ postojeći:** Opcija 1 → izbor NetBox-a, pa Opcija 4 → novi token.

---

## 14. Superset (izveštaji)

- Slika `hydra-aiops/superset:6.1.0-clickhouse` (gradi se u Opciji 1 ili Opciji 2) sa drajverima
  `clickhouse-connect` i `psycopg2`.
- `superset-init` pri svakom pokretanju: migracije, admin (`HYDRA_ADMIN_USER`),
  uloge i baza **„Hydra ClickHouse“** (nalog `hydra_ro`).
- Prijava preko Authelia zaglavlja (`AUTH_REMOTE_USER`). Novi korisnici dobijaju
  ulogu **Gamma** (pregled), a admin dodeljuje više prava u *Settings → List Users*.
- Podešavanja: `config/superset/superset_config.py` (ručno, pa
  `sudo docker compose restart superset`).

### Primeri upita za dashboard-e (SQL Lab → *Save as dataset*)

```sql
-- MTTR po danu (minuti)
SELECT toDate(started_at) AS dan, round(avg(time_to_resolve_min), 1) AS mttr_min, count() AS incidenata
FROM hydra.v_incident_mttr GROUP BY dan ORDER BY dan;

-- Najbučniji hostovi poslednjih 7 dana
SELECT host, count() AS logova, countIf(severity <= 3) AS gresaka
FROM hydra.logs WHERE timestamp > now() - INTERVAL 7 DAY
GROUP BY host ORDER BY gresaka DESC LIMIT 20;

-- AI izveštaji po ozbiljnosti
SELECT toStartOfWeek(created_at) AS nedelja, severity, count() AS izvestaja
FROM hydra.ai_reports GROUP BY nedelja, severity ORDER BY nedelja;
```

> Kolone pogleda `v_incident_mttr`: `zabbix_event_id`, `alert_name`, `host`, `severity`,
> `started_at`, `resolved_at`, `time_to_resolve_sec`, `time_to_resolve_min`.

---

<a id="portal"></a>
## 15. Portal

`https://portal.HYDRA_DOMAIN` je početna strana sa živom mapom sistema.

| Fajl | Uloga |
|---|---|
| `config/portal/server.py` | mali HTTP server (samo Python standardna biblioteka) |
| `config/portal/static/index.html`, `app.css`, `app.js` | izgled, mapa (SVG), animacije |
| `config/portal/static/favicon.svg` | ikona |

### Kako radi
1. Server na 10 s proverava sve komponente (zdravlje, odziv) i čita brojke iz
   ClickHouse-a **jednim** `SELECT` upitom kao `hydra_ro`.
2. Pregledač čita `GET /api/status` (keš, bez opterećenja izvora) i crta stanje.
3. Tačke na vezama se pokreću **samo kada se brojka promeni**: novi alarm, novi AI
   izveštaj. Tok logova prati broj logova u minutu. Nema izmišljenih animacija.
4. **Desni panel „Incidents“** je uvek otvoren: Zabbix događaji čije je
   poslednje stanje „problem“ (poslednjih 7 dana), sortirani po ozbiljnosti, sa
   Zabbix bojama (Disaster, High, Warning, Information, Not classified). Ispod
   svakog incidenta je HolmesGPT analiza (prvih 5 redova; „cela analiza“ otvara
   ostatak). Podaci: `hydra.alert_events` i `hydra.ai_reports` (nalog `hydra_ro`).
   Klik na kocku bez web interfejsa prikazuje njene detalje u istom panelu
   (← INCIDENTS ili Esc).

### `GET /api/status` — polja
| Polje | Opis |
|---|---|
| `overall` | `ok` / `warn` / `down` |
| `problems` | spisak komponenti koje ne rade, uz razlog |
| `services.<id>` | `state`, `latency_ms`, `detail` za: zabbix, keep, holmes, vllm, netbox, vector, clickhouse, superset, authelia, email, ldap, rundeck, stackstorm, k8s, devices |
| `metrics` | `logs_per_min`, `logs_total`, `alerts_15m`, `alerts_active`, `alerts_firing_total`, `alerts_high_total`, `ai_reports_today`, `ai_reports_total`, `last_ai_report_ts`, `last_high_alert_ts` |
| `urls` | linkovi za klik na kocke |
| `modules`, `k8s_enabled`, `netbox_mode` | šta je uključeno (sive kocke za isključeno) |
| `incidents` | aktuelni incidenti za sekciju INCIDENTS (do 50): `id` (Zabbix event), `trigger_id`, `name`, `host`, `host_ip`, `environment`, `severity` (Zabbix nivo: `disaster`/`high`/`average`/`warning`/`information`/`not classified`), `started_ts`, `last_ts`, `occurrences` i `history` (isti trigger u poslednjih 30 dana), `ai_analysis` (HolmesGPT, do 6000 znakova), `ai_ts`. Vrsta opreme (ikonica) i „Cause“ izvode se u pregledaču iz imena hosta i alarma. |
| `zabbix_configured` | da li je Zabbix unet (poruka u praznom panelu) |
| `severity_counts` | broj aktivnih problema po Zabbix nivou: `disaster`, `high`, `average`, `warning`, `information`, `not classified` (gornji red portala) |

Ostali API-ji portala: `GET /api/skills` (HolmesGPT skill-ovi), `POST /api/ask` (pitanje za HolmesGPT), `GET /api/settings` (strana **Settings**: pregled vrednosti iz `.env`, koji ne sadrži lozinke; portal ga dobija kao `env_file`, samo za čitanje — izmene i dalje preko `sudo ./install.sh 1` i Opcije 4).
| `age_s` | starost podataka u sekundama |

### Podešavanja
Portal koristi promenljive iz `.env` (domen, adrese, moduli) i tajne `ch_ro_password`
i `llm_api_key`. Posebnih podešavanja nema. Interval osvežavanja (`REFRESH_SECONDS`)
i vreme čekanja provere (`PROBE_TIMEOUT`) su na vrhu `server.py`.

### HolmesGPT na portalu (pitanja i skill-ovi)
- Panel **HOLMESGPT** ispod mape: pitanje → `POST /api/ask` → HolmesGPT `/api/chat`.
  Dodatna pitanja nastavljaju isti razgovor (istorija se čuva samo u pregledaču),
  „Novi razgovor“ počinje ispočetka. Ispod odgovora: „Korišćeni alati“.
- `GET /api/skills` čita `config/holmes/skills/*/SKILL.md` (montirano read-only u
  `/hydra/skills`). Klik na skill predlaže početak pitanja; HolmesGPT sam bira
  skill po opisu. Nov skill: novi folder u `config/holmes/skills/`, pa
  `sudo docker compose restart holmes portal`.
- Ograničenja: pitanje do 4000 znakova, zahtev do 2 MB, najviše **2 istovremena**
  pitanja (ostali dobijaju „pokušajte za minut“), odgovor čeka do 10 minuta.
- HolmesGPT i dalje samo čita (Zabbix, NetBox, ClickHouse, Kubernetes).

### Bezbednost
- radi kao `nobody` (65534), `read_only`, bez Linux capabilities, samo na `hydra_edge`;
- dozvoljen `GET`, a `POST` samo na `/api/ask`, i to samo sa same strane portala
  (provera `Origin`/`Referer` protiv `Host`, zaštita od CSRF-a); ostalo vraća 405;
- strogi CSP (bez spoljnih skripti i fontova, `frame-ancestors 'self'`);
- iza Authelia prijave: vide ga samo `Hydra-Users` i `Hydra-Admins`.

### Demo režim
`?demo=1` prikazuje izmišljene podatke sa oznakom **DEMO PODACI**. Ništa se ne čita
sa servera, pa je pogodno za prezentacije.

### Dodavanje nove kocke — ručno
1. `app.js` → niz `NODES`: novi objekat (`id`, `code`, `name`, `group`, `x`, `y`,
   `role`, `where`, `ports`). Grupe/boje: `src` cijan, `alert` roze, `ai` ljubičasta,
   `data` plava, `auto` žuta.
2. `app.js` → niz `EDGES`: veze (`from`, `to`, `kind: "flow"` ili `"ro"`).
3. `server.py` → nova provera u funkciji koja puni `services` i link u `urls`.
4. `sudo docker compose restart portal`, pa osvežite stranicu (Ctrl+F5).

---

## 16. Rundeck

Modul `rundeck` (profil `rundeck`), `https://rundeck.HYDRA_DOMAIN`.

| Podešavanje | Vrednost |
|---|---|
| Prijava | preauthenticated: `RUNDECK_PREAUTH_*` čita `Remote-User` / `Remote-Groups` iz Authelia |
| Baza | PostgreSQL `rundeck` (nalog `rundeck`, `pg_rundeck_password`) |
| ACL | `runtime/rundeck/hydra.aclpolicy` iz šablona `config/rundeck/hydra.aclpolicy.tpl` |
| Mreže | `hydra_edge` (SSH ka serverima), `hydra_internal` (baza) |
| Podaci | volume-i `rundeck_data`, `rundeck_logs` |

### Prava (ACL)
| Grupa | Može | Ne može |
|---|---|---|
| `Hydra-Admins` | sve: projekti, job-ovi, Key Storage, sistem | — |
| `Hydra-Users` | da vidi projekte i job-ove, pokrene ih i prekine, vidi istoriju | da menja job-ove, pokreće proizvoljne (ad-hoc) komande, vidi ključeve |

ACL menjate u **šablonu** `config/rundeck/hydra.aclpolicy.tpl` (placeholder-i
`__HYDRA_ADMINS_GROUP__` i `__HYDRA_USERS_GROUP__`), pa pokrenite Opciju 1.
Rundeck učitava `.aclpolicy` fajlove bez restarta.

> **Read-only princip:** Hydra AI komponente (HolmesGPT, Keep) nemaju nikakav pristup
> Rundeck-u. Job-ove pokreću isključivo ljudi, a Rundeck beleži ko je šta pokrenuo.

---

## 17. StackStorm

Modul `stackstorm` (profil `stackstorm`), `https://st2.HYDRA_DOMAIN`, samo `Hydra-Admins`.

| Fajl | Sadržaj |
|---|---|
| `config/stackstorm/st2.docker.conf` | auth (`flat_file` → `/etc/st2/htpasswd`, token 8 h), RabbitMQ, MongoDB, Redis koordinacija, maskiranje tajni |
| `config/stackstorm/st2.user.conf` | rokovi čuvanja istorije (garbage collector) |
| `config/stackstorm/makesecrets.sh` | jednom pravi ključ za šifrovanje datastore-a |
| `runtime/stackstorm/htpasswd` | korisnik `st2admin` (heš iz `secrets/st2_admin_password`) |

Pozadinski servisi (MongoDB, RabbitMQ, Redis) su na `hydra_automation`, mreži bez
izlaza. Na `hydra_edge` su samo `st2web`, `st2actionrunner` i `st2sensorcontainer`
(potrebni za akcije ka infrastrukturi).

### Promena `st2admin` lozinke

```bash
sudo rm secrets/st2_admin_password
sudo ./install.sh 1          # napravi novu lozinku i novi htpasswd
sudo docker compose restart st2auth
sudo ./install.sh 4          # prikaz nove lozinke
```

### Dodatni korisnici — ručno
Dodajte redove u `runtime/stackstorm/htpasswd`
(`openssl passwd -apr1` za heš), pa `sudo docker compose restart st2auth`.
Opcija 1 ponovo pravi taj fajl samo sa `st2admin`, zato dodatne korisnike čuvajte
i u posebnom fajlu.

### Važno
- **Ključ datastore-a** (volume `stackstorm_keys`) šifruje sačuvane tajne. Bez
  backup-a tog volume-a tajne su nepovratno izgubljene.
- Za radnje koje menjaju infrastrukturu koristite workflow sa korakom `core.ask`
  (odobrenje čoveka). HolmesGPT i Keep nemaju pristup StackStorm API-ju.
- Slike postoje samo za x86_64.

---

## 18. PostgreSQL i Redis

### PostgreSQL
- **Lokalni** (profil `localdb`): `config/postgres/init/10-create-databases.sh` pri
  prvom pokretanju pravi baze i naloge `netbox`, `keep`, `superset`, `authelia`,
  `rundeck`, svaki sa svojom lozinkom iz `secrets/`. Rundeck dodat kasnije: bazu
  pravi Opcija 1 (`ensure_module_databases`).
- **Spoljni:** `out/postgres_external_init.sql` pokreće DBA. `PG_HOST`/`PG_PORT` u `.env`.
- Mreža `hydra_internal`, bez objavljenog porta.

```bash
sudo docker compose exec postgres psql -U postgres -c '\l'
```

### Redis
- Verzija 7.2 (BSD licenca), lozinka `redis_password`, samo `hydra_internal`.
- Koriste ga NetBox (keš i redovi), Superset (keš), Authelia (sesije).
- StackStorm ima **svoj** Redis (`st2-redis`) na `hydra_automation`.

---

## 19. Šta zahteva restart

| Izmena | Komanda |
|---|---|
| `.env` (bilo šta) | Opcija 1, ili `sudo docker compose up -d` (menja samo pogođene kontejnere) |
| `versions.env` | Opcija 1 (preuzima nove slike), pa Opcija 2 (novi offline paket) |
| izbor lokalno / zaseban server (LLM, ClickHouse) | Opcija 1 |
| `VLLM_EXTRA_ARGS`, `OLLAMA_*`, model lokalnog LLM-a | `sudo docker compose up -d vllm` (ili `ollama` / `ollama-cpu`) |
| tajna u `secrets/` | `sudo docker compose up -d --force-recreate <servis>` |
| `config/traefik/dynamic.yml` | ništa (`watch: true`); ako se promene promenljive iz `.env`: `restart traefik` |
| `certs/hydra.*` | `sudo docker compose restart traefik` |
| `config/authelia/configuration.yml` | `sudo docker compose restart authelia` |
| Keep workflow šablon | Opcija 1, ili `restart keep-api` |
| HolmesGPT config/alati/skill-ovi | `sudo docker compose restart holmes` |
| `config/vector/vector.toml` | `sudo docker compose restart vector` |
| portal (`server.py`, `static/`) | `restart portal` (statika: dovoljan Ctrl+F5) |
| `config/superset/superset_config.py` | `restart superset` |
| `config/netbox/extra.py` | `restart netbox netbox-worker` |
| Rundeck ACL šablon | Opcija 1 (bez restarta) |
| StackStorm `st2.*.conf` / htpasswd | `restart st2api st2auth` (ili ceo profil) |

---

## 20. Rešavanje problema

> Detaljnije, korak po korak: **[RESAVANJE-PROBLEMA.md](RESAVANJE-PROBLEMA.md)**.

| Simptom | Uzrok / rešenje |
|---|---|
| Ne mogu da se prijavim, a AD nije podešen | prijava lokalnim admin nalogom: korisnik `HYDRA_ADMIN_USER` (podrazumevano `admin`), lozinka iz Opcije 4 |
| Stranica „403 Forbidden“ posle prijave | korisnik nije u `Hydra-Users`/`Hydra-Admins` (ili `st2.` za ne-admina) |
| Prijava ne uspeva | `docker compose logs authelia`: bind DN/lozinka, LDAPS sertifikat (`certs/trusted/`), `LDAP_TLS_SERVER_NAME` |
| Zabbix test → 403 | IP Zabbix servera nije u `ZABBIX_SOURCE_CIDRS` |
| Zabbix test → 401 | pogrešan `keepApiKey` (Opcija 4 prikazuje tačan) |
| Zabbix test → SSL greška | Zabbix ne veruje Hydra sertifikatu (INSTALACIJA §13B) |
| Nema emaila, a alarm je u Keep-u | CEL filter (samo Zabbix High/Disaster), `docker compose logs keep-api` |
| Email „AI analiza NIJE uspela“ | `docker compose logs holmes`; Opcija 3 (LLM, tool calling) |
| Portal: ClickHouse crven | Storage server: `hydra_ro` ne postoji ili IP Hydra servera ≠ `HYDRA_SERVER_IP`; lokalni: `docker compose logs clickhouse`, ponovite Opciju 1 |
| Lokalni vLLM se ne pokreće („could not select device driver nvidia“) | nema nvidia-container-toolkit: instalirajte ga, `sudo nvidia-ctk runtime configure --runtime=docker`, restart Docker-a |
| Lokalni vLLM: „model ne postoji u /models“ | model nije u `models/hf/<VLLM_MODEL_DIR>/`: Opcija 1 (online) ili kopirajte `models/` |
| Lokalni vLLM: „CUDA out of memory“ | manji `AI_MAX_CONTEXT` ili `VLLM_EXTRA_ARGS=--gpu-memory-utilization 0.85` |
| Lokalni Ollama: analiza odsečena ili besmislena | kontekst premali: `AI_MAX_CONTEXT` (= `OLLAMA_CONTEXT_LENGTH`); na CPU-u izaberite manji model |
| Preuzimanje slike: crvena linija | razlog je ispisan ispod; najčešće pogrešna verzija u `versions.env` ili nema interneta |
| Portal: nema tačaka na mapi | nema novih događaja (to je ispravno); `?demo=1` za prikaz |
| Nema logova u ClickHouse-u | firewall 514; severity > 5 se odbacuje; `docker compose logs vector` |
| Kontejner „permission denied“ na `/run/secrets` | `sudo chmod 700 secrets && sudo chmod 644 secrets/*` |
| StackStorm ne kreće na ARM-u | slike postoje samo za x86_64 |

Korisne komande:

```bash
sudo docker compose ps
sudo docker compose logs --tail 200 -f <servis>
sudo ./install.sh 3
curl -sk https://portal.hydra.firma.lan/api/status   # (zahteva prijavu; lakše iz pregledača)
```

## Chat sa HolmesGPT-om (INVESTIGATION)

Portal pita HolmesGPT preko `POST /api/ask/stream` (NDJSON, jedan događaj po redu) i prikazuje
korake istrage uživo: koji alat radi, tačan upit i skraćeni rezultat (klik „UPIT I REZULTAT“).

| Šta | Kako |
|---|---|
| **Red čekanja** | lokalni CPU model radi jedno pitanje u isto vreme (`OLLAMA_NUM_PARALLEL`); ostala čekaju u redu i to piše u chat-u i u naslovu (HOLMESGPT RADI · N min · K ČEKA). Ručno: `HOLMES_PORTAL_PARALLEL` u `.env`. |
| **PREKINI** | zatvara vezu; portal odmah prekida i HolmesGPT (posle tekućeg koraka modela). |
| **REŽIM: BRZO / DETALJNO** | `behavior_controls`: Brzo = bez faze planiranja; Detaljno = HolmesGPT prvo napravi plan. Pamti se u pregledaču. |
| **Prikaz odgovora** | Markdown (naslovi, liste, tabele, kod) gradi se samo DOM-om, bez `innerHTML`; dugmad KOPIRAJ. |
| **Starija verzija HolmesGPT-a** | ako ne šalje događaje (nema SSE), portal prikaže ceo odgovor odjednom. |
| **Odobravanje akcija** | ne postoji: HolmesGPT je samo za čitanje; ako bi ikad tražio odobrenje, istraga se prekida. |

