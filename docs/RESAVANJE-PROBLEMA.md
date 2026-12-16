# Hydra AIOps — rešavanje najčešćih problema

Ovaj dokument skuplja probleme koji se najčešće javljaju pri prvoj instalaciji i
prvom otvaranju, sa tačnim koracima za rešavanje. U primerima su vrednosti
zamenjene oznakama:

| Oznaka | Šta je |
|---|---|
| `<IP-HYDRA-SERVERA>` | IP adresa Hydra servera (npr. iz `ip -4 addr show`) |
| `hydra.example.lan` | bazni domen izabran u instalaciji (`HYDRA_DOMAIN` u `.env`) |
| `<korisnik>` | vaš Linux korisnik na Hydra serveru |
| `/opt/hydra` | folder u koji je kloniran repozitorijum |

Uvek prvo: **`sudo ./diag.sh`**, potpuna dijagnostika u jednoj komandi:

| Komanda | Šta radi |
|---|---|
| `sudo ./diag.sh` | sve provere + test toka logova (pošalje 60 test logova na port 514) |
| `sudo ./diag.sh quick` | sve provere, bez slanja test logova |
| `sudo ./diag.sh logs` | samo tok logova: syslog → Vector → ClickHouse → portal |
| `sudo ./diag.sh proba` | jedan log sa nasumičnom šifrom: prikaže ga iz baze i pita HolmesGPT da ga nađe (dokaz da je sve stvarno) |

Proverava redom: sistem (disk, memorija, verzija, prava na `secrets/`), sve kontejnere
(i broj restarta), web alate kroz Traefik (bez DNS-a), prijavu (AD ili lokalni admin),
StackStorm prijavu, Superset (greške 500), Keep i Zabbix, NetBox, HolmesGPT i LLM,
ClickHouse (nalozi, tabele, šema), tok logova, šta vidi portal i greške u logovima svih
kontejnera u poslednjih 15 minuta. Svaki problem ima i predlog šta pokrenuti. Ništa ne
menja i ne ispisuje lozinke. Izveštaj se čuva u `diag/diag-<datum>-<vreme>.txt`.

Za proveru veza sa spoljnim sistemima (pozivanje alata na LLM-u, Zabbix token, AD, SMTP)
postoji i **Opcija 3** (`sudo ./install.sh 3`).

Ako na konzoli servera nemate kopiranje, povežite se preko SSH-a sa mašine na
kojoj radi kopiranje (`ssh <korisnik>@<IP-HYDRA-SERVERA>`), pa komande lepite tamo.

Stanje kontejnera:

```bash
cd /opt/hydra
sudo docker compose ps
```

---

## Sadržaj

**Instalacija**
1. [„Image missing from the bundle“](#1-image-missing-from-the-bundle)
2. [Ne mogu da nastavim jer nemam Zabbix / AI server / AD još](#2-ne-mogu-da-nastavim-jer-nemam-zabbix--ai-server--ad-još)
3. [Na ekranu se vide ♦ ili čudni znakovi](#3-na-ekranu-se-vide--ili-čudni-znakovi)
4. [„Start failed“ — neki kontejner ne radi](#4-start-failed--neki-kontejner-ne-radi)
5. [Authelia se stalno restartuje](#5-authelia-se-stalno-restartuje)
6. [NetBox „unhealthy“ / netbox-worker se ne pokreće](#6-netbox-unhealthy--netbox-worker-se-ne-pokreće)
7. [Opcija 3 prijavljuje grešku za `st2makesecrets` ili `superset-init`](#7-opcija-3-prijavljuje-grešku-za-st2makesecrets-ili-superset-init)

**Pristup i prijava**

8. [Kako da otvorim Hydru kada server nema grafički interfejs](#8-kako-da-otvorim-hydru-kada-server-nema-grafički-interfejs)
9. [Nemam domen / DNS](#9-nemam-domen--dns)
10. [Pregledač upozorava na sertifikat](#10-pregledač-upozorava-na-sertifikat)
11. [Šta da upišem na ekranu za prijavu](#11-šta-da-upišem-na-ekranu-za-prijavu)
12. [`sudo: a terminal is required to read the password`](#12-sudo-a-terminal-is-required-to-read-the-password)
13. [Lozinka je tačna, a prijava ne prolazi](#13-lozinka-je-tačna-a-prijava-ne-prolazi)
14. [Kako da stavim kraću lozinku](#14-kako-da-stavim-kraću-lozinku)

**Alati**

15. [StackStorm: 401 iako je lozinka tačna](#15-stackstorm-401-iako-je-lozinka-tačna)
16. [Superset: greška 500](#16-superset-greška-500)
17. [Keep: „API server not available“](#17-keep-api-server-not-available)
18. [HolmesGPT, LLM, Vector, ClickHouse ne otvaraju web stranu](#18-holmesgpt-llm-vector-clickhouse-ne-otvaraju-web-stranu)
19. [Izmene na portalu se ne vide](#19-izmene-na-portalu-se-ne-vide)

**Opšte**

20. [Kako da pročitam log i nađem pravu grešku](#20-kako-da-pročitam-log-i-nađem-pravu-grešku)
21. [Preuzimanje ispravki (git pull) i primena](#21-preuzimanje-ispravki-git-pull-i-primena)
22. [Keep: „Permission denied: '/state/…'“ / „Error creating API key“](#22-keep-permission-denied-state--error-creating-api-key)

---

## Instalacija

### 1. „Image missing from the bundle“

**Simptom:** Opcija 1 stane uz poruku da u offline paketu nedostaje slika (npr.
`clickhouse-server`), a ispod piše „Unexpected error at line …“.

**Uzrok:** offline paket (Opcija 2) je napravljen pre nego što je izabrana neka
komponenta (lokalni ClickHouse, lokalni LLM, Rundeck, StackStorm), pa njenih slika
nema u paketu.

**Rešenje:**
- Ažurna verzija instalacije sama preuzme slike kojih nema u paketu, ako server ima
  internet (progres linija po slici). Uradite [git pull](#21-preuzimanje-ispravki-git-pull-i-primena)
  i ponovite Opciju 1.
- Bez interneta: na mašini sa internetom napravite novi paket (**Opcija 2**) sa istim
  izborom komponenti i kopirajte **ceo** folder.
- Pre izolacije servera uvek napravite paket ponovo, da sadrži sve izabrano.

### 2. Ne mogu da nastavim jer nemam Zabbix / AI server / AD još

**Simptom:** pitanje za adresu se ponavlja kada ostavite prazno.

**Rešenje:** u ažurnoj verziji prazno polje + **Enter** znači „preskoči“ (u
tekstualnom režimu i `-`). Instalacija se završava, a na kraju je spisak
preskočenog. Kada sistem postoji, pokrenite **Opciju 1** ponovo: sve uneto je
ponuđeno, popunjavate samo ono što nedostaje.

Dok je nešto preskočeno:

| Preskočeno | Ponašanje |
|---|---|
| AI server | sve radi osim AI analize |
| Storage server (ClickHouse) | logovi čekaju u baferu na disku (do 1 GB) |
| Zabbix | webhook zatvoren, nema alarma |
| SMTP | email se ne šalje |
| Active Directory | prijava lokalnim admin nalogom ([11](#11-šta-da-upišem-na-ekranu-za-prijavu)) |

### 3. Na ekranu se vide ♦ ili čudni znakovi

**Uzrok:** konzola servera (TTY) nema u fontu znakove ✔ ✘ ━.

**Rešenje:** ažurna verzija na konzoli (`TERM=linux`) sama prelazi na ASCII (`+` `x`
`!` `#`). Ručno: `HYDRA_ASCII=1 sudo ./install.sh`. Preko SSH-a iz modernog
terminala sve se vidi normalno.

### 4. „Start failed“ — neki kontejner ne radi

**Simptom:** Opcija 1 javi „Start failed“ ili `docker compose up` prijavi
`dependency failed to start`.

**Rešenje:** ažurna verzija ispod greške sama ispiše koji kontejneri ne rade i
poslednjih 25 linija njihovog loga. Ručno:

```bash
sudo docker compose ps -a
sudo docker compose logs <servis> --tail 60
```

Najčešći slučajevi su opisani u [5](#5-authelia-se-stalno-restartuje) i
[6](#6-netbox-unhealthy--netbox-worker-se-ne-pokreće).

### 5. Authelia se stalno restartuje

**Simptom:** `authelia` je u stanju `restarting`, prijava ne radi ni za jedan alat.

**Kako naći uzrok:**
```bash
sudo docker compose logs authelia --tail 30
```
Tražite red sa `level=error` i `Configuration:`. On kaže tačno koja vrednost u
`config/authelia/configuration.yml` nije ispravna.

**Primer:** `'session.remember_me' could not decode '-1' to a time.Duration` znači
da je `-1` napisano sa navodnicima. Ispravno je `remember_me: -1` (bez navodnika).
Ovo je ispravljeno u repozitorijumu, pa je dovoljan
[git pull](#21-preuzimanje-ispravki-git-pull-i-primena), a zatim:

```bash
sudo docker compose restart authelia
```

### 6. NetBox „unhealthy“ / netbox-worker se ne pokreće

**Simptom:** `netbox` je `unhealthy`, a `netbox-worker` piše
`condition "service_healthy" of service "netbox" not met`.

**Uzrok:** pri prvom pokretanju NetBox pravi bazu, statičke fajlove i indeks
pretrage, što na manjem serveru traje 5–10 minuta.

**Rešenje:** sačekajte, pa:
```bash
sudo docker compose up -d
sudo docker compose ps netbox
```
Ažurna verzija daje NetBox-u do 15 minuta za prvi start. Ako ni tada ne postane
`healthy`, pogledajte `sudo docker compose logs netbox --tail 60`. Najčešći uzrok je
baza (lozinka ili spoljni DB server nedostupan).

### 7. Opcija 3 prijavljuje grešku za `st2makesecrets` ili `superset-init`

Ovo **nije greška**. Ti kontejneri (i `keep-state-init`) jednom urade posao (ključ za StackStorm,
priprema Superset-a, prava na Keep folder) i ugase se sa kodom 0. Ažurna Opcija 3 ih prikazuje kao
„završen“. Prava greška je samo ako je kod različit od 0:

```bash
sudo docker compose ps -a --format '{{.Service}} {{.State}} {{.ExitCode}}' | grep -E 'st2makesecrets|superset-init|keep-state-init'
```

---

## Pristup i prijava

### 8. Kako da otvorim Hydru kada server nema grafički interfejs

Hydra se otvara **sa druge mašine** u istoj mreži (laptop, radna stanica, jump host
sa pregledačem), ne na samom serveru.

1. Na Hydra serveru saznajte IP adresu:
   ```bash
   ip -4 addr show | grep inet
   ```
   Uzmite adresu mrežne kartice (npr. `ens192`, `eth0`). Adrese `127.0.0.1` i
   `172.17–172.31.x.x` su interne (Docker) i nisu za pristup.
2. Na mašini sa pregledačem proverite da se vide:
   ```bash
   ping -c 2 <IP-HYDRA-SERVERA>
   ```
3. Ako je server virtuelna mašina sa mrežom tipa **NAT**, druga mašina do nje ne
   može. Prebacite mrežu VM-a na **Bridged** (ili ono što vaša platforma koristi
   za direktan pristup).
4. Firewall između mašina mora propustiti **443** i **80** ka Hydra serveru.

### 9. Nemam domen / DNS

Domen ne mora da postoji nigde. Dovoljno je da mašina sa pregledačem zna da ime vodi
na IP Hydra servera, a za to služi **hosts** fajl.

Proverite domen na serveru:
```bash
grep -E "^(HYDRA_DOMAIN|HYDRA_SERVER_IP)=" /opt/hydra/.env
```

Na mašini sa pregledačem dodajte jedan red (sa vašim IP-om i domenom):

- Linux / Mac:
  ```bash
  echo "<IP-HYDRA-SERVERA>  portal.hydra.example.lan auth.hydra.example.lan keep.hydra.example.lan keep-api.hydra.example.lan superset.hydra.example.lan netbox.hydra.example.lan rundeck.hydra.example.lan st2.hydra.example.lan" | sudo tee -a /etc/hosts
  ```
- Windows: Notepad **kao administrator** → `C:\Windows\System32\drivers\etc\hosts` →
  isti red na kraj → sačuvati.

Provera:
```bash
curl -kI https://portal.hydra.example.lan
```
Odgovor `HTTP/2 302` sa `location: https://auth.hydra.example.lan/...` znači da je sve
povezano.

> Zašto ne može samo preko IP adrese? Prijava važi za ceo domen (jedna prijava za
> sve alate), a pregledači to ne dozvoljavaju za golu IP adresu.

Za ceo tim kasnije: jedan zapis u internom DNS-u, `*.hydra.example.lan → <IP-HYDRA-SERVERA>`.

### 10. Pregledač upozorava na sertifikat

Sertifikat izdaje Hydra-ina sopstvena CA, pa ga pregledač ne poznaje.

- Za test: **Advanced → Accept the Risk and Continue** (Firefox) /
  **Advanced → Proceed** (Chrome/Edge).
- Trajno: CA uvezite kao pouzdanu.
  ```bash
  # na Hydra serveru
  sudo cp /opt/hydra/certs/ca/hydra-ca.crt ~ && sudo chown $USER ~/hydra-ca.crt
  # na mašini sa pregledačem
  scp <korisnik>@<IP-HYDRA-SERVERA>:hydra-ca.crt .
  ```
  - Firefox: Settings → Privacy & Security → Certificates → View Certificates →
    Authorities → Import → „Trust this CA to identify websites“.
  - Windows (Chrome/Edge): dupli klik na `.crt` → Install Certificate → Local Machine
    → „Trusted Root Certification Authorities“.

### 11. Šta da upišem na ekranu za prijavu

| Situacija | Korisnik | Lozinka |
|---|---|---|
| AD nije povezan (preskočen) | `admin` (ili `HYDRA_ADMIN_USER` iz `.env`) | `sudo cat /opt/hydra/secrets/authelia_local_admin_password; echo` |
| AD povezan | vaš AD nalog (sAMAccountName) | vaša AD lozinka |
| StackStorm (druga prijava) | `st2admin` | `sudo cat /opt/hydra/secrets/st2_admin_password; echo` |

Isto prikazuje i **Opcija 4**.

### 12. `sudo: a terminal is required to read the password`

Javlja se kada lozinku čitate sa druge mašine preko SSH-a. Dodajte `-t`:

```bash
ssh -t <korisnik>@<IP-HYDRA-SERVERA> "sudo cat /opt/hydra/secrets/authelia_local_admin_password; echo"
```

Proverite i ime fajla: `authelia_local_`**`admin_`**`password`.

### 13. Lozinka je tačna, a prijava ne prolazi

Generisane lozinke imaju **64 znaka** (samo `0–9` i `a–f`). Najčešće greške:
- kopiran je i razmak ili deo sledećeg reda (npr. prompt `root@...`);
- kopiran je samo deo niza.

Saveti:
- uvek čitajte sa `; echo` na kraju, da lozinka bude sama u redu;
- u terminalu kopirajte sa Ctrl+Shift+C, u pregledač nalepite sa Ctrl+V;
- ako niste sigurni, nalepite prvo u tekst editor i proverite dužinu.

Za trajno lakši rad: [14](#14-kako-da-stavim-kraću-lozinku).

### 14. Kako da stavim kraću lozinku

**Lokalni admin (Hydra prijava):**
```bash
cd /opt/hydra
printf '%s' 'NovaLozinka123' | sudo tee secrets/authelia_local_admin_password >/dev/null
sudo ./install.sh 1          # Enter do kraja — skripta ponovo napravi nalog
sudo docker compose restart authelia
```

**StackStorm (`st2admin`):**
```bash
cd /opt/hydra
printf '%s' 'NovaLozinka123' | sudo tee secrets/st2_admin_password >/dev/null
sudo sh -c 'printf "st2admin:%s\n" "$(openssl passwd -apr1 -stdin < secrets/st2_admin_password)" > runtime/stackstorm/htpasswd'
sudo docker compose restart st2auth
```

Lozinku pišite između **jednostrukih navodnika**. Pre produkcije vratite duge
lozinke: obrišite fajl i pokrenite Opciju 1, koja napravi novu, nasumičnu.

---

## Alati

### 15. StackStorm: 401 iako je lozinka tačna

**Provera da li je lozinka zaista dobra** (zaobilazi pregledač i Hydra prijavu):
```bash
cd /opt/hydra
sudo docker compose exec -T st2api sh -c \
  'curl -s -o /dev/null -w "%{http_code}\n" -u "st2admin:$(cat)" -X POST http://st2auth:9100/tokens' \
  < secrets/st2_admin_password
```
- `201` → lozinka je dobra, problem je na putu kroz pregledač (vidi ispod ili [13](#13-lozinka-je-tačna-a-prijava-ne-prolazi)).
- `401` → lozinka ili `htpasswd` fajl nisu usklađeni: ponovite drugi blok iz [14](#14-kako-da-stavim-kraću-lozinku) sa postojećom lozinkom.

**Uzrok (rešen u repozitorijumu):** StackStorm prijavu šalje kao zaglavlje
`Authorization: Basic`, a Authelia ga je tumačila kao svoju prijavu i vraćala 401.
Ažurna verzija proverava samo Hydra sesiju (endpoint `forward-auth-session`).

```bash
cd /opt/hydra && git pull
sudo docker compose restart authelia traefik
```
Pa se odjavite i ponovo prijavite na portal.

### 16. Superset: greška 500

**Kako naći uzrok** (filter izbacuje provere zdravlja koje zatrpaju log):
```bash
sudo docker compose logs superset | grep -v "/health" | tail -60
```

**Primer:** `KeyError: 'RECAPTCHA_PUBLIC_KEY'` na `/login/`. Superset 6 je
prikazivao svoju formu za prijavu umesto da prepozna korisnika iz Hydra prijave.
Rešeno u repozitorijumu (`config/superset/superset_config.py`):
```bash
cd /opt/hydra && git pull
sudo docker compose restart superset
```
Sačekajte da `sudo docker compose ps superset` pokaže `healthy`.

### 17. Keep: „API server not available“

Keep web strana ne uspeva da dođe do svog API-ja.

1. Proverite da `keep-api` radi i da je završio migracije baze (prvi start traje):
   ```bash
   sudo docker compose ps keep-api keep-ui
   sudo docker compose logs keep-api --tail 40
   ```
   Kada se pojavi `Application startup complete`, API je spreman.
2. Osvežite stranu sa **Ctrl+F5**.
3. Ako i dalje ne radi, pogledajte `sudo docker compose logs keep-ui --tail 40`.

Prazna lista incidenata je normalna dok Zabbix ne pošalje prvi alarm.

### 18. HolmesGPT, LLM, Vector, ClickHouse ne otvaraju web stranu

Tako treba. Ti delovi **nemaju svoju web stranu**, rade u pozadini. Na portalu
klik na njih prikazuje detalje u desnom panelu (stanje, odziv, portovi), a opis
je iza znaka ⓘ pored naslova.

| Komponenta | Gde se vidi rezultat |
|---|---|
| HolmesGPT | panel **Incidents** na portalu, email, Superset |
| LLM (vLLM / Ollama) | posredno, kroz HolmesGPT analize |
| Vector | brojka „logovi/min“ na portalu |
| ClickHouse | Superset (SQL Lab, dashboard-i) |

Pitanja HolmesGPT-u postavljate u panelu **HOLMESGPT** na dnu portala. Ako odgovor
ne stiže: proverite Opcijom 3 da LLM radi i da „Tool calling works“, pa
`sudo docker compose logs holmes --tail 40`. Poruka „HolmesGPT već odgovara na druga
pitanja“ znači da su zauzeta oba mesta (najviše 2 pitanja odjednom).

Kocka **Syslog** predstavlja uređaje koji šalju logove (port 514). To nije NetBox:
NetBox je spisak i opis opreme.

### 19. Izmene na portalu se ne vide

Pregledač drži staru verziju u kešu:
```bash
cd /opt/hydra && git pull
sudo docker compose restart portal
```
Pa u pregledaču **Ctrl+F5** (Mac: Cmd+Shift+R).

---

## Opšte

### 20. Kako da pročitam log i nađem pravu grešku

```bash
cd /opt/hydra
sudo docker compose ps -a                                # ko ne radi
sudo docker compose logs <servis> --tail 60              # poslednjih 60 linija
sudo docker compose logs <servis> | grep -v "/health" | tail -60   # bez provera zdravlja
sudo docker compose logs <servis> | grep -iE "error|traceback|fatal" | tail -20
sudo docker compose logs -f <servis>                     # uživo (Ctrl+C za izlaz)
```

Saveti:
- Pravi uzrok je obično **prvi** `ERROR` ili poslednji red `Traceback`-a
  (npr. `KeyError: ...`, `could not decode ...`).
- Ponovite radnju koja pravi grešku (otvorite stranu, prijavite se), pa **odmah**
  pogledajte log.
- `docker compose logs` radi samo iz foldera `/opt/hydra`.

### 21. Preuzimanje ispravki (git pull) i primena

Jedna komanda, bez pitanja (iz bilo kog foldera):
```bash
hydra update                    # isto: sudo ./install.sh update, ili Opcija 5 u meniju
```

Šta radi, redom:
1. proveri da fajlovi iz git-a nisu ručno menjani na serveru (ako jesu — staje i
   ispiše ih; `git stash` ili `git checkout -- <fajl>`, pa ponovo);
2. `git pull` (bez interneta: primenjuje fajlove koji su već na serveru);
3. pokrene **novu** verziju `install.sh` i ispiše spisak novih izmena;
4. u `.env` doda samo podešavanja koja nova verzija traži (postojeća ne menja);
   napravi samo tajne koje nedostaju — **lozinke, tokeni, `.env` i sertifikati
   ostaju isti**;
5. ponovo generiše `runtime/` (Keep workflow-i, Authelia, Rundeck ACL…);
6. preuzme nove Docker slike iz `versions.env` (ili ih učita iz offline paketa),
   a Superset sliku ponovo gradi samo ako mu je promenjen Dockerfile;
7. lokalni ClickHouse: primeni šemu (`IF NOT EXISTS` — podaci ostaju);
   Storage server: ispiše komande ako je šema promenjena;
8. `docker compose up -d` (ponovo pravi samo kontejnere kojima se promenila
   definicija ili slika) i **restartuje samo servise čiji su fajlovi promenjeni**
   (npr. `config/portal/` → portal, `config/vector/` → vector);
9. podseti na ručne korake (npr. novi Zabbix skript za media type).

Posle toga: Ctrl+F5 u pregledaču i po želji `sudo ./diag.sh quick`.

> Prvi put (kada je na serveru verzija bez komande `hydra`): jednom
> `cd <folder> && sudo git pull && sudo ./install.sh update` — to instalira i
> komandu `hydra`. Posle toga samo `hydra update`.

Premeštanje postojeće instalacije u kraći folder (podaci, lozinke i tokeni ostaju,
jer Docker projekat ima fiksno ime `hydra-aiops`):
```bash
hydra move /opt/hydra
```

Tajne (`secrets/`), `.env`, `certs/`, `runtime/` i `models/` nisu u git-u, pa ih
`git pull` nikad ne dira.

### 22. Keep: „Permission denied: '/state/…'“ / „Error creating API key“

U logu `keep-api` se vide redovi:
`Error creating API key: [Errno 13] Permission denied: '/state/keep-webhook'`,
`Error retrieving webhook settings` i `Unsupported authentication scheme: Bearer`.

**Uzrok:** Docker volumen `keep_state` (folder `/state`) pravi kao `root`, a Keep
radi kao korisnik `keep` (UID 1000), pa ne može da upiše svoje ključeve. Strana
*Settings → Webhook* u Keep-u tada ne radi.

**Rešenje:** od ove verzije jednokratni kontejner `keep-state-init` pre Keep-a
podesi vlasnika foldera. Na postojećoj instalaciji:
```bash
cd /opt/hydra && git pull
sudo docker compose up -d
sudo docker compose logs keep-state-init     # [hydra] /state -> 1000:1000
```
Zatim u Keep-u ponovo otvorite *Settings → Webhook*. Provera:
`sudo docker compose logs keep-api --since 5m | grep -E 'ERROR|Permission'` ne
vraća ništa. `zabbix-webhook` ključ (Opcija 4) radio je i pre ove ispravke.

**Napomena:** poruka `Unsupported authentication scheme: Bearer` (ERROR) ostaje i
posle ispravke i javlja se pri svakom učitavanju Keep strane. Ona je bezopasna:
Keep UI uz svaki zahtev šalje i `Authorization: Bearer …`, Keep prvo pokuša da ga
proveri kao API ključ, to ne uspe i zabeleži se, a zatim prijavi korisnika preko
Authelia zaglavlja i zahtev prođe. `diag.sh` ovu poruku ne broji kao grešku.

### 23. Mašine iz 172.17–172.31 su nedostupne sa Hydre

**Simptom:** Hydra ne može da dođe do servera ili uređaja u nekom 172.x opsegu (Zabbix, NetBox,
SIEM), ili se Hydra portal / TCP syslog ne otvara sa tih mašina. `ip route get 172.17.X.Y`
na Hydri pokazuje `dev docker0` ili `dev br-…`.

**Uzrok:** Docker podrazumevano uzima 172.17–172.31 za svoje mreže; ruta ka tim opsezima
tada vodi u Docker bridge, a ne u firmsku mrežu.

**Rešenje:** u `.env` upišite slobodnu /24 (dodeljuje mrežni tim), pa `hydra update`:

```
HYDRA_DOCKER_NET=192.168.252
```

`hydra update` zaustavi Hydru, upiše `bip` i `default-address-pools` u `/etc/docker/daemon.json`
(rezerva: `daemon.json.bak`), restartuje Docker i podigne Hydrine mreže u novom opsegu.
Podaci, lozinke i podešavanja ostaju. Provera: `hydra diag` → „Docker mreže: 192.168.252.0/24“.

