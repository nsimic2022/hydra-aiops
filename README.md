# Hydra AIOps

Lokalna, open-source AIOps platforma za **zatvoreni (air-gapped) data centar**.
Namenjena je L2/L3 timovima.

```
Zabbix alarm ─► Keep (spaja duplikate, grupiše) ─► HolmesGPT (AI istraga, SAMO čitanje)
            ─► email L2/L3 timu  +  arhiva u ClickHouse ─► izveštaji u Superset-u
```

**AI nikada ništa ne menja na infrastrukturi.** Svi nalozi koje koristi su
read-only. Inženjer čita izveštaj i sam odlučuje šta dalje.

> **Dokumentacija:**
> - **[docs/INSTALACIJA.md](docs/INSTALACIJA.md)**: instalacija korak po korak (priprema servera, AD, Zabbix, vLLM, ClickHouse, sva pitanja TUI-ja, Zabbix webhook, test, izolacija, backup)
> - **[docs/KONFIGURACIJA.md](docs/KONFIGURACIJA.md)**: referenca svih podešavanja (`.env`, tajne, profili, svaka komponenta, portal, Rundeck, StackStorm, šta zahteva restart)
> - **[docs/RESAVANJE-PROBLEMA.md](docs/RESAVANJE-PROBLEMA.md)**: najčešći problemi pri instalaciji, pristupu i prijavi, sa tačnim koracima za rešavanje
> - **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**: dijagrami, tokovi i sve tabele portova

![Hydra portal — interaktivna mapa sistema](docs/img/06-portal.png)

*Početna strana (`https://portal.<domen>`): komponente kao kocke, veze kao tokovi
podataka. Tačke se kreću samo kada se nešto stvarno desi (novi alarm, nova AI
analiza, novi logovi). Klik na kocku otvara alat; kocke bez web interfejsa prikazuju
detalje. Slika je iz demo režima (`?demo=1`).*

---

## Sadržaj

1. [Serveri](#1-serveri)
2. [Alati i šta koji radi](#2-alati-i-šta-koji-radi)
3. [Redosled komunikacije](#3-redosled-komunikacije)
4. [Mrežni portovi i firewall pravila](#4-mrežni-portovi-i-firewall-pravila)
5. [Pre instalacije](#5-pre-instalacije-checklist)
6. [Instalacija (online → offline)](#6-instalacija-online--offline)
7. [Posle instalacije](#7-posle-instalacije)
8. [Bezbednost](#8-bezbednost)
9. [Svakodnevni rad i održavanje](#9-svakodnevni-rad-i-održavanje)
10. [Rešavanje problema](#10-rešavanje-problema)
11. [Struktura repozitorijuma](#11-struktura-repozitorijuma)
12. [Licence](#12-licence)

---

## 1. Serveri

| Server | Uloga | Šta radi na njemu |
|---|---|---|
| **AI server** (postoji) | AI inference | vLLM + **Qwen3.6-35B-A3B** na NVIDIA H200, OpenAI-kompatibilan API na `:8000/v1`; može i **Ollama** (`:11434/v1`) |
| **Hydra server** | Hydra AIOps (ovaj repozitorijum) | Docker Compose: Traefik, Authelia, portal, Keep, HolmesGPT, NetBox, Superset, Vector, PostgreSQL, Redis; opciono Rundeck i StackStorm |
| **Storage server** | Arhiva i analitika | ClickHouse (`:8123` HTTP, `:9000` native) na velikom HDD-u |
| **DB server** (opciono) | PostgreSQL | Samo ako bazu ne želite u kontejneru na Hydra serveru |
| **NetBox server** (opciono, postoji) | Source of Truth | Ako već imate NetBox, Hydra ga koristi umesto svog kontejnera (samo čitanje preko API-ja) |
| Zabbix 7.0.2 (postoji) | Monitoring | Šalje alarme Keep-u; HolmesGPT ga samo čita |

> **Sve na jednom serveru (opciono):** ClickHouse i LLM su predviđeni za zasebne
> servere, ali instalacija nudi i da se podignu kao kontejneri na Hydra serveru:
> ClickHouse, vLLM (NVIDIA GPU) ili Ollama (GPU ili CPU). Rade na izolovanoj mreži
> `hydra_data`, bez objavljenih portova. Zasebni AI server može biti vLLM ili Ollama.

**Preporuka za Hydra server:** 8 vCPU, 32 GB RAM, 200 GB SSD, Ubuntu 24.04 / RHEL 9,
Docker Engine 24+ i Docker Compose v2.24+.

## 2. Alati i šta koji radi

| # | Alat | Gde | Uloga |
|---|---|---|---|
| 1 | **Zabbix 7.0.2** | zaseban server | Nadgleda mrežu, servere i Kubernetes; **pravi alarme** |
| 2 | **Vector 0.63** | Hydra server | **Prima syslog**, odbacuje šum (INFO/DEBUG), u batch-evima piše u ClickHouse |
| 3 | **ClickHouse 26.8** | Storage server | **Arhiva** logova, AI izveštaja i istorije alarma; stari podaci se brišu automatski (TTL) |
| 4 | **Keep 0.55** | Hydra server | **Centrala za alarme**: spaja duplikate, grupiše u incidente, pokreće workflow-e |
| 5 | **HolmesGPT 0.49** | Hydra server | **AI detektiv**: samo čita Zabbix, NetBox, ClickHouse i K8s i traži uzrok |
| 6 | **vLLM + Qwen3.6-35B-A3B** | AI server | **Mozak** iza HolmesGPT-a |
| 7 | **NetBox 4.7** | Hydra server **ili postojeći NetBox** | **Mapa mreže**: portovi, kablovi, VLAN-ovi, IP adrese, rekovi |
| 8 | **Superset 6.1** | Hydra server | **Izveštaji**: trendovi kvarova, MTTR, arhiva AI analiza |
| 9 | **PostgreSQL 16** | Hydra server ili DB server | Baze za Keep, NetBox, Superset i Authelia |
| 10 | **Redis 7** | Hydra server | Keš, redovi čekanja, sesije |
| 11 | **Traefik 3.8** | Hydra server | **Jedina ulazna vrata** (HTTPS :443) |
| 12 | **Authelia 4.39** | Hydra server | **Prijava** jednom AD lozinkom za sve alate |
| 13 | **Hydra portal** | Hydra server | **Početna strana**: interaktivna mapa sistema sa stanjem uživo |
| 14 | **Rundeck 5.20** *(opciono)* | Hydra server | **Runbook-ovi na dugme**: admin napravi job, L2/L3 ga svesno pokreće, sve se beleži |
| 15 | **StackStorm 3.9** *(opciono)* | Hydra server | **Event-driven automatizacija**, radnje samo uz ljudsko odobrenje |
| 16 | SMTP, Active Directory | postoje | Email i provera korisnika |

## 3. Redosled komunikacije

**Tok 1: alarm → AI izveštaj**

1. **Zabbix** otkrije problem (npr. port down).
2. **Zabbix → Traefik → Keep:** webhook sa API ključem. Dozvoljen je samo sa IP-a Zabbix servera.
3. **Keep:** spoji duplikate, grupiše povezane alarme i proveri da je ozbiljnost High ili Disaster.
4. **Keep → HolmesGPT:** `POST /api/chat` sa kontekstom alarma.
5. **HolmesGPT ↔ vLLM:** 5–30 krugova u kojima AI bira šta da proveri.
6. **HolmesGPT samo čita:** Zabbix (istorija, metrike), NetBox (kablovi, VLAN), ClickHouse (syslog) i K8s.
7. **HolmesGPT → Keep:** gotova analiza (uzrok, dokazi, preporuke).
8. **Keep → SMTP → L2/L3:** email sa alarmom i AI analizom.
9. **Keep → Vector → ClickHouse:** izveštaj se arhivira u `hydra.ai_reports`.
10. **Superset** prikazuje izveštaje, trendove i MTTR.

Ako AI ne uspe (npr. AI server nedostupan), inženjeri **ipak dobijaju email** sa alarmom.

**Tok 2: logovi.** Oprema šalje syslog na `:514` → Vector odbaci INFO/DEBUG →
batch na svakih 10 s ili 5000 poruka → ClickHouse `hydra.logs`.

**Tok 3: prijava.** Browser → Traefik → Authelia → AD → aplikacija dobija ime
korisnika u zaglavlju, pa nema drugog logovanja.

## 4. Mrežni portovi i firewall pravila

Sve što nije navedeno: **DENY**. Smer = ko otvara konekciju.

| # | Izvor | Odredište | Port | Svrha |
|---|---|---|---|---|
| 1 | Mreža inženjera | Hydra server | 443/tcp (80 → redirect) | Web portal |
| 2 | Zabbix server (i proxy-ji) | Hydra server | 443/tcp | Webhook ka Keep-u |
| 3 | Mrežna oprema, serveri | Hydra server | 514/udp, 514/tcp | Syslog ka Vector-u |
| 4 | Aplikacije (opciono) | Hydra server | 8687/tcp | JSON logovi ka Vector-u |
| 5 | Hydra server | AI server | 8000/tcp | HolmesGPT → vLLM |
| 6 | Hydra server | Storage server | 8123/tcp | Vector upis; HolmesGPT i Superset čitanje |
| 7 | Admin stanica | Storage server | 9000/tcp | `clickhouse-client` (opciono) |
| 8 | Hydra server | Zabbix server | 443/tcp | HolmesGPT read-only API |
| 9 | Hydra server | Kubernetes API | 6443/tcp | HolmesGPT read-only (opciono) |
| 10 | Hydra server | AD domain controller | 636/tcp | Authelia LDAPS |
| 11 | Hydra server | SMTP | 587/tcp (ili 25/465) | Email |
| 12 | Hydra server | DB server | 5432/tcp | Samo ako je PostgreSQL spoljni |
| 12a | Hydra server | NetBox server | 443/tcp | Samo ako se koristi postojeći (spoljni) NetBox |
| 13 | Admin stanica | Hydra server | 22/tcp | SSH |

AI server i Storage server **nikada ne otvaraju konekciju** ka Hydra serveru.

**DNS (interni):** `portal`, `auth`, `keep`, `keep-api`, `superset` (i `netbox` ako je lokalni,
`rundeck` i `st2` ako su ti moduli uključeni) +
`.<HYDRA_DOMAIN>` → IP Hydra servera. Najlakše je napraviti wildcard zapis
`*.hydra.firma.lan`.

## 5. Pre instalacije (checklist)

### AI server (vLLM)
vLLM mora da radi sa uključenim pozivanjem alata, inače HolmesGPT ne može da radi:

```bash
vllm serve Qwen/Qwen3.6-35B-A3B \
  --host 0.0.0.0 --port 8000 \
  --max-model-len 262144 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3
```

Proveru radi `install.sh` → Opcija 3 („Pozivanje alata radi“).

### Storage server (ClickHouse)
- ClickHouse 24.x ili noviji (preporučeno 26.8 LTS), slušanje na IP-u dostupnom Hydra serveru.
- Administratorski nalog sa `access_management = 1`, potreban da skripta kreira naloge.
- Šemu, tabele i naloge pravi `out/clickhouse_init.sql`, koji generiše `install.sh`.

### Active Directory
- Servisni nalog (npr. `svc-hydra`) sa pravom **čitanja** korisnika i grupa.
- Dve grupe: `Hydra-Users` (L2/L3) i `Hydra-Admins`. Samo njihovi članovi mogu da se prijave.
- Ako AD koristi internu CA: njen sertifikat stavite u `certs/trusted/` (npr. `ad-ca.crt`).

### Zabbix nalog za HolmesGPT (read-only)
1. **Users → User roles → Create:** `Hydra Read-only`, tip **User**.
   - *API access:* uključeno; *API methods:* **Allow list** → `*.get` i `apiinfo.version`.
   - Pristup UI elementima nije potreban.
2. **Users → User groups:** grupa `Hydra-RO` sa **Read** pravom na host grupe koje Hydra treba da vidi.
3. **Users → Users:** korisnik `hydra-ro` (uloga `Hydra Read-only`, grupa `Hydra-RO`).
4. **Users → API tokens → Create** za `hydra-ro`. Token unosite u `install.sh`.

### Postojeći NetBox (opciono)
Ako već imate NetBox, `install.sh` (Opcija 1) pita **„NetBox Lokalno ili Spoljni?“**. Izaberite **S**:
- NetBox kontejner se tada **ne pokreće** na Hydra serveru (profil `localnetbox` je isključen).
- HolmesGPT čita vaš NetBox preko API-ja, **samo `GET`**, sa read-only tokenom.
- Podržani su v2 tokeni (NetBox 4.5+, `nbt_...`) i stari v1 tokeni (40 heks. znakova).
- Ako NetBox koristi internu CA, njen sertifikat stavite u `certs/trusted/`
  (isti folder kao za AD). HolmesGPT ga automatski dodaje u poverenje.
- Portal linkuje direktno na vaš NetBox.
- Prelazak lokalni ↔ spoljni: ponovo pokrenite Opciju 1 i izaberite drugu opciju.

### Automatizacija: Rundeck i StackStorm (opciono)
Opcija 1 i Opcija 2 pitaju da li se dodaju. Oba modula su **isključena dok ih ne izaberete**
i uvek se mogu dodati kasnije (Opcija 1; bez interneta slike moraju biti u offline paketu).

| | Rundeck | StackStorm |
|---|---|---|
| Namena | runbook-ovi „na dugme“ (sakupi dijagnostiku, restart servisa…) | event-driven automatizacija (pravila, workflow-i, pack-ovi) |
| Prijava | **Authelia SSO** (AD), bez druge prijave | Authelia SSO **samo za administratore** + StackStorm nalog `st2admin` |
| Ko šta sme | admini prave job-ove; L2/L3 ih samo pokreću (bez ad-hoc komandi) | samo administratori |
| Baza | postojeći PostgreSQL (baza `rundeck`) | sopstveni MongoDB, RabbitMQ i Redis na izolovanoj mreži `hydra_automation` |
| Veličina | 1 kontejner, ~1–2 GB RAM | ~16 kontejnera, ~4 GB RAM, **samo x86_64** |
| Zapis | svako pokretanje: ko, kada, sa kojim parametrima | istorija izvršavanja (90 dana) |

**Važno:** Hydra ih **ne poziva automatski**. AI i dalje samo čita, a radnju na
infrastrukturi uvek pokreće inženjer: u Rundeck-u dugmetom, u StackStorm-u kroz
workflow sa odobrenjem (*Inquiry*). Lozinku za `st2admin` prikazuje Opcija 4.

### Kubernetes (opciono)
Read-only kubeconfig za HolmesGPT:

```bash
kubectl create serviceaccount hydra-holmes -n kube-system
kubectl create clusterrolebinding hydra-holmes-view --clusterrole=view --serviceaccount=kube-system:hydra-holmes
kubectl create token hydra-holmes -n kube-system --duration=8760h   # token za kubeconfig
```

Napravite kubeconfig sa tim tokenom. `install.sh` ga kopira u `secrets/kubeconfig`.

## 6. Instalacija (online → offline)

> Ovo je kratak pregled. Kompletno uputstvo sa svim pitanjima i podešavanjima drugih
> sistema je u **[docs/INSTALACIJA.md](docs/INSTALACIJA.md)**, a značenje svakog
> podešavanja u **[docs/KONFIGURACIJA.md](docs/KONFIGURACIJA.md)**.

Hydra server je **online samo dok se sve ne podigne**, zatim se izoluje.

Instalacija je **vođena kroz TUI** ([gum](https://github.com/charmbracelet/gum)): meni sa
predlogom sledećeg koraka, polja sa ponuđenim vrednostima, izbor strelicama, spinneri
za duge korake, tabela sa pregledom svih podešavanja pre upisa i okviri sa sledećim
koracima. Skripta sama preuzima gum (proveren sha256) u `tools/` i pakuje ga u offline
paket. Bez gum-a radi isto, samo u običnom tekstualnom režimu (`HYDRA_NO_GUM=1`).

| Taster | Radnja |
|---|---|
| ↑ ↓ | izbor opcije |
| Enter | potvrda / prihvatanje ponuđene vrednosti |
| ← → ili d / n | Da / Ne |
| Esc ili Ctrl+C | prekid koraka i povratak u meni |

```bash
sudo ./install.sh        # meni (bira se jezik, pa korak)
sudo ./install.sh 3      # direktno jedan korak, bez menija
sudo ./install.sh update # ažuriranje: git pull + primena, bez pitanja (lozinke ostaju)
```

```bash
sudo git clone https://github.com/nsimic2022/hydra-aiops.git /opt/hydra
cd /opt/hydra
sudo ./install.sh          # posle instalacije postoji i komanda: hydra help
```

Posle instalacije sve ide preko komande **`hydra`** (radi iz bilo kog foldera):

| Komanda | Šta radi |
|---|---|
| `hydra update` | git pull + primena izmena, bez pitanja (lozinke, tokeni, `.env`, sertifikati ostaju) |
| `hydra status` | provera zdravlja (Opcija 3) |
| `hydra test` | dokaz da radi: log sa šifrom → baza → HolmesGPT |
| `hydra test zabbix` | Zabbix: adresa, token, hostovi, samo čitanje |
| `hydra test links [--ai]` | svaka veza između alata pravim pozivom (HolmesGPT → Zabbix/NetBox kroz njegov alat, Keep, portal, Vector, LLM, SMTP, ruta za webhook); `--ai`: da li AI tačno odgovara |
| `hydra errors [servis]` | samo greške iz logova, poslednjih 30 min |
| `hydra logs <servis> [-f]` | log jednog servisa |
| `hydra restart <servis\|all>`, `hydra ps`, `hydra urls` | upravljanje i pregled |
| `hydra install` / `hydra setup` / `hydra bundle` | Opcije 1 / 4 / 2 |
| `hydra move /opt/hydra` | premeštanje instalacije u drugi folder (podaci ostaju) |

### Meni

| # | Korak |
|---|---|
| **1** | **Instalacija**: vođena podešavanja, Docker slike, pokretanje |
| **2** | **Offline paket**: slike i modeli za rad bez interneta ili za drugu mašinu |
| 3 | Provera zdravlja |
| 4 | Posle instalacije: NetBox token, Zabbix webhook |

Svaka slika koja se preuzima ima svoju liniju sa progres trakom:

```
  ✔ [ 3/14] docker.io/library/traefik:v3.8.1        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 100%
  ↓ [ 4/14] docker.io/authelia/authelia:4.39.28     ━━━━━━━━━━━━━━━━━━────────────  61%
```

### Korak 1: instalacija
```bash
sudo ./install.sh 1
```
Skripta redom:
1. **Generiše tajne** u `secrets/`: 32 bajta entropije (`openssl rand -hex 32`), folder
   `chmod 700`. Postojeće tajne se nikad ne prepisuju.
2. Pita za Hydra server, **LLM** (AI server sa vLLM ili Ollama, ili lokalni kontejner),
   **ClickHouse** (Storage server ili lokalni kontejner), Zabbix, SMTP, AD, PostgreSQL,
   NetBox, opcione module i Kubernetes. Na kraju prikazuje **tabelu sa svim
   podešavanjima** (Sačuvaj / Izmeni / Odustani), pa pravi `.env`. U `.env` **nema lozinki**.
3. Traži lozinke i tokene (Zabbix token, AD servisni nalog, SMTP), koji idu samo u `secrets/`.
4. Pravi TLS sertifikat (sopstvena Hydra CA) ako ga ne obezbedite sami.
5. Docker slike: iz offline paketa (provera sha256), a ako paketa nema, preuzima sa
   interneta samo one koje nedostaju.
6. Lokalni LLM: proverava da model postoji u `models/` (dok ste online i preuzima ga).
7. ClickHouse: lokalni kontejner pokreće i sam pravi šemu i naloge; za Storage server
   pravi `out/clickhouse_init.sql` i proverava naloge.
8. Pokreće `docker compose up -d --pull never`.

### Korak 2: offline paket (pre izolacije servera)
```bash
sudo ./install.sh 2
```
- Pita za opcione module (Rundeck, StackStorm) i lokalne komponente (ClickHouse, vLLM, Ollama).
- Preuzima slike iz `versions.env` (fiksne verzije) i pravi Superset sliku sa ClickHouse drajverom.
- Za lokalni LLM preuzima model u `models/` (vLLM sa Hugging Face-a, Ollama iz svog registra).
- Pakuje slike u `offline-bundle/hydra-aiops-images.tar.gz` (+ `.sha256`).
- Preuzima gum TUI za x86_64 i arm64 u `tools/`, da bi i offline instalacija imala TUI.

Paket čuvajte, jer omogućava ponovnu instalaciju ili oporavak bez interneta.
Za prenos na drugu mašinu kopirajte **ceo** folder `/opt/hydra/` (uključujući
`offline-bundle/`, `tools/` i `models/`).

**Na Storage serveru** (kada skripta to zatraži; kod lokalnog ClickHouse-a nije potrebno):
```bash
clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql
shred -u /tmp/clickhouse_init.sql
```

### Korak 3: izolacija
Kada Opcija 3 prođe bez greške, Hydra server se može prebaciti u offline zonu.
Ništa u sistemu ne zahteva internet: telemetrija je isključena u svim alatima.

## 7. Posle instalacije

```bash
sudo ./install.sh 4
```

**A) NetBox token za HolmesGPT** (lokalni ili postojeći NetBox). U NetBox-u napravite
korisnika `hydra-holmes` sa dozvolom **samo „Can view“** i API token sa isključenim
„Write enabled“. Skripta ga sačuva i restartuje HolmesGPT.

**B) Zabbix → Keep webhook.**
1. **Alerts → Media types → Create:** tip *Webhook*, ime `Hydra Keep`, skripta iz
   [`config/zabbix/keep-webhook-mediatype.js`](config/zabbix/keep-webhook-mediatype.js),
   parametri iz zaglavlja tog fajla. `keepApiUrl` = `https://keep-api.<domen>/alerts/event/zabbix`,
   a `keepApiKey` prikazuje Opcija 4.
2. **Users:** korisnik `hydra-keep` sa medijem `Hydra Keep`.
3. **Alerts → Actions → Trigger actions:** šalje *problem* i *recovery* korisniku `hydra-keep`.
4. Zabbix server mora da veruje Hydra CA (`certs/ca/hydra-ca.crt`) ili vašoj internoj CA.

**C) Superset.** Baza `Hydra ClickHouse` je već registrovana. Korisni izvori za dashboard-e:
`hydra.v_incident_mttr` (MTTR), `hydra.v_daily_alerts` (trendovi alarma),
`hydra.v_daily_log_volume` („bučni“ uređaji) i `hydra.ai_reports` (arhiva AI analiza).
Prvi administrator je AD nalog iz `HYDRA_ADMIN_USER`. Ostali korisnici dobijaju ulogu
*Gamma* (pregled), a admin im dodeljuje veće uloge.

**D) Ocena AI izveštaja.** Kolona `engineer_rating` u `hydra.ai_reports` (1 / −1)
omogućava merenje koliko AI zaista pomaže.

## 8. Bezbednost

| Zahtev | Kako je rešeno |
|---|---|
| Read-only AI | Svi nalozi HolmesGPT-a su read-only (tabela u ARCHITECTURE.md §8). HTTP alati dozvoljavaju samo navedene hostove, putanje i metode. `bash` i `internet` alati su isključeni. |
| Bez hardkodovanih lozinki | Sve tajne su u `secrets/` (`.gitignore`) i ulaze kao **Docker Secrets**. Folder `secrets/` je `chmod 700` (vidi ga samo root); fajlovi su `644` jer ih Docker Compose montira sa istim pravima, a deo kontejnera (PostgreSQL, NetBox, Superset, portal) ne radi kao root. Za slike bez `*_FILE` podrške mali wrapper učitava tajnu tek pri pokretanju. |
| Mrežna izolacija | `hydra_internal` (`internal: true`): PostgreSQL i Redis nemaju izlaz. `hydra_data` (`internal: true`): opcioni lokalni ClickHouse i LLM, bez objavljenih portova. `hydra_edge`: Traefik i odlazni saobraćaj. |
| Jedan ulaz | Na hostu su izloženi samo 80/443 (Traefik) i 514, 8687 (logovi). HolmesGPT i interni Vector portovi nemaju rutu. |
| Portal | Samo čita: proverava komponente i čita brojke iz ClickHouse-a nalogom `hydra_ro`. Strogi CSP (bez spoljnih resursa i inline skripti), radi kao neprivilegovan korisnik na read-only fajl sistemu. |
| Opciona automatizacija | StackStorm ima sopstvenu izolovanu mrežu za MongoDB/RabbitMQ/Redis; dostupan je samo administratorima. Rundeck koristi SSO i ACL (L2/L3 bez ad-hoc komandi). |
| Lažiranje identiteta | Traefik briše `Remote-*` zaglavlja iz zahteva klijenta; postavlja ih samo Authelia. |
| Webhook | Dozvoljen samo sa IP-a Zabbix-a, samo `POST /alerts/event/zabbix`, uz API ključ i rate limit. |
| Docker socket | Traefik **ne** koristi Docker socket (rute su u fajlu). |
| Storm zaštita | Keep deduplikacija + najviše 4 paralelna AI workflow-a. |
| Nepromenljivost logova | Vector upisuje nalogom `hydra_writer` koji ima **samo INSERT** (ne može da briše ni menja); portal, Superset i AI čitaju nalogom `hydra_ro` (samo SELECT). `diag.sh` proverava da prava nisu proširena. |
| Utihnuli izvori logova | Vector beleži koji je uređaj kada slao logove (`hydra.log_sources`, pre filtera šuma). Uređaj koji je redovno slao, a ćuti duže od `SILENT_LOG_MINUTES`, pojavljuje se kao *Log Source Alert* u INCIDENTS i u `diag.sh`. |
| Trag AI odluka | Uz svaku AI analizu u `hydra.ai_reports.ai_tool_calls` čuva se koje je read-only alate i upite HolmesGPT pozvao, i model (`ai_model`) — za objašnjivost pred revizorom. |
| Tačno vreme | `diag.sh` proverava NTP sinhronizaciju Hydra servera i uređaje čije vreme u logu odstupa više od 60 s. |
| Kopija za SIEM (opciono) | `SIEM_ENABLED=true`: Vector šalje kopiju svih logova (JSON po redu, TCP/TLS) SIEM-u bezbednosnog tima, sa sopstvenim baferom; od SIEM-a ništa u Hydri ne zavisi. |

**Napomena o prompt injection-u:** syslog poruke su tekst koji može da kontroliše
napadač i idu u LLM. Read-only pristup sprečava štetu na infrastrukturi, ali AI
izveštaj uvek tretirajte kao predlog, ne kao činjenicu.

## 9. Svakodnevni rad i održavanje

```bash
docker compose ps                          # stanje
docker compose logs -f --tail 100 holmes   # logovi jednog servisa
sudo ./install.sh 3                        # kompletna provera
docker compose restart keep-api            # restart servisa
```

- **Promena workflow-a:** izmenite `config/keep/workflows/*.yaml`, pa pokrenite Opciju 1
  (generiše `runtime/`) i `docker compose restart keep-api`.
- **Novi runbook za AI:** dodajte `config/holmes/skills/<ime>/SKILL.md` i
  `docker compose restart holmes`.
- **Backup:** `docker run --rm -v hydra-aiops_pg_data:/d -v $PWD:/b alpine tar czf /b/pg.tgz -C /d .`,
  plus `secrets/`, `.env` i `certs/`. Čuvati na sigurnom mestu.
- **Nadogradnja:** promenite verziju u `versions.env` → Opcija 1 (online, preuzima nove slike) → Opcija 2 (novi paket).

## 10. Rešavanje problema

> Prvo pokrenite **`sudo ./diag.sh`** (dijagnostika celog sistema, izveštaj u `diag/`).
> Kompletan vodič sa koracima za najčešće greške: **[docs/RESAVANJE-PROBLEMA.md](docs/RESAVANJE-PROBLEMA.md)**.

| Simptom | Uzrok / rešenje |
|---|---|
| Email stiže sa „AI analiza NIJE uspela“ | AI server nedostupan ili vLLM bez `--enable-auto-tool-choice`. Proveriti Opciju 3 i `docker compose logs holmes`. |
| Prijava se vrti u krug | DNS za `auth.<domen>` ili sertifikat. Proverite da je `HYDRA_DOMAIN` isti svuda. |
| Authelia: „LDAP Result Code 49“ | Pogrešna lozinka ili DN servisnog naloga (`secrets/ldap_bind_password`, `LDAP_BIND_USER`). |
| Authelia: x509 greška ka AD-u | CA sertifikat AD-a nedostaje u `certs/trusted/`. |
| Zabbix webhook: HTTP 403 | IP Zabbix-a nije u `ZABBIX_SOURCE_CIDRS`. |
| Zabbix webhook: HTTP 401 | `keepApiKey` u Zabbix-u ne odgovara `secrets/keep_zabbix_api_key`. |
| Nema logova u ClickHouse-u | Vector logovi (`docker compose logs vector`); da li uređaji šalju na `:514`; nalog `hydra_writer` na Storage serveru. Poruke koje nisu ispravan syslog Vector odbacuje (vidi log). |
| HolmesGPT ne vidi NetBox | Token nije unet (Opcija 4). Kod spoljnog NetBox-a: firewall (pravilo 12a), `NETBOX_URL` u `.env` ili CA sertifikat koji nedostaje u `certs/trusted/`. Opcija 3 proverava spoljni NetBox. |
| Superset bez ClickHouse baze | Storage server nije bio dostupan pri inicijalizaciji: `docker compose up superset-init`. |

## 11. Struktura repozitorijuma

```
hydra/                      (podrazumevano /opt/hydra)
├── README.md                     ← ovaj fajl
├── install.sh                    ← instalacija: gum TUI (SR/EN), opcije 1–4
├── diag.sh                       ← dijagnostika celog sistema (sudo ./diag.sh [quick|logs])
├── docker-compose.yml            ← svi servisi Hydra servera
├── versions.env                  ← fiksne verzije Docker slika
├── .env.example                  ← primer podešavanja (pravi .env pravi install.sh)
├── docs/
│   ├── INSTALACIJA.md            ← instalacija korak po korak
│   ├── KONFIGURACIJA.md          ← referenca svih podešavanja
│   ├── RESAVANJE-PROBLEMA.md     ← najčešće greške i kako ih rešiti
│   ├── ARCHITECTURE.md           ← dijagrami, tokovi, portovi, read-only garancije
│   └── img/                      ← dijagrami kao slike
├── config/
│   ├── traefik/traefik.yml       ← statička konfiguracija (ulaz :443)
│   ├── traefik/dynamic.yml       ← rute, SSO, sigurnosna zaglavlja, TLS
│   ├── authelia/configuration.yml← SSO prema Active Directory-ju
│   ├── portal/                   ← početna strana: mapa sistema + read-only status API
│   ├── rundeck/                  ← (opciono) ACL: ko sme da pravi, a ko da pokreće job-ove
│   ├── stackstorm/               ← (opciono) StackStorm konfiguracija
│   ├── keep/
│   │   ├── keep-api-entrypoint.sh
│   │   └── workflows/
│   │       ├── ai_incident_triage.yaml        ← Zabbix → HolmesGPT → email → ClickHouse
│   │       └── alert_events_to_clickhouse.yaml← istorija alarma (MTTR)
│   ├── holmes/
│   │   ├── config.yaml           ← model, isključeni alati
│   │   ├── custom_toolsets.yaml  ← Zabbix, NetBox, ClickHouse (read-only)
│   │   ├── holmes-entrypoint.sh
│   │   └── skills/l2-network-triage/SKILL.md  ← runbook za L2/L3 mrežnu trijažu
│   ├── vector/vector.toml        ← syslog/HTTP → filter → batch → ClickHouse
│   ├── clickhouse/init_schema.sql← tabele, TTL, pogledi, nalozi (Storage server ili lokalni)
│   ├── clickhouse/local-server.xml← (opciono) lokalni ClickHouse kontejner
│   ├── llm/vllm-entrypoint.sh    ← (opciono) lokalni vLLM: parametri i pozivanje alata
│   ├── netbox/extra.py           ← samo za lokalni NetBox kontejner
│   ├── superset/                 ← Dockerfile (ClickHouse drajver), config, init
│   ├── postgres/init/            ← baze i nalozi pri prvom pokretanju
│   └── zabbix/keep-webhook-mediatype.js
├── secrets/                      ← (generiše install.sh, NIKAD u git)
├── certs/                        ← (generiše install.sh, NIKAD u git)
├── runtime/  out/                ← (generiše install.sh, NIKAD u git)
├── offline-bundle/               ← Docker slike za offline instalaciju
├── models/                       ← (opciono) modeli lokalnog LLM-a (ne ide u git)
└── tools/                        ← gum TUI (preuzima install.sh; ne ide u git)
```

> **Napomena o putanji runbook-a:** specifikacija je tražila `config/holmes/runbooks/l2_network_triage.md`.
> HolmesGPT od verzije 0.26 više ne podržava stari runbook format i koristi „skills“ (`<ime>/SKILL.md`),
> pa je runbook na `config/holmes/skills/l2-network-triage/SKILL.md`.

## 12. Licence

Sve komponente su besplatne za self-hosting, bez komercijalnih licenci:

| Komponenta | Licenca |
|---|---|
| Traefik, Authelia, NetBox, Superset, ClickHouse, vLLM | Apache 2.0 |
| Ollama | MIT |
| Keep (bez `ee/` direktorijuma, koji se ne koristi), HolmesGPT | MIT |
| Vector | MPL 2.0 |
| PostgreSQL | PostgreSQL License |
| Redis 7.2 (fiksirana verzija; 7.4+ više nije open source) | BSD-3 |
| Zabbix 7.0 (postojeći, nije deo ovog repozitorijuma) | AGPL 3.0 |
| Qwen3.6 model | Apache 2.0 |
| gum (TUI za install.sh) | MIT |
| Rundeck Community, StackStorm *(opciono)* | Apache 2.0 |
| MongoDB 7 *(samo uz StackStorm)* | SSPL — besplatno za interni self-hosting |
| RabbitMQ *(samo uz StackStorm)* | MPL 2.0 |

**Kod ovog repozitorijuma** (install.sh, hydra, diag.sh, portal, konfiguracije, šabloni,
dokumentacija) objavljen je pod licencom **Apache 2.0** — vidi [`LICENSE`](LICENSE) i
[`NOTICE`](NOTICE). Slobodna upotreba, izmena i distribucija, i u komercijalnim
(enterprise) okruženjima, uz zadržavanje obaveštenja o autorskim pravima i licenci.
Komponente iz tabele iznad se ne menjaju i ne distribuiraju kao deo ovog koda: rade
kao zasebne Docker slike pod svojim licencama.

> Napomena za enterprise: MongoDB (SSPL) se koristi samo uz opcioni StackStorm i samo
> interno; ako je SSPL problem za vašu organizaciju, ne uključujte StackStorm modul.
