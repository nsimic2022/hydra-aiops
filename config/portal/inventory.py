"""Hydra AIOps — inventory (a pipeline stage between the alert and the AI).

Imports an RVTools export (vCenter: VMs, ESXi hosts, datastores) or any Excel/CSV list of
devices (name, IP, role, site, rack …), keeps an in-memory index and builds the short
"Inventory" block that the portal adds to every AI question.

Standard library only (the Hydra server is air-gapped): an .xlsx file is a zip of XML.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Any, Iterator

MAX_UNCOMPRESSED = 600 * 1024 * 1024   # zip bomb protection (sum of the parts we read)
MAX_ROWS = 300_000                     # per sheet
FIELDS = ("kind", "name", "dns", "ips", "macs", "os", "power", "esxi_host", "cluster", "datacenter",
          "datastores", "role", "site", "rack", "vendor", "model", "serial", "version", "cpu",
          "memory_mib", "capacity_mib", "free_mib", "tools", "snapshots", "oldest_snapshot", "notes", "vcenter")
INT_FIELDS = ("cpu", "memory_mib", "capacity_mib", "free_mib", "snapshots")
LIST_FIELDS = ("ips", "macs", "datastores")


class InventoryError(ValueError):
    """A file Hydra cannot use; the message is shown to the user."""


def _norm(s: str) -> str:
    """Header name for matching: lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9#]", "", str(s).lower())


def _local(tag: str) -> str:
    """XML tag without its namespace."""
    return tag.rsplit("}", 1)[-1]


# -----------------------------------------------------------------------------
# .xlsx reader (zip + XML), only the sheets that are needed
# -----------------------------------------------------------------------------
def _xml_open(zf: zipfile.ZipFile, name: str):
    """Opens an XML file inside the .xlsx; refuses DOCTYPE / ENTITY (no entity attacks)."""
    fh = zf.open(name)
    head = fh.peek(4096)[:4096] if hasattr(fh, "peek") else b""
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise InventoryError("the Excel file contains a DOCTYPE/ENTITY declaration — refused")
    return fh


def _cell_index(ref: str) -> int:
    """Excel cell reference → column index (B7 → 1)."""
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return max(0, n - 1)


class Xlsx:
    """A minimal .xlsx reader (zip + XML, standard library only): sheet names and rows, streamed, with size limits."""
    def __init__(self, data: bytes) -> None:
        try:
            self.zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise InventoryError("not a valid .xlsx file (save it as Excel Workbook .xlsx or CSV)") from exc
        names = set(self.zf.namelist())
        if "xl/workbook.xml" not in names:
            raise InventoryError("not an Excel workbook (xl/workbook.xml missing); old .xls is not supported — save as .xlsx")
        total = sum(i.file_size for i in self.zf.infolist() if i.filename.startswith("xl/"))
        if total > MAX_UNCOMPRESSED:
            raise InventoryError("the Excel file is too large when unpacked")
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for el in ET.parse(_xml_open(self.zf, "xl/_rels/workbook.xml.rels")).getroot():
                target = el.get("Target", "")
                target = target.lstrip("/") if target.startswith("/") else "xl/" + target
                rels[el.get("Id", "")] = target
        self.sheets: dict[str, str] = {}
        for el in ET.parse(_xml_open(self.zf, "xl/workbook.xml")).getroot().iter():
            if _local(el.tag) == "sheet":
                rid = next((v for k, v in el.attrib.items() if _local(k) == "id"), "")
                path = rels.get(rid) or f"xl/worksheets/sheet{el.get('sheetId', '')}.xml"
                if path in names:
                    self.sheets[el.get("name", "")] = path
        self.shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for _ev, el in ET.iterparse(_xml_open(self.zf, "xl/sharedStrings.xml")):
                if _local(el.tag) == "si":
                    self.shared.append("".join(t.text or "" for t in el.iter() if _local(t.tag) == "t"))
                    el.clear()

    def names(self) -> list[str]:
        """Sheet names of the workbook."""
        return list(self.sheets)

    def rows(self, sheet: str) -> Iterator[list[str]]:
        """Rows of one sheet as lists of text, read row by row (shared strings resolved)."""
        path = self.sheets[sheet]
        count = 0
        for _ev, el in ET.iterparse(_xml_open(self.zf, path)):
            if _local(el.tag) != "row":
                continue
            out: list[str] = []
            for c in el:
                if _local(c.tag) != "c":
                    continue
                idx = _cell_index(c.get("r", "")) if c.get("r") else len(out)
                t = c.get("t", "")
                val = ""
                if t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter() if _local(x.tag) == "t")
                else:
                    v = next((x.text for x in c if _local(x.tag) == "v"), None) or ""
                    if t == "s":
                        try:
                            val = self.shared[int(v)]
                        except (ValueError, IndexError):
                            val = ""
                    elif t == "b":
                        val = "TRUE" if v == "1" else "FALSE"
                    else:
                        val = v[:-2] if v.endswith(".0") else v
                while len(out) < idx:
                    out.append("")
                out.append(val.strip())
            el.clear()
            count += 1
            if count > MAX_ROWS:
                raise InventoryError(f"sheet {sheet} has more than {MAX_ROWS} rows")
            yield out


def _csv_rows(data: bytes) -> list[list[str]]:
    """Rows of a CSV file; the encoding (UTF-8, cp1250, Latin-1) and the separator are detected."""
    for enc in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:20000]
    try:
        delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        delim = ";" if sample.count(";") > sample.count(",") else ","
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    if len(rows) > MAX_ROWS:
        raise InventoryError(f"the CSV file has more than {MAX_ROWS} rows")
    return rows


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
class Table:
    """Rows of one sheet with columns found by (normalized) header names."""

    def __init__(self, rows: Any, header_row: int = 0) -> None:
        it = iter(rows)                      # an iterator: big RVTools sheets are read row by row, once
        for _ in range(header_row):
            next(it, None)
        self.head = [_norm(h) for h in next(it, [])]
        self.rows = it

    def col(self, *names: str) -> int:
        """Index of the first column whose header is one of these names (-1 = none)."""
        for n in names:
            if n in self.head:
                return self.head.index(n)
        return -1


def _get(row: list[str], i: int) -> str:
    """One cell of a row as stripped text ('' when the column is missing)."""
    return row[i].strip() if 0 <= i < len(row) else ""


def _int(s: str) -> int:
    """A number from a cell ('1,024 MB' → 1024); 0 when there is none."""
    try:
        return max(0, int(float(str(s).replace(",", "").replace(" ", "") or 0)))
    except ValueError:
        return 0


def _split_list(s: str) -> list[str]:
    """'a, b; c' → ['a', 'b', 'c']."""
    return [x for x in re.split(r"[,;\s]+", s or "") if x]


def _ipv4s(s: str) -> list[str]:
    """Only the IPv4 addresses of a list."""
    return [x for x in _split_list(s) if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", x)]


def _date(s: str) -> str:
    """A date from a cell (Excel serial number or a common text format) as YYYY-MM-DD."""
    s = (s or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"\d+(\.\d+)?", s) and 20000 < float(s) < 80000:      # Excel serial date
        return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(s))).strftime("%Y-%m-%d")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S",
                "%m/%d/%Y %H:%M", "%m/%d/%Y", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s.rstrip("."), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    return "-".join(m.groups()) if m else ""


def _empty(kind: str) -> dict[str, Any]:
    """An empty inventory record of one kind."""
    rec: dict[str, Any] = {f: "" for f in FIELDS}
    for f in INT_FIELDS:
        rec[f] = 0
    for f in LIST_FIELDS:
        rec[f] = []
    rec["kind"] = kind
    return rec


# -----------------------------------------------------------------------------
# RVTools — the Excel export of the equipment Zabbix monitors; with CSV lists it is Hydra's own
# inventory of all equipment (like NetBox, when NetBox is not reachable). Sheets read:
# vInfo (VMs, required), vNetwork (IPs/MACs), vSnapshot, vTools, vHost (ESXi), vDatastore.
# -----------------------------------------------------------------------------
def _parse_rvtools(x: Xlsx, sheets: dict[str, str], filename: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """RVTools export → VMs, ESXi hosts and datastores with IPs, snapshots, VMware Tools, where they run."""
    warn: list[str] = []

    def table(name: str) -> Table | None:
        real = sheets.get(name.lower())
        if not real:
            if name != "vInfo":
                warn.append(f"sheet {name} is missing (export with \"Export all\" for full data)")
            return None
        return Table(x.rows(real))

    vi = table("vInfo")
    if vi is None:   # parse() sends only exports with a vInfo sheet here; checked anyway (not an assert: python -O drops those)
        raise InventoryError("the vInfo sheet is missing — is this an RVTools export?")
    c = {k: vi.col(*v) for k, v in {
        "vm": ("vm",), "power": ("powerstate",), "template": ("template",), "dns": ("dnsname",),
        "ip": ("primaryipaddress", "ipaddress"),
        "os": ("osaccordingtothevmwaretools", "osaccordingtotheconfigurationfile", "os", "guestos"),
        "os2": ("osaccordingtotheconfigurationfile",), "notes": ("annotation", "annotations"),
        "dc": ("datacenter",), "cluster": ("cluster",), "host": ("host",), "path": ("path",),
        "cpu": ("cpus",), "mem": ("memory",), "vc": ("visdkserver",)}.items()}
    if c["vm"] < 0:
        raise InventoryError("vInfo sheet has no VM column — is this an RVTools export?")
    vms: dict[str, dict[str, Any]] = {}
    vcenters: set[str] = set()
    for r in vi.rows:
        name = _get(r, c["vm"])
        if not name or _get(r, c["template"]).lower() == "true":
            continue
        rec = _empty("vm")
        rec.update(name=name, dns=_get(r, c["dns"]), os=_get(r, c["os"]) or _get(r, c["os2"]),
                   power={"poweredon": "on", "poweredoff": "off", "suspended": "suspended"}.get(
                       _norm(_get(r, c["power"])), _get(r, c["power"])),
                   esxi_host=_get(r, c["host"]), cluster=_get(r, c["cluster"]), datacenter=_get(r, c["dc"]),
                   notes=_get(r, c["notes"])[:500], cpu=_int(_get(r, c["cpu"])), memory_mib=_int(_get(r, c["mem"])),
                   vcenter=_get(r, c["vc"]))
        rec["ips"] = _ipv4s(_get(r, c["ip"]))
        rec["datastores"] = re.findall(r"\[([^\]]+)\]", _get(r, c["path"]))[:1]
        if rec["vcenter"]:
            vcenters.add(rec["vcenter"])
        vms[name.lower()] = rec

    vn = table("vNetwork")
    if vn:
        cv, cip, cmac = vn.col("vm"), vn.col("ipv4address", "ipaddress"), vn.col("macaddress")
        for r in vn.rows:
            rec = vms.get(_get(r, cv).lower())
            if rec is None:
                continue
            for ip in _ipv4s(_get(r, cip)):
                if ip not in rec["ips"]:
                    rec["ips"].append(ip)
            mac = _get(r, cmac).lower()
            if mac and mac not in rec["macs"]:
                rec["macs"].append(mac)
    vs = table("vSnapshot")
    if vs:
        cv, cd = vs.col("vm"), vs.col("datetime", "date")
        for r in vs.rows:
            rec = vms.get(_get(r, cv).lower())
            if rec is None:
                continue
            rec["snapshots"] += 1
            d = _date(_get(r, cd))
            if d and (not rec["oldest_snapshot"] or d < rec["oldest_snapshot"]):
                rec["oldest_snapshot"] = d
    vt = table("vTools")
    if vt:
        cv, ct = vt.col("vm"), vt.col("tools")
        for r in vt.rows:
            rec = vms.get(_get(r, cv).lower())
            if rec is not None:
                rec["tools"] = _get(r, ct)

    out = list(vms.values())
    vh = table("vHost")
    if vh:
        cc = {k: vh.col(*v) for k, v in {
            "host": ("host",), "dc": ("datacenter",), "cluster": ("cluster",), "vendor": ("vendor",),
            "model": ("model",), "serial": ("serialnumber", "servicetag"), "ver": ("esxversion",),
            "cpu": ("#cores", "#cpu"), "mem": ("#memory",), "vc": ("visdkserver",)}.items()}
        for r in vh.rows:
            name = _get(r, cc["host"])
            if not name:
                continue
            rec = _empty("esxi")
            rec.update(name=name, datacenter=_get(r, cc["dc"]), cluster=_get(r, cc["cluster"]),
                       vendor=_get(r, cc["vendor"]), model=_get(r, cc["model"]), serial=_get(r, cc["serial"]),
                       version=_get(r, cc["ver"])[:120], cpu=_int(_get(r, cc["cpu"])),
                       memory_mib=_int(_get(r, cc["mem"])), vcenter=_get(r, cc["vc"]))
            rec["ips"] = _ipv4s(name)
            out.append(rec)
    vd = table("vDatastore")
    if vd:
        cc = {k: vd.col(*v) for k, v in {
            "name": ("name",), "cap": ("capacitymib", "capacitymb"), "free": ("freemib", "freemb"),
            "type": ("type",), "vc": ("visdkserver",), "hosts": ("hosts",)}.items()}
        for r in vd.rows:
            name = _get(r, cc["name"])
            if not name:
                continue
            rec = _empty("datastore")
            rec.update(name=name, capacity_mib=_int(_get(r, cc["cap"])), free_mib=_int(_get(r, cc["free"])),
                       version=_get(r, cc["type"]), vcenter=_get(r, cc["vc"]), notes=_get(r, cc["hosts"])[:500])
            out.append(rec)
    scope = "rvtools:" + (",".join(sorted(vcenters)) if vcenters else _stem(filename))
    return scope[:200], out, warn


# -----------------------------------------------------------------------------
# Any device list (Excel or CSV)
# -----------------------------------------------------------------------------
DEVICE_COLS: dict[str, tuple[str, ...]] = {
    "name": ("name", "hostname", "host", "device", "devicename", "ime", "uredjaj", "server", "servername", "naziv"),
    "ip": ("ip", "ipaddress", "ipadresa", "managementip", "mgmtip", "primaryip", "ipv4", "address"),
    "role": ("role", "devicerole", "type", "devicetype", "uloga", "tip", "function", "namena"),
    "site": ("site", "location", "lokacija", "datacenter", "dc", "room", "sala"),
    "rack": ("rack", "orman", "rek", "position"),
    "vendor": ("vendor", "manufacturer", "proizvodjac", "make"),
    "model": ("model", "devicemodel"),
    "serial": ("serial", "serialnumber", "sn", "servicetag", "serijskibroj"),
    "os": ("os", "platform", "firmware", "version", "software", "verzija"),
    "notes": ("notes", "note", "description", "comment", "napomena", "opis", "owner", "vlasnik"),
}


def _header_row(rows: list[list[str]]) -> int:
    """Which of the first rows is the header (the one with a device-name column)."""
    for i, r in enumerate(rows[:10]):
        normed = {_norm(c) for c in r}
        if normed & set(DEVICE_COLS["name"]):
            return i
    raise InventoryError("no column with device names found — the first row needs a header such as "
                         "name, ip, role, site, rack, vendor, model, serial, os, notes (download the template)")


def _parse_devices(rows: list[list[str]], filename: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Any device list (Excel or CSV with a header row) → device records."""
    t = Table(rows, _header_row(rows))
    cols = {k: t.col(*v) for k, v in DEVICE_COLS.items()}
    out = []
    seen: set[str] = set()
    for r in t.rows:
        name = _get(r, cols["name"])
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        rec = _empty("device")
        for k in ("role", "site", "rack", "vendor", "model", "serial", "os"):
            rec[k] = _get(r, cols[k])[:200]
        rec.update(name=name[:255], notes=_get(r, cols["notes"])[:500], ips=_ipv4s(_get(r, cols["ip"])))
        out.append(rec)
    warn = [f"column \"{k}\" not found" for k in ("ip", "role") if cols[k] < 0]
    return "devices:" + _stem(filename), out, warn


def _stem(filename: str) -> str:
    """File name without folder and extension (part of the import scope)."""
    base = re.split(r"[\\/]", filename or "list")[-1]
    return (re.sub(r"\.(xlsx|xlsm|csv|txt)$", "", base, flags=re.I) or "list").lower()[:120]


def parse(data: bytes, filename: str) -> dict[str, Any]:
    """→ {scope, source, records, warnings}. Raises InventoryError with a readable message."""
    if not data:
        raise InventoryError("the file is empty")
    if data[:2] == b"PK":
        x = Xlsx(data)
        sheets = {n.lower(): n for n in x.names()}
        if "vinfo" in sheets:
            scope, recs, warn = _parse_rvtools(x, sheets, filename)
            source = "rvtools"
        else:
            rows: list[list[str]] = []
            for name in x.names():
                rows = list(x.rows(name))
                try:
                    _header_row(rows)
                    break
                except InventoryError:
                    continue
            scope, recs, warn = _parse_devices(rows, filename)
            source = "sheet"
    elif data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise InventoryError("old Excel .xls format — open it in Excel and save as .xlsx (or CSV)")
    else:
        scope, recs, warn = _parse_devices(_csv_rows(data), filename)
        source = "sheet"
    if not recs:
        raise InventoryError("no rows found in the file")
    return {"scope": scope, "source": source, "records": recs, "warnings": warn}


TEMPLATE_CSV = ("name,ip,role,site,rack,vendor,model,serial,os,notes\n"
                "sw-core-01,10.0.0.1,core switch,DC1 room A,R12,Cisco,Nexus 9336C,FDO12345,NX-OS 10.3,uplinks to all access switches\n"
                "ups-a1,10.0.9.11,UPS,DC1 room A,R01,APC,Smart-UPS SRT 10k,AS1234,,feeds racks R01-R10\n")


# -----------------------------------------------------------------------------
# Index and the "Inventory" block for the AI question
# -----------------------------------------------------------------------------
KIND_ORDER = {"vm": 0, "esxi": 1, "device": 2, "datastore": 3}


def _short(name: str) -> str:
    """Host name without the domain (an IP stays as it is), for matching."""
    n = name.lower().strip()
    return n if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", n) else n.split(".")[0]


class Index:
    """The inventory in memory: find a host by name or IP, the card line and the AI context."""
    def __init__(self, records: list[dict[str, Any]], imports: list[dict[str, Any]]) -> None:
        self.records = records
        self.imports = imports
        self.keys: dict[str, list[dict[str, Any]]] = {}
        self.vms_on: dict[str, list[dict[str, Any]]] = {}
        self.datastores: dict[str, dict[str, Any]] = {}
        for r in records:
            keys = {r["name"].lower(), _short(r["name"])}
            if r.get("dns"):
                keys |= {r["dns"].lower(), _short(r["dns"])}
            keys |= set(r.get("ips") or [])
            for k in keys:
                if k:
                    self.keys.setdefault(k, []).append(r)
            if r["kind"] == "vm" and r.get("esxi_host"):
                self.vms_on.setdefault(_short(r["esxi_host"]), []).append(r)
            if r["kind"] == "datastore":
                self.datastores[r["name"].lower()] = r

    def counts(self) -> dict[str, int]:
        """How many VMs, ESXi hosts, datastores and devices are loaded."""
        out = {"vm": 0, "esxi": 0, "datastore": 0, "device": 0}
        for r in self.records:
            out[r["kind"]] = out.get(r["kind"], 0) + 1
        return out

    def find(self, host: str = "", ip: str = "") -> dict[str, Any] | None:
        """The record of a host, by name (with or without domain) or by IP."""
        for k in (host.lower().strip(), _short(host) if host else "", ip.strip()):
            hits = self.keys.get(k) if k else None
            if hits:
                return sorted(hits, key=lambda r: KIND_ORDER.get(r["kind"], 9))[0]
        return None

    def _ds_text(self, name: str) -> str:
        """A datastore with its free space, for the AI context."""
        d = self.datastores.get(name.lower())
        if not d or not d.get("capacity_mib"):
            return name
        used = 100 - round(d["free_mib"] * 100 / d["capacity_mib"])
        return f"{name} {used}% used ({d['free_mib'] // 1024} GiB free of {d['capacity_mib'] // 1024} GiB)"

    def card_line(self, host: str, ip: str = "") -> str:
        """One short line for the incident card: what the host is and where it runs."""
        r = self.find(host, ip)
        if r is None:
            return ""
        if r["kind"] == "vm":
            parts = [f"VM on {_short(r['esxi_host']) or '?'}", r.get("cluster", "")]
            if r.get("datastores"):
                d = self.datastores.get(r["datastores"][0].lower())
                pct = f" {100 - round(d['free_mib'] * 100 / d['capacity_mib'])}%" if d and d.get("capacity_mib") else ""
                parts.append(r["datastores"][0] + pct)
            if r.get("power") and r["power"] != "on":
                parts.append(f"power {r['power']}")
            return " · ".join(p for p in parts if p)
        if r["kind"] == "esxi":
            return f"ESXi host · {r.get('cluster') or '?'} · {len(self.vms_on.get(_short(r['name']), []))} VMs"
        if r["kind"] == "device":
            return " · ".join(p for p in (r.get("role"), " ".join(x for x in (r.get("site"), r.get("rack")) if x),
                                          " ".join(x for x in (r.get("vendor"), r.get("model")) if x)) if p)
        return "datastore"

    def context(self, host: str, ip: str = "", open_hosts: set[str] | None = None, max_age_days: int = 14) -> str:
        """Markdown block added to the AI question. Short: the local model reads every word."""
        if not self.records:
            return ""
        r = self.find(host, ip)
        open_short = {_short(h) for h in (open_hosts or set()) if h} - {_short(host)} if host else set()
        if r is None:
            return (f"## Inventory\n- {host or ip} is not in the imported inventory "
                    f"({len(self.records)} records: RVTools / device lists).")
        imp = next((i for i in self.imports if i.get("scope") == r.get("scope")), {})
        age = imp.get("age_days")
        head = f"## Inventory ({imp.get('source') or 'import'}"
        if age is not None:
            head += f", imported {age} d ago" + (" — may be OUTDATED, verify" if age > max_age_days else "")
        lines = [head + ")"]
        if r["kind"] == "vm":
            spec = ", ".join(x for x in (f"power {r['power']}" if r.get("power") else "", r.get("os"),
                                         f"{r['cpu']} vCPU" if r.get("cpu") else "",
                                         f"{r['memory_mib'] // 1024} GiB RAM" if r.get("memory_mib") else "") if x)
            lines.append(f"- {r['name']}: VMware VM ({spec})")
            where = ", ".join(x for x in (f"cluster {r['cluster']}" if r.get("cluster") else "",
                                          f"datacenter {r['datacenter']}" if r.get("datacenter") else "",
                                          f"vCenter {r['vcenter']}" if r.get("vcenter") else "") if x)
            lines.append(f"- Runs on ESXi host {r.get('esxi_host') or '?'}" + (f" ({where})" if where else ""))
            for ds in r.get("datastores") or []:
                lines.append(f"- Datastore {self._ds_text(ds)}")
            if r.get("snapshots"):
                lines.append(f"- Snapshots: {r['snapshots']}" + (f", oldest {r['oldest_snapshot']}" if r.get("oldest_snapshot") else ""))
            if r.get("tools") and _norm(r["tools"]) not in ("toolsok", "ok"):
                lines.append(f"- VMware Tools: {r['tools']}")
            if r.get("ips"):
                lines.append(f"- IPs: {', '.join(r['ips'][:6])}")
            if r.get("notes"):
                lines.append(f"- Notes: {r['notes'][:200]}")
            mates = [v["name"] for v in self.vms_on.get(_short(r.get("esxi_host", "")), []) if v is not r]
            if mates:
                hit = sorted({m for m in mates if _short(m) in open_short})
                lines.append(f"- Same ESXi host: {len(mates)} other VM{'' if len(mates) == 1 else 's'}" +
                             (f"; with an open alert now: {', '.join(hit[:10])}" if hit else "; none has an open alert"))
            lines.append("- Suggested skills: vmware" + (", cross_correlation" if mates and open_short & {_short(m) for m in mates} else ""))
        elif r["kind"] == "esxi":
            vms = self.vms_on.get(_short(r["name"]), [])
            lines.append(f"- {r['name']}: ESXi host, cluster {r.get('cluster') or '?'}, "
                         f"{' '.join(x for x in (r.get('vendor'), r.get('model')) if x)}, {r.get('version') or ''}".rstrip(", "))
            if r.get("serial"):
                lines.append(f"- Serial: {r['serial']}")
            hit = sorted({v["name"] for v in vms if _short(v["name"]) in open_short})
            lines.append(f"- Runs {len(vms)} VMs" + (f"; with an open alert now: {', '.join(hit[:10])}" if hit else ""))
            lines.append("- Suggested skills: vmware, hardware_oob" + (", cross_correlation" if hit else ""))
        else:
            info = ", ".join(f"{k} {r[k]}" for k in ("role", "site", "rack", "vendor", "model", "serial", "os") if r.get(k))
            lines.append(f"- {r['name']}: {info or 'device'}")
            if r.get("ips"):
                lines.append(f"- IPs: {', '.join(r['ips'][:6])}")
            if r.get("notes"):
                lines.append(f"- Notes: {r['notes'][:200]}")
        lines.append("More: SQL on hydra.inventory (latest import per scope) — e.g. other VMs on the same host or datastore.")
        return "\n".join(lines)
