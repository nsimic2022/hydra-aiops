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

Komande `hydra` za brzu proveru (rade iz bilo kog foldera):

| Komanda | Šta radi |
|---|---|
| `hydra test links` | **svaka veza između alata** pravim pozivom (HolmesGPT → Zabbix/NetBox kroz njegov alat, Keep ↔ HolmesGPT, ruta za Zabbix webhook, portal, Vector, LLM, SMTP); `--ai`: da li AI tačno odgovara |
| `hydra test zabbix` | Zabbix: adresa, token, vidljivi hostovi, da li je token zaista samo za čitanje |
| `hydra errors [servis]` | samo greške iz logova (30 min), uz celu poslednju Python grešku |
| `hydra paste` | pokreće komande koje je pripremio Claude na git-u (prikaže opis i traži potvrdu) |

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
23. [Mašine iz 172.17–172.31 su nedostupne sa Hydre](#23-mašine-iz-1721731-su-nedostupne-sa-hydre)

**Zabbix**

24. [Zabbix: „404 Not Found“ ili link vodi na praznu Apache stranu](#24-zabbix-404-not-found-ili-link-vodi-na-praznu-apache-stranu)
25. [Zabbix ne odgovara: „Connection timed out“](#25-zabbix-ne-odgovara-connection-timed-out)
26. [Zabbix: „Not authorized“, a token je ispravan](#26-zabbix-not-authorized-a-token-je-ispravan)
27. [Token se ne lepi ili je pogrešno nalepljen](#27-token-se-ne-lepi-ili-je-pogrešno-nalepljen)
28. [Zabbix read-only korisnik: Deny/Allow lista, „Permissions: None“](#28-zabbix-read-only-korisnik-denyallow-lista-permissions-none)
29. [Zabbix agent: ZBX je siv ili crven](#29-zabbix-agent-zbx-je-siv-ili-crven)
30. [Zabbix → Keep: „ZABBIX_SOURCE_CIDRS is empty“](#30-zabbix--keep-zabbix_source_cidrs-is-empty)
31. [Zabbix webhook: dugme Test ne prolazi](#31-zabbix-webhook-dugme-test-ne-prolazi)

**HolmesGPT i AI**

32. [HolmesGPT kaže „0 hostova“ / Zabbix vraća prazan odgovor](#32-holmesgpt-kaže-0-hostova--zabbix-vraća-prazan-odgovor)
33. [HolmesGPT: greška 500](#33-holmesgpt-greška-500)
34. [Portal: „HolmesGPT is answering other questions“](#34-portal-holmesgpt-is-answering-other-questions)
35. [AI je veoma spor (lokalni model na CPU-u)](#35-ai-je-veoma-spor-lokalni-model-na-cpu-u)
36. [Ocene (zvezdice) se ne čuvaju](#36-ocene-zvezdice-se-ne-čuvaju)

**Hydra server i komande**

37. [Nova komanda pokreće staru proveru (npr. `hydra test links`)](#37-nova-komanda-pokreće-staru-proveru-npr-hydra-test-links)
38. [Posle `hydra update`: StackStorm „ECONNREFUSED“](#38-posle-hydra-update-stackstorm-econnrefused)
39. [StackStorm ne radi posle uvođenja lozinki (RabbitMQ, Redis, MongoDB)](#39-stackstorm-ne-radi-posle-uvođenja-lozinki-rabbitmq-redis-mongodb)
40. [Settings: prikazuje samo „General“ ili „403 Forbidden“](#40-settings-prikazuje-samo-general-ili-403-forbidden)
41. [`ip a` prikazuje stotine interfejsa](#41-ip-a-prikazuje-stotine-interfejsa)
42. [„free disk: … less than 10 GB“ — proširenje diska (vCenter)](#42-free-disk--less-than-10-gb--proširenje-diska-vcenter)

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

---

## Zabbix

### 24. Zabbix: „404 Not Found“ ili link vodi na praznu Apache stranu

**Simptom:** `hydra test zabbix` u koraku 1 prijavi HTML stranu „404 Not Found“, Zabbix
kocka u portalu je crvena, ili klik na Zabbix otvara podrazumevanu Apache stranu.

**Uzrok:** Zabbix iz paketa (Apache) je na putanji **`/zabbix`**, a upisana je adresa bez nje
(`http://10.223.9.80/api_jsonrpc.php` umesto `http://10.223.9.80/zabbix/api_jsonrpc.php`).

**Rešenje:**
```bash
hydra update
hydra test zabbix        # sam pronađe ispravnu putanju i pita „Fix the URL in Hydra? [y/N]“ → y
```
Web adresa Zabbix-a (link u portalu i email-u) izvodi se iz API adrese, pa se ispravi i ona.
Ručna provera: `curl -sS -o /dev/null -w '%{http_code}\n' http://<zabbix>/zabbix/api_jsonrpc.php`
→ **412** znači da je adresa dobra (Zabbix samo odbija prazan zahtev).

### 25. Zabbix ne odgovara: „Connection timed out“

**Simptom:** `curl: (28) Connection timed out` (a ne „Connection refused“).

**Uzrok:** firewall na Zabbix serveru (`ufw`) ne propušta Hydru. Timeout = paket nestaje;
„refused“ bi značilo da web ne radi.

**Rešenje** — na **Zabbix serveru**:
```bash
ss -tlnp | grep -E ':(80|443) '            # gde web sluša (apache2/nginx)
sudo ufw status
sudo ufw allow from <IP-HYDRA-SERVERA> to any port 80 proto tcp
```
Napomena: `uvicorn` na 8080 nije Zabbix. Za produkciju Zabbix web prebacite na `https`.

### 26. Zabbix: „Not authorized“, a token je ispravan

**Simptom:** `hydra test zabbix`, korak 2: „Token does NOT work: Invalid params. Not authorized.“,
a ispod piše „The token itself IS valid“ i „does not pass the Authorization header“.

**Uzrok:** Zabbix na Apache-u + PHP-FPM ne prosleđuje zaglavlje `Authorization` do PHP-a, pa
token „ne stigne“. Kod Zabbix-a 7.2 i novijih web je u `/usr/share/zabbix/ui` (7.0: `/usr/share/zabbix`).

**Rešenje** (sa Hydre, bez kucanja na Zabbix serveru):
```bash
hydra fix zabbix          # pita korisničko ime na Zabbix serveru (Enter = poslednje), pa lozinku (SSH, pa sudo)
```
Doda `CGIPassAuth On` u Apache konfiguraciju Zabbix-a (prepoznaje 7.0 i 7.2+; ako ne nađe blok —
`SetEnvIf Authorization …`), sačuva rezervu u `/root/zabbix-apache.conf.bak`, proveri
`apache2ctl configtest` (ako ne prođe — sam vrati staro), uradi `reload` i odmah pokrene
`hydra test zabbix`. Ista ispravka je potrebna i HolmesGPT-u.

### 27. Token se ne lepi ili je pogrešno nalepljen

**Simptom:** posle lepljenja tokena „Not authorized“, ili „Got 0 characters“.

**Uzrok:** u Ubuntu terminalu **Ctrl+V ne lepi** (ubaci nevidljiv znak); token se pri skrivenom
unosu ne vidi, pa se greška ne primeti. Zabbix token ima **tačno 64** znaka.

**Rešenje:**
- lepljenje u terminalu: **Ctrl+Shift+V** (ili desni klik → Paste);
- ili ručno, uz vidljiv token:
  ```bash
  nano /opt/hydra-aiops/secrets/zabbix_api_token     # Ctrl+Shift+V, pa Ctrl+O, Enter, Ctrl+X
  hydra restart holmes
  hydra test zabbix
  ```
- token koji je bio na slici ili u poruci zamenite novim (Users → API tokens).

### 28. Zabbix read-only korisnik: Deny/Allow lista, „Permissions: None“

Ispravna podešavanja za korisnika koga koristi Hydra (npr. `hydra-read`):

| Gde | Mora biti |
|---|---|
| User role → Access to API → **API methods** | **Allow list** (ne Deny list!) sa `*.get` — na kartici korisnika piše „Allowed methods: *.get“ |
| User role → **Access to actions** | sve isključeno (posebno *Execute scripts*, *Close problems*, *Manage API tokens*) |
| User group → **Host permissions** | grupe hostova sa pravom **Read** (inače „Permissions: None“ i 0 hostova) |
| User → Groups / Role | ta grupa i ta uloga |

Provera: `hydra test zabbix` — korak 3 „Sees N hosts“, korak 4 „Read-only: Zabbix rejects every change“.

### 29. Zabbix agent: ZBX je siv ili crven

- **Siv** = Zabbix još nije proverio agenta (sačekajte 1–2 min); **crven** = ne može do njega.
- Na nadziranoj mašini, `/etc/zabbix/zabbix_agent2.conf`:
  `Server=<zabbix>` (passive, port **10050**), `ServerActive=<zabbix>` (active, port **10051**),
  `Hostname=` **isto** kao Host name u Zabbix web-u; posle izmene `systemctl restart zabbix-agent2`.
- Template: **„Linux by Zabbix agent“** = passive (otvoren 10050 na mašini za Zabbix server),
  **„… agent active“** = active (otvoren 10051 na Zabbix serveru). Ne oba.
- Firewall: `ufw allow from <zabbix> to any port 10050 proto tcp` (na mašini) /
  `ufw allow from <mašina> to any port 10051 proto tcp` (na Zabbix serveru).
- Provera sa Zabbix servera: `timeout 3 bash -c '</dev/tcp/<mašina>/10050' && echo OK`
  i `grep <host> /var/log/zabbix/zabbix_server.log` („connection restored“ = radi).
- Poruke „not supported … not enough data“ za disk na početku su normalne.

### 30. Zabbix → Keep: „ZABBIX_SOURCE_CIDRS is empty“

**Simptom:** `hydra test links` → „Zabbix → Keep (IP filter): ZABBIX_SOURCE_CIDRS is empty“.

**Uzrok:** Traefik pušta webhook samo sa adresa u `ZABBIX_SOURCE_CIDRS`; prazno = niko (osim samog
servera). Najčešće je instalacija prekinuta pre čuvanja te vrednosti.

**Rešenje:** `hydra install` (Zabbix deo — sada sam nudi IP Zabbix servera) ili u `.env`
`ZABBIX_SOURCE_CIDRS=10.223.9.80`, pa `docker compose up -d traefik` (ili `hydra update`).
Provera: red „Zabbix → Keep (route) … only 10.223.9.80 may send“.

### 31. Zabbix webhook: dugme Test ne prolazi

Media type „Hydra Keep“ se uvozi iz portala (**Settings → Zabbix → Hydra alerts → DOWNLOAD**),
pa adresa i ključ ne mogu biti pogrešno prekucani. Ako Test ipak ne prođe, poruka kaže zašto:

| Poruka u Zabbix-u | Uzrok | Rešenje |
|---|---|---|
| `Keep returned HTTP 403` | Traefik IP filter: Zabbix server nije u `ZABBIX_SOURCE_CIDRS` | tačka 30 |
| `Keep returned HTTP 401` | ključ ne važi (npr. fajl sa druge Hydre) | ponovo preuzmite fajl sa **ove** Hydre i uvezite (Update existing) |
| `Couldn't resolve host` | Zabbix server ne zna `keep-api.<domen>` | DNS zapis ili `/etc/hosts` na Zabbix serveru |
| `SSL certificate problem` | Zabbix server ne veruje Hydra CA | `certs/ca.crt` sa Hydre u `/usr/local/share/ca-certificates/` + `update-ca-certificates` na Zabbix serveru |
| `Timeout` | firewall između Zabbix-a i Hydre (443) | mrežni tim / `ufw` na Hydri |

Fajl sadrži API ključ — posle importa ga obrišite. Isključivanje: *Alerts → Actions → Hydra AI triage → Disable*.

---

## HolmesGPT i AI

### 32. HolmesGPT kaže „0 hostova“ / Zabbix vraća prazan odgovor

**Simptom:** u chat-u ili `hydra paste` HolmesGPT tvrdi da u Zabbix-u nema hostova, a
`hydra test zabbix` vidi hostove; u koracima istrage „got back: {"status_code":200,"body":""}“.

**Uzrok:** mali model je u poziv alata sam dodao zaglavlje `Authorization: Token <token>`
(doslovno), a HolmesGPT-ov HTTP alat zaglavlja modela upisuje **preko** pravog tokena.

**Rešenje (ugrađeno):** u `config/holmes/custom_toolsets.yaml` za Zabbix i NetBox postavljen je
`extra_headers` sa pravim tokenom — primenjuje se **poslednji**, pa ga model ne može pregaziti;
modelu je rečeno i da ne šalje zaglavlja i ne koristi `jq`. Provera:
`hydra test links` → „HolmesGPT → Zabbix: N hosts, through the HolmesGPT tool (a wrong header from
the model is ignored)“.

### 33. HolmesGPT: greška 500

Najčešće pogrešna Zabbix adresa ili token (tačke 24–27). Pogledajte uzrok:
```bash
hydra errors holmes          # prikazuje i celu poslednju Python grešku
hydra test links
```

### 34. Portal: „HolmesGPT is answering other questions“

Lokalni model na CPU-u radi **jedno pitanje u isto vreme**. Portal ostala pitanja drži u redu
(„Queued: HolmesGPT is answering another question …“), a stanje se vidi u naslovu
INVESTIGATION (*HOLMESGPT BUSY · 3 min · 1 WAITING*). Stara poruka ostaje na ekranu dok se strana
ne osveži (F5). Dugo pitanje se prekida dugmetom **STOP**. Broj istovremenih pitanja:
`HOLMES_PORTAL_PARALLEL` u `.env`.

### 35. AI je veoma spor (lokalni model na CPU-u)

- Prvi korak traje ~5 min: HolmesGPT modelu šalje ~10.000 tokena uputstava i opisa alata, a CPU ih
  čita sporo. Sledeći koraci su ~1 min (uputstva ostaju u memoriji modela).
- U chat-u izaberite **MODE: FAST** za jednostavna pitanja.
- Ollama troši previše RAM-a: kontekst (`AI_MAX_CONTEXT`, CPU: 16384) × `OLLAMA_NUM_PARALLEL` (CPU: 1).
- Na GPU serverima (vLLM, veći model) isti tok traje sekunde — CPU je samo za razvoj i test.

### 36. Ocene (zvezdice) se ne čuvaju

**Simptom:** posle klika na zvezdicu piše „Not saved: ratings table or account missing“.

**Uzrok:** šema i nalog `hydra_rating` (sme samo INSERT u `hydra.ai_ratings`) još nisu primenjeni.

**Rešenje:** `hydra update` (lokalni ClickHouse — primeni se samo). **Storage server:** ponovo
pokrenite `out/clickhouse_init.sql` na njemu (idempotentno). Provera: `hydra test links` →
„Portal → ClickHouse (ratings): account hydra_rating works“. Ocene su u Superset-u u pogledu
`hydra.v_ai_ratings` (poslednja ocena po incidentu).

---

## Hydra server i komande

### 37. Nova komanda pokreće staru proveru (npr. `hydra test links`)

Ako `hydra test links` ili `hydra test zabbix` pokrene „Hydra AIOps — diagnostics … mode: proba“,
na serveru je još **stara** verzija komande `hydra`. Prvo `hydra update`, pa ponovo.

### 38. Posle `hydra update`: StackStorm „ECONNREFUSED“

`st2scheduler` / `st2workflowengine` u logu imaju `kombu.exceptions.OperationalError: [Errno 111]
ECONNREFUSED` neposredno posle restarta. To je normalno: StackStorm krene pre RabbitMQ-a, padne i
sam se podigne čim RabbitMQ proradi (10–60 s). `hydra update` čeka do 2 minuta pre nego što prijavi
servis koji ne radi. Provera: `hydra logs st2scheduler | tail -3` → „Connected to amqp://…“.
Greške iz tog trenutka nestaju iz `hydra errors` posle 30 minuta.

### 39. StackStorm ne radi posle uvođenja lozinki (RabbitMQ, Redis, MongoDB)

Od ove verzije StackStorm-ovi RabbitMQ (korisnik `hydra`, bez `guest`), Redis i MongoDB (korisnik
`st2`) imaju generisane lozinke (`secrets/st2_*_password`), a `runtime/stackstorm/st2.docker.conf`
ih sadrži. Prvo pokretanje posle `hydra update`: RabbitMQ kreće sa praznim redom poruka, a MongoDB
jednom kratko pokrene „init“ (u logu `[hydra] MongoDB: creating/updating user st2`).

Ako StackStorm i posle 2–3 minuta ne radi:
```bash
hydra logs st2-mongo | tail -20          # "created" / "updated", pa normalan start
hydra logs st2scheduler | tail -5        # Authentication failed / ACCESS_REFUSED?
hydra update                             # ponovo upiše runtime/stackstorm/st2.docker.conf
```
`ACCESS_REFUSED` (RabbitMQ) ili `Authentication failed` (Mongo) znače da kontejner koristi staru
konfiguraciju — `hydra update` je ponovo napravi i restartuje StackStorm.

### 40. Settings: prikazuje samo „General“ ili „403 Forbidden“

- **Samo „General“:** pregledač ima staru verziju strane — **Ctrl+F5**; ako ostane, `hydra restart portal`.
- **403 Forbidden:** Settings (i preuzimanje media type-a sa API ključem) smeju samo **administratori**
  (grupa `LDAP_ADMINS_GROUP`, lokalni admin je u njoj). Ostali korisnici vide kontrolnu tablu.

### 41. `ip a` prikazuje stotine interfejsa

Normalno. To su Docker `veth` interfejsi (po jedan za svaku mrežu svakog kontejnera) i njihove
IPv6 link-local adrese (`fe80::…`); redni broj (npr. `392:`) samo raste posle restarta. Pregledno:
```bash
ip -br a | grep -v veth                                   # pravi interfejsi i bridge-ovi
ip -br link | grep -c veth                                # broj veth-ova …
docker ps -q | xargs docker inspect -f '{{len .NetworkSettings.Networks}}' | paste -sd+ | bc   # … mora biti isti
```

### 42. „free disk: … less than 10 GB“ — proširenje diska (vCenter)

**Simptom:** `hydra diag` → `x free disk: 9 GB (less than 10 GB)`. Docker slike, ClickHouse logovi i
model brzo pune disk.

**Rešenje:**
1. vCenter → VM → *Edit Settings* → Hard disk 1: povećajte (npr. 100 → 200 GB). VM ne sme imati snapshot.
2. Na Hydri (radi bez gašenja): ponovo pročitati disk, proširiti particiju, LVM i fajl sistem:
   ```bash
   echo 1 | sudo tee /sys/class/block/sda/device/rescan
   sudo growpart /dev/sda 3                                  # broj particije sa LVM-om (lsblk)
   sudo pvresize /dev/sda3
   sudo lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv    # -r proširi i ext4
   df -h /
   ```
   Napomena: Ubuntu instalacija podrazumevano daje LVM-u samo deo diska — `lvextend … +100%FREE`
   uzme i taj ostatak.

