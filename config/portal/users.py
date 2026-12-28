"""Hydra portal — users: Local accounts (Settings → Users) in Authelia's users.yml: list, add with a one-time password, reset,
disable, delete, roles, your own password. Only the part below the marker is written; every value is quoted."""
from __future__ import annotations

import hmac
import hashlib
import re
import secrets
import threading
import time
from typing import Any

from core import (
    DOMAIN,
    ENV,
)


# -----------------------------------------------------------------------------
# Local accounts (Settings → Users, super admins). Only when Active Directory is not connected:
# the Authelia file users.yml. The installation admin (above the marker line) is written by
# install.sh; the users below the marker are managed here. Passwords: SHA-512 crypt hashes only.
# -----------------------------------------------------------------------------
USERS_FILE = ENV("HYDRA_USERS_FILE", "/hydra/authelia/users.yml")
USERS_MARKER = "# --- USERS ADDED IN THE PORTAL"
_USERS_LOCK = threading.Lock()
_B64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
USER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")


def sha512_crypt(password: str, salt: str | None = None, rounds: int = 5000) -> str:
    """SHA-512 crypt ($6$) — the same as `openssl passwd -6` (install.sh) and Authelia "sha2crypt"."""
    pw = password.encode("utf-8")
    salt = (salt or "".join(secrets.choice(_B64) for _ in range(16)))[:16]
    sb_ = salt.encode("ascii")
    b = hashlib.sha512(pw + sb_ + pw).digest()
    a = hashlib.sha512(pw + sb_)
    a.update((b * (len(pw) // 64 + 1))[:len(pw)])
    n = len(pw)
    while n:
        a.update(b if n & 1 else pw)
        n >>= 1
    ad = a.digest()
    p = (hashlib.sha512(pw * len(pw)).digest() * (len(pw) // 64 + 1))[:len(pw)]
    sx = (hashlib.sha512(sb_ * (16 + ad[0])).digest() * (len(sb_) // 64 + 1))[:len(sb_)]
    c = ad
    for i in range(rounds):
        h = hashlib.sha512()
        h.update(p if i & 1 else c)
        if i % 3:
            h.update(sx)
        if i % 7:
            h.update(p)
        h.update(c if i & 1 else p)
        c = h.digest()
    order = [(0, 21, 42), (22, 43, 1), (44, 2, 23), (3, 24, 45), (25, 46, 4), (47, 5, 26), (6, 27, 48),
             (28, 49, 7), (50, 8, 29), (9, 30, 51), (31, 52, 10), (53, 11, 32), (12, 33, 54), (34, 55, 13),
             (56, 14, 35), (15, 36, 57), (37, 58, 16), (59, 17, 38), (18, 39, 60), (40, 61, 19), (62, 20, 41)]
    out = []
    for x, y, z in order:
        v = (c[x] << 16) | (c[y] << 8) | c[z]
        for _ in range(4):
            out.append(_B64[v & 63])
            v >>= 6
    v = c[63]
    for _ in range(2):
        out.append(_B64[v & 63])
        v >>= 6
    prefix = "$6$" if rounds == 5000 else f"$6$rounds={rounds}$"
    return f"{prefix}{salt}${''.join(out)}"


def sha512_check(password: str, hashed: str) -> bool:
    """Does the password match its SHA-512 crypt hash (as Authelia stores it)? Constant-time compare."""
    parts = hashed.split("$")
    if len(parts) < 4 or parts[1] != "6":
        return False
    rounds, salt = 5000, parts[2]
    if salt.startswith("rounds="):
        rounds, salt = int(salt[7:]), parts[3]
    return hmac.compare_digest(sha512_crypt(password, salt, rounds), hashed)


def _q(v: str) -> str:
    """A YAML single-quoted value (' doubled), so a typed name can never become YAML structure."""
    return "'" + str(v).replace("'", "''") + "'"


def _unq(v: str) -> str:
    """Reads a quoted YAML value back."""
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1]
    return v


def _parse_users(text: str) -> dict[str, dict[str, Any]]:
    """The users.yml that install.sh and this portal write (a fixed, simple shape)."""
    users: dict[str, dict[str, Any]] = {}
    cur: dict[str, Any] | None = None
    in_groups = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        ind = len(line) - len(line.lstrip(" "))
        body = line.strip()
        if ind == 2 and body.endswith(":"):
            cur = users.setdefault(body[:-1].strip(), {"groups": [], "disabled": False})
            in_groups = False
        elif cur is not None and ind == 4 and ":" in body:
            k, v = body.split(":", 1)
            in_groups = k.strip() == "groups"
            if not in_groups:
                cur[k.strip()] = _unq(v)
        elif cur is not None and in_groups and body.startswith("- "):
            cur["groups"].append(_unq(body[2:]))
    for u in users.values():
        u["disabled"] = str(u.get("disabled", "false")).lower() == "true"
    return users


def _user_block(name: str, u: dict[str, Any]) -> str:
    """One user as users.yml lines (every value quoted)."""
    lines = [f"  {name}:", f"    disabled: {'true' if u.get('disabled') else 'false'}",
             f"    displayname: {_q(u.get('displayname') or name)}", f"    password: {_q(u['password'])}",
             f"    email: {_q(u.get('email') or '')}", "    groups:"]
    lines += [f"      - {_q(g)}" for g in u.get("groups") or []]
    return "\n".join(lines) + "\n"


def users_local() -> bool:
    """Local accounts mode (no Active Directory connected)?"""
    return not ENV("LDAP_URL", "")


def _read_users() -> tuple[str, dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """(text above the marker incl. the marker, built-in users, portal users)."""
    with open(USERS_FILE, encoding="utf-8") as fh:
        text = fh.read()
    pos = text.find(USERS_MARKER)
    if pos < 0:
        raise RuntimeError("users.yml has no portal section yet — run hydra update once")
    end = text.find("\n", pos)
    head = text[: end + 1 if end >= 0 else len(text)]
    return head, _parse_users(text[:pos]), _parse_users("users:\n" + text[len(head):])


def _write_users(head: str, portal: dict[str, dict[str, Any]]) -> None:
    """Writes users.yml in place (Authelia watches that file): the part above the marker unchanged, then the portal users."""
    body = "".join(_user_block(n, u) for n, u in sorted(portal.items()))
    with open(USERS_FILE, "w", encoding="utf-8") as fh:   # in place: the same file Authelia watches
        fh.write(head + body)


def _role_groups(role: str) -> list[str]:
    """The groups of a role: super admin = all three, admin = admins + users, user = users."""
    users = ENV("LDAP_USERS_GROUP", "") or "Hydra-Users"
    admins = ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins"
    supers = ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins"
    return {"superadmin": [supers, admins, users], "admin": [admins, users]}.get(role, [users])


def _role_of(groups: list[str]) -> str:
    """The role of a user from its groups."""
    g = [x.lower() for x in groups]
    if (ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins").lower() in g:
        return "superadmin"
    if (ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins").lower() in g:
        return "admin"
    return "user"


def users_list(me: str = "") -> dict[str, Any]:
    """Settings → Users: built-in and portal accounts with role and state; in AD mode the groups only."""
    info: dict[str, Any] = {"mode": "local" if users_local() else "ad",
                            "groups": {"superadmin": ENV("HYDRA_SUPERADMINS_GROUP", "") or "Hydra-SuperAdmins",
                                       "admin": ENV("LDAP_ADMINS_GROUP", "") or "Hydra-Admins",
                                       "user": ENV("LDAP_USERS_GROUP", "") or "Hydra-Users"}}
    if not users_local():
        info["users"] = []
        return info
    with _USERS_LOCK:
        _head, builtin, portal = _read_users()
    rows = [{"username": n, "displayname": u.get("displayname", ""), "email": u.get("email", ""),
             "role": _role_of(u["groups"]), "disabled": u["disabled"], "builtin": True} for n, u in builtin.items()]
    rows += [{"username": n, "displayname": u.get("displayname", ""), "email": u.get("email", ""),
              "role": _role_of(u["groups"]), "disabled": u["disabled"], "builtin": False} for n, u in sorted(portal.items())]
    info["users"] = rows
    info["me"] = me
    return info


def users_action(body: dict[str, Any], who: str) -> tuple[int, dict[str, Any]]:
    """Settings → Users actions: add (one-time password), reset, disable / enable, delete, role (checked input)."""
    if not users_local():
        return 409, {"error": "Active Directory is connected — users are managed in AD (groups shown here)"}
    action = str(body.get("action") or "")
    name = str(body.get("username") or "").strip().lower()
    if not USER_RE.match(name):
        return 400, {"error": "username: 2–32 characters, lowercase letters, digits, . _ -"}
    with _USERS_LOCK:
        try:
            head, builtin, portal = _read_users()
        except (OSError, RuntimeError) as exc:
            return 503, {"error": f"cannot read the users file: {exc}"}
        if name in builtin:
            return 409, {"error": "the installation admin is changed only with install.sh (option 4)"}
        res: dict[str, Any] = {"ok": True}
        if action == "add":
            if name in portal:
                return 409, {"error": f"user {name} already exists"}
            role = str(body.get("role") or "admin")
            if role not in ("superadmin", "admin", "user"):
                return 400, {"error": "role: superadmin, admin or user"}
            email = str(body.get("email") or "").strip() or f"{name}@{DOMAIN}"
            if not re.match(r"^[^@\s']+@[^@\s']+$", email):
                return 400, {"error": "email is not valid"}
            pw = secrets.token_urlsafe(12)
            portal[name] = {"disabled": False, "displayname": str(body.get("displayname") or name).strip()[:64].replace("\n", " "),
                            "password": sha512_crypt(pw), "email": email, "groups": _role_groups(role)}
            res.update(msg=f"user {name} added ({role})", password=pw)
        elif name not in portal:
            return 404, {"error": f"user {name} not found"}
        elif action == "reset":
            pw = secrets.token_urlsafe(12)
            portal[name]["password"] = sha512_crypt(pw)
            res.update(msg=f"new password for {name}", password=pw)
        elif action in ("disable", "enable"):
            portal[name]["disabled"] = action == "disable"
            res.update(msg=f"user {name} {'disabled' if action == 'disable' else 'enabled'}")
        elif action == "delete":
            portal.pop(name)
            res.update(msg=f"user {name} deleted")
        elif action == "role":
            role = str(body.get("role") or "")
            if role not in ("superadmin", "admin", "user"):
                return 400, {"error": "role: superadmin, admin or user"}
            portal[name]["groups"] = _role_groups(role)
            res.update(msg=f"{name} is now {role}")
        else:
            return 400, {"error": "action: add, reset, disable, enable, delete or role"}
        try:
            _write_users(head, portal)
        except OSError as exc:
            return 503, {"error": f"cannot write the users file: {exc} (run hydra update once)"}
    print(f"[hydra-portal] users: {res['msg']} — by {who}", flush=True)
    return 200, res


ADMIN_PW_MARKER = "# ADMIN PASSWORD SET IN THE PORTAL"   # install.sh keeps the admin hash while this line exists


def change_own_password(who: str, old: str, new: str) -> tuple[int, dict[str, Any]]:
    """Changes the signed-in user's own password (old password checked; local accounts)."""
    if not users_local():
        return 409, {"error": "passwords are changed in Active Directory"}
    if len(new) < 10:
        return 400, {"error": "the new password must have at least 10 characters"}
    with _USERS_LOCK:
        try:
            head, builtin, portal = _read_users()
        except (OSError, RuntimeError) as exc:
            return 503, {"error": f"cannot read the users file: {exc}"}
        if who in builtin:
            # The installation admin: new hash in the head + a marker, so hydra update keeps it
            # (without the marker install.sh would set the password from secrets/ again).
            if not sha512_check(old, builtin[who].get("password", "")):
                return 403, {"error": "the current password is not correct"}
            new_head, n = re.subn(r"(?m)^(\s+password:\s*)'[^']*'", lambda m: m.group(1) + "'" + sha512_crypt(new) + "'",
                                  head, count=1)
            if n != 1:
                return 503, {"error": "cannot find the admin password in users.yml — run hydra update"}
            if ADMIN_PW_MARKER not in new_head:
                new_head = f"{ADMIN_PW_MARKER} {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n" + new_head
            head = new_head
        else:
            u = portal.get(who)
            if not u or not sha512_check(old, u.get("password", "")):
                return 403, {"error": "the current password is not correct"}
            u["password"] = sha512_crypt(new)
        try:
            _write_users(head, portal)
        except OSError as exc:
            return 503, {"error": f"cannot write the users file: {exc}"}
    print(f"[hydra-portal] users: {who} changed the password", flush=True)
    return 200, {"ok": True, "msg": "password changed — use it at the next sign-in"}
