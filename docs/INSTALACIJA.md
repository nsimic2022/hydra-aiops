# Hydra AIOps — uputstvo za instalaciju

Ovo uputstvo vodi kroz celu instalaciju, korak po korak: od pripreme servera do
prvog AI izveštaja u inboxu. Za značenje svakog podešavanja posle instalacije
pogledajte **[KONFIGURACIJA.md](KONFIGURACIJA.md)**, a za dijagrame i tokove
**[ARCHITECTURE.md](ARCHITECTURE.md)**. Ako nešto ne radi: **[RESAVANJE-PROBLEMA.md](RESAVANJE-PROBLEMA.md)**.

> **Konvencija u primerima:** domen `hydra.firma.lan`, Hydra server `10.10.20.12`,
> AI server `10.10.20.11`, Storage server `10.10.20.13`, Zabbix `10.10.20.5`.
> Zamenite ih svojim vrednostima.

---

## Sadržaj

0. [Pregled: šta se radi i kojim redom](#0-pregled-šta-se-radi-i-kojim-redom)
1. [Zahtevi](#1-zahtevi)
2. [Priprema AI servera (vLLM ili Ollama)](#2-priprema-ai-servera-vllm-ili-ollama)
3. [Priprema Storage servera (ClickHouse)](#3-priprema-storage-servera-clickhouse)
4. [Active Directory, DNS i sertifikati](#4-active-directory-dns-i-sertifikati)
5. [Zabbix: read-only nalog za AI](#5-zabbix-read-only-nalog-za-ai)
6. [Opciono: postojeći NetBox, DB server, Kubernetes](#6-opciono-postojeći-netbox-db-server-kubernetes)
7. [Priprema Hydra servera](#7-priprema-hydra-servera)
8. [Instalacioni TUI — kako se koristi](#8-instalacioni-tui--kako-se-koristi)
9. [Opcija 1 — instalacija (sva pitanja objašnjena)](#9-opcija-1--instalacija-sva-pitanja-objašnjena)
10. [Opcija 2 — offline paket](#10-opcija-2--offline-paket)
11. [ClickHouse šema na Storage serveru](#11-clickhouse-šema-na-storage-serveru)
12. [Opcija 3 — provera zdravlja](#12-opcija-3--provera-zdravlja)
13. [Opcija 4 — NetBox token i Zabbix webhook](#13-opcija-4--netbox-token-i-zabbix-webhook)
14. [Portal — početna strana](#14-portal--početna-strana)
15. [Opciono: prvi koraci u Rundeck-u i StackStorm-u](#15-opciono-prvi-koraci-u-rundeck-u-i-stackstorm-u)
16. [Test od početka do kraja](#16-test-od-početka-do-kraja)
17. [Izolacija (prelazak u offline)](#17-izolacija-prelazak-u-offline)
18. [Prenos, ponovna instalacija, nadogradnja, backup](#18-prenos-ponovna-instalacija-nadogradnja-backup)
19. [Deinstalacija](#19-deinstalacija)

---

## 0. Pregled: šta se radi i kojim redom

| # | Gde | Šta | Ko obično radi |
|---|---|---|---|
| 1 | AI server | vLLM ili Ollama sa pozivanjem alata (*preskače se ako LLM radi lokalno*) | AI/infra tim |
| 2 | Storage server | ClickHouse dostupan sa Hydra servera (*preskače se ako ClickHouse radi lokalno*) | DBA / infra |
| 3 | AD | servisni nalog + grupe `Hydra-Users`, `Hydra-Admins` | AD administrator |
| 4 | DNS | poddomeni `*.hydra.firma.lan` → Hydra server | mrežni tim |
| 5 | Firewall | pravila iz README §4 | mrežni / security tim |
| 6 | Zabbix | read-only korisnik i API token | Zabbix administrator |
| 7 | Hydra server | Docker, `git clone`, **Opcija 1**: vođena instalacija (dok je server online, slike se preuzimaju same) | vi |
| 8 | Storage server | pokretanje `clickhouse_init.sql` (*kod lokalnog ClickHouse-a to radi skripta*) | DBA / vi |
| 9 | Hydra server | **Opcija 3** (provera) i **Opcija 4** (NetBox token, Zabbix webhook) | vi |
| 10 | Zabbix | media type „Hydra Keep“ + akcija | Zabbix administrator |
| 11 | — | test od početka do kraja | vi |
| 12 | Hydra server | **Opcija 2**: offline paket, pa izolacija servera | vi |

Koraci 1–6 se mogu raditi paralelno. Hydra instalacija (korak 7) ne zahteva da su
svi oni gotovi, ali Opcija 3 će prijaviti sve što nedostaje.

> **Sve na jednom serveru?** ClickHouse i LLM su predviđeni za zasebne servere
> (bezbednost, resursi), ali Opcija 1 nudi i da ih podigne kao kontejnere na Hydra
> serveru. Lokalni LLM: **vLLM** (NVIDIA GPU) ili **Ollama** (GPU ili CPU).
> Zasebni AI server takođe može biti vLLM ili Ollama.

---

## 1. Zahtevi

### Hydra server

| | Minimum | Preporučeno | Sa StackStorm-om |
|---|---|---|---|
| CPU | 4 vCPU | 8 vCPU | 12 vCPU |
| RAM | 16 GB | 32 GB | 40 GB |
| Disk | 120 GB SSD | 200 GB SSD | 250 GB SSD |
| Arhitektura | x86_64 ili arm64 | x86_64 | **samo x86_64** |

- Linux: Ubuntu 22.04/24.04, Debian 12, RHEL/Rocky/Alma 9.
- **Docker Engine 24+** i **Docker Compose v2.24+** (`docker compose version`).
- Alati: `git`, `curl`, `openssl`, `tar`, `gzip`, `sha256sum` (postoje na svim navedenim sistemima).
- Dok je server online: pristup Docker Hub-u, GitHub-u i us-central1-docker.pkg.dev
  (Keep slike); za lokalni LLM i Hugging Face (vLLM) ili registry.ollama.ai (Ollama).
- Offline paket je 6–10 GB bez opcionih modula, uz StackStorm oko 4 GB više, uz
  vLLM sliku oko 10 GB više. Modeli su posebno, u `models/` (Qwen3.6-35B-A3B za vLLM:
  ~70 GB; qwen3.5:4b za lokalni Ollama: ~3,4 GB).

**Dodatno, ako ClickHouse ili LLM rade lokalno na Hydra serveru:**

| Lokalno | Dodati na Hydra server |
|---|---|
| ClickHouse | +4 vCPU, +16 GB RAM, disk za arhivu (logovi 90 dana; HDD je u redu, vidi `CLICKHOUSE_DATA_DIR`) |
| vLLM | NVIDIA GPU sa ≥ 80 GB memorije (H100/H200) za Qwen3.6-35B-A3B u punoj preciznosti, NVIDIA drajver + **nvidia-container-toolkit**, +32 GB RAM, ~100 GB diska za model |
| Ollama (GPU) | NVIDIA GPU sa ≥ 8 GB memorije, nvidia-container-toolkit, ~5 GB diska (model `qwen3.5:4b`) |
| Ollama (CPU) | +8 GB RAM, ~5 GB diska; radi bez GPU-a, ali je istraga sporija |

> Lokalni Ollama koristi mali model (`qwen3.5:4b`, ~3,4 GB) da bi radio i na običnom
> serveru. Analize su jednostavnije nego sa 35B modelom na AI serveru. Za ozbiljniju
> produkciju preporuka je zaseban AI server.

### AI server (ako LLM nije lokalni)
- **vLLM:** NVIDIA GPU (npr. H200), model **Qwen/Qwen3.6-35B-A3B**, port 8000 dostupan sa Hydra servera.
- **Ollama:** model po vašem izboru (sa oznakom „tools“), port 11434 dostupan sa Hydra servera.

### Storage server (ako ClickHouse nije lokalni)
ClickHouse 24.x ili noviji (preporučeno 26.8 LTS), dosta RAM-a (16 GB+), veliki disk
(HDD je u redu: Hydra piše u velikim paketima). Port 8123 dostupan sa Hydra servera.

### Postojeći sistemi
Zabbix 7.0, Active Directory (LDAPS 636), interni SMTP; opciono Kubernetes, NetBox, PostgreSQL server.

---

## 2. Priprema AI servera (vLLM ili Ollama)

> **LLM lokalno na Hydra serveru?** Preskočite ovo poglavlje. Opcija 1 sama podiže
> vLLM ili Ollama kontejner sa ispravnim parametrima (vidi poglavlje 9, „AI model“).

HolmesGPT radi kao agent: model mu u svakom koraku odgovara pozivom alata. **Bez
uključenog pozivanja alata HolmesGPT ne može da radi.**

### 2A. vLLM (preporučeno za H100/H200)

```bash
vllm serve Qwen/Qwen3.6-35B-A3B \
  --host 0.0.0.0 --port 8000 \
  --max-model-len 262144 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3
# opciono: --api-key <ključ>  (isti ključ se unosi u install.sh)
```

**Provera sa Hydra servera** (posle podešavanja firewall-a):

```bash
# 1) Spisak modela — zapamtite tačno "id", unosi se u install.sh
curl -s http://10.10.20.11:8000/v1/models | python3 -m json.tool

# 2) Pozivanje alata — u odgovoru mora postojati "tool_calls"
curl -s http://10.10.20.11:8000/v1/chat/completions -H 'Content-Type: application/json' -d '{
  "model": "Qwen/Qwen3.6-35B-A3B",
  "messages": [{"role": "user", "content": "Koliko je sati u Beogradu? Pozovi alat."}],
  "tools": [{"type": "function", "function": {"name": "get_time",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}],
  "tool_choice": "auto"
}' | grep -o '"tool_calls"' && echo "TOOL CALLING RADI"
```

### 2B. Ollama

```bash
# /etc/systemd/system/ollama.service.d/hydra.conf
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
Environment="OLLAMA_CONTEXT_LENGTH=131072"   # bez ovoga je kontekst premali za istragu
Environment="OLLAMA_KEEP_ALIVE=-1"           # model ostaje učitan
Environment="OLLAMA_NUM_PARALLEL=4"
```

```bash
sudo systemctl daemon-reload && sudo systemctl restart ollama
ollama pull <model>              # model po izboru, sa oznakom "tools"
```

Provera je ista kao gore, sa portom `11434` i imenom vašeg modela.
Ollama nema prijavu: na firewall-u dozvolite port 11434 **samo sa Hydra servera**.

Opcija 3 u `install.sh` radi istu proveru automatski (za oba servera).

---

## 3. Priprema Storage servera (ClickHouse)

> **ClickHouse lokalno na Hydra serveru?** Preskočite ovo i poglavlje 11. Opcija 1
> podiže kontejner na izolovanoj mreži, pravi šemu i naloge sama.

### 3.1 Instalacija ClickHouse-a
Ako ClickHouse već radi, preskočite na 3.2. Za novu instalaciju koristite zvanične
pakete (`clickhouse-server`, `clickhouse-client`, `clickhouse-common-static`):
- **sa internetom:** po uputstvu sa clickhouse.com (apt/yum repozitorijum, LTS verzija);
- **air-gapped:** na mašini sa internetom preuzmite `.deb`/`.rpm` pakete iste verzije
  sa `packages.clickhouse.com`, prenesite ih i instalirajte lokalno
  (`dpkg -i *.deb` ili `dnf install ./*.rpm`).

### 3.2 Podešavanja servera
`/etc/clickhouse-server/config.d/hydra.xml`:

```xml
<clickhouse>
  <!-- Slušaj na IP adresi dostupnoj Hydra serveru -->
  <listen_host>0.0.0.0</listen_host>
  <!-- Podaci na velikom disku (HDD) -->
  <path>/data/clickhouse/</path>
  <tmp_path>/data/clickhouse/tmp/</tmp_path>
</clickhouse>
```

`/etc/clickhouse-server/users.d/admin.xml` — administratorski nalog koji sme da
kreira korisnike (potrebno za Hydra skript):

```xml
<clickhouse>
  <users>
    <default>
      <access_management>1</access_management>
      <networks><ip>127.0.0.1</ip><ip>::1</ip></networks>   <!-- admin samo lokalno -->
    </default>
  </users>
</clickhouse>
```

Postavite lozinku za `default` (ili posebnog admina) prema svojoj politici, pa
`systemctl restart clickhouse-server`.

### 3.3 Firewall na Storage serveru
- `8123/tcp` — dozvoljeno **samo sa Hydra servera**.
- `9000/tcp` — samo sa admin stanice (opciono).

Šemu i Hydra naloge pravite tek posle Opcije 1 (poglavlje 11), jer ih skripta
generiše sa lozinkama.

---

## 4. Active Directory, DNS i sertifikati

### 4.1 Active Directory
1. **Servisni nalog**, npr. `svc-hydra` u `OU=Service Accounts`: običan korisnik,
   lozinka bez isteka (ili po politici, uz promenu u Hydri), **samo čitanje** AD-a.
2. **Dve grupe:**
   - `Hydra-Users`: L2/L3 inženjeri (pregled svega, pokretanje Rundeck job-ova);
   - `Hydra-Admins`: administratori Hydre (NetBox izmene, Superset admin, StackStorm).
3. Zapišite: adresu domain controller-a (`ldaps://dc01.firma.lan:636`), Base DN
   (`DC=firma,DC=lan`) i pun DN servisnog naloga.
4. Ako AD koristi internu CA, izvezite **CA sertifikat** (Base-64 `.cer`/`.crt`).
   Posle `git clone` ide u `certs/trusted/`.

### 4.2 DNS
Jedan wildcard zapis je najjednostavniji:

```
*.hydra.firma.lan.   A   10.10.20.12
```

Ili pojedinačno: `portal`, `auth`, `keep`, `keep-api`, `superset`, `netbox` (ako je
lokalni), `rundeck` i `st2` (ako su moduli uključeni).

### 4.3 Sertifikati
Dve mogućnosti:
- **Interna CA (preporučeno):** zatražite wildcard sertifikat za `*.hydra.firma.lan`
  (i `hydra.firma.lan`). Pre Opcije 1 stavite ga u:
  - `certs/hydra.crt`: sertifikat + lanac (intermediate) CA;
  - `certs/hydra.key`: privatni ključ (bez lozinke).
- **Sopstvena Hydra CA:** ako `certs/hydra.crt` ne postoji, Opcija 1 nudi da napravi
  internu Hydra CA i wildcard sertifikat. Tada `certs/ca/hydra-ca.crt` treba
  distribuirati na računare inženjera (GPO → Trusted Root) i na Zabbix server.

---

## 5. Zabbix: read-only nalog za AI

U Zabbix 7.0 web interfejsu:

1. **Users → User roles → Create user role**
   - Name: `Hydra Read-only`, User type: **User**
   - Access to API: **Enabled**
   - API methods: **Allow list** → `*.get`, `apiinfo.version`
   - Pristup UI elementima i akcijama nije potreban (može sve isključeno).
2. **Users → User groups → Create user group**: `Hydra-RO`, na kartici *Host
   permissions* **Read** za host grupe koje Hydra treba da vidi (npr. sve).
3. **Users → Users → Create user**: `hydra-ro`, grupa `Hydra-RO`, uloga `Hydra Read-only`.
4. **Users → API tokens → Create API token** za `hydra-ro` (bez isteka ili po politici).
   **Kopirajte token**, jer ga `install.sh` traži u Opciji 1.

Zabbix webhook ka Keep-u se podešava kasnije (poglavlje 13).

---

## 6. Opciono: postojeći NetBox, DB server, Kubernetes

### 6.1 Postojeći NetBox
Ako već imate NetBox, Hydra ga koristi umesto sopstvenog kontejnera (samo čitanje):
- U NetBox-u napravite korisnika `hydra-holmes` sa dozvolom **samo „Can view“** i
  API token sa isključenim **Write enabled** (vidi poglavlje 13A).
- Firewall: Hydra server → NetBox server, 443/tcp.
- Ako NetBox koristi internu CA, njen sertifikat u `certs/trusted/`.

### 6.2 PostgreSQL na zasebnom DB serveru
Ako ne želite PostgreSQL kontejner: Opcija 1 → „Postojeći DB server“. Skripta
napravi `out/postgres_external_init.sql` (baze i nalozi sa lozinkama) koji DBA pokreće:

```bash
psql -U postgres -f postgres_external_init.sql
```

U `pg_hba.conf` dozvolite samo IP Hydra servera (`scram-sha-256`), a na firewall-u
Hydra server → DB server, 5432/tcp.

### 6.3 Kubernetes (read-only za HolmesGPT)

```bash
kubectl create serviceaccount hydra-holmes -n kube-system
kubectl create clusterrolebinding hydra-holmes-view \
  --clusterrole=view --serviceaccount=kube-system:hydra-holmes

# Dugotrajni token (Secret tipa service-account-token)
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: Secret
metadata:
  name: hydra-holmes-token
  namespace: kube-system
  annotations:
    kubernetes.io/service-account.name: hydra-holmes
type: kubernetes.io/service-account-token
EOF

TOKEN=$(kubectl -n kube-system get secret hydra-holmes-token -o jsonpath='{.data.token}' | base64 -d)
CA=$(kubectl -n kube-system get secret hydra-holmes-token -o jsonpath='{.data.ca\.crt}')
SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')

cat > hydra-kubeconfig <<EOF
apiVersion: v1
kind: Config
clusters:
- name: prod
  cluster: {server: ${SERVER}, certificate-authority-data: ${CA}}
users:
- name: hydra-holmes
  user: {token: ${TOKEN}}
contexts:
- name: hydra
  context: {cluster: prod, user: hydra-holmes}
current-context: hydra
EOF
```

Fajl `hydra-kubeconfig` prenesite na Hydra server. Opcija 1 pita za putanju i
kopira ga u `secrets/kubeconfig`. ClusterRole `view` ne daje pristup Secret-ima.

---

## 7. Priprema Hydra servera

### 7.1 Docker
**Ubuntu / Debian** (dok je server online):

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
docker compose version     # mora biti v2.24 ili novije
```

**RHEL / Rocky / Alma 9:**

```bash
sudo dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
```

> SELinux (RHEL): ako kontejneri ne mogu da čitaju montirane fajlove, proverite
> `ausearch -m avc -ts recent`. Najčešće pomaže da repozitorijum bude u `/opt`.

### 7.2 Preuzimanje koda

```bash
sudo git clone https://github.com/nsimic2022/hydra-aiops.git /opt/hydra
cd /opt/hydra
sudo chmod +x install.sh hydra
```

Privatan repozitorijum: git traži korisničko ime i kao lozinku **token**
(GitHub → Settings → Developer settings → Fine-grained token, samo ovaj repo,
*Contents: Read-only*).

### 7.3 Sertifikati koje već imate
Pre Opcije 1 kopirajte:
- CA sertifikat AD-a, Zabbix-a i spoljnog NetBox-a → `certs/trusted/` (`.crt` ili `.pem`);
- Hydra wildcard sertifikat (ako ga imate) → `certs/hydra.crt` i `certs/hydra.key`.

```bash
sudo mkdir -p certs/trusted
sudo cp /putanja/ad-ca.crt certs/trusted/
```

---

## 8. Instalacioni TUI — kako se koristi

```bash
sudo ./install.sh          # meni: izbor jezika, pa korak
sudo ./install.sh 3        # direktno jedan korak, bez menija
HYDRA_NO_GUM=1 sudo ./install.sh   # običan tekstualni režim
```

- Meni:

  | # | Korak |
  |---|---|
  | **1** | **Instalacija**: vođena podešavanja, slike, pokretanje |
  | **2** | **Offline paket**: slike i modeli za rad bez interneta ili za drugu mašinu |
  | 3 | Provera zdravlja |
  | 4 | Posle instalacije (NetBox token, Zabbix webhook) |
  | 0 | Izlaz |

- Iznad menija stoji šta je već urađeno (✔ `.env`, ✔ kontejneri, ✔ offline paket), a
  meni sam označava sledeći korak.
- Preuzimanje slika prikazuje jednu liniju po slici, sa progres trakom od 0 do 100 %:

  ```
    ✔ [ 3/14] docker.io/library/traefik:v3.8.1        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 100%
    ↓ [ 4/14] docker.io/authelia/authelia:4.39.28     ━━━━━━━━━━━━━━━━━━────────────  61%
  ```
- Polja nude vrednost: **Enter** je prihvata. Pri ponovnom pokretanju to su vrednosti
  iz postojećeg `.env`.
- **Preskakanje:** sve adrese drugih sistema (AI server, Storage server, Zabbix, SMTP,
  primaoci email-a, Active Directory, DB server, postojeći NetBox) mogu ostati prazne.
  Prazno polje + **Enter** = preskoči (u tekstualnom režimu i `-`). Instalacija se
  nastavlja, sistem se pokreće, a na kraju se prikazuje spisak preskočenog. Kada
  sistem bude spreman, ponovo pokrenite **Opciju 1**: ponuđene su sve već unete
  vrednosti, pa popunjavate samo ono što nedostaje.
- Boje: samo zelena na crnoj pozadini. Stanje se vidi po znaku: ✔ uspeh, ! upozorenje,
  ✘ greška, » preskočeno. Na Linux konzoli (TTY, `TERM=linux`), čiji font nema ove
  znakove, koristi se ASCII: `+` uspeh, `!` upozorenje, `x` greška, `>` preskočeno,
  `####....` progres. ASCII se može uključiti i ručno: `HYDRA_ASCII=1 sudo ./install.sh`.
- **Komponenta izabrana posle pravljenja offline paketa** (npr. lokalni ClickHouse):
  instalacija učita paket, a slike koje u njemu nema preuzme sa interneta. Bez
  interneta napravite novi paket (Opcija 2) sa istim izborom.
- Izbor strelicama **↑ ↓**, Da/Ne strelicama **← →** ili tasterima **d / n**.
- **Esc** ili **Ctrl+C** prekida korak i vraća u meni. Već sačuvane tajne i `.env` ostaju.
- TUI koristi [gum](https://github.com/charmbracelet/gum). Skripta ga sama preuzima
  (provera sha256) u `tools/`, a Opcija 2 ga pakuje i za offline instalaciju.

---

## 9. Opcija 1 — instalacija (sva pitanja objašnjena)

```bash
sudo ./install.sh 1
```

Skripta prvo generiše tajne u `secrets/` (32 bajta entropije, postojeće se nikad ne
prepisuju), a zatim postavlja pitanja:

### Hydra server
| Pitanje | Primer | Napomena |
|---|---|---|
| Bazni domen | `hydra.firma.lan` | poddomeni: `portal.`, `auth.`, `keep.`… |
| IP adresa Hydra servera | `10.10.20.12` | ClickHouse nalozi dozvoljavaju prijavu samo sa ove adrese |
| Vremenska zona | `Europe/Belgrade` | |

### AI model (LLM)
Prvo pitanje: **„Gde radi LLM?“**

| Izbor | Šta se dešava |
|---|---|
| Zaseban AI server — vLLM | pita IP i port (8000) |
| Zaseban AI server — Ollama | pita IP i port (11434) |
| Lokalno — vLLM kontejner | profil `localvllm`; potreban NVIDIA GPU i nvidia-container-toolkit |
| Lokalno — Ollama kontejner | profil `localollama` (GPU) ili `localollamacpu` (samo CPU) |

Zatim, zavisno od izbora:

| Pitanje | Primer | Napomena |
|---|---|---|
| IP adresa AI servera / port | `10.10.20.11` / `8000` ili `11434` | samo zaseban server |
| Ime modela | izbor sa liste | samo zaseban server: skripta pročita sve modele sa `/v1/models` i vi birate jedan (ili „Drugi model“ i ručni unos); ako server ne odgovara, unosite ime ručno |
| Hugging Face ime modela | `Qwen/Qwen3.6-35B-A3B` | samo lokalni vLLM; model u `models/hf/Qwen3.6-35B-A3B/` |
| Ollama model | `qwen3.5:4b` | samo lokalni Ollama; mali model (~3,4 GB) sa pozivanjem alata, u `models/ollama/` |
| Ollama na GPU-u? | Da / Ne | samo lokalni Ollama; skripta predlaže „Da“ ako Docker vidi NVIDIA GPU |
| Maks. kontekst | `131072` (lokalni Ollama: `16384` na CPU-u, `32768` na GPU-u) | vLLM: ne veće od `--max-model-len`; lokalni Ollama: postaje `OLLAMA_CONTEXT_LENGTH` (manji kontekst = manje RAM-a) |

Ako model za lokalni LLM ne postoji u `models/`, skripta ga preuzima pre pokretanja
(dok je server online) ili javlja da ga treba doneti sa offline paketom.

### Arhiva (ClickHouse)
| Pitanje | Primer | Napomena |
|---|---|---|
| Gde radi ClickHouse? | Storage server / kontejner | kontejner = profil `localch` |
| IP adresa Storage servera, port | `10.10.20.13`, `8123` | samo Storage server |
| Folder za podatke | prazno ili `/data/clickhouse` | samo kontejner; prazno = Docker volume. Za arhivu koristite veliki disk |

### Zabbix
| Pitanje | Primer | Napomena |
|---|---|---|
| Web adresa | `https://zabbix.firma.lan` | link u portalu |
| Puna adresa API-ja | `https://zabbix.firma.lan/api_jsonrpc.php` | kod nekih instalacija `/zabbix/api_jsonrpc.php` |
| Provera TLS sertifikata | Da | za samopotpisan sertifikat izaberite Ne ili stavite CA u `certs/trusted/` |
| IP/CIDR za webhook | `10.10.20.5/32` | Zabbix server i proxy-ji, zarezom odvojeno; ostali dobijaju HTTP 403 |

### Email (SMTP)
| Pitanje | Primer | Napomena |
|---|---|---|
| SMTP server / port | `smtp.firma.lan` / `587` | |
| Enkripcija | STARTTLS / SSL / bez | |
| SMTP korisnik | prazno | prazno = relay bez prijave |
| Pošiljalac | `hydra-aiops@firma.lan` | |
| Primaoci | `noc-l2@firma.lan,noc-l3@firma.lan` | dobijaju AI izveštaje |

### Active Directory
| Pitanje | Primer |
|---|---|
| LDAPS adresa | `ldaps://dc01.firma.lan:636` |
| Provera sertifikata | Proveravaj (CA u `certs/trusted/`) |
| Base DN | `DC=firma,DC=lan` |
| DN servisnog naloga | `CN=svc-hydra,OU=Service Accounts,DC=firma,DC=lan` |
| AD grupe | `Hydra-Users`, `Hydra-Admins` |
| Prvi administrator | `pera.peric` (sAMAccountName; postaje Superset admin) |

### PostgreSQL, NetBox, automatizacija, Kubernetes
| Pitanje | Izbor | Posledica |
|---|---|---|
| Gde radi PostgreSQL? | kontejner / postojeći DB server | spoljni: skripta pravi `out/postgres_external_init.sql` |
| Koji NetBox? | novi kontejner / postojeći | postojeći: adresa + provera sertifikata; skripta odmah testira API |
| Dodati Rundeck? StackStorm? | Da / Ne | uključuje Compose profile i rute `rundeck.` / `st2.` |
| Kubernetes read-only? | Da / Ne | putanja do kubeconfig-a (poglavlje 6.3) |

### Šta ako nešto još ne postoji
Svako od ovih polja može ostati prazno (Enter):

| Preskočeno | Šta radi do tada | Kako se dopuni |
|---|---|---|
| AI server | sve radi osim AI analize; Keep šalje email „AI analiza NIJE uspela“ | Opcija 1 → IP AI servera |
| Storage server (ClickHouse) | Vector prima logove i čuva ih u disk baferu (do 1 GB); Superset bez izvora | Opcija 1 → IP Storage servera, pa `clickhouse_init.sql` |
| Zabbix | webhook je zatvoren (prima samo sa samog servera); HolmesGPT bez Zabbix alata | Opcija 1 → adrese i token, pa Opcija 4 |
| SMTP / primaoci | alarmi i arhiva rade, email se ne šalje | Opcija 1 |
| Active Directory | prijava **lokalnim admin nalogom** (korisnik `admin`, lozinku prikazuje Opcija 4) | Opcija 1 → AD; lokalni nalog se tada više ne koristi |
| DB server | koristi se PostgreSQL kontejner | Opcija 1 → „Postojeći DB server“ |
| Postojeći NetBox | koristi se NetBox kontejner | Opcija 1 → „Postojeći NetBox“ |

Opcija 3 prikazuje preskočeno kao upozorenje (!), ne kao grešku.

### Pregled pre upisa
Tabela sa svim podešavanjima i izbor **Sačuvaj i nastavi / Izmeni / Odustani**.
„Izmeni“ ponavlja pitanja sa upravo unetim vrednostima.

### Lozinke i tokeni
Unose se skriveno i čuvaju **samo** u `secrets/` (svaku možete preskočiti praznim unosom;
pitanje za Zabbix token i AD lozinku se ne postavlja ako je taj sistem preskočen):
- Zabbix API token (poglavlje 5);
- lozinka AD servisnog naloga;
- SMTP lozinka (samo ako je unet SMTP korisnik);
- API ključ LLM-a (Enter ako ga nema; Ollama nema ključ).

### Šta skripta zatim radi sama
1. Upisuje `.env` (bez lozinki).
2. Sertifikat: koristi `certs/hydra.crt` ili nudi da napravi Hydra CA.
3. Generiše iz šablona:
   - `runtime/keep/workflows/` (AI trijaža i arhiva alarma);
   - `runtime/rundeck/hydra.aclpolicy`;
   - `runtime/stackstorm/htpasswd` (samo heš lozinke);
   - `out/clickhouse_init.sql` (sa lozinkama ClickHouse naloga);
   - `out/postgres_external_init.sql` (samo za spoljni PostgreSQL).
4. **Docker slike:** učitava ih iz offline paketa, a ako paketa nema, preuzima sa
   interneta samo slike koje nedostaju (jedna linija sa progres trakom po slici).
5. **Lokalni LLM:** proverava da model postoji u `models/` (ako ne postoji i ima
   interneta, preuzima ga).
6. **ClickHouse:**
   - lokalni: pokreće kontejner, sačeka ga i sam primenjuje `out/clickhouse_init.sql`;
   - Storage server: proverava naloge. Ako ne postoje, prikazuje komande iz poglavlja 11
     i pita da li da nastavi (Vector čuva logove u baferu dok baza ne bude spremna).
7. `docker compose up -d --pull never`. Kod lokalnog PostgreSQL-a, ako je Rundeck
   dodat kasnije, sama pravi njegovu bazu.

Prvo pokretanje traje 2–4 minuta (migracije baza za Keep, NetBox, Superset). Lokalni
LLM posle toga učitava model u memoriju još do 15 minuta (vLLM). Za to vreme Opcija 3
prijavljuje da LLM ne odgovara.

---

## 10. Opcija 2 — offline paket

```bash
sudo ./install.sh 2
```

Kada je potreban:
- **pre izolacije servera**, da biste mogli da reinstalirate sistem bez interneta;
- za **prenos na drugu mašinu** ili instalaciju na mašini koja nikad nije online
  (paket se pravi na mašini sa internetom, pa se kopira ceo folder).

Ako je server bio online tokom Opcije 1, slike su već preuzete, pa paket samo pakuje
ono što postoji. Koraci:

1. **Opcioni moduli:** pitanja „Dodati Rundeck?“ i „Dodati StackStorm?“.
2. **Lokalne komponente:** „Uključiti ClickHouse kontejner?“ i „Lokalni LLM?“ (ne / vLLM / Ollama).
   Preuzimaju se samo slike onoga što je izabrano.
3. **Docker slike:** sve slike iz `versions.env`, svaka sa svojom progres linijom.
4. **Superset slika:** gradi se lokalno sa ClickHouse i PostgreSQL drajverima.
5. **Model za lokalni LLM** (samo ako je izabran):
   - vLLM: Hugging Face ime (podrazumevano `Qwen/Qwen3.6-35B-A3B`) → `models/hf/Qwen3.6-35B-A3B/`;
   - Ollama: oznaka modela (podrazumevano `qwen3.5:4b`, ~3,4 GB) → `models/ollama/`.
   Oba alata prikazuju svoju progres liniju. Modeli ne ulaze u `.tar.gz`: ostaju u
   `models/` i prenose se zajedno sa folderom.
6. **gum TUI** za x86_64 i arm64 → `tools/`.
7. **Pakovanje:** `offline-bundle/hydra-aiops-images.tar.gz` + `.sha256` +
   `images.txt` + `modules.txt` + `local.txt`.

Traje 15–40 minuta, zavisno od brzine interneta (uz model za vLLM i duže). Ako
preuzimanje neke slike ne uspe, njena linija postaje crvena sa razlogom ispod.
Najčešće rešenje je ispravka verzije u `versions.env`.

Za instalaciju bez interneta kopirajte **ceo** folder `/opt/hydra/` (sa
`offline-bundle/`, `tools/` i `models/`) i pokrenite Opciju 1: slike se učitavaju iz paketa.

---

## 11. ClickHouse šema na Storage serveru

> Samo za ClickHouse na Storage serveru. Lokalni kontejner Opcija 1 priprema sama.

Opcija 1 pravi `out/clickhouse_init.sql` sa:
- bazom `hydra` i tabelama `logs` (90 dana), `ai_reports` i `alert_events` (2 godine);
- pogledima za Superset: `v_incident_mttr`, `v_daily_alerts`, `v_daily_log_volume`;
- nalozima `hydra_writer` (samo INSERT, Vector) i `hydra_ro` (samo SELECT, HolmesGPT,
  Superset, portal), oba **samo sa IP adrese Hydra servera**.

```bash
# na Hydra serveru
scp out/clickhouse_init.sql admin@10.10.20.13:/tmp/

# na Storage serveru
clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql
shred -u /tmp/clickhouse_init.sql
```

Skript je idempotentan, pa ga je bezbedno pokrenuti ponovo (npr. posle promene IP adrese).

**Provera sa Hydra servera:**

```bash
curl -s -u "hydra_ro:$(sudo cat secrets/ch_ro_password)" \
  "http://10.10.20.13:8123/?query=SHOW%20TABLES%20FROM%20hydra"
```

---

## 12. Opcija 3 — provera zdravlja

```bash
sudo ./install.sh 3
```

| Provera | Šta znači crveno |
|---|---|
| Kontejneri | `docker compose logs --tail 100 <servis>` |
| LLM: modeli | AI server ne radi, firewall ili pogrešna adresa; lokalni LLM još učitava model (`docker compose logs vllm` / `ollama`) |
| LLM: model postoji | ime modela u `.env` se ne poklapa sa `/v1/models` |
| LLM: pozivanje alata | vLLM bez `--enable-auto-tool-choice --tool-call-parser …`; Ollama model bez oznake „tools“ |
| ClickHouse: `hydra_ro` / `hydra_writer` | Storage server: `clickhouse_init.sql` nije pokrenut ili IP Hydra servera nije isti; lokalni: ponovite Opciju 1 |
| Zabbix API / token | adresa API-ja, sertifikat ili token |
| NetBox (spoljni) | adresa, firewall, token ili CA |
| AD, SMTP | firewall ili pogrešna adresa/port |
| `secrets/` | prava pristupa: `chmod 700 secrets && chmod 644 secrets/*` |

---

## 13. Opcija 4 — NetBox token i Zabbix webhook

```bash
sudo ./install.sh 4
```

### 13A. NetBox read-only token za HolmesGPT
U NetBox-u (lokalnom ili postojećem):
1. **Admin → Users → Add**: `hydra-holmes` (bez staff/superuser prava).
2. **Admin → Permissions → Add**: ime `hydra-readonly`, *Actions* **samo „Can view“**,
   *Object types*: DCIM, IPAM, Circuits, Virtualization, Tenancy; *Users*: `hydra-holmes`.
3. **Admin → API Tokens → Add**: korisnik `hydra-holmes`, **Write enabled isključeno**.
4. Kopirajte token:
   - NetBox 4.5+ daje v2 token oblika `nbt_<key>.<token>`;
   - stariji NetBox daje v1 token od 40 heks. znakova;
   - oba rade.

Opcija 4 traži token, čuva ga i restartuje HolmesGPT.

> Lokalni NetBox: prvi put se prijavite kao član `Hydra-Admins` (dobija superuser
> prava automatski), pa uradite korake iznad.

### 13B. Zabbix → Keep webhook
1. **Administration → Macros**: globalni makro `{$ZABBIX.URL}` = `https://zabbix.firma.lan`
   (koristi se za link u alarmu).
2. **Alerts → Media types → Create media type**
   - Name: `Hydra Keep`, Type: **Webhook**
   - Script: ceo sadržaj fajla `config/zabbix/keep-webhook-mediatype.js`
     (posle ažuriranja Hydre ponovo nalepite skript ako se fajl promenio — npr. verzija
     koja šalje i originalni Zabbix nivo, da Average i Warning budu odvojeni)
   - Parameters:

     | Name | Value |
     |---|---|
     | keepApiUrl | `https://keep-api.hydra.firma.lan/alerts/event/zabbix` |
     | keepApiKey | prikazuje Opcija 4 (sadržaj `secrets/keep_zabbix_api_key`) |
     | id | `{EVENT.ID}` |
     | triggerId | `{TRIGGER.ID}` |
     | lastReceived | `{DATE} {TIME}` |
     | message | `{ALERT.MESSAGE}` |
     | name | `{EVENT.NAME}` |
     | service | `{HOST.HOST}` |
     | severity | `{EVENT.SEVERITY}` |
     | status | `{EVENT.STATUS}` |
     | tags | `{EVENT.TAGSJSON}` |
     | description | `{TRIGGER.DESCRIPTION}` |
     | time | `{EVENT.TIME}` |
     | value | `{EVENT.VALUE}` |
     | hostIp | `{HOST.IP}` |
     | hostName | `{HOST.NAME}` |
     | url | `{$ZABBIX.URL}` |
     | update_action | `{EVENT.UPDATE.ACTION}` |
     | event_ack | `{EVENT.ACK.STATUS}` |
     | HTTPProxy | *(prazno)* |

   - Na kartici *Message templates* dodajte šablone za **Problem**, **Problem recovery** i
     **Problem update** (sadržaj nije bitan, jer Keep koristi parametre).
3. **Users → Users → Create user** `hydra-keep` (grupa bez prava na UI je dovoljna);
   kartica *Media* → Add → Type `Hydra Keep`, Send to `keep`, svi nivoi ozbiljnosti.
4. **Alerts → Actions → Trigger actions → Create action** `Hydra → Keep`:
   - *Conditions*: po želji (npr. sve host grupe, ozbiljnost ≥ Warning);
   - *Operations*: Send message → user `hydra-keep` → only `Hydra Keep`;
   - *Recovery operations*: Send message → user `hydra-keep` (**obavezno**: bez
     oporavka Keep ne zna da je problem rešen, pa MTTR ne radi);
   - *Update operations*: po želji (potvrde, komentari).
5. **Test:** u *Media types* kliknite **Test** kod `Hydra Keep` (popunite id,
   name, severity=High, status=PROBLEM). Odgovor mora biti `OK`, a alarm se pojavljuje u Keep-u.

Zabbix server mora da veruje sertifikatu Hydre: interna CA ili `certs/ca/hydra-ca.crt`
u sistemskom skladištu sertifikata na Zabbix serveru (`update-ca-certificates` ili
`update-ca-trust`).

---

## 14. Portal — početna strana

`https://portal.hydra.firma.lan` (prijava AD nalogom, članovi `Hydra-Users`/`Hydra-Admins`).

| Element | Šta prikazuje |
|---|---|
| Gornji indikator | „SISTEM RADI“ / broj upozorenja / broj problema |
| Mapa | svaka kocka je komponenta: šifra (H/01…), lampica stanja, živa brojka |
| Tačke na vezama | **samo stvarni događaji**: novi Zabbix alarm (Zabbix → Keep), ozbiljan alarm (→ HolmesGPT), istraga u toku (HolmesGPT ⇄ vLLM + read-only čitanja), gotova analiza (→ email i arhiva), logovi (oprema → Vector → ClickHouse, brzinom koja odgovara broju logova u minutu) |
| Klik na kocku | otvara alat u novom tabu; kocke bez web interfejsa (HolmesGPT, LLM, Vector, ClickHouse, Email, Syslog) prikazuju u desnom panelu stanje, odziv, lokaciju i portove |
| Gornji red | broj aktivnih problema po Zabbix nivou (Disaster, High, Average, Warning, Information, Not classified); klik na nivo filtrira listu Incidents, ponovni klik vraća sve |
| HOLMESGPT (ispod mape) | direktna pitanja HolmesGPT-u (npr. „Zašto je switch X Gi1/0/24 down?“), nastavak razgovora, spisak skill-ova; odgovor stiže za 1–5 min |
| Desni panel | **aktuelni incidenti** sa Zabbix nivoima i bojama, a ispod svakog HolmesGPT analiza; posle klika na kocku bez web interfejsa: detalji te komponente |
| Brzi pristup | kartice za Keep, NetBox, Superset, Zabbix i (ako su uključeni) Rundeck i StackStorm |

**Boje lampica:** zelena = radi · narandžasta = upozorenje · crvena = ne radi · siva = isključeno / nije podešeno.

**Demo prikaz** (izmišljeni podaci, jasno označeni „DEMO PODACI“):
`https://portal.hydra.firma.lan/?demo=1`, korisno za prezentaciju pre nego što stignu pravi alarmi.

Kako radi i kako se menja: [KONFIGURACIJA.md → Portal](KONFIGURACIJA.md#portal).

---

## 15. Opciono: prvi koraci u Rundeck-u i StackStorm-u

### 15.1 Rundeck — prvi runbook
1. Kao član `Hydra-Admins` otvorite `https://rundeck.hydra.firma.lan`.
2. **New Project** → npr. `noc-runbooks`.
3. *Project Settings → Edit Nodes*: dodajte izvor čvorova (npr. YAML/ručni spisak servera).
   SSH ključ za Rundeck stavite u *Key Storage*.
4. **Jobs → New Job**, npr. „Sakupi dijagnostiku servera“:
   - Workflow → Command: `uptime; df -h; free -m; systemctl --failed`
   - Nodes: filter po imenu ili tagu
   - Options: `host` (obavezno, izbor sa spiska)
5. Sačuvajte. Članovi `Hydra-Users` sada vide job i mogu da ga pokrenu dugmetom
   **Run Job Now**, ali ne mogu da ga menjaju ni da pokreću proizvoljne komande.
6. Istorija (**Activity**) beleži ko je, kada i sa kojim parametrima pokrenuo job.

### 15.2 StackStorm — prvi koraci
1. Kao član `Hydra-Admins` otvorite `https://st2.hydra.firma.lan`, pa se prijavite
   kao `st2admin` (lozinku prikazuje Opcija 4).
2. CLI:
   ```bash
   docker compose exec st2actionrunner st2 login st2admin
   docker compose exec st2actionrunner st2 action list --pack=core
   docker compose exec st2actionrunner st2 run core.local cmd="hostname"
   ```
3. **Pack-ovi u air-gapped okruženju:** `st2 pack install <ime>` traži internet. Offline:
   na mašini sa internetom `git clone` pack repozitorijuma, prenesite ga, kopirajte u
   kontejner i instalirajte iz lokalnog foldera:
   ```bash
   docker compose cp ./stackstorm-napalm st2actionrunner:/tmp/napalm
   docker compose exec st2actionrunner st2 pack install file:///tmp/napalm
   ```
   Python zavisnosti pack-a takođe traže internet (pip). Zato pack-ove instalirajte
   dok je server još online ili koristite interni PyPI mirror.
4. **Pravilo za radnje na infrastrukturi:** koristite Orquesta workflow sa korakom
   `core.ask` (*Inquiry*). Workflow tada čeka odobrenje čoveka pre izvršenja.

---

## 16. Test od početka do kraja

1. **Logovi** (sa bilo kog Linux servera ili sa samog Hydra servera):
   ```bash
   logger -n hydra.firma.lan -P 514 -d -p local0.err "HYDRA TEST: link down Gi1/0/24"
   ```
   Posle ~10 s:
   ```bash
   curl -s -u "hydra_ro:$(sudo cat secrets/ch_ro_password)" \
     "http://10.10.20.13:8123/?query=SELECT%20timestamp,host,message%20FROM%20hydra.logs%20ORDER%20BY%20timestamp%20DESC%20LIMIT%205"

   # lokalni ClickHouse:
   sudo docker compose exec clickhouse clickhouse-client --user hydra_ro \
     --password "$(sudo cat secrets/ch_ro_password)" \
     --query "SELECT timestamp, host, message FROM hydra.logs ORDER BY timestamp DESC LIMIT 5"
   ```
   Na portalu se brojka „logovi/min“ povećava i tačke idu oprema → Vector → ClickHouse.
2. **Alarm:** u Zabbix-u testirajte media type `Hydra Keep` (severity **High**, status PROBLEM)
   ili izazovite pravi problem na test hostu.
3. **Keep:** alarm se vidi na `https://keep.hydra.firma.lan`; u *Workflows* se pokreće
   „Hydra: AI trijaža Zabbix incidenta“.
4. **AI:** posle 1–5 minuta stiže email „[Hydra AI] high | …“ sa analizom.
   Na portalu se vidi „istraga u toku…“, pa gotova analiza.
5. **Arhiva:** u Superset-u (SQL Lab, baza *Hydra ClickHouse*):
   ```sql
   SELECT created_at, host, alert_name, substring(ai_analysis, 1, 300)
   FROM hydra.ai_reports ORDER BY created_at DESC LIMIT 5
   ```
6. **Oporavak:** kada Zabbix pošalje recovery, `hydra.v_incident_mttr` dobija red sa vremenom rešavanja.

Ako email ne stigne: `docker compose logs --tail 200 keep-api holmes`.
Ako stigne email „AI analiza NIJE uspela“, AI server ili neki izvor nije bio dostupan
(Opcija 3).

---

## 17. Izolacija (prelazak u offline)

Kada Opcija 3 prolazi bez greške i test iz poglavlja 16 uspe:
1. **Opcija 2**: napravite offline paket (dok je server još online).
2. Sačuvajte ceo folder `/opt/hydra/` (sa `offline-bundle/`, `tools/`, `models/`,
   `secrets/`, `certs/`, `.env`) na sigurno mesto. To je kompletan paket za oporavak.
3. Uklonite izlaz na internet sa Hydra servera (firewall/ruting).
4. Ponovo pokrenite Opciju 3. Ništa u sistemu ne zahteva internet (telemetrija je
   isključena u svim komponentama).

---

## 18. Prenos, ponovna instalacija, nadogradnja, backup

### Prenos na novu mašinu
1. Na staroj mašini: Opcija 2 (ako paket nije ažuran), pa backup (ispod).
2. Kopirajte ceo folder `/opt/hydra/` na novu mašinu (USB / interni share), zajedno sa `models/` ako LLM radi lokalno.
3. Na novoj mašini instalirajte Docker (offline paketi za OS ako nema interneta).
4. Vratite volume-e iz backup-a, pa Opcija 1 (vrednosti se nude iz postojećeg `.env`).
5. Ako se promenila IP adresa Hydra servera: ponovo pokrenite `out/clickhouse_init.sql`
   na Storage serveru (kod lokalnog ClickHouse-a nije potrebno) i ažurirajte DNS,
   firewall i `ZABBIX_SOURCE_CIDRS`.

### Nadogradnja verzija
1. Dok ste online: `git pull`, izmenite verzije u `versions.env` ako treba.
2. Opcija 1. Sve vrednosti su već ponuđene, pa je dovoljno Enter i „Sačuvaj“. Nove
   slike se preuzimaju same, uz progres liniju.
3. Opcija 3.
4. Opcija 2 (novi offline paket), pa ponovo izolacija.

### Backup
Šta se čuva:

| Šta | Gde |
|---|---|
| Tajne, podešavanja, sertifikati | `secrets/`, `.env`, `certs/` |
| PostgreSQL (Keep, NetBox, Superset, Authelia, Rundeck) | volume `hydra-aiops_pg_data` ili `pg_dumpall` |
| NetBox fajlovi | volume `hydra-aiops_netbox_media` |
| Keep stanje | volume `hydra-aiops_keep_state` |
| Rundeck projekti | volume-i `hydra-aiops_rundeck_*` |
| StackStorm | volume-i `hydra-aiops_stackstorm_*` (posebno `stackstorm_keys`!) |
| ClickHouse | Storage server: `clickhouse-backup` ili snapshot diska; lokalni: volume `hydra-aiops_clickhouse_data` ili folder `CLICKHOUSE_DATA_DIR` (zaustavite kontejner pre kopiranja) |
| Modeli lokalnog LLM-a | `models/` (mogu se i ponovo preuzeti dok ste online) |

Primer (PostgreSQL logički backup, bez zaustavljanja):

```bash
sudo docker compose exec -T postgres pg_dumpall -U postgres | gzip > backup-pg-$(date +%F).sql.gz
sudo tar czf backup-config-$(date +%F).tgz secrets .env certs
```

Backup sadrži lozinke, pa ga čuvajte kao tajnu.

---

## 19. Deinstalacija

```bash
sudo docker compose --profile localdb --profile localnetbox --profile stackstorm --profile rundeck down
# Brisanje i podataka (NEPOVRATNO):
sudo docker compose --profile localdb --profile localnetbox --profile stackstorm --profile rundeck down -v
```

Na Storage serveru (ako treba):

```sql
DROP DATABASE hydra;
DROP USER hydra_ro, hydra_writer;
DROP SETTINGS PROFILE hydra_readonly_profile, hydra_writer_profile;
```

U Zabbix-u uklonite akciju `Hydra → Keep`, media type `Hydra Keep` i korisnike `hydra-keep`, `hydra-ro`.
