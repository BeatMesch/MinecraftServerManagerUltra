import ctypes
import hashlib
import hmac
import http.client
import ssl
import importlib
import io
import json
import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

# ───────────────────────── Konfiguracja i ścieżki ─────────────────────────
APP_NAME = "MinecraftServerManagerUltra"
APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
CONFIG_FILE = os.path.join(APP_DIR, "config.json")
DEFAULT_SERVER_DIR = os.path.join(os.path.expanduser("~"), "MinecraftServer")
UA = "MinecraftServerManager/1.0"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

MOJANG_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
FABRIC_META = "https://meta.fabricmc.net/v2/versions"

CONFIG = {}
SERVER_DIR = PROPS_FILE = MODS_DIR = JAR_FILE = BACKUP_DIR = ""


SERVER_TYPES = {
    "vanilla": {"title": "Vanilla", "icon": "🟩", "kind": "none", "loaders": [],
                "label": "Vanilla (bez modów i pluginów)",
                "desc": "Czysta gra. Najprostszy i najstabilniejszy.", "note": ""},
    "paper": {"title": "Paper", "icon": "📄", "kind": "plugins", "loaders": ["paper", "spigot", "bukkit"],
              "label": "Paper (pluginy Bukkit/Spigot)",
              "desc": "Szybki serwer na pluginy Bukkit i Spigot. Najpopularniejszy wybór.",
              "note": "Paper obsługuje pluginy Bukkit i Spigot."},
    "spigot": {"title": "Spigot / Bukkit", "icon": "🔧", "kind": "plugins", "loaders": ["spigot", "bukkit"],
               "label": "Spigot / Bukkit (pluginy)",
               "desc": "Klasyczny serwer pluginów Bukkit. Budowany lokalnie.",
               "note": "Spigot jest budowany lokalnie narzędziem BuildTools — instalacja potrwa od kilku do "
                       "kilkunastu minut."},
    "purpur": {"title": "Purpur", "icon": "🟪", "kind": "plugins",
               "loaders": ["purpur", "paper", "spigot", "bukkit"],
               "label": "Purpur (pluginy Bukkit/Spigot/Paper)",
               "desc": "Fork Papera z dodatkowymi opcjami rozgrywki.",
               "note": "Purpur obsługuje pluginy Bukkit, Spigot i Paper."},
    "fabric": {"title": "Fabric", "icon": "🧩", "kind": "mods", "loaders": ["fabric"],
               "label": "Fabric (mody)", "desc": "Lekki loader modów (Sodium, Lithium…).",
               "note": "Gracze muszą mieć Fabric Loader i te same mody co serwer."},
    "quilt": {"title": "Quilt", "icon": "🧶", "kind": "mods", "loaders": ["quilt", "fabric"],
              "label": "Quilt (mody Quilt i Fabric)", "desc": "Loader zgodny z większością modów Fabric.",
              "note": "Quilt uruchamia mody Quilt oraz większość modów Fabric."},
    "forge": {"title": "Forge", "icon": "⚒", "kind": "mods", "loaders": ["forge"],
              "label": "Forge (mody)", "desc": "Klasyczny loader dużych modów i modpacków.",
              "note": "Forge jest dostępny od wersji 1.13. Instalacja trwa kilka minut."},
    "neoforge": {"title": "NeoForge", "icon": "🦊", "kind": "mods", "loaders": ["neoforge"],
                 "label": "NeoForge (mody)", "desc": "Nowoczesny następca Forge dla nowszych wersji.",
                 "note": "Instalacja trwa kilka minut. Gracze potrzebują NeoForge w tej samej wersji."},
}
TYPE_ORDER = ["vanilla", "paper", "spigot", "purpur", "fabric", "quilt", "forge", "neoforge"]


def server_type():
    t = CONFIG.get("server_type") or "vanilla"
    return t if t in SERVER_TYPES else "vanilla"


def type_info(typ=None):
    return SERVER_TYPES[typ if typ in SERVER_TYPES else server_type()]


def content_kind(typ=None):
    return type_info(typ)["kind"]


def content_dirname(typ=None):
    return "plugins" if content_kind(typ) == "plugins" else "mods"


def content_title(typ=None):
    return "Pluginy" if content_kind(typ) == "plugins" else "Mody"


# ───────────────────────── Wiele serwerów (profile) ─────────────────────────
SERVER_KEYS = ("server_dir", "jar_name", "launch_args", "server_type", "mc_version", "java_path", "ram",
               "peak_players", "tunnel_enabled")
MAX_SERVERS = 12


def new_profile_id():
    return "s" + os.urandom(6).hex()


def unique_server_name(base=None):
    servers = CONFIG.get("servers", [])
    names = {str(p.get("name", "")).strip().lower() for p in servers}
    n = len(servers) + 1
    name = base or f"Serwer {n}"
    while name.strip().lower() in names:
        n += 1
        name = f"Serwer {n}"
    return name


def active_profile():
    sid = CONFIG.get("active_server")
    return next((p for p in CONFIG.get("servers", []) if p.get("id") == sid), None)


def sync_active_profile():
    """Zapisuje ustawienia aktywnego serwera (te z góry CONFIG) w jego profilu."""
    p = active_profile()
    if p is None:
        return None
    for k in SERVER_KEYS:
        if k in CONFIG:
            p[k] = CONFIG[k]
        else:
            p.pop(k, None)
    return p


def ensure_profiles():
    """Dba o spójność: istniejący pojedynczy serwer staje się profilem „Serwer 1”."""
    servers = CONFIG.setdefault("servers", [])
    if not CONFIG.get("server_dir"):
        return
    if active_profile() is None:
        norm = os.path.normcase(os.path.normpath(CONFIG["server_dir"]))
        match = next((p for p in servers
                      if os.path.normcase(os.path.normpath(p.get("server_dir", ""))) == norm), None)
        if match is None:
            match = {"id": new_profile_id(), "name": unique_server_name()}
            servers.append(match)
        CONFIG["active_server"] = match["id"]
    sync_active_profile()


def begin_new_profile(name=None):
    """Zaczyna nowy, pusty profil (po udanej instalacji kreator wpisze do niego dane)."""
    sync_active_profile()
    servers = CONFIG.setdefault("servers", [])
    sid = new_profile_id()
    servers.append({"id": sid, "name": name or unique_server_name()})
    CONFIG["active_server"] = sid
    for k in SERVER_KEYS:
        CONFIG.pop(k, None)
    return sid


def activate_profile(sid):
    """Wczytuje ustawienia wybranego profilu na górę CONFIG (aktywny serwer)."""
    target = next((p for p in CONFIG.get("servers", []) if p.get("id") == sid), None)
    if target is None:
        return False
    for k in SERVER_KEYS:
        CONFIG.pop(k, None)
    for k in SERVER_KEYS:
        if k in target:
            CONFIG[k] = target[k]
    CONFIG["active_server"] = sid
    return True


def _paths_overlap(a, b):
    """Czy jedna ścieżka jest tą samą, leży wewnątrz drugiej albo ją zawiera."""
    a, b = os.path.normcase(os.path.abspath(a)), os.path.normcase(os.path.abspath(b))
    try:
        c = os.path.commonpath([a, b])
    except ValueError:
        return False
    return c == a or c == b


def next_free_server_dir():
    used = {os.path.normcase(os.path.normpath(p.get("server_dir", ""))) for p in all_profiles()}
    n = 2
    while True:
        cand = f"{DEFAULT_SERVER_DIR}-{n}"
        if os.path.normcase(os.path.normpath(cand)) not in used and not os.path.exists(cand):
            return cand
        n += 1


# ───────────────────────── Konta użytkowników (lokalne) ─────────────────────────
WORKING_KEYS = frozenset({"servers", "active_server", *SERVER_KEYS})
SESSION = {"user": None}
FAILS = {}
PBKDF_ITERS = 200_000
USER_RE = re.compile(r"^[A-Za-z0-9ĄąĆćĘęŁłŃńÓóŚśŹźŻż._\-]{3,24}$")


def accounts():
    return CONFIG.setdefault("accounts", {})


def account_key(name):
    return (name or "").strip().lower()


def _hash_pw(password, salt, iters=PBKDF_ITERS):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters).hex()


def validate_username(name):
    name = (name or "").strip()
    if not name:
        return "Wpisz nazwę użytkownika."
    if not USER_RE.match(name):
        return "Nazwa użytkownika: 3–24 znaki (litery, cyfry, kropka, myślnik, podkreślnik)."
    return None


def validate_password(pw, name=""):
    if not pw or len(pw) < 6:
        return "Hasło musi mieć co najmniej 6 znaków."
    if len(pw) > 128:
        return "Hasło jest za długie (maks. 128 znaków)."
    if name and pw.strip().lower() == name.strip().lower():
        return "Hasło nie może być takie samo jak nazwa użytkownika."
    return None


EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s.]{2,}$")


def validate_email(email):
    email = (email or "").strip()
    if not email:
        return "Podaj adres e-mail."
    if len(email) > 150 or not EMAIL_RE.match(email):
        return "Podaj poprawny adres e-mail (np. jan@example.com)."
    return None


def mask_email(email):
    local, _, domain = (email or "").partition("@")
    return (local[:2] + "***@" + domain) if domain else (email or "")


def local_key(ident):
    """Nazwa użytkownika albo e-mail → klucz lokalnego konta (None, gdy nie ma takiego konta)."""
    ident = (ident or "").strip().lower()
    if "@" in ident:
        return next((k for k, a in accounts().items() if str(a.get("email", "")).lower() == ident), None)
    return ident if ident in accounts() else None


def register_account(name, password, password2=None, email=None):
    """Tworzy konto lokalnie (bez komputera synchronizacji). Zwraca (klucz, błąd)."""
    err = validate_username(name) or validate_email(email) or validate_password(password, name)
    if err:
        return None, err
    if password2 is not None and password != password2:
        return None, "Hasła nie są takie same."
    key, em = account_key(name), email.strip().lower()
    if key in accounts():
        return None, "Konto o takiej nazwie już istnieje."
    if any(str(a.get("email", "")).lower() == em for a in accounts().values()):
        return None, "Konto z takim adresem e-mail już istnieje."
    salt = os.urandom(16)
    first = not accounts()
    acc = {"name": name.strip(), "email": em, "email_verified": False, "salt": salt.hex(), "iters": PBKDF_ITERS,
           "hash": _hash_pw(password, salt), "created": time.strftime("%Y-%m-%d %H:%M"), "servers": [], "active_server": None}
    legacy = CONFIG.get("legacy_servers") or []
    if first and legacy:
        acc["servers"] = [dict(p, owner=key) for p in legacy]
        acc["active_server"] = acc["servers"][0].get("id")
        CONFIG["legacy_servers"] = []
    accounts()[key] = acc
    save_config()
    return key, None


def verify_login(ident, password):
    """Logowanie lokalne nazwą użytkownika lub e-mailem. Zwraca (klucz, błąd). Po 5 błędach blokada na 30 s."""
    fkey, now = (ident or "").strip().lower(), time.time()
    fails = FAILS.get(fkey, [0, 0.0])
    if fails[1] > now:
        return None, f"Zbyt wiele nieudanych prób. Spróbuj ponownie za {int(fails[1] - now) + 1} s."
    key = local_key(ident)
    acc = accounts().get(key) if key else None
    ok = False
    if acc:
        calc = _hash_pw(password or "", bytes.fromhex(acc["salt"]), acc.get("iters", PBKDF_ITERS))
        ok = hmac.compare_digest(calc, acc["hash"])
    else:
        _hash_pw(password or "", b"\x00" * 16)  # wyrównanie czasu — nie zdradzamy, czy konto istnieje
    if not ok:
        fails[0] += 1
        if fails[0] >= 5:
            fails = [0, now + 30]
        FAILS[fkey] = fails
        return None, "Nieprawidłowa nazwa użytkownika lub hasło."
    FAILS.pop(fkey, None)
    return key, None


def all_profiles():
    """Profile serwerów wszystkich kont (do pilnowania, żeby foldery się nie nakładały)."""
    out = list(CONFIG.get("servers", []))
    ids = {id(p) for p in out}
    for acc in accounts().values():
        out += [p for p in acc.get("servers", []) if id(p) not in ids]
    out += list(CONFIG.get("legacy_servers") or [])
    return out


def current_account():
    return accounts().get(SESSION.get("user") or "")


def begin_session(key):
    acc = accounts()[key]
    servers = acc.setdefault("servers", [])
    for p in servers:
        p["owner"] = key
    CONFIG["servers"] = servers
    for k in SERVER_KEYS:
        CONFIG.pop(k, None)
    CONFIG.pop("active_server", None)
    SESSION["user"] = key
    sid = acc.get("active_server")
    if not any(p.get("id") == sid for p in servers) and servers:
        sid = servers[0]["id"]
    if sid:
        activate_profile(sid)
    apply_paths()


def commit_session():
    acc = current_account()
    if acc is None:
        return
    sync_active_profile()
    acc["servers"] = CONFIG.get("servers", [])
    for p in acc["servers"]:
        p["owner"] = SESSION["user"]
    acc["active_server"] = CONFIG.get("active_server")


def end_session():
    commit_session()
    for k in WORKING_KEYS:
        CONFIG.pop(k, None)
    SESSION["user"] = None
    for rt in list(RUNTIMES.values()):
        rt.bore.stop()
    RUNTIMES.clear()
    del EVENTS[:]
    sync_stop()


def change_password(key, old, new, new2):
    acc = accounts().get(key)
    if acc is None:
        return "Nie ma takiego konta."
    _k, err = verify_login(acc["name"], old)
    if err:
        return "Obecne hasło jest nieprawidłowe." if "Nieprawidłowa" in err else err
    err = validate_password(new, acc["name"])
    if err:
        return err
    if new != new2:
        return "Nowe hasła nie są takie same."
    salt = os.urandom(16)
    acc.update(salt=salt.hex(), iters=PBKDF_ITERS, hash=_hash_pw(new, salt))
    save_config()
    return None


def remove_account(key, password, wipe=False):
    """Usuwa konto (po podaniu hasła). Pliki serwerów kasuje tylko na życzenie. Zwraca błąd albo None."""
    acc = accounts().get(key)
    if acc is None:
        return "Nie ma takiego konta."
    _k, err = verify_login(acc["name"], password)
    if err:
        return "Hasło jest nieprawidłowe." if "Nieprawidłowa" in err else err
    if SESSION.get("user") == key:
        commit_session()
    if wipe:
        for p in acc.get("servers", []):
            d = p.get("server_dir")
            if d and _safe_to_wipe(d):
                rmtree_retry(d)
    del accounts()[key]
    if CONFIG.get("remember_user") == key:
        CONFIG.pop("remember_user", None)
    if SESSION.get("user") == key:
        for k in WORKING_KEYS:
            CONFIG.pop(k, None)
        SESSION["user"] = None
        for rt in list(RUNTIMES.values()):
            rt.bore.stop()
        RUNTIMES.clear()
        sync_stop()
    save_config()
    return None


def stash_legacy():
    """Serwery zapisane przez starszą wersję (bez kont) czekają na pierwsze konto."""
    servers = list(CONFIG.get("servers") or [])
    if not servers and CONFIG.get("server_dir"):
        servers = [{"id": new_profile_id(), "name": "Serwer 1", **{k: CONFIG[k] for k in SERVER_KEYS if k in CONFIG}}]
    if servers:
        known = {p.get("id") for p in CONFIG.get("legacy_servers", [])}
        CONFIG.setdefault("legacy_servers", []).extend(p for p in servers if p.get("id") not in known)
    for k in WORKING_KEYS:
        CONFIG.pop(k, None)
    accounts()


# ───────────────────────── Limit graczy ─────────────────────────
def player_limit(profile):
    v = profile_prop(profile, "max-players")
    return int(v) if v and v.strip().isdigit() and int(v) > 0 else None


def ops_names(profile):
    try:
        with open(os.path.join(profile["server_dir"], "ops.json"), "r", encoding="utf-8") as f:
            return {str(e.get("name", "")).lower() for e in json.load(f) if isinstance(e, dict)}
    except (OSError, ValueError, KeyError):
        return set()


def scrub_op_limit_bypass(server_dir):
    """Operatorzy z flagą bypassesPlayerLimit wchodzą na pełny serwer — wyłączamy ją. Zwraca liczbę zmian."""
    path = os.path.join(server_dir, "ops.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return 0
    changed = 0
    for e in data if isinstance(data, list) else []:
        if isinstance(e, dict) and e.get("bypassesPlayerLimit"):
            e["bypassesPlayerLimit"] = False
            changed += 1
    if changed:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except OSError:
            return 0
    return changed


def players_over_limit(rt, profile, now=None):
    """Gracze do wyrzucenia, gdy jest ich więcej niż wynosi limit (najpóźniej dołączeni)."""
    limit = player_limit(profile)
    if not limit or not CONFIG.get("enforce_player_cap", True):
        return [], limit
    now = now or time.time()
    for n in rt.players:
        rt.join_times.setdefault(n, now)
    for n in list(rt.join_times):
        if n not in rt.players:
            rt.join_times.pop(n)
    counted = [n for n in rt.players if now - rt.kicked.get(n, 0) > 10]
    excess = len(counted) - limit
    if excess <= 0:
        return [], limit
    exempt = ops_names(profile) if CONFIG.get("cap_allow_ops") else set()
    victims = sorted((n for n in counted if n.lower() not in exempt), key=lambda n: rt.join_times.get(n, now),
                     reverse=True)
    return victims[:excess], limit


def migrate_legacy_config():
    """Pierwsze uruchomienie ULTRA: przejmuje serwery i ustawienia ze zwykłej wersji programu."""
    if os.path.exists(CONFIG_FILE):
        return
    legacy = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MinecraftServerManager", "config.json")
    if os.path.exists(legacy):
        try:
            os.makedirs(APP_DIR, exist_ok=True)
            shutil.copyfile(legacy, CONFIG_FILE)
        except OSError:
            pass


def load_config():
    migrate_legacy_config()
    CONFIG.clear()
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            CONFIG.update(json.load(f))
    except Exception:
        pass
    stash_legacy()


def save_config():
    if SESSION.get("user"):
        ensure_profiles()
        commit_session()
    data = {k: v for k, v in CONFIG.items() if k not in WORKING_KEYS}
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except OSError:
        pass


def apply_paths():
    """Ustawia globalne ścieżki na podstawie zapisanej konfiguracji."""
    global SERVER_DIR, PROPS_FILE, MODS_DIR, JAR_FILE, BACKUP_DIR
    SERVER_DIR = CONFIG.get("server_dir") or DEFAULT_SERVER_DIR
    PROPS_FILE = os.path.join(SERVER_DIR, "server.properties")
    MODS_DIR = os.path.join(SERVER_DIR, content_dirname())
    JAR_FILE = os.path.join(SERVER_DIR, CONFIG.get("jar_name", "server.jar"))
    BACKUP_DIR = os.path.join(SERVER_DIR, "backups")


load_config()
apply_paths()


def java_exe():
    p = CONFIG.get("java_path")
    return p if p and os.path.exists(p) else "java"


def props_decode(s):
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)


def props_encode(s):
    return "".join(c if ord(c) < 128 else "\\u%04x" % ord(c) for c in s)


# ───────────────────────── Sieć: pobieranie, IP, porty ─────────────────────────
def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def download_file(url, dest, progress=None):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    part = dest + ".part"
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    os.replace(part, dest)


def get_public_ip():
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip", "https://icanhazip.com"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=6) as r:
                ip = r.read().decode().strip()
            if re.fullmatch(r"[0-9a-fA-F:.]{7,45}", ip):
                return ip
        except Exception:
            continue
    return None


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


LIBS_DIR = os.path.join(APP_DIR, "libs")


def import_miniupnpc():
    """Importuje miniupnpc (także z własnego folderu programu). None, jeśli go nie ma."""
    if os.path.isdir(LIBS_DIR) and LIBS_DIR not in sys.path:
        sys.path.insert(0, LIBS_DIR)
    try:
        importlib.invalidate_caches()
        return importlib.import_module("miniupnpc")
    except Exception:
        return None


def ensure_miniupnpc(log=None):
    """Instaluje miniupnpc (pip) bez pytania użytkownika; postęp tylko w logach. Zwraca moduł albo None."""
    log = log or (lambda t: None)
    mod = import_miniupnpc()
    if mod:
        log("miniupnpc jest już zainstalowany.")
        return mod
    if getattr(sys, "frozen", False):
        log("miniupnpc: program działa jako plik .exe, więc nie można go doinstalować (brak pip).")
        return None
    log("Instaluję miniupnpc — biblioteka do automatycznego otwierania portów (UPnP)…")
    os.makedirs(LIBS_DIR, exist_ok=True)
    base = [sys.executable, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check", "--no-input",
            "--target", LIBS_DIR]
    last_err = None
    for extra in (["--only-binary=:all:"], []):
        try:
            _run_logged(base + extra + ["miniupnpc"], APP_DIR, log, None)
            mod = import_miniupnpc()
            if mod:
                log("miniupnpc zainstalowany.")
                return mod
        except Exception as e:
            last_err = e
            log("Instalacja miniupnpc nie powiodła się" + (" — próbuję inaczej…" if not extra == [] else "."))
    if last_err:
        log(f"miniupnpc: {str(last_err).splitlines()[-1] if str(last_err) else last_err}")
    return None


def upnp_open_port(port, description="Minecraft Server", log=None):
    """Otwiera port na routerze przez miniupnpc. Zwraca (ok, komunikat)."""
    mod = ensure_miniupnpc(log)
    if mod is None:
        return False, ("Nie udało się zainstalować biblioteki miniupnpc. Zainstaluj ją ręcznie "
                       "(python -m pip install miniupnpc) albo ustaw przekierowanie portu w routerze.")
    try:
        u = mod.UPnP()
        u.discoverdelay = 300
        if not u.discover():
            return False, ("Nie znaleziono routera z włączonym UPnP. Włącz UPnP w panelu routera albo ustaw "
                           "przekierowanie portu ręcznie.")
        u.selectigd()
        try:
            u.deleteportmapping(port, "TCP")  # usuwa stary wpis, jeśli router go pamięta
        except Exception:
            pass
        u.addportmapping(port, "TCP", u.lanaddr, port, description, "")
        ext = ""
        try:
            ext = u.externalipaddress()
        except Exception:
            pass
        return True, f"Port {port} został otwarty na routerze (miniupnpc)." + (f" Adres zewnętrzny routera: {ext}." if ext else "")
    except Exception as e:
        return False, f"Router nie przyjął otwarcia portu przez miniupnpc ({e}). Ustaw przekierowanie portu ręcznie."


def add_firewall_rule(port):
    """Dodaje regułę przychodzącą w zaporze Windows (pojawi się prośba o zgodę administratora)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        params = (f'advfirewall firewall add rule name="Minecraft Server {port}" '
                  f'dir=in action=allow protocol=TCP localport={port}')
        res = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", params, None, 0)
        return res > 32
    except Exception:
        return False


def total_ram_gb():
    try:
        class MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = MemStatus()
        ms.dwLength = ctypes.sizeof(MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        return ms.ullTotalPhys / 1024 ** 3
    except Exception:
        return 8.0


# ───────────────────────── Java ─────────────────────────
def find_system_java():
    exe = shutil.which("java")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=15,
                             creationflags=NO_WINDOW)
        text = (out.stderr or "") + (out.stdout or "")
        m = re.search(r'version "(\d+)(?:\.(\d+))?', text)
        major = int(m.group(1))
        if major == 1 and m.group(2):
            major = int(m.group(2))
        return exe, major
    except Exception:
        return None


def find_java_exe(base):
    for folder, _, files in os.walk(base):
        if "java.exe" in files and os.path.basename(folder) == "bin":
            return os.path.join(folder, "java.exe")
    return None


def ensure_java(required, progress, log):
    """Zwraca ścieżkę do Javy w wymaganej wersji (systemowej albo pobranej automatycznie)."""
    sysj = find_system_java()
    if sysj and (sysj[1] == required or (required >= 17 and sysj[1] >= required)):
        log(f"Znaleziono Javę {sysj[1]} w systemie — użyję jej.")
        return sysj[0]

    jdir = os.path.join(APP_DIR, "java", str(required))
    exe = find_java_exe(jdir) if os.path.isdir(jdir) else None
    if exe:
        log(f"Używam wcześniej pobranej Javy {required}.")
        return exe

    if not sys.platform.startswith("win"):
        raise RuntimeError(f"Zainstaluj Javę {required} (np. z adoptium.net) i uruchom kreator ponownie.")

    log(f"Pobieram Javę {required} (Eclipse Temurin) — to jednorazowe, bez instalatora…")
    zpath = os.path.join(APP_DIR, "java", f"jre{required}.zip")
    base = f"https://api.adoptium.net/v3/binary/latest/{required}/ga/windows/x64/%s/hotspot/normal/eclipse"
    try:
        download_file(base % "jre", zpath, progress)
    except urllib.error.HTTPError:
        download_file(base % "jdk", zpath, progress)
    log("Rozpakowuję Javę…")
    with zipfile.ZipFile(zpath) as z:
        z.extractall(jdir)
    try:
        os.remove(zpath)
    except OSError:
        pass
    exe = find_java_exe(jdir)
    if not exe:
        raise RuntimeError("Nie udało się przygotować Javy (brak java.exe po rozpakowaniu).")
    return exe


# ───────────────────────── Wersje Minecrafta i instalacja serwera ─────────────────────────
BUILDTOOLS_URL = "https://hub.spigotmc.org/jenkins/job/BuildTools/lastSuccessfulBuild/artifact/target/BuildTools.jar"
PAPER_API = "https://fill.papermc.io/v3"
PURPUR_API = "https://api.purpurmc.org/v2/purpur"
QUILT_META = "https://meta.quiltmc.org/v3/versions"
QUILT_MAVEN = "https://maven.quiltmc.org/repository/release/org/quiltmc/quilt-installer"
FORGE_PROMOS = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge/forge"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"
NEOFORGE_VERSIONS = "https://maven.neoforged.net/api/maven/versions/releases/net/neoforged/neoforge"


def http_text(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def build_version_labels(items, snaps, current=None):
    """items: [(id, stabilna)] od najnowszej. Zwraca [(etykieta, id)]."""
    first_stable = next((v for v, st in items if st), None)
    out = []
    for vid, stable in items:
        if not stable and not snaps:
            continue
        label = (vid + ("   ★ najnowsza" if vid == first_stable else "") + ("" if stable else "   (snapshot)")
                 + ("   ✔ obecna" if vid == current else ""))
        out.append((label, vid))
    return out


# ───────────────────────── Listy wersji ─────────────────────────
def fetch_version_lists():
    """Spis wersji Minecrafta (Mojang) — baza dla wszystkich typów serwera."""
    manifest = http_json(MOJANG_MANIFEST)
    allv = manifest["versions"]
    cutoff = next((v["releaseTime"] for v in allv if v["id"] == "1.2.5"), "2012-03-29T00:00:00+00:00")
    vanilla = [v for v in allv if v["type"] in ("release", "snapshot") and v["releaseTime"] >= cutoff]
    return {"latest": manifest["latest"], "vanilla": vanilla,
            "order": {v["id"]: i for i, v in enumerate(allv)},
            "rtime": {v["id"]: v["releaseTime"] for v in allv}}


def _sort_mc(versions, data):
    order = data["order"]
    return sorted(set(versions), key=lambda v: order.get(v, 10 ** 6))


def neoforge_mc_version(nf):
    """21.1.172 -> 1.21.1,  21.0.5 -> 1.21,  20.4.x -> 1.20.4 (nowy schemat 26.x -> 26.x)."""
    m = re.match(r"(\d+)\.(\d+)", nf)
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    if a >= 26:
        return f"{a}.{b}"
    return f"1.{a}" if b == 0 else f"1.{a}.{b}"


def _vt(s):
    return tuple(int(x) for x in re.findall(r"\d+", s.split("-")[0]))


def neoforge_pick(mc, versions):
    cands = [v for v in versions if neoforge_mc_version(v) == mc]
    pool = [v for v in cands if "-" not in v] or cands
    return max(pool, key=_vt) if pool else None


def fetch_type_versions(typ, data):
    """Zwraca [(wersja, stabilna)] od najnowszej dla wybranego typu serwera."""
    rel = {v["id"] for v in data["vanilla"] if v["type"] == "release"}
    rtime = data["rtime"]
    if typ == "vanilla":
        return [(v["id"], v["type"] == "release") for v in data["vanilla"]]
    if typ == "spigot":
        cut = rtime.get("1.8", "2014-09-02T00:00:00+00:00")
        return [(v["id"], True) for v in data["vanilla"] if v["type"] == "release" and v["releaseTime"] >= cut]
    if typ in ("fabric", "quilt"):
        try:
            raw = http_json(f"{FABRIC_META}/game" if typ == "fabric" else f"{QUILT_META}/game")
            return [(g["version"], bool(g.get("stable"))) for g in raw]
        except Exception:
            if typ == "fabric":
                raise
            cut = rtime.get("1.14", "2019-04-23T00:00:00+00:00")
            return [(v["id"], True) for v in data["vanilla"] if v["type"] == "release" and v["releaseTime"] >= cut]
    if typ == "paper":
        d = http_json(f"{PAPER_API}/projects/paper")
        vs = d.get("versions", {})
        flat = [v for g in vs.values() for v in g] if isinstance(vs, dict) else list(vs)
        return [(v, v in rel) for v in _sort_mc(flat, data)]
    if typ == "purpur":
        vs = http_json(PURPUR_API).get("versions", [])
        return [(v, v in rel) for v in _sort_mc(vs, data)]
    if typ == "forge":
        promos = http_json(FORGE_PROMOS, timeout=30).get("promos", {})
        cut = rtime.get("1.13", "2018-07-18T00:00:00+00:00")
        mcs = [v for v in {k.rsplit("-", 1)[0] for k in promos} if rtime.get(v, "") >= cut]
        return [(v, v in rel) for v in _sort_mc(mcs, data)]
    if typ == "neoforge":
        vs = http_json(NEOFORGE_VERSIONS, timeout=30).get("versions", [])
        mcs = [v for v in ({neoforge_mc_version(x) for x in vs} - {None}) if v in data["order"]]
        return [(v, v in rel) for v in _sort_mc(mcs, data)]
    return []


# ───────────────────────── Instalatory poszczególnych typów ─────────────────────────
def _check_hash(path, expected, algo):
    if not expected:
        return
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest().lower() != expected.lower():
        os.remove(path)
        raise RuntimeError("Pobrany plik jest uszkodzony (zła suma kontrolna). Spróbuj ponownie.")


def _run_logged(cmd, cwd, log, report=None, est_lines=300):
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", bufsize=1, creationflags=NO_WINDOW)
    n, tail = 0, []
    for line in proc.stdout:
        line = line.rstrip()
        if not line:
            continue
        n += 1
        tail = (tail + [line])[-12:]
        log(line[:220])
        if report:
            report(n / (n + est_lines))
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError("Instalator zakończył się błędem (kod %s):\n%s" % (rc, "\n".join(tail[-6:])))


def _inst_vanilla(ctx):
    folder, version, info, dl, log = ctx["folder"], ctx["version"], ctx["info"], ctx["dl"], ctx["log"]
    srv = info.get("downloads", {}).get("server") if info else None
    if not srv:
        raise RuntimeError("Ta wersja Minecrafta nie ma oficjalnego pliku serwera. Wybierz inną wersję.")
    log("Pobieram oficjalny serwer Minecraft od Mojang…")
    path = os.path.join(folder, "server.jar")
    download_file(srv["url"], path, dl(0.5, 0.95, "Pobieranie serwera"))
    _check_hash(path, srv.get("sha1"), "sha1")
    return "server.jar", None


def _inst_fabric(ctx):
    folder, version, dl, log = ctx["folder"], ctx["version"], ctx["dl"], ctx["log"]
    loaders = http_json(f"{FABRIC_META}/loader")
    loader = next((l["version"] for l in loaders if l.get("stable")), loaders[0]["version"])
    installers = http_json(f"{FABRIC_META}/installer")
    inst = next((i["version"] for i in installers if i.get("stable")), installers[0]["version"])
    url = f"{FABRIC_META}/loader/{urllib.parse.quote(version)}/{loader}/{inst}/server/jar"
    log(f"Pobieram launcher Fabric (loader {loader})…")
    download_file(url, os.path.join(folder, "fabric-server.jar"), dl(0.5, 0.95, "Pobieranie Fabric"))
    return "fabric-server.jar", None


def _inst_paper(ctx):
    folder, version, dl, log = ctx["folder"], ctx["version"], ctx["dl"], ctx["log"]
    builds = http_json(f"{PAPER_API}/projects/paper/versions/{urllib.parse.quote(version)}/builds")
    if not builds:
        raise RuntimeError(f"Paper nie ma jeszcze wydania dla Minecrafta {version}. Wybierz inną wersję.")
    b = next((x for x in builds if str(x.get("channel", "")).upper() == "STABLE"), builds[0])
    dls = b.get("downloads", {})
    d = dls.get("server:default") or (next(iter(dls.values())) if dls else None)
    if not d or not d.get("url"):
        raise RuntimeError("Nie znaleziono pliku do pobrania dla tego wydania Papera.")
    log(f"Pobieram Paper (build {b.get('id', '?')}, {str(b.get('channel', '')).lower()})…")
    path = os.path.join(folder, "paper-server.jar")
    download_file(d["url"], path, dl(0.5, 0.95, "Pobieranie Papera"))
    _check_hash(path, (d.get("checksums") or {}).get("sha256"), "sha256")
    return "paper-server.jar", None


def _inst_purpur(ctx):
    folder, version, dl, log = ctx["folder"], ctx["version"], ctx["dl"], ctx["log"]
    v = urllib.parse.quote(version)
    http_json(f"{PURPUR_API}/{v}")  # sprawdza, czy wersja istnieje
    log("Pobieram najnowszy build Purpur…")
    download_file(f"{PURPUR_API}/{v}/latest/download", os.path.join(folder, "purpur-server.jar"),
                  dl(0.5, 0.95, "Pobieranie Purpur"))
    return "purpur-server.jar", None


def _inst_spigot(ctx):
    folder, version, java, dl, report, log = (ctx["folder"], ctx["version"], ctx["java"], ctx["dl"],
                                              ctx["report"], ctx["log"])
    bt_dir = os.path.join(APP_DIR, "buildtools")
    os.makedirs(bt_dir, exist_ok=True)
    bt = os.path.join(bt_dir, "BuildTools.jar")
    log("Pobieram BuildTools (narzędzie do budowy Spigota)…")
    download_file(BUILDTOOLS_URL, bt, dl(0.45, 0.5, "Pobieranie BuildTools"))
    log("Buduję Spigot lokalnie — to potrwa od kilku do kilkunastu minut. Nie zamykaj programu.")
    _run_logged([java, "-jar", "BuildTools.jar", "--rev", version, "--output-dir", folder], bt_dir, log,
                lambda f: report(0.5 + 0.45 * f, "Budowanie Spigota (BuildTools)… to potrwa kilka minut"),
                est_lines=900)
    built = os.path.join(folder, f"spigot-{version}.jar")
    if not os.path.exists(built):
        found = [f for f in os.listdir(folder) if f.lower().startswith("spigot-") and f.lower().endswith(".jar")]
        if not found:
            raise RuntimeError("BuildTools zakończył pracę, ale nie utworzył pliku spigot-*.jar.")
        built = os.path.join(folder, found[0])
    target = os.path.join(folder, "spigot-server.jar")
    if os.path.exists(target):
        os.remove(target)
    os.replace(built, target)
    return "spigot-server.jar", None


def _inst_quilt(ctx):
    folder, version, java, dl, report, log = (ctx["folder"], ctx["version"], ctx["java"], ctx["dl"],
                                              ctx["report"], ctx["log"])
    meta = http_text(f"{QUILT_MAVEN}/maven-metadata.xml")
    m = re.search(r"<release>([^<]+)</release>", meta) or re.search(r"<latest>([^<]+)</latest>", meta)
    if not m:
        raise RuntimeError("Nie udało się ustalić wersji instalatora Quilt.")
    iv = m.group(1)
    inst = os.path.join(folder, "quilt-installer.jar")
    log(f"Pobieram instalator Quilt {iv}…")
    download_file(f"{QUILT_MAVEN}/{iv}/quilt-installer-{iv}.jar", inst, dl(0.45, 0.5, "Pobieranie instalatora Quilt"))
    log("Instaluję serwer Quilt (pobiera też pliki Minecrafta)…")
    _run_logged([java, "-jar", "quilt-installer.jar", "install", "server", version, "--download-server",
                 "--install-dir=" + folder], folder, log,
                lambda f: report(0.5 + 0.45 * f, "Instalacja Quilt…"), est_lines=120)
    try:
        os.remove(inst)
    except OSError:
        pass
    if not os.path.exists(os.path.join(folder, "quilt-server-launch.jar")):
        raise RuntimeError("Instalator Quilt nie utworzył pliku quilt-server-launch.jar.")
    return "quilt-server-launch.jar", None


def _find_args_file(folder, vendor):
    base = os.path.join(folder, "libraries", *vendor.split("/"))
    name = "win_args.txt" if sys.platform.startswith("win") else "unix_args.txt"
    if os.path.isdir(base):
        for ver in sorted(os.listdir(base), reverse=True):
            p = os.path.join(base, ver, name)
            if os.path.exists(p):
                return p
    return None


def _finish_forge_like(folder, vendor, log):
    args = _find_args_file(folder, vendor)
    if args:
        rel = os.path.relpath(args, folder).replace("\\", "/")
        launch = (["@user_jvm_args.txt"] if os.path.exists(os.path.join(folder, "user_jvm_args.txt")) else []) + ["@" + rel]
        return rel, launch
    jars = [f for f in os.listdir(folder) if f.lower().startswith("forge-") and f.lower().endswith(".jar")
            and "installer" not in f.lower()]
    if jars:
        return jars[0], None
    raise RuntimeError("Instalator zakończył pracę, ale nie utworzył plików startowych serwera.")


def _inst_forge(ctx):
    folder, version, java, dl, report, log = (ctx["folder"], ctx["version"], ctx["java"], ctx["dl"],
                                              ctx["report"], ctx["log"])
    promos = http_json(FORGE_PROMOS, timeout=30).get("promos", {})
    fv = promos.get(f"{version}-recommended") or promos.get(f"{version}-latest")
    if not fv:
        raise RuntimeError(f"Forge nie ma jeszcze wydania dla Minecrafta {version}. Wybierz inną wersję.")
    full = f"{version}-{fv}"
    inst = os.path.join(folder, "forge-installer.jar")
    log(f"Pobieram instalator Forge {full}…")
    download_file(f"{FORGE_MAVEN}/{full}/forge-{full}-installer.jar", inst, dl(0.45, 0.5, "Pobieranie instalatora Forge"))
    log("Instaluję serwer Forge (pobiera Minecrafta i biblioteki — kilka minut)…")
    _run_logged([java, "-jar", "forge-installer.jar", "--installServer"], folder, log,
                lambda f: report(0.5 + 0.45 * f, "Instalacja Forge…"), est_lines=400)
    for junk in ("forge-installer.jar", "forge-installer.jar.log"):
        try:
            os.remove(os.path.join(folder, junk))
        except OSError:
            pass
    return _finish_forge_like(folder, "net/minecraftforge/forge", log)


def _inst_neoforge(ctx):
    folder, version, java, dl, report, log = (ctx["folder"], ctx["version"], ctx["java"], ctx["dl"],
                                              ctx["report"], ctx["log"])
    vs = http_json(NEOFORGE_VERSIONS, timeout=30).get("versions", [])
    nv = neoforge_pick(version, vs)
    if not nv:
        raise RuntimeError(f"NeoForge nie ma jeszcze wydania dla Minecrafta {version}. Wybierz inną wersję.")
    inst = os.path.join(folder, "neoforge-installer.jar")
    log(f"Pobieram instalator NeoForge {nv}…")
    download_file(f"{NEOFORGE_MAVEN}/{nv}/neoforge-{nv}-installer.jar", inst,
                  dl(0.45, 0.5, "Pobieranie instalatora NeoForge"))
    log("Instaluję serwer NeoForge (pobiera Minecrafta i biblioteki — kilka minut)…")
    _run_logged([java, "-jar", "neoforge-installer.jar", "--installServer"], folder, log,
                lambda f: report(0.5 + 0.45 * f, "Instalacja NeoForge…"), est_lines=400)
    for junk in ("neoforge-installer.jar", "neoforge-installer.jar.log"):
        try:
            os.remove(os.path.join(folder, junk))
        except OSError:
            pass
    return _finish_forge_like(folder, "net/neoforged/neoforge", log)


INSTALLERS = {"vanilla": _inst_vanilla, "fabric": _inst_fabric, "paper": _inst_paper, "purpur": _inst_purpur,
              "spigot": _inst_spigot, "quilt": _inst_quilt, "forge": _inst_forge, "neoforge": _inst_neoforge}


def install_server(cfg, report, log):
    """Instalacja w wątku tła. cfg: folder, type, version, motd, max_players, gamemode,
    difficulty, online_mode, ram. report(frac, tekst), log(tekst). Zwraca słownik do CONFIG."""
    folder, typ, version = cfg["folder"], cfg["type"], cfg["version"]
    tinfo = SERVER_TYPES[typ]
    os.makedirs(folder, exist_ok=True)
    os.makedirs(os.path.join(folder, "backups"), exist_ok=True)
    if tinfo["kind"] != "none":
        os.makedirs(os.path.join(folder, content_dirname(typ)), exist_ok=True)

    def dl(lo, hi, what):
        def cb(done, total):
            frac = (done / total) if total else 0.0
            txt = (f"{what}: {done / 1048576:.1f} / {total / 1048576:.1f} MB" if total
                   else f"{what}: {done / 1048576:.1f} MB")
            report(lo + (hi - lo) * frac, txt)
        return cb

    log(f"Wybrana wersja: Minecraft {version} ({tinfo['title']})")
    report(0.02, "Pobieranie informacji o wersji…")
    manifest = http_json(MOJANG_MANIFEST)
    entry = next((v for v in manifest["versions"] if v["id"] == version), None)
    info = http_json(entry["url"]) if entry else {}
    required = int(info.get("javaVersion", {}).get("majorVersion", 8)) if info else 8
    if typ in ("fabric", "quilt"):
        required = max(required, 17)
    log(f"Ta wersja wymaga Javy {required}.")

    report(0.05, f"Przygotowywanie Javy {required}…")
    java = ensure_java(required, dl(0.05, 0.45, f"Pobieranie Javy {required}"), log)

    ctx = {"folder": folder, "version": version, "info": info, "java": java, "dl": dl,
           "report": report, "log": log}
    jar_name, launch = INSTALLERS[typ](ctx)

    report(0.96, "Instaluję miniupnpc (otwieranie portów)…")
    try:
        ensure_miniupnpc(log)
    except Exception as e:
        log(f"Nie udało się zainstalować miniupnpc: {e}")

    report(0.97, "Zapisywanie ustawień serwera…")
    with open(os.path.join(folder, "eula.txt"), "w", encoding="utf-8") as f:
        f.write("# Zaakceptowano w kreatorze (https://aka.ms/MinecraftEULA)\neula=true\n")
    props = {
        "motd": props_encode(cfg["motd"].replace("\n", " ")),
        "max-players": str(cfg["max_players"]),
        "gamemode": cfg["gamemode"],
        "difficulty": cfg["difficulty"],
        "online-mode": "true" if cfg["online_mode"] else "false",
        "server-port": str(cfg.get("port") or next_free_port()),
        "white-list": "false",
        "enable-command-block": "false",
    }
    with open(os.path.join(folder, "server.properties"), "w", encoding="utf-8") as f:
        f.write("#Minecraft server properties\n" + "\n".join(f"{k}={v}" for k, v in props.items()) + "\n")

    report(1.0, "Gotowe!")
    log("Instalacja zakończona.")
    return {"server_dir": folder, "jar_name": jar_name, "launch_args": launch, "server_type": typ,
            "mc_version": version, "java_path": java, "ram": cfg["ram"], "setup_done": True}


# ───────────────────────── Narzędzia: statystyki, rozmiary, zmiana wersji ─────────────────────────
def process_memory_mb(proc):
    """Zużycie RAM procesu (Windows). None, jeśli się nie da."""
    try:
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(wintypes.HANDLE(int(proc._handle)), ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / 1048576
    except Exception:
        pass
    return None


def process_cpu_seconds(proc):
    """Łączny czas CPU procesu w sekundach (Windows)."""
    try:
        from ctypes import wintypes
        c, e, k, u = (ctypes.c_ulonglong() for _ in range(4))
        fn = ctypes.windll.kernel32.GetProcessTimes
        fn.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
        fn.restype = wintypes.BOOL
        if fn(wintypes.HANDLE(int(proc._handle)), ctypes.byref(c), ctypes.byref(e),
              ctypes.byref(k), ctypes.byref(u)):
            return (k.value + u.value) / 1e7
    except Exception:
        pass
    return None


def folder_size(path):
    total = 0
    for d, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
    return total


def read_properties_file(path):
    props = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    props[k.strip()] = v.strip()
    except OSError:
        pass
    return props


def version_key(v):
    m = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?", v or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def detect_mc_version(server_dir):
    """Odczytuje wersję Minecrafta z logu serwera (dla serwerów zainstalowanych wcześniej)."""
    try:
        with open(os.path.join(server_dir, "logs", "latest.log"), encoding="utf-8", errors="replace") as f:
            for _ in range(400):
                line = f.readline()
                if not line:
                    break
                m = (re.search(r"Starting minecraft server version (\S+)", line)
                     or re.search(r"Loading Minecraft (\S+) with Fabric Loader", line))
                if m:
                    return m.group(1)
    except OSError:
        pass
    return None


def rmtree_retry(path, tries=3):
    import stat

    def onerr(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:
            pass

    for _ in range(tries):
        if not os.path.exists(path):
            return True
        shutil.rmtree(path, onerror=onerr)
        if not os.path.exists(path):
            return True
        time.sleep(1)
    return not os.path.exists(path)


def zip_folder(src, zip_path, base, progress=None):
    files = [os.path.join(d, f) for d, _, fs in os.walk(src) for f in fs if f != "session.lock"]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for i, full in enumerate(files):
            try:
                z.write(full, os.path.relpath(full, base))
            except OSError:
                continue
            if progress and i % 25 == 0:
                progress(i / max(1, len(files)))
    if progress:
        progress(1.0)


def switch_server_version(cfg, report, log):
    """Zmiana wersji w wątku tła: buduje NOWY serwer obok starego, przenosi świat/ustawienia,
    a po sukcesie usuwa stary. cfg: type, version, keep_world, ram. Zwraca słownik do CONFIG."""
    old = os.path.normpath(CONFIG.get("server_dir") or DEFAULT_SERVER_DIR)
    if not os.path.isdir(old):
        raise RuntimeError(f"Nie znaleziono folderu serwera: {old}")
    new = old + "__nowy"
    ts = time.strftime("%Y%m%d_%H%M%S")
    props = read_properties_file(os.path.join(old, "server.properties"))
    world = props.get("level-name", "world")
    world_dir = os.path.join(old, world)

    if cfg["keep_world"] and os.path.isdir(world_dir):
        report(0.02, "Tworzenie kopii zapasowej świata…")
        os.makedirs(os.path.join(old, "backups"), exist_ok=True)
        bpath = os.path.join(old, "backups", f"{world}_przed_zmiana_wersji_{ts}.zip")
        zip_folder(world_dir, bpath, old, lambda f: report(0.02 + 0.08 * f, "Tworzenie kopii zapasowej świata…"))
        log(f"Zapisano kopię zapasową świata: {os.path.basename(bpath)}")

    if os.path.exists(new):
        rmtree_retry(new)
    max_players = props.get("max-players", "10")
    inst_cfg = {
        "folder": new, "type": cfg["type"], "version": cfg["version"],
        "motd": props_decode(props.get("motd", "Mój serwer Minecraft")),
        "max_players": int(max_players) if max_players.isdigit() else 10,
        "gamemode": props.get("gamemode", "survival"),
        "difficulty": props.get("difficulty", "normal"),
        "online_mode": props.get("online-mode", "true") == "true",
        "ram": cfg["ram"],
    }
    try:
        res = install_server(inst_cfg, lambda f, m: report(0.10 + 0.70 * f, m), log)
    except Exception:
        rmtree_retry(new)
        raise

    report(0.82, "Przenoszenie świata i ustawień…")

    def move(name, dst_name=None):
        src = os.path.join(old, name)
        if not os.path.exists(src):
            return False
        dst = os.path.join(new, dst_name or name)
        if os.path.isdir(dst):
            rmtree_retry(dst)
        elif os.path.exists(dst):
            os.remove(dst)
        shutil.move(src, dst)
        return True

    content_src = content_dst = None
    try:
        for name in ("server.properties", "ops.json", "whitelist.json", "banned-players.json",
                     "banned-ips.json", "usercache.json", "backups"):
            move(name)
        if cfg["keep_world"] and move(world):
            log(f"Przeniesiono świat „{world}”.")
        if cfg["keep_world"]:
            for extra in ("world_nether", "world_the_end"):
                if move(extra):
                    log(f"Przeniesiono folder „{extra}”.")
        old_dir_name = os.path.basename(MODS_DIR)
        old_content = os.path.join(old, old_dir_name)
        new_kind = SERVER_TYPES.get(cfg["type"], {}).get("kind")
        if os.path.isdir(old_content) and any(f.lower().endswith((".jar", ".jar.disabled"))
                                              for f in os.listdir(old_content)):
            if content_kind() == "plugins" and new_kind == "plugins":
                move(old_dir_name, "plugins")
                log("Pluginy zostały przeniesione do nowego serwera.")
                content_src = content_dst = os.path.join(new, "plugins")
            else:
                move(old_dir_name, f"{old_dir_name}_poprzednie")
                log(f"Stare dodatki przeniesiono do folderu „{old_dir_name}_poprzednie” "
                    "(nowy rodzaj serwera ich nie wczyta).")
                if new_kind in ("mods", "plugins"):
                    content_src = os.path.join(new, f"{old_dir_name}_poprzednie")
                    content_dst = os.path.join(new, content_dirname(cfg["type"]))
    except Exception as e:
        raise RuntimeError(f"Nie udało się przenieść plików ze starego serwera ({e}). "
                           f"Stary serwer pozostał w: {old}, a nowy w: {new}.")

    content_report = None
    if cfg.get("update_content", True) and content_src:
        report(0.85, "Aktualizuję mody i pluginy do nowej wersji…")
        try:
            content_report = migrate_content(content_src, content_dst, cfg["version"], cfg["type"],
                                             lambda f, m: report(0.85 + 0.06 * f, m), log)
        except Exception as e:
            log(f"Aktualizacja modów i pluginów nie powiodła się: {e}")

    report(0.92, "Usuwanie starego serwera…")
    final_dir = old
    if rmtree_retry(old):
        try:
            os.rename(new, old)
        except OSError:
            final_dir = new
            log(f"Nie udało się zmienić nazwy folderu — nowy serwer jest w: {new}")
    else:
        stale = f"{old}__stary_{ts}"
        try:
            os.rename(old, stale)
            os.rename(new, old)
            log(f"Nie udało się całkowicie usunąć starego serwera (pliki w użyciu). Usuń ręcznie folder: {stale}")
        except OSError:
            final_dir = new
            log(f"Stary serwer nie został w pełni usunięty. Nowy serwer jest w: {new}")

    res["server_dir"] = final_dir
    res["content_report"] = content_report
    report(1.0, "Gotowe!")
    return res


# ───────────────────────── Stałe: komendy, flagi JVM, Modrinth ─────────────────────────
COMMANDS = [
    "advancement", "attribute", "ban", "ban-ip", "banlist", "clear", "clone", "defaultgamemode", "deop",
    "difficulty", "effect", "enchant", "execute", "experience", "fill", "forceload", "function", "gamemode",
    "gamerule", "give", "help", "kick", "kill", "list", "locate", "loot", "msg", "op", "pardon", "pardon-ip",
    "particle", "playsound", "reload", "save-all", "save-off", "save-on", "say", "scoreboard", "seed",
    "setblock", "setidletimeout", "setworldspawn", "spawnpoint", "spectate", "spreadplayers", "stop", "summon",
    "tag", "team", "teleport", "tellraw", "time", "title", "tp", "trigger", "weather", "whitelist",
    "worldborder", "xp",
]

JVM_FLAGS = [
    "-XX:+UseG1GC", "-XX:+ParallelRefProcEnabled", "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions", "-XX:+DisableExplicitGC", "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40", "-XX:G1HeapRegionSize=8M", "-XX:G1ReservePercent=20",
    "-XX:InitiatingHeapOccupancyPercent=15", "-XX:+PerfDisableSharedMem",
]

TASK_KINDS = ["📢  Ogłoszenie na czacie", "⌨  Komenda serwera"]

RE_CHAT = re.compile(r"\]: <([^>]+)> (.*)")
RE_SAY = re.compile(r"\]: \[Server\] (.*)")
RE_IP = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")

MODRINTH = "https://api.modrinth.com/v2"


def fmt_num(n):
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def http_post_json(url, payload, timeout=25):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"User-Agent": UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def modrinth_search(query, mc_version, typ=None):
    info = type_info(typ)
    facets = []
    if info["kind"] == "mods":
        facets.append(["project_type:mod"])
    facets.append([f"categories:{l}" for l in info["loaders"]])
    if mc_version:
        facets.append([f"versions:{mc_version}"])
    params = {"query": query, "facets": json.dumps(facets), "limit": 40,
              "index": "relevance" if query else "downloads"}
    data = http_json(f"{MODRINTH}/search?{urllib.parse.urlencode(params)}", timeout=25)
    skip = ("modpack", "resourcepack", "shader")
    return [h for h in data.get("hits", [])
            if h.get("server_side") != "unsupported" and h.get("project_type") not in skip]


def modrinth_lookup(hashes):
    """Sumy SHA-1 plików -> wersje na Modrinth (słownik hash -> wersja)."""
    if not hashes:
        return {}
    return http_post_json(f"{MODRINTH}/version_files", {"hashes": hashes, "algorithm": "sha1"})


# ───────────────────────── CurseForge (opcjonalne, wymaga własnego klucza API) ─────────────────────────
CURSEFORGE = "https://api.curseforge.com/v1"
CF_GAME = 432
CF_UNIVERSAL_KEY = "$2a$10$bL4bIL5pUWqfcO7KQtnMReakwtfHbNKh6v1uTpKlzhwoueEJQnPnm"
CF_LOADER = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}


def cf_key():
    return (CONFIG.get("curseforge_key") or "").strip()


def cf_enabled():
    return bool(cf_key())


def src_name():
    return "Modrinth i CurseForge" if cf_enabled() else "Modrinth"


def cf_request(path, params=None, payload=None, timeout=25):
    url = CURSEFORGE + path + (("?" + urllib.parse.urlencode(params)) if params else "")
    headers = {"User-Agent": UA, "Accept": "application/json", "x-api-key": cf_key()}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError("klucz API CurseForge jest nieprawidłowy lub wygasł") from e
        raise


def _murmur2(data, seed=1):
    m, r = 0x5BD1E995, 24
    length = len(data)
    h = (seed ^ length) & 0xFFFFFFFF
    i = 0
    while length - i >= 4:
        k = int.from_bytes(data[i:i + 4], "little")
        k = (k * m) & 0xFFFFFFFF
        k ^= k >> r
        k = (k * m) & 0xFFFFFFFF
        h = ((h * m) & 0xFFFFFFFF) ^ k
        i += 4
    rem = length - i
    if rem == 3:
        h ^= data[i + 2] << 16
    if rem >= 2:
        h ^= data[i + 1] << 8
    if rem >= 1:
        h ^= data[i]
        h = (h * m) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * m) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def cf_fingerprint(path):
    """Odcisk pliku w formacie CurseForge: Murmur2 (seed 1) z pominięciem białych znaków."""
    with open(path, "rb") as f:
        data = f.read()
    return _murmur2(data.translate(None, bytes([9, 10, 13, 32])), 1)


def _cf_mc_versions(f):
    return [v for v in f.get("gameVersions", []) if re.match(r"^\d", v)]


def cf_loader_param(loaders):
    """Jedna konkretna wartość modLoaderType albo None (Quilt, pluginy — bez filtra)."""
    found = [CF_LOADER[l] for l in (loaders or []) if l in CF_LOADER]
    return found[0] if len(found) == 1 and "quilt" not in (loaders or []) else None


def curseforge_search(query, mc_version, typ=None):
    info = type_info(typ)
    params = {"gameId": CF_GAME, "classId": 5 if info["kind"] == "plugins" else 6, "pageSize": 40,
              "searchFilter": query}
    if not query:
        params.update(sortField=2, sortOrder="desc")
    if mc_version:
        params["gameVersion"] = mc_version
    lp = cf_loader_param(info["loaders"]) if info["kind"] == "mods" else None
    if lp:
        params["modLoaderType"] = lp
    hits = []
    for m in cf_request("/mods/search", params).get("data", []):
        authors = m.get("authors") or [{}]
        desc = m.get("summary") or ""
        if m.get("allowModDistribution") is False:
            desc = "[pobieranie przez aplikacje zablokowane przez autora] " + desc
        hits.append({"project_id": f"cf:{m['id']}", "slug": f"cf:{m['id']}", "real_slug": m.get("slug"),
                     "title": m.get("name", "?"), "author": authors[0].get("name", "?"),
                     "downloads": m.get("downloadCount", 0), "description": desc,
                     "server_side": "unknown", "project_type": "mod"})
    return hits


def curseforge_best_version(mod_id, mc_version, loaders=None):
    """Najlepszy plik moda na CurseForge w kształcie zgodnym z wersjami Modrinth (files/dependencies)."""
    params = {"gameVersion": mc_version, "pageSize": 50}
    lp = cf_loader_param(loaders)
    if lp:
        params["modLoaderType"] = lp
    files = cf_request(f"/mods/{mod_id}/files", params).get("data", [])
    if loaders and "quilt" in loaders:
        files = [f for f in files if {"Quilt", "Fabric"} & set(f.get("gameVersions", [])) or not any(
            g in f.get("gameVersions", []) for g in ("Forge", "NeoForge"))]
    files = [f for f in files if mc_version in f.get("gameVersions", [])] or files
    if not files:
        return None
    files.sort(key=lambda f: f.get("fileDate") or "", reverse=True)
    pick = next((f for f in files if f.get("releaseType") == 1), files[0])
    sha1 = next((h.get("value") for h in pick.get("hashes", []) if h.get("algo") == 1), None)
    url = pick.get("downloadUrl")
    if not url:
        slug = name = str(mod_id)
        try:
            info = cf_request(f"/mods/{mod_id}").get("data", {})
            name, slug = info.get("name", name), (info.get("links") or {}).get("websiteUrl") or slug
        except Exception:
            pass
        raise RuntimeError(f"autor „{name}” nie pozwala na pobieranie przez aplikacje — pobierz go ręcznie: {slug}")
    deps = [{"project_id": f"cf:{d['modId']}", "dependency_type": "required"}
            for d in pick.get("dependencies", []) if d.get("relationType") == 3 and d.get("modId")]
    return {"id": pick.get("id"), "project_id": f"cf:{mod_id}",
            "version_type": {1: "release", 2: "beta", 3: "alpha"}.get(pick.get("releaseType"), "release"),
            "game_versions": _cf_mc_versions(pick),
            "files": [{"primary": True, "filename": pick["fileName"], "url": url, "hashes": {"sha1": sha1}}],
            "dependencies": deps}


def curseforge_lookup(jars):
    """Rozpoznaje pliki po odcisku w CurseForge. Zwraca {sha1 pliku: pseudo-wersja} jak w Modrinth."""
    if not cf_enabled() or not jars:
        return {}
    fps = {}
    for j in jars:
        try:
            fps[cf_fingerprint(j["path"])] = j
        except OSError:
            continue
    if not fps:
        return {}
    data = cf_request(f"/fingerprints/{CF_GAME}", payload={"fingerprints": list(fps)})
    out = {}
    for m in (data.get("data") or {}).get("exactMatches", []):
        f = m.get("file") or {}
        j = fps.get(f.get("fileFingerprint"))
        if j:
            out[j["sha1"]] = {"project_id": f"cf:{m.get('id') or f.get('modId')}",
                              "game_versions": _cf_mc_versions(f),
                              "loaders": [v.lower() for v in f.get("gameVersions", []) if not re.match(r"^\d", v)],
                              "id": f.get("id")}
    return out


def lookup_jars(jars):
    """Rozpoznaje pliki w Modrinth, a nierozpoznane — w CurseForge (jeśli jest klucz API)."""
    found, err = {}, None
    if jars:
        try:
            found = dict(modrinth_lookup([j["sha1"] for j in jars]) or {})
        except Exception as e:
            err = e
    if cf_enabled():
        missing = [j for j in jars if j["sha1"] not in found]
        if missing:
            try:
                found.update(curseforge_lookup(missing))
                err = None if found else err
            except Exception:
                pass
    if err is not None and not found:
        raise err
    return found


def modrinth_best_version(project, mc_version, loaders=None):  # noqa: F811 — obsługuje też projekty CurseForge ("cf:ID")
    if str(project).startswith("cf:"):
        return curseforge_best_version(str(project)[3:], mc_version, loaders or type_info()["loaders"])
    loaders = loaders or type_info()["loaders"]
    params = {"game_versions": json.dumps([mc_version]), "loaders": json.dumps(loaders)}
    versions = http_json(f"{MODRINTH}/project/{urllib.parse.quote(project)}/version?"
                         f"{urllib.parse.urlencode(params)}", timeout=25)
    if not versions:
        return None
    for v in versions:
        if v.get("version_type") == "release":
            return v
    return versions[0]


def modrinth_find_project(key, mc_version, typ=None):  # noqa: F811 — Modrinth, a potem CurseForge
    """Znajduje identyfikator projektu po slugu/ID albo po dokładnej nazwie. None, jeśli nie ma pewności."""
    key = (key or "").strip()
    if not key:
        return None
    try:
        p = http_json(f"{MODRINTH}/project/{urllib.parse.quote(key)}")
        if p.get("id"):
            return p["id"]
    except Exception:
        pass
    try:
        for h in modrinth_search(key, mc_version, typ):
            if key.lower() in ((h.get("slug") or "").lower(), (h.get("title") or "").lower()):
                return h.get("project_id")
    except Exception:
        pass
    if cf_enabled():
        try:
            for h in curseforge_search(key, mc_version, typ):
                if key.lower() in ((h.get("real_slug") or "").lower(), (h.get("title") or "").lower()):
                    return h["project_id"]
        except Exception:
            pass
    return None


# ───────────────────────── Samo-naprawa: analiza błędów i wymiana modów ─────────────────────────
SKIP_DEPS = {"minecraft", "java", "fabricloader", "fabric-loader", "quilt_loader", "quilt-loader", "forge",
             "neoforge", "fml", "javafml", "lowcodefml", "mixinextras"}


def jar_identity(path):
    """Odczytuje id, nazwę i wersję moda/pluginu z wnętrza pliku .jar."""
    out = {"id": None, "name": None, "version": None}
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())

            def text(n):
                return z.read(n).decode("utf-8", "replace")

            if "fabric.mod.json" in names:
                d = json.loads(text("fabric.mod.json"))
                out.update(id=d.get("id"), name=d.get("name") or d.get("id"), version=str(d.get("version", "")))
            elif "quilt.mod.json" in names:
                q = json.loads(text("quilt.mod.json")).get("quilt_loader", {})
                meta = q.get("metadata") or {}
                out.update(id=q.get("id"), name=meta.get("name") or q.get("id"), version=str(q.get("version", "")))
            else:
                for toml in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                    if toml in names:
                        t = text(toml)
                        mid = re.search(r'modId\s*=\s*"([^"]+)"', t)
                        ver = re.search(r'^\s*version\s*=\s*"([^"]+)"', t, re.M)
                        nm = re.search(r'displayName\s*=\s*"([^"]+)"', t)
                        out.update(id=mid.group(1) if mid else None,
                                   name=(nm.group(1) if nm else None) or (mid.group(1) if mid else None),
                                   version=ver.group(1) if ver else None)
                        return out
                for yml in ("paper-plugin.yml", "plugin.yml"):
                    if yml in names:
                        t = text(yml)
                        nm = re.search(r"^name:\s*['\"]?([^'\"\r\n]+)", t, re.M)
                        ver = re.search(r"^version:\s*['\"]?([^'\"\r\n]+)", t, re.M)
                        nm = nm.group(1).strip() if nm else None
                        out.update(id=nm, name=nm, version=ver.group(1).strip() if ver else None)
                        break
    except Exception:
        pass
    return out


def scan_jars(folder):
    jars = []
    if not os.path.isdir(folder):
        return jars
    for fn in sorted(os.listdir(folder)):
        if not fn.lower().endswith(".jar"):
            continue
        p = os.path.join(folder, fn)
        try:
            h = hashlib.sha1()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            jars.append({"file": fn, "path": p, "sha1": h.hexdigest(), **jar_identity(p)})
        except OSError:
            continue
    return jars


def analyze_failure(text, mc, jars=None):
    """Szuka w logu / raporcie awarii przyczyn niepowodzenia. Zwraca słownik z listą problemów."""
    problems, seen = [], set()
    mc_txt = f"Minecraft {mc}" if mc else "tą wersją Minecrafta"
    mc_with = f"Minecraftem {mc}" if mc else "tą wersją Minecrafta"

    def add(action, ident, name, reason, file=None, from_log=True, soft=False):
        keys = {(action, str(k).lower()) for k in (ident, file) if k} or {(action, str(name or "").lower())}
        if not (ident or name or file) or keys & seen:
            return
        seen.update(keys)
        problems.append({"action": action, "id": ident, "name": name or ident or file, "file": file,
                         "reason": reason, "from_log": from_log, "soft": soft})

    generic = f"nie działa z {mc_with} lub z innym zainstalowanym dodatkiem"

    # — Fabric / Quilt —
    for m in re.finditer(r"Replace mod '([^']+)' \(([^)]+)\)", text):
        add("replace", m.group(2), m.group(1), generic)
    for m in re.finditer(r"-\s*Install ([\w\-\.]+)(?:,|\s|$)", text):
        dep = m.group(1)
        if dep.lower() not in SKIP_DEPS:
            add("install", dep, dep, "brakuje wymaganego dodatku")
    for m in re.finditer(r"Remove mod '([^']+)' \(([^)]+)\)", text):
        add("remove", m.group(2), m.group(1), "powoduje konflikt z innym dodatkiem")
    for m in re.finditer(r"Mod '([^']+)' \(([^)]+)\)[^\n]*? requires [^\n]*? mod '([^']+)' \(([^)]+)\), which is missing", text):
        if m.group(4).lower() not in SKIP_DEPS:
            add("install", m.group(4), m.group(3), f"wymagany przez {m.group(1)}")
    for m in re.finditer(r"of mod '([^']+)' \(([^)]+)\), but only the wrong version is present", text):
        add("replace", m.group(2), m.group(1), "zainstalowana jest zła wersja wymagana przez inny mod")
    for m in re.finditer(r"Mod '([^']+)' \(([^)]+)\)[^\n]*? (?:is incompatible with|conflicts with)", text):
        add("replace", m.group(2), m.group(1), generic)

    # — Forge / NeoForge —
    for m in re.finditer(r"Mod ID: '([^']+)', Requested by: '([^']+)', Expected range: '([^']*)', "
                         r"Actual version: '([^']*)'", text):
        mid, by, rng, act = m.groups()
        if mid.lower() in SKIP_DEPS or mid.lower() in ("minecraft", "forge", "neoforge"):
            add("replace", by, by, f"wymaga {mid} {rng}, a ta wersja serwera to {act}")
        elif act.strip("[] ").upper() == "MISSING":
            add("install", mid, mid, f"wymagany przez {by}")
        else:
            add("replace", mid, mid, f"{by} wymaga wersji {rng}, a zainstalowana jest {act}")
    for m in re.finditer(r"Mod File:\s*([^\r\n]+?\.jar)", text):
        fn = os.path.basename(m.group(1).replace("\\", "/"))
        add("replace", None, fn[:-4], "ten plik zgłosił błąd ładowania", file=fn)
    for m in re.finditer(r"([^\n(]+?) \(([\w\-\.]+)\) has failed to load correctly", text):
        add("replace", m.group(2), m.group(1).strip(), "nie załadował się poprawnie")

    # — Paper / Spigot / Purpur —
    for m in re.finditer(r"Could not load '(?:plugins[/\\])?([^']+\.jar)' in folder 'plugins'", text):
        fn, region = m.group(1), text[m.end():m.end() + 700]
        reason = "nie może się załadować"
        if "Unsupported API version" in region:
            reason = f"jest zbudowany pod inną wersję API niż {mc_txt}"
        elif "UnsupportedClassVersionError" in region:
            reason = "wymaga nowszej Javy"
        elif "InvalidDescriptionException" in region:
            reason = "ma uszkodzony opis (plugin.yml)"
        add("replace", None, fn[:-4], reason, file=fn)
    for m in re.finditer(r"Unknown/missing dependency plugins: \[([^\]]+)\]", text):
        for dep in [d.strip() for d in m.group(1).split(",") if d.strip()]:
            add("install", dep, dep, "wymagany plugin-zależność")
    for m in re.finditer(r"Unknown dependency ([\w\-\.]+)\.", text):
        add("install", m.group(1), m.group(1), "wymagany plugin-zależność")
    for m in re.finditer(r"Could not pass event \w+ to ([\w\-\. ]+?) v?\d[\w\.\-]*", text):
        add("replace", m.group(1).strip(), m.group(1).strip(), "powoduje błędy podczas działania serwera")
    for m in re.finditer(r"Plugin ([\w\-\. ]+?) v\d[\w\.\-]* generated an exception", text):
        add("replace", m.group(1).strip(), m.group(1).strip(), "zgłasza wyjątki podczas działania serwera")
    for m in re.finditer(r"Error occurred while enabling ([\w\-\. ]+?) v?[^\s()]* \(Is it up to date\?\)", text):
        add("replace", m.group(1).strip(), m.group(1).strip(), "nie uruchamia się na tej wersji serwera (zła wersja?)")

    # — Ogólne wskazówki (Mixin, raport awarii) —
    for m in re.finditer(r"Mixin apply for mod ([\w\-\.]+) failed", text):
        add("replace", m.group(1), m.group(1), "nie pasuje do tej wersji gry (błąd Mixin)")
    for m in re.finditer(r"Suspected Mods?:\s*([^\n]+)", text):
        for name, mid in re.findall(r"([^,()]+?)\s*\(([\w\-\.]+)\)", m.group(1)):
            if mid.lower() not in SKIP_DEPS and name.strip().lower() not in ("none", "minecraft"):
                add("replace", mid, name.strip(), "wskazany w raporcie awarii jako podejrzany")

    for jar, why in attribute_errors(text, jars or []):
        add("replace", jar.get("id"), jar.get("name") or jar["file"], why, file=jar["file"], from_log=False, soft=True)

    diag = {"problems": problems, "java": None, "ram": None, "eula": False, "info": [],
            "error_lines": extract_error_lines(text)}
    jm = re.search(r"class file version (\d+)\.\d+\), this version of the Java Runtime only recognizes", text)
    if jm:
        diag["java"] = max(8, int(jm.group(1)) - 44)
    if re.search(r"Could not reserve enough space for object heap|Invalid maximum heap size|"
                 r"There is insufficient memory for the Java Runtime", text):
        diag["ram"] = "down"
    elif re.search(r"OutOfMemoryError: Java heap space", text):
        diag["ram"] = "up"
    if re.search(r"You need to agree to the EULA|eula\.txt", text) and "agree to the EULA" in text:
        diag["eula"] = True
    if re.search(r"Address already in use|FAILED TO BIND TO PORT|Failed to bind to port", text):
        diag["info"].append("Port serwera jest zajęty przez inny program (np. drugi serwer Minecraft). "
                            "Zamknij go albo zmień port w zakładce „Edytor Properties”.")
    return diag


def deep_check(jars, mc, typ):
    """Porównuje pliki z Modrinth: wskazuje dodatki, które nie deklarują zgodności z daną wersją Minecrafta."""
    lookup = lookup_jars(jars)
    problems = []
    for j in jars:
        v = lookup.get(j["sha1"])
        if not v:
            continue
        gv = v.get("game_versions") or []
        if gv and mc not in gv:
            shown = ", ".join(gv[:4]) + ("…" if len(gv) > 4 else "")
            problems.append({"action": "replace", "id": j.get("id"), "name": j.get("name") or j["file"],
                             "file": j["file"], "from_log": False,
                             "reason": f"nie działa z Minecraftem {mc} (autor deklaruje: {shown})"})
    return problems, lookup


def repair_content(diag, mc, typ, progress, log, running=False):
    """Wątek tła: wymienia niekompatybilne dodatki na zgodne wersje z Modrinth. Zwraca podsumowanie."""
    folder = MODS_DIR
    dirname = os.path.basename(folder)
    loaders = SERVER_TYPES[typ]["loaders"]
    backup_dir = os.path.join(SERVER_DIR, f"{dirname}_stare_wersje")
    res = {"replaced": [], "installed": [], "disabled": [], "unresolved": [], "java": None, "ram": None,
           "eula": False, "backup_dir": backup_dir, "pending": []}

    progress(0.03, "Sprawdzam zainstalowane pliki…")
    jars = scan_jars(folder)
    try:
        lookup = diag.get("lookup") or lookup_jars(jars)
    except Exception:
        lookup = {}

    def find_jar(p):
        fn = (p.get("file") or "").lower()
        pid, pname = (p.get("id") or "").lower(), (p.get("name") or "").lower()
        for j in jars:
            if fn and j["file"].lower() == fn:
                return j
        for j in jars:
            if pid and (j.get("id") or "").lower() == pid:
                return j
        for j in jars:
            if pname and pname in ((j.get("name") or "").lower(), (j.get("id") or "").lower(),
                                   j["file"].lower()[:-4]):
                return j
        return None

    def shelve(j):
        os.makedirs(backup_dir, exist_ok=True)
        dst = os.path.join(backup_dir, j["file"])
        if os.path.exists(dst):
            dst = os.path.join(backup_dir, time.strftime("%H%M%S_") + j["file"])
        try:
            shutil.move(j["path"], dst)
        except OSError:
            if not running:
                raise
            res["pending"].append((j["path"], dst))  # plik używany przez serwer — odłożymy po zatrzymaniu
        if j in jars:
            jars.remove(j)

    # 1) Java / RAM / EULA
    if diag.get("java"):
        progress(0.08, f"Przygotowuję Javę {diag['java']}…")
        exe = ensure_java(diag["java"], lambda d, t: None, log)
        CONFIG["java_path"] = exe
        save_config()
        res["java"] = diag["java"]
    if diag.get("ram"):
        total = total_ram_gb()
        res["ram"] = ("down", max(1, int(total * 0.5))) if diag["ram"] == "down" else ("up", min(int(total * 0.75), 16))
    if diag.get("eula"):
        res["eula"] = True

    # 2) Duplikaty tego samego dodatku — zostaje najnowszy
    groups = {}
    for j in jars:
        if j.get("id"):
            groups.setdefault(j["id"].lower(), []).append(j)
    for items in groups.values():
        if len(items) > 1:
            keep = max(items, key=lambda x: (_vt(x.get("version") or "0"), os.path.getmtime(x["path"])))
            for j in items:
                if j is not keep:
                    shelve(j)
                    res["disabled"].append((j["file"], f"duplikat — zostaje {keep['file']}"))

    probs = list(diag["problems"])
    if diag.get("full_check"):
        progress(0.12, "Sprawdzam zgodność wszystkich dodatków…")
        extra = []
        try:
            extra += local_check(jars, mc, typ)
        except Exception:
            pass
        try:
            dprobs, lk = deep_check(jars, mc, typ)
            lookup.update(lk)
            extra += dprobs
        except Exception:
            pass
        known = {x.lower() for p in probs for x in (p.get("id"), p.get("name"), p.get("file")) if x}
        for p in extra:
            if not any((x or "").lower() in known for x in (p.get("id"), p.get("name"), p.get("file"))):
                probs.append(p)
                known |= {x.lower() for x in (p.get("id"), p.get("name"), p.get("file")) if x}
    total = max(1, len(probs))
    for idx, p in enumerate(probs):
        progress(0.15 + 0.8 * idx / total, f"Naprawiam: {p['name']}…")
        try:
            if p["action"] == "install":
                pid = modrinth_find_project(p.get("id") or p.get("name"), mc, typ)
                if not pid:
                    res["unresolved"].append((p["name"], f"nie znaleziono tego dodatku w: {src_name()} — pobierz go ręcznie" + ("" if cf_enabled() else " (dodaj klucz CurseForge w Ustawieniach, by szukać też tam)")))
                    continue
                new = install_modrinth_project(pid, mc, log)
                (res["installed"].extend(new) if new else None)
                if not new:
                    res["unresolved"].append((p["name"], "jest już zainstalowany, ale serwer go nie widzi"))
            elif p["action"] == "remove":
                j = find_jar(p)
                if j:
                    shelve(j)
                    res["disabled"].append((j["file"], p["reason"]))
            else:  # replace
                j = find_jar(p)
                if not j:
                    res["unresolved"].append((p["name"], "nie znaleziono pliku w folderze " + dirname))
                    continue
                ver = lookup.get(j["sha1"])
                pid = ver.get("project_id") if ver else modrinth_find_project(p.get("id") or p.get("name"), mc, typ)
                if not pid:
                    if p.get("from_log"):
                        shelve(j)
                        res["disabled"].append((j["file"], f"nie ma go w: {src_name()} — wyłączony, żeby serwer wstał"))
                    else:
                        res["unresolved"].append((j["file"], f"nie ma go w: {src_name()} — sprawdź ręcznie"))
                    continue
                best = modrinth_best_version(pid, mc, loaders)
                files = (best or {}).get("files") or []
                f = next((x for x in files if x.get("primary")), files[0] if files else None)
                if not best or not f:
                    if p.get("from_log"):
                        shelve(j)
                        res["disabled"].append((j["file"], f"brak wersji dla Minecrafta {mc} — wyłączony"))
                    else:
                        res["unresolved"].append((j["file"], f"brak zgodnej wersji dla Minecrafta {mc}"))
                elif (f.get("hashes") or {}).get("sha1") == j["sha1"]:
                    if p.get("from_log"):
                        shelve(j)
                        res["disabled"].append((j["file"], "to już najnowsza zgodna wersja, a nadal powoduje błąd — wyłączony"))
                    else:
                        res["unresolved"].append((j["file"], "ma już najnowszą zgodną wersję — błąd może mieć inną przyczynę"))
                else:
                    install_modrinth_project(pid, mc, log)
                    shelve(j)
                    res["replaced"].append((j["file"], f["filename"]))
        except Exception as e:
            res["unresolved"].append((p["name"], f"błąd: {e}"))
    progress(1.0, "Gotowe!")
    return res


# ───────────────────────── Okno naprawy niekompatybilnych modów ─────────────────────────
def describe_diag(diag):
    """Zamienia wynik analizy na teksty do okna. Zwraca None, gdy nie ma czego pokazać."""
    plugins = content_kind() == "plugins"
    noun = "plugin" if plugins else "mod"
    mc = diag.get("mc") or "?"
    fatal = diag.get("fatal", True)
    lines, fixable = [], False
    for p in diag["problems"]:
        if p["action"] == "install":
            lines.append(f"📥  {p['name']} — {p['reason']}.   → zostanie pobrany")
        elif p["action"] == "remove":
            lines.append(f"🚫  {p['name']} — {p['reason']}.   → zostanie wyłączony")
        elif p.get("soft"):
            lines.append(f"🔍  {p['name']} — {p['reason']}.")
        else:
            lines.append(f"🔄  {p['name']} — {p['reason']}.   → zostanie zastąpiony zgodną wersją")
        fixable = True
    if diag.get("java"):
        lines.append(f"☕  Dodatek wymaga Javy {diag['java']}.   → pobiorę i ustawię właściwą Javę")
        fixable = True
    if diag.get("ram") == "down":
        lines.append("💾  Za mało pamięci RAM dla ustawionego limitu.   → zmniejszę limit RAM")
        fixable = True
    elif diag.get("ram") == "up":
        lines.append("💾  Serwerowi zabrakło pamięci RAM.   → zwiększę limit RAM")
        fixable = True
    if diag.get("eula"):
        lines.append("📜  Nie zaakceptowano umowy EULA Minecrafta.   → zapytam o akceptację")
        fixable = True
    for i in diag.get("info", []):
        lines.append("ℹ  " + i)
    unknown = bool(diag.get("unknown")) or (fatal and not lines)
    if unknown:
        errs = diag.get("error_lines") or []
        lines.append("Najważniejsze komunikaty z konsoli:")
        lines += ["   " + e for e in errs] or ["   (serwer zakończył pracę bez komunikatu o błędzie w logu)"]
        fixable = fixable or content_kind() != "none"
    elif fatal and diag.get("error_lines"):
        lines.append("")
        lines.append("Z konsoli:")
        lines += ["   " + e[:140] for e in diag["error_lines"][:3]]
    if not lines:
        return None
    hard = [p for p in diag["problems"] if p["action"] in ("replace", "remove") and not p.get("soft")]
    soft = [p for p in diag["problems"] if p.get("soft")]
    has_ins = any(p["action"] == "install" for p in diag["problems"])
    title = "Serwer nie mógł się uruchomić" if fatal else "Serwer działa, ale część dodatków nie działa"
    if hard:
        title += f" — niekompatybilny {noun}"
    elif has_ins:
        title += " — brakuje wymaganego dodatku"
    elif soft:
        title += f" — podejrzany {noun}"
    if hard:
        summary = (f"Wykryłem {noun}, który nie działa z tą wersją serwera (Minecraft {mc}) albo z innym "
                   f"dodatkiem. Kliknij „Napraw teraz”, a pobiorę zgodne wersje z {src_name()} i zastąpię nimi "
                   f"niekompatybilne pliki. Stare pliki zostaną zachowane w osobnym folderze.")
    elif has_ins:
        summary = "Brakuje dodatku wymaganego przez inne. Kliknij „Napraw teraz”, a pobiorę go automatycznie."
    elif soft:
        summary = (f"W błędach z konsoli pojawia się {noun}, który może być przyczyną. Kliknij „Napraw teraz”, "
                   f"a sprawdzę, czy istnieje nowsza wersja zgodna z Minecraftem {mc}, i ją pobiorę.")
    elif unknown and fixable:
        summary = ("Nie znalazłem w logu konkretnego modu ani pluginu, który byłby jednoznaczną przyczyną. "
                   "Kliknij „Napraw teraz”, a sprawdzę wszystkie dodatki pod kątem zgodności z wersją serwera "
                   f"i brakujących zależności (zgodne wersje pobiorę z: {src_name()}). Poniżej najważniejsze błędy z konsoli.")
    elif unknown:
        summary = ("Nie rozpoznałem konkretnej przyczyny. Poniżej najważniejsze komunikaty błędów z konsoli — "
                   "przycisk „Kopiuj log” skopiuje ostatnie linie, żeby łatwo je komuś pokazać.")
    elif fixable:
        summary = "Wykryłem przyczynę problemu. Kliknij „Napraw teraz”, aby ją usunąć."
    else:
        summary = "Wykryłem przyczynę problemu, ale tego nie da się naprawić automatycznie."
    return {"icon": "⚠" if fatal else "ℹ", "title": title, "summary": summary, "lines": lines, "fixable": fixable}


class RepairDialog:
    """Okno na środku aplikacji: co jest niekompatybilne + przycisk „Napraw teraz” / „Zignoruj”."""

    def __init__(self, app, diag, desc):
        self.app, self.diag, self.desc = app, diag, desc
        self.busy = False
        root = app.root
        self.back = tk.Frame(root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        self.card = tk.Frame(self.back, bg=CARD, highlightthickness=2,
                             highlightbackground=AMBER if diag.get("fatal", True) else ACCENT_2)
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=720)
        inner = tk.Frame(self.card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=28, pady=24)
        self.title = tk.Label(inner, text=f"{desc['icon']}  {desc['title']}", font=(FONT, 15, "bold"), bg=CARD,
                              fg=TEXT, wraplength=660, justify="left")
        self.title.pack(anchor="w")
        self.summary = tk.Label(inner, text=desc["summary"], font=(FONT, 10), bg=CARD, fg=MUTED, wraplength=660,
                                justify="left")
        self.summary.pack(anchor="w", pady=(8, 14))
        box = tk.Frame(inner, bg=INPUT, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="x")
        self.text = tk.Text(box, bg=INPUT, fg=TEXT, font=(FONT, 10), relief="flat", bd=0, padx=14, pady=10,
                            wrap="word", state="disabled", spacing1=4, spacing3=2,
                            height=min(11, max(3, len(desc["lines"]) * 2)))
        self.text.pack(fill="x")
        self.set_lines(desc["lines"])
        self.status = tk.Label(inner, text="", font=(FONT, 10, "bold"), bg=CARD, fg=AMBER, wraplength=660,
                               justify="left")
        self.status.pack(anchor="w", pady=(12, 0))
        self.progress = ttk.Progressbar(inner, style="Wiz.Horizontal.TProgressbar", maximum=100)
        self.btns = tk.Frame(inner, bg=CARD)
        self.btns.pack(fill="x", pady=(18, 0))
        self.build_buttons()

    def set_lines(self, lines):
        self.text.config(state="normal")
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", "\n".join(lines))
        self.text.config(state="disabled")

    def build_buttons(self):
        for w in self.btns.winfo_children():
            w.destroy()
        if self.desc["fixable"]:
            RoundedButton(self.btns, "🔧  Napraw teraz", self.fix, bg=GREEN, width=220, height=46,
                          parent_bg=CARD).pack(side="left")
            RoundedButton(self.btns, "Zignoruj", self.ignore, bg=BTN_GREY, width=140, height=46,
                          parent_bg=CARD).pack(side="left", padx=12)
        else:
            RoundedButton(self.btns, "Zamknij", self.close, bg=BTN_GREY, width=140, height=46,
                          parent_bg=CARD).pack(side="left")
        RoundedButton(self.btns, "📋  Kopiuj log", self.copy_log, bg=BTN_GREY, width=140, height=46,
                      parent_bg=CARD).pack(side="right")

    def copy_log(self):
        try:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(self.diag.get("raw_tail") or "\n".join(self.diag.get("error_lines", [])))
            self.status.config(text="📋 Skopiowano ostatnie linie logu do schowka.", fg=MUTED)
        except tk.TclError:
            pass

    def ignore(self):
        if self.busy:
            return
        self.app.repair_ignored.add(self.diag.get("sig", ""))
        self.close()

    def close(self):
        if self.busy:
            return
        self.app.repair_dialog = None
        try:
            self.back.destroy()
        except tk.TclError:
            pass

    def _ui(self, fn):
        self.app.msg_queue.put(("call", fn))

    def fix(self):
        if self.busy:
            return
        if self.diag.get("eula"):
            if not messagebox.askyesno("Umowa EULA",
                                       "Serwer wymaga zaakceptowania umowy licencyjnej Minecrafta (EULA):\n"
                                       "https://aka.ms/MinecraftEULA\n\nCzy ją akceptujesz?"):
                self.diag["eula"] = False
        self.busy = True
        for w in self.btns.winfo_children():
            w.destroy()
        self.progress.pack(fill="x", pady=(8, 0))
        self.status.config(text="⏳ Naprawiam… nie zamykaj programu.", fg=AMBER)
        diag, mc, typ = self.diag, self.diag.get("mc") or CONFIG.get("mc_version") or "", server_type()

        def prog(frac, msg):
            def apply():
                try:
                    self.progress["value"] = frac * 100
                    self.status.config(text="⏳ " + msg, fg=AMBER)
                except tk.TclError:
                    pass
            self._ui(apply)

        def work():
            try:
                if content_kind() == "none" and not (diag.get("java") or diag.get("ram") or diag.get("eula")):
                    raise RuntimeError("Ten serwer nie ma modów ani pluginów do naprawy.")
                res = repair_content(diag, mc, typ, prog, lambda t: self._ui(lambda: self.app.log(f"[Naprawa] {t}\n", "system")))
                self._ui(lambda: self.finish(res, None))
            except Exception as e:
                err = str(e)
                self._ui(lambda: self.finish(None, err))

        threading.Thread(target=work, daemon=True).start()

    def finish(self, res, err):
        self.busy = False
        self.progress.pack_forget()
        if err:
            self.status.config(text="✖ Naprawa nie powiodła się: " + err, fg=RED)
            self.build_close_only()
            return
        lines = []
        for old, new in res["replaced"]:
            lines.append(f"✔  Zaktualizowano: {old}  →  {new}")
        for n in res["installed"]:
            lines.append(f"✔  Pobrano brakujący plik: {n}")
        for f, why in res["disabled"]:
            lines.append(f"🚫  Wyłączono: {f} ({why})")
        if res["java"]:
            lines.append(f"✔  Ustawiono Javę {res['java']}")
        if res["ram"]:
            mode, gb = res["ram"]
            self.app.ram_var.set(str(max(1, gb)))
            lines.append(f"✔  Limit RAM ustawiono na {gb} GB")
        if res["eula"]:
            try:
                with open(os.path.join(SERVER_DIR, "eula.txt"), "w", encoding="utf-8") as f:
                    f.write("# Zaakceptowano przez użytkownika (https://aka.ms/MinecraftEULA)\neula=true\n")
                lines.append("✔  Zaakceptowano EULA")
            except OSError as e:
                lines.append(f"⚠  Nie udało się zapisać eula.txt ({e})")
        for n, why in res["unresolved"]:
            lines.append(f"⚠  {n}: {why}")
        if not lines:
            lines = ["Nie znalazłem niczego do zmiany."]
        if res["replaced"] or res["disabled"]:
            lines.append(f"\nStare pliki są w folderze „{os.path.basename(res['backup_dir'])}” — możesz je przywrócić.")
        self.set_lines(lines)
        self.text.config(height=min(14, max(4, len(lines) + 1)))
        ok = bool(res["replaced"] or res["installed"] or res["java"] or res["ram"] or res["eula"] or res["disabled"])
        self.title.config(text="✔  Naprawa zakończona" if ok else "ℹ  Nic nie zostało zmienione")
        self.summary.config(text="Spróbuj teraz uruchomić serwer ponownie." if ok else
                            "Nie udało się znaleźć zgodnych wersji. Sprawdź wiadomości poniżej.")
        self.status.config(text="", fg=MUTED)
        self.card.config(highlightbackground=GREEN if ok else AMBER)
        self.app.run_log.append(REPAIR_MARK)
        self.app.refresh_mods()
        self.app.add_event("🔧 Samo-naprawa zakończona", "ok" if ok else "warn")
        for w in self.btns.winfo_children():
            w.destroy()
        if ok:
            RoundedButton(self.btns, "▶  Uruchom serwer", self.start_server, bg=GREEN, width=200, height=46,
                          parent_bg=CARD).pack(side="left")
        RoundedButton(self.btns, "Zamknij", self.close, bg=BTN_GREY, width=140, height=46,
                      parent_bg=CARD).pack(side="left", padx=12)

    def build_close_only(self):
        for w in self.btns.winfo_children():
            w.destroy()
        RoundedButton(self.btns, "Zamknij", self.close, bg=BTN_GREY, width=140, height=46,
                      parent_bg=CARD).pack(side="left")

    def start_server(self):
        self.close()
        self.app.start_server()


REPAIR_MARK = "=== [naprawa wykonana] ==="


def install_modrinth_project(project, mc_version, log, visited=None, depth=0, dest_dir=None, loaders=None):
    """Pobiera mod z Modrinth razem z wymaganymi zależnościami. Zwraca listę nowych plików."""
    visited = visited if visited is not None else set()
    if project in visited or depth > 3:
        return []
    visited.add(project)
    dest_dir = dest_dir or MODS_DIR
    ver = modrinth_best_version(project, mc_version, loaders)
    if not ver:
        raise RuntimeError(f"Brak wersji zgodnej z Minecraftem {mc_version} dla projektu „{project}”.")
    files = ver.get("files") or []
    f = next((x for x in files if x.get("primary")), files[0] if files else None)
    if not f:
        raise RuntimeError("Ta wersja moda nie ma pliku do pobrania.")

    installed = []
    for dep in ver.get("dependencies", []):
        if dep.get("dependency_type") != "required":
            continue
        pid = dep.get("project_id")
        if not pid and dep.get("version_id"):
            try:
                pid = http_json(f"{MODRINTH}/version/{dep['version_id']}").get("project_id")
            except Exception:
                pid = None
        if pid:
            installed += install_modrinth_project(pid, mc_version, log, visited, depth + 1, dest_dir, loaders)

    dest = os.path.join(dest_dir, f["filename"])
    if os.path.exists(dest) or os.path.exists(dest + ".disabled"):
        log(f"Już zainstalowany: {f['filename']}")
    else:
        os.makedirs(dest_dir, exist_ok=True)
        log(f"Pobieram {f['filename']}…")
        download_file(f["url"], dest)
        sha1 = (f.get("hashes") or {}).get("sha1")
        if sha1:
            h = hashlib.sha1()
            with open(dest, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != sha1:
                os.remove(dest)
                raise RuntimeError(f"Plik {f['filename']} jest uszkodzony (zła suma kontrolna).")
        installed.append(f["filename"])
    return installed


def migrate_content(src_dir, dst_dir, mc, typ, progress, log):
    """Po zmianie wersji: do każdego moda/pluginu dobiera zgodną wersję (Modrinth), pobiera ją razem
    z wymaganymi zależnościami do dst_dir. Gdy src_dir == dst_dir (pluginy), stare pliki są odkładane."""
    loaders = SERVER_TYPES[typ]["loaders"]
    rep = {"updated": [], "kept": [], "no_version": [], "unknown": [], "errors": [], "deps": []}
    in_place = os.path.abspath(src_dir) == os.path.abspath(dst_dir)
    jars = scan_jars(src_dir)
    if not jars:
        return rep
    progress(0.0, f"Sprawdzam mody i pluginy w: {src_name()}…")
    try:
        lookup = lookup_jars(jars)
    except Exception as e:
        lookup = {}
        rep["errors"].append(("Modrinth", f"brak połączenia ({e})"))
    backup_dir = dst_dir.rstrip("\\/") + "_stare_wersje"
    visited = set()
    for i, j in enumerate(jars):
        name = j.get("name") or j["file"]
        progress(i / len(jars), f"Aktualizuję: {name}")
        v = lookup.get(j["sha1"])
        pid = v.get("project_id") if v else None
        if not pid:
            pid = modrinth_find_project(j.get("id") or "", mc, typ)
        if not pid:
            rep["unknown"].append(name)
            continue
        try:
            best = modrinth_best_version(pid, mc, loaders)
            files = (best or {}).get("files") or []
            f = next((x for x in files if x.get("primary")), files[0] if files else None)
            if not best or not f:
                rep["no_version"].append(name)
                continue
            if in_place and (f.get("hashes") or {}).get("sha1") == j["sha1"]:
                rep["kept"].append(name)
                continue
            visited.discard(pid)
            new = install_modrinth_project(pid, mc, log, visited, 0, dst_dir, loaders)
            rep["updated"].append((j["file"], f["filename"]))
            rep["deps"] += [n for n in new if n != f["filename"]]
            if in_place and f["filename"] != j["file"]:
                try:
                    os.makedirs(backup_dir, exist_ok=True)
                    shutil.move(j["path"], os.path.join(backup_dir, j["file"]))
                except OSError as e:
                    rep["errors"].append((j["file"], f"nie udało się odłożyć starego pliku ({e})"))
        except Exception as e:
            rep["errors"].append((name, str(e)))
    progress(1.0, "Gotowe")
    return rep


def format_content_report(rep):
    if not rep:
        return ""
    lines = []
    if rep["updated"]:
        lines.append(f"✔ Zaktualizowano do nowej wersji: {len(rep['updated'])}")
    if rep["deps"]:
        lines.append(f"✔ Dopobrano wymagane zależności: {len(set(rep['deps']))}")
    if rep["kept"]:
        lines.append(f"✔ Już zgodne, bez zmian: {len(rep['kept'])}")
    short = lambda names: ", ".join(names[:6]) + ("…" if len(names) > 6 else "")
    if rep["no_version"]:
        lines.append(f"⚠ Brak zgodnej wersji (nie zadziałają): {short(rep['no_version'])}")
    if rep["unknown"]:
        lines.append(f"⚠ Nieznane w {src_name()} — dodaj ręcznie: {short(rep['unknown'])}")
    if rep["errors"]:
        lines.append("⚠ Błędy: " + "; ".join(f"{n}: {e}" for n, e in rep["errors"][:3]))
    return ("\n\n" + "\n".join(lines)) if lines else ""


def repair_summary_lines(res):
    lines = []
    for old, new in res["replaced"]:
        lines.append(f"✔  Zaktualizowano: {old}  →  {new}")
    for n in res["installed"]:
        lines.append(f"✔  Pobrano brakujący plik: {n}")
    for f, why in res["disabled"]:
        lines.append(f"🚫  Wyłączono: {f} ({why})")
    for n, why in res["unresolved"]:
        lines.append(f"⚠  {n}: {why}")
    if res.get("pending"):
        lines.append("\nNiektóre stare pliki są teraz używane przez serwer — zostaną odłożone po jego zatrzymaniu.")
    if res["replaced"] or res["disabled"]:
        lines.append(f"Stare pliki są w folderze „{os.path.basename(res['backup_dir'])}”.")
    return lines or ["Nie znalazłem niczego do zmiany."]


class NoticeDialog:
    """Powiadomienie na środku aplikacji: co zostało zrobione (np. po automatycznej naprawie)."""

    def __init__(self, app, icon, title, summary, lines, buttons, color=None):
        self.app = app
        if getattr(app, "notice_dialog", None):
            app.notice_dialog.close()
        app.notice_dialog = self
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=color or GREEN)
        card.place(relx=0.5, rely=0.5, anchor="center", width=720)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=28, pady=24)
        tk.Label(inner, text=f"{icon}  {title}", font=(FONT, 15, "bold"), bg=CARD, fg=TEXT, wraplength=660,
                 justify="left").pack(anchor="w")
        tk.Label(inner, text=summary, font=(FONT, 10), bg=CARD, fg=MUTED, wraplength=660,
                 justify="left").pack(anchor="w", pady=(8, 14))
        box = tk.Frame(inner, bg=INPUT, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="x")
        text = tk.Text(box, bg=INPUT, fg=TEXT, font=(FONT, 10), relief="flat", bd=0, padx=14, pady=10, wrap="word",
                       spacing1=4, height=min(14, max(3, len(lines) + 1)))
        text.insert("1.0", "\n".join(lines))
        text.config(state="disabled")
        text.pack(fill="x")
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x", pady=(18, 0))
        for label, cb, bg, width in buttons:
            RoundedButton(row, label, lambda c=cb: self._click(c), bg=bg, width=width, height=46,
                          parent_bg=CARD).pack(side="left", padx=(0, 12))

    def _click(self, cb):
        self.close()
        if cb:
            cb()

    def close(self):
        if getattr(self.app, "notice_dialog", None) is self:
            self.app.notice_dialog = None
        try:
            self.back.destroy()
        except tk.TclError:
            pass


def _safe_to_wipe(path):
    """Czy folder wygląda na serwer Minecraft i da się go bezpiecznie usunąć w całości."""
    p = os.path.normpath(path or "")
    if not p or not os.path.isdir(p):
        return False
    parts = [x for x in re.split(r"[\\/]+", p) if x and not x.endswith(":")]
    if len(parts) < 2 or p.lower() == os.path.normpath(os.path.expanduser("~")).lower():
        return False
    try:
        names = {n.lower() for n in os.listdir(p)}
    except OSError:
        return False
    return bool({"server.properties", "eula.txt", "world", "mods", "plugins"} & names
                or any(n.endswith(".jar") for n in names))


def create_new_server(cfg, old_dir, report, log):
    """Tworzy zupełnie nowy serwer, a po UDANEJ instalacji całkowicie usuwa stary."""
    final = os.path.normpath(cfg["folder"])
    old = os.path.normpath(old_dir) if old_dir else None
    ts = time.strftime("%Y%m%d_%H%M%S")
    tmp = final + "__nowy"
    if os.path.exists(tmp):
        rmtree_retry(tmp)
    try:
        res = install_server(dict(cfg, folder=tmp, port=profile_port({"server_dir": old}) if old else None),
                             lambda f, m: report(0.9 * f, m), log)
    except Exception:
        rmtree_retry(tmp)  # stary serwer zostaje nietknięty
        raise

    report(0.92, "Usuwanie starego serwera…")
    final_dir = final
    if old and os.path.isdir(old):
        if not _safe_to_wipe(old):
            log(f"Uwaga: folder „{old}” nie wygląda na serwer Minecraft — nie usuwam go automatycznie.")
        elif rmtree_retry(old):
            log("Stary serwer został całkowicie usunięty.")
        else:
            stale = f"{old}__stary_{ts}"
            try:
                os.rename(old, stale)
                log(f"Nie udało się usunąć wszystkiego (pliki w użyciu). Usuń ręcznie folder: {stale}")
            except OSError:
                final_dir = tmp
                log(f"Stary serwer nie został w pełni usunięty. Nowy serwer jest w: {tmp}")
    if final_dir == final:
        try:
            if os.path.isdir(final) and not os.listdir(final):
                os.rmdir(final)
            os.rename(tmp, final)
        except OSError:
            final_dir = tmp
            log(f"Nowy serwer został w folderze: {tmp}")
    res["server_dir"] = final_dir
    report(1.0, "Gotowe!")
    return res


class WipeConfirmDialog:
    """Potwierdzenie na środku aplikacji: nowy serwer + całkowite usunięcie starego (wymaga wpisania słowa)."""

    def __init__(self, app, on_confirm):
        self.app, self.on_confirm = app, on_confirm
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=RED)
        card.place(relx=0.5, rely=0.5, anchor="center", width=740)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=28, pady=24)
        tk.Label(inner, text="🗑  Utworzyć nowy serwer i całkowicie usunąć obecny?", font=(FONT, 15, "bold"),
                 bg=CARD, fg=TEXT, wraplength=680, justify="left").pack(anchor="w")
        tk.Label(inner, text=f"Folder obecnego serwera:\n{SERVER_DIR}", font=("Consolas", 10), bg=CARD, fg=AMBER,
                 justify="left", wraplength=680).pack(anchor="w", pady=(10, 2))
        self.size_lbl = tk.Label(inner, text="Liczę rozmiar do usunięcia…", font=(FONT, 9), bg=CARD, fg=MUTED)
        self.size_lbl.pack(anchor="w")
        tk.Label(inner, text="Zostaną bezpowrotnie usunięte: świat gry, mody i pluginy, konfiguracje, whitelista, "
                             "OP, bany oraz backupy znajdujące się w folderze serwera.\n\n"
                             "Nowy serwer powstaje najpierw — stary jest usuwany dopiero po udanej instalacji, więc "
                             "przy błędzie nic nie stracisz. Kopie backupów w „dodatkowym folderze” poza serwerem "
                             "nie są ruszane.", font=(FONT, 10), bg=CARD, fg=TEXT, wraplength=680,
                 justify="left").pack(anchor="w", pady=(12, 14))
        tk.Label(inner, text="Aby potwierdzić, wpisz słowo  USUŃ:", font=(FONT, 10, "bold"), bg=CARD,
                 fg="#f87171").pack(anchor="w")
        self.var = tk.StringVar(value="")
        w, e = make_entry(inner, 18)
        e.config(textvariable=self.var)
        w.pack(anchor="w", pady=(6, 0))
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x", pady=(18, 0))
        self.btn_go = RoundedButton(row, "🗑  Utwórz nowy serwer i usuń stary", self.go, bg=RED, width=340, height=46,
                                    parent_bg=CARD, disabled=True)
        self.btn_go.pack(side="left")
        RoundedButton(row, "Anuluj", self.close, bg=BTN_GREY, width=130, height=46,
                      parent_bg=CARD).pack(side="left", padx=12)
        self.var.trace_add("write", lambda *a: self.btn_go.set_enabled(self.var.get().strip().lower() in ("usuń", "usun")))

        def work():
            size = folder_size(SERVER_DIR) if os.path.isdir(SERVER_DIR) else 0
            app.msg_queue.put(("call", lambda: self._set_size(size)))

        threading.Thread(target=work, daemon=True).start()

    def _set_size(self, size):
        try:
            self.size_lbl.config(text=f"Do usunięcia: {fmt_size(size)}")
        except tk.TclError:
            pass

    def go(self):
        if self.var.get().strip().lower() not in ("usuń", "usun"):
            return
        self.close()
        self.on_confirm()

    def close(self):
        try:
            self.back.destroy()
        except tk.TclError:
            pass


# ───────────────────────── Lokalna kontrola zgodności (bez internetu) ─────────────────────────
BUILTIN_DEPS = {"minecraft", "java", "fabricloader", "fabric-loader", "quilt_loader", "quilt-loader", "forge",
                "neoforge", "fml", "javafml", "lowcodefml", "mixinextras", "mod_loader"}


def version_tuple(s):
    m = re.match(r"^\s*(\d+(?:\.\d+)*)\s*$", s or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _cmp(a, b):
    n = max(len(a), len(b), 3)
    a, b = tuple(a) + (0,) * (n - len(a)), tuple(b) + (0,) * (n - len(b))
    return (a > b) - (a < b)


def _semver_part(part, mct):
    if part in ("", "*", "x", "X"):
        return True
    for pred in part.split():
        m = re.match(r"^(\d+(?:\.\d+)*)\.[xX*]$", pred)
        if m:
            pre = tuple(int(x) for x in m.group(1).split("."))
            if mct[:len(pre)] != pre:
                return False
            continue
        m = re.match(r"^(>=|<=|>|<|=|~|\^)?\s*(\d+(?:\.\d+)*)$", pred)
        if not m:
            return None  # np. wersje testowe — nie umiem ocenić
        op, v = m.group(1) or "=", tuple(int(x) for x in m.group(2).split("."))
        c = _cmp(mct, v)
        if op == "=":
            ok = c == 0
        elif op == ">=":
            ok = c >= 0
        elif op == "<=":
            ok = c <= 0
        elif op == ">":
            ok = c > 0
        elif op == "<":
            ok = c < 0
        elif op == "~":
            up = (v[0], v[1] + 1) if len(v) >= 2 else (v[0] + 1,)
            ok = c >= 0 and _cmp(mct, up) < 0
        else:  # ^
            ok = c >= 0 and _cmp(mct, (v[0] + 1,)) < 0
        if not ok:
            return False
    return True


def mc_in_semver_range(rng, mc):
    """Zakresy w stylu Fabric/Quilt. True / False albo None, gdy nie da się ocenić."""
    mct = version_tuple(mc)
    if mct is None or rng is None:
        return None
    unknown = False
    for alt in (rng if isinstance(rng, list) else [rng]):
        for part in str(alt).split("||"):
            r = _semver_part(part.strip(), mct)
            if r is True:
                return True
            if r is None:
                unknown = True
    return None if unknown else False


def mc_in_maven_range(rng, mc):
    """Zakresy w stylu Forge/NeoForge, np. [1.20.1,1.21). True / False / None."""
    mct = version_tuple(mc)
    if mct is None or not rng or not rng.strip():
        return None
    items = list(re.finditer(r"([\[\(])\s*([^,\]\)]*?)\s*(?:(,)\s*([^,\]\)]*?)\s*)?([\]\)])", rng))
    if not items:
        v = version_tuple(rng.strip())
        return None if v is None else _cmp(mct, v) >= 0
    unknown = False
    for m in items:
        lo_b, lo, comma, hi, hi_b = m.groups()
        ok = True
        if not comma:
            v = version_tuple(lo)
            if v is None:
                unknown = True
                continue
            ok = _cmp(mct, v) == 0
        else:
            if lo:
                v = version_tuple(lo)
                if v is None:
                    unknown = True
                    continue
                c = _cmp(mct, v)
                ok = ok and (c > 0 if lo_b == "(" else c >= 0)
            if hi:
                v = version_tuple(hi)
                if v is None:
                    unknown = True
                    continue
                c = _cmp(mct, v)
                ok = ok and (c < 0 if hi_b == ")" else c <= 0)
        if ok:
            return True
    return None if unknown else False


def _ids_from_fabric_json(d):
    ids = set()
    if d.get("id"):
        ids.add(str(d["id"]).lower())
    for p in d.get("provides") or []:
        ids.add(str(p.get("id") if isinstance(p, dict) else p).lower())
    return ids


def _nested_fabric_ids(data, depth=0):
    ids = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if "fabric.mod.json" in z.namelist():
                d = json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"))
                ids |= _ids_from_fabric_json(d)
                if depth < 2:
                    for e in d.get("jars") or []:
                        fn = e.get("file") if isinstance(e, dict) else None
                        if fn and fn in z.namelist():
                            ids |= _nested_fabric_ids(z.read(fn), depth + 1)
    except Exception:
        pass
    return ids


def parse_forge_deps(text):
    deps = []
    for m in re.finditer(r"\[\[dependencies\.([^\]]+)\]\](.*?)(?=\n\s*\[\[|\Z)", text, re.S):
        body = m.group(2)
        mid = re.search(r'modId\s*=\s*"([^"]+)"', body)
        rng = re.search(r'versionRange\s*=\s*"([^"]*)"', body)
        mand = re.search(r"mandatory\s*=\s*(true|false)", body)
        typ = re.search(r'type\s*=\s*"(\w+)"', body)
        required = (mand.group(1) == "true") if mand else bool(typ and typ.group(1).lower() == "required")
        deps.append({"id": mid.group(1) if mid else None, "range": rng.group(1) if rng else None,
                     "required": required})
    return deps


def parse_plugin_yml(text):
    api = re.search(r"^api-version:\s*['\"]?([\d\.]+)", text, re.M)
    deps = []
    m = re.search(r"^depend:\s*\[(.*?)\]", text, re.M | re.S)
    if m:
        deps = [x.strip(" '\"") for x in m.group(1).split(",") if x.strip(" '\"")]
    else:
        m = re.search(r"^depend:\s*\n((?:[ \t]*-[^\n]*\n?)+)", text, re.M)
        if m:
            deps = [x.strip(" -'\"\t\r") for x in m.group(1).splitlines() if x.strip(" -'\"\t\r")]
    return api.group(1) if api else None, deps


def jar_meta(path):
    """Metadane zgodności z wnętrza pliku: zakres wersji Minecrafta, wymagane zależności, co dostarcza."""
    meta = {"mc_range": None, "mc_kind": None, "deps": [], "provides": set(), "api_version": None, "id": None}
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            text = lambda n: z.read(n).decode("utf-8", "replace")
            if "fabric.mod.json" in names:
                d = json.loads(text("fabric.mod.json"))
                meta["id"] = d.get("id")
                meta["provides"] = _ids_from_fabric_json(d)
                for e in d.get("jars") or []:
                    fn = e.get("file") if isinstance(e, dict) else None
                    if fn and fn in names:
                        meta["provides"] |= _nested_fabric_ids(z.read(fn))
                for k, v in (d.get("depends") or {}).items():
                    if k == "minecraft":
                        meta["mc_range"], meta["mc_kind"] = v, "semver"
                    elif k.lower() not in BUILTIN_DEPS:
                        meta["deps"].append(k)
            elif "quilt.mod.json" in names:
                q = json.loads(text("quilt.mod.json")).get("quilt_loader", {})
                meta["id"] = q.get("id")
                meta["provides"] = {str(q.get("id", "")).lower()} | {
                    str(p.get("id") if isinstance(p, dict) else p).lower() for p in q.get("provides") or []}
                for dep in q.get("depends") or []:
                    did = dep if isinstance(dep, str) else dep.get("id")
                    opt = isinstance(dep, dict) and dep.get("optional")
                    if did == "minecraft" and isinstance(dep, dict):
                        meta["mc_range"], meta["mc_kind"] = dep.get("versions"), "semver"
                    elif did and not opt and did.lower() not in BUILTIN_DEPS:
                        meta["deps"].append(did)
            else:
                for toml in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                    if toml in names:
                        t = text(toml)
                        mid = re.search(r'modId\s*=\s*"([^"]+)"', t)
                        meta["id"] = mid.group(1) if mid else None
                        meta["provides"] = {meta["id"].lower()} if meta["id"] else set()
                        for dep in parse_forge_deps(t):
                            if dep["id"] == "minecraft":
                                meta["mc_range"], meta["mc_kind"] = dep["range"], "maven"
                            elif dep["required"] and dep["id"] and dep["id"].lower() not in BUILTIN_DEPS:
                                meta["deps"].append(dep["id"])
                        return meta
                for yml in ("plugin.yml",):
                    if yml in names:
                        t = text(yml)
                        nm = re.search(r"^name:\s*['\"]?([^'\"\r\n]+)", t, re.M)
                        meta["id"] = nm.group(1).strip() if nm else None
                        meta["provides"] = {meta["id"].lower()} if meta["id"] else set()
                        meta["api_version"], meta["deps"] = parse_plugin_yml(t)
                if "paper-plugin.yml" in names and not meta["id"]:
                    t = text("paper-plugin.yml")
                    nm = re.search(r"^name:\s*['\"]?([^'\"\r\n]+)", t, re.M)
                    meta["id"] = nm.group(1).strip() if nm else None
                    meta["provides"] = {meta["id"].lower()} if meta["id"] else set()
    except Exception:
        pass
    return meta


def local_check(jars, mc, typ):
    """Szybka kontrola offline: zakres wersji Minecrafta, brakujące zależności, wersja API pluginów."""
    probs = []
    if not mc or version_tuple(mc) is None:
        return probs
    metas = {j["file"]: jar_meta(j["path"]) for j in jars}
    provided = set()
    for j in jars:
        provided |= {x.lower() for x in metas[j["file"]]["provides"]}
        if j.get("id"):
            provided.add(j["id"].lower())
    seen_missing = set()
    for j in jars:
        m = metas[j["file"]]
        name = j.get("name") or j["file"]
        if m["mc_range"] is not None:
            ok = (mc_in_maven_range(m["mc_range"], mc) if m["mc_kind"] == "maven"
                  else mc_in_semver_range(m["mc_range"], mc))
            if ok is False:
                shown = m["mc_range"] if isinstance(m["mc_range"], str) else " lub ".join(map(str, m["mc_range"]))
                probs.append({"action": "replace", "id": j.get("id"), "name": name, "file": j["file"],
                              "reason": f"wymaga Minecrafta {shown}, a ten serwer ma {mc}", "from_log": False})
                continue
        if m["api_version"] and version_tuple(m["api_version"]):
            api, srv = version_tuple(m["api_version"]), version_tuple(mc)
            if api > srv[:len(api)]:
                probs.append({"action": "replace", "id": j.get("id"), "name": name, "file": j["file"],
                              "reason": f"wymaga API Minecrafta {m['api_version']}, a serwer ma {mc}", "from_log": False})
                continue
        for dep in m["deps"]:
            if dep.lower() not in provided and dep.lower() not in seen_missing:
                seen_missing.add(dep.lower())
                probs.append({"action": "install", "id": dep, "name": dep, "file": None,
                              "reason": f"wymagany przez {name}, a nie jest zainstalowany", "from_log": False})
    return probs


FRAMEWORK_PKGS = ("net/minecraft", "com/mojang", "org/spongepowered", "net/fabricmc", "net/minecraftforge",
                  "net/neoforged", "org/bukkit", "io/papermc", "org/apache", "com/google", "org/objectweb",
                  "java/", "javax/", "kotlin/", "org/slf4j", "org/lwjgl", "io/netty", "it/unimi", "META-INF")


def attribute_errors(text, jars):
    """Szuka w logu śladów wskazujących konkretny mod/plugin (nazwy w komunikatach, ślad stosu)."""
    if not jars:
        return []
    keys = {}
    for j in jars:
        for k in (j.get("id"), j.get("name"), j["file"][:-4]):
            if k:
                keys[str(k).lower()] = j
    score, why = {}, {}

    def hit(key, reason, weight=3):
        j = keys.get((key or "").strip().lower())
        if j:
            score[j["file"]] = score.get(j["file"], 0) + weight
            why.setdefault(j["file"], reason)

    for m in re.finditer(r"from mod ([\w\-\.]+)\]", text):
        hit(m.group(1), "wskazany przez błąd Mixin")
    for m in re.finditer(r"Mixin apply for mod ([\w\-\.]+) failed", text):
        hit(m.group(1), "wskazany przez błąd Mixin")
    for m in re.finditer(r"/ERROR\] \(([^)\n]+)\)", text):
        hit(m.group(1), "zgłasza błąd w konsoli")
    for m in re.finditer(r"/ERROR\] \[([\w\-\.]+)/[^\]]*\]", text):
        hit(m.group(1), "zgłasza błąd w konsoli")
    for m in re.finditer(r"/ERROR\]: \[([\w\-\. ]+)\]", text):
        hit(m.group(1), "zgłasza błąd w konsoli")
    for m in re.finditer(r"(?:Could not pass event \w+ to|Error occurred while enabling|Disabling|disabled due to) ([\w\-\.]+)", text):
        hit(m.group(1), "powoduje błąd podczas pracy")

    by_file = {j["file"].lower(): j for j in jars}
    for m in re.finditer(r"~\[([^\]\s:]+\.jar):", text):
        j = by_file.get(m.group(1).lower())
        if j:
            score[j["file"]] = score.get(j["file"], 0) + 1
            why.setdefault(j["file"], "w śladzie błędu występuje kod tego dodatku")
    for m in re.finditer(r"^\s*at ([^\s/(]+\.jar)/", text, re.M):
        j = by_file.get(m.group(1).lower())
        if j:
            score[j["file"]] = score.get(j["file"], 0) + 1
            why.setdefault(j["file"], "w śladzie błędu występuje kod tego dodatku")

    frames = re.findall(r"^\s*at (?:[^\s/(]+/)?([\w\.$]+)\.[\w$<>]+\(", text, re.M)
    if frames:
        index = {}
        for j in jars:
            try:
                with zipfile.ZipFile(j["path"]) as z:
                    pk = set()
                    for n in z.namelist():
                        if n.endswith(".class") and not n.startswith(FRAMEWORK_PKGS):
                            parts = n.split("/")[:-1]
                            if len(parts) >= 2:
                                pk.add("/".join(parts[:min(4, len(parts))]))
                    index[j["file"]] = (j, pk)
            except Exception:
                continue
        for fr in frames:
            path = fr.replace(".", "/")
            for fn, (j, pk) in index.items():
                if any(path.startswith(p + "/") or path == p for p in pk):
                    score[fn] = score.get(fn, 0) + 1
                    why.setdefault(fn, "kod tego dodatku występuje w śladzie błędu")
                    break
    if not score:
        return []
    top = max(score.values())
    byfile = {j["file"]: j for j in jars}
    picked = sorted((f for f, s in score.items() if s >= max(1, top // 2)), key=lambda f: -score[f])[:5]
    return [(byfile[f], why[f]) for f in picked]


def extract_error_lines(text, limit=8):
    keys = ("ERROR", "Exception", "Caused by", "FATAL", "Error:", "Incompatible mods", "Failed to",
            "Unsupported", "Could not", "Unable to")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    picked = []
    for l in lines:
        if any(k in l for k in keys) and l not in picked:
            picked.append(l)
    if not picked:
        picked = lines[-limit:]
    if len(picked) > limit:
        picked = picked[:limit // 2] + picked[-(limit - limit // 2):]
    return [l[:220] for l in picked]


# ───────────────────────── Playit.gg: tunel, gdy router nie ma UPnP ─────────────────────────
PLAYIT_RELEASES = "https://api.github.com/repos/playit-cloud/playit-agent/releases/latest"
PLAYIT_DIRECT = "https://github.com/playit-cloud/playit-agent/releases/latest/download/"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
CLAIM_RE = re.compile(r"https://playit\.gg/claim/[\w\-]+")
ADDR_RE = re.compile(r"\b((?:[a-z0-9\-]+\.)+(?:joinmc\.link|ply\.gg|playit\.plus))(?::(\d{2,5}))?\b", re.I)


def playit_default_exe():
    return os.path.join(APP_DIR, "playit", "playit.exe" if sys.platform.startswith("win") else "playit")


def playit_exe_path():
    p = CONFIG.get("playit_exe")
    if p and os.path.exists(p):
        return p
    if os.path.exists(playit_default_exe()):
        return playit_default_exe()
    return shutil.which("playit")


def playit_parse(line):
    """Z linii wyjścia agenta wyciąga link łączenia konta i adres tunelu (jeśli są)."""
    clean = ANSI_RE.sub("", line)
    claim = CLAIM_RE.search(clean)
    addr = None
    for m in ADDR_RE.finditer(clean):
        host = m.group(1).lower()
        if not host.startswith(("www.", "api.")):
            addr = host + (f":{m.group(2)}" if m.group(2) else "")
            break
    return (claim.group(0) if claim else None), addr


def playit_pick_asset(assets):
    bits = struct.calcsize("P") * 8
    prefs = (["playit-windows-x86_64-signed.exe", "playit-windows-x86_64.exe", "playit-windows-x86-signed.exe",
              "playit-windows-x86.exe"] if bits == 64 else
             ["playit-windows-x86-signed.exe", "playit-windows-x86.exe"])
    by_name = {a.get("name"): a for a in assets}
    for p in prefs:
        if p in by_name:
            return by_name[p]
    for a in assets:
        n = (a.get("name") or "").lower()
        if re.search(r"windows.*\.exe$", n) and "installer" not in n and "arm" not in n:
            return a
    return None


def playit_install(progress=None):
    """Pobiera oficjalnego agenta Playit z GitHuba (portable .exe). Zwraca ścieżkę pliku."""
    if not sys.platform.startswith("win"):
        raise RuntimeError("Automatyczna instalacja działa w Windows. Zainstaluj Playit ze strony playit.gg/download "
                           "i wskaż plik przyciskiem „Wskaż plik…”.")
    url = None
    try:
        asset = playit_pick_asset(http_json(PLAYIT_RELEASES, timeout=20).get("assets", []))
        url = asset.get("browser_download_url") if asset else None
    except Exception:
        url = None
    if not url:
        url = PLAYIT_DIRECT + ("playit-windows-x86_64-signed.exe" if struct.calcsize("P") * 8 == 64
                               else "playit-windows-x86-signed.exe")
    dest = playit_default_exe()
    download_file(url, dest, progress)
    CONFIG["playit_exe"] = dest
    save_config()
    return dest


BORE_RELEASES = "https://api.github.com/repos/ekzhang/bore/releases/latest"
BORE_LISTEN_RE = re.compile(r"listening at ([\w\.\-]+:\d{2,5})")


def playit_kill_orphans(exe):
    """Zamyka „wiszące” procesy agenta z naszego pliku (np. uruchomione wcześniej w ukryciu)."""
    if not sys.platform.startswith("win"):
        return
    path = exe.replace("'", "''")
    ps = f"Get-Process playit -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq '{path}' }} | Stop-Process -Force"
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=20,
                       creationflags=NO_WINDOW)
    except Exception:
        pass


def playit_find_secret():
    """Klucz agenta zapisywany przez Playit po połączeniu konta (playit.toml). None, gdy konta jeszcze nie połączono."""
    exe = playit_exe_path()
    home = os.path.expanduser("~")
    cands = [os.path.join(os.path.dirname(exe), "playit.toml")] if exe else []
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA"), os.path.join(home, ".config"),
                 os.path.join(home, "Library", "Application Support")):
        if base:
            cands.append(os.path.join(base, "playit_gg", "playit.toml"))
    for p in cands:
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                m = re.search(r'secret_key\s*=\s*"([^"]+)"', f.read())
            if m:
                return m.group(1)
        except OSError:
            continue
    return None


def playit_fetch_address(secret):
    """Próba odczytania adresu tunelu z API Playit (po połączeniu konta). None, gdy się nie uda."""
    req = urllib.request.Request("https://api.playit.gg/agents/rundata", data=b"{}", headers={
        "User-Agent": UA, "Content-Type": "application/json", "Authorization": f"Agent {secret}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    d = data.get("data", data) if isinstance(data, dict) else {}
    best = None
    for t in d.get("tunnels", []) or []:
        dom = t.get("custom_domain") or t.get("assigned_domain") or t.get("display_address")
        if not dom:
            continue
        port = t.get("port_start")
        pr = t.get("port")
        if port is None and isinstance(pr, dict):
            port = pr.get("from")
        host = dom if ":" in dom else (dom if (dom.endswith("joinmc.link") or not port or int(port) == 25565)
                                       else f"{dom}:{port}")
        if "minecraft" in str(t.get("tunnel_type") or t.get("name") or "").lower():
            return host
        best = best or host
    return best


class PlayitAgent:
    """Agent Playit uruchamiany w OSOBNYM oknie konsoli — tylko tak działa jego interfejs i sam otwiera przeglądarkę."""

    def __init__(self):
        self.proc = None
        self.address = None
        self.started = 0.0
        self.linked_by_user = False
        self.lines = []
        self.claim_url = None

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, console=True):
        if self.running():
            return
        exe = playit_exe_path()
        if not exe:
            raise RuntimeError("Playit nie jest zainstalowany.")
        playit_kill_orphans(exe)
        self.started = time.time()
        self.proc = subprocess.Popen([exe], cwd=os.path.dirname(exe),
                                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

    def linked(self):
        return self.running() and (self.linked_by_user or bool(playit_find_secret()))

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


def bore_default_exe():
    return os.path.join(APP_DIR, "bore", "bore.exe" if sys.platform.startswith("win") else "bore")


def bore_exe_path():
    p = CONFIG.get("bore_exe")
    if p and os.path.exists(p):
        return p
    if os.path.exists(bore_default_exe()):
        return bore_default_exe()
    return shutil.which("bore")


def bore_pick_asset(assets):
    cands = [a for a in assets if re.search(r"windows.*\.zip$", (a.get("name") or "").lower())]
    for a in cands:
        if re.search(r"x86_64|amd64", a["name"].lower()):
            return a
    return cands[0] if cands else None


def bore_install(progress=None):
    """Pobiera bore (mały, darmowy tunel TCP bez konta). Zwraca ścieżkę bore.exe."""
    if not sys.platform.startswith("win"):
        raise RuntimeError("Automatyczna instalacja działa w Windows. Zainstaluj bore (github.com/ekzhang/bore) "
                           "i wskaż plik przyciskiem „Wskaż plik…”.")
    urls = []
    try:
        asset = bore_pick_asset(http_json(BORE_RELEASES, timeout=20).get("assets", []))
        if asset:
            urls.append(asset["browser_download_url"])
    except Exception:
        pass
    urls += [f"https://github.com/ekzhang/bore/releases/download/v{v}/bore-v{v}-x86_64-pc-windows-msvc.zip"
             for v in ("0.5.3", "0.5.2", "0.5.1")]
    tmp = os.path.join(APP_DIR, "bore", "bore.zip")
    last = None
    for url in urls:
        try:
            download_file(url, tmp, progress)
            break
        except Exception as e:
            last = e
    else:
        raise RuntimeError(f"Nie udało się pobrać bore: {last}")
    dest = bore_default_exe()
    with zipfile.ZipFile(tmp) as z:
        member = next((n for n in z.namelist() if n.lower().endswith("bore.exe")), None)
        if not member:
            raise RuntimeError("W pobranym archiwum nie ma pliku bore.exe.")
        with z.open(member) as src_f, open(dest, "wb") as out:
            shutil.copyfileobj(src_f, out)
    try:
        os.remove(tmp)
    except OSError:
        pass
    CONFIG["bore_exe"] = dest
    save_config()
    return dest


class BoreAgent:
    """Tunel TCP przez publiczny przekaźnik bore.pub: bez konta i bez przeglądarki, adres pojawia się sam."""

    def __init__(self):
        self.proc = None
        self.address = None
        self.lines = []

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, port):
        if self.running():
            return
        exe = bore_exe_path()
        if not exe:
            raise RuntimeError("bore nie jest zainstalowany.")
        self.address, self.lines = None, []
        self.proc = subprocess.Popen([exe, "local", str(port), "--to", "bore.pub"], cwd=os.path.dirname(exe),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, errors="replace", bufsize=1, creationflags=NO_WINDOW)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _reader(self, proc):
        for raw in proc.stdout:
            line = ANSI_RE.sub("", raw).strip()
            if not line:
                continue
            self.lines.append(line)
            del self.lines[:-100]
            m = BORE_LISTEN_RE.search(line)
            if m and proc is self.proc:
                self.address = m.group(1)
        proc.wait()
        if proc is self.proc:
            self.address = None

    def stop(self):
        p, self.proc = self.proc, None
        self.address = None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


PLAYIT = PlayitAgent()
BORE = BoreAgent()


# ───────────────────────── Odczyt logów serwera niezależny od formatu i wersji ─────────────────────────
LOG_PREFIXES = [
    # Vanilla / Forge / NeoForge:  [12:00:00] [Server thread/INFO] [klasa/]: wiadomość
    re.compile(r"^\[\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\]\s*\[[^\]]*\]\s*(?:\[[^\]]*\])?\s*:\s?(.*)$"),
    # Paper / Spigot / Purpur:  [12:00:00 INFO]: wiadomość
    re.compile(r"^\[\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s+[A-Za-z]+\]\s*:\s?(.*)$"),
    # Fabric / Quilt:  [12:00:00] [Server thread/INFO] (Minecraft) wiadomość
    re.compile(r"^\[\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\]\s*\[[^\]]*\]\s*\([^)]*\)\s?(.*)$"),
    # prefiks z datą:  [2025-10-16 12:00:00] [Server thread/INFO]: wiadomość
    re.compile(r"^\[[\d\-T: \.]+\]\s*\[[^\]]*\]\s*(?:\([^)]*\)|\[[^\]]*\])?\s*:?\s?(.*)$"),
    # bez nawiasów:  12:00:00 INFO: wiadomość
    re.compile(r"^\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s+\[?[A-Za-z]+\]?:?\s+(.*)$"),
]
MSG_NAME = r"((?:\[[^\]]*\]\s*)*)([^\s<>\[\]/]{1,40})"
MSG_JOIN = re.compile(r"^(?:\[[^\]]*\]\s*)*([^\s<>\[\]/]{1,40}) joined the game$")
MSG_LEAVE = re.compile(r"^(?:\[[^\]]*\]\s*)*([^\s<>\[\]/]{1,40}) left the game$")
MSG_LOGIN = re.compile(r"^([^\s<>\[\]/]{1,40})\[/?[^\]\s]+\] logged in with entity id")
MSG_LOST = re.compile(r"^([^\s<>\[\]/]{1,40}) lost connection:")
MSG_CHAT = re.compile(r"^(?:\[Not Secure\]\s*)?<([^>\s]{1,48})> (.*)$")
MSG_SAY = re.compile(r"^\[(?:Server|Rcon)\] (.*)$")


def log_message(line):
    """Wyciąga samą treść komunikatu z linii logu — niezależnie od formatu prefiksu (czas, wątek, logger)."""
    s = ANSI_RE.sub("", line).strip()
    for rx in LOG_PREFIXES:
        m = rx.match(s)
        if m:
            return m.group(1).strip()
    return s


def _mc_varint(n):
    n &= 0xFFFFFFFF
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _mc_recv(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("rozłączono")
        buf += chunk
    return buf


def _mc_read_varint(s):
    num = 0
    for i in range(5):
        v = _mc_recv(s, 1)[0]
        num |= (v & 0x7F) << (7 * i)
        if not v & 0x80:
            return num
    raise ValueError("zły VarInt")


def _mc_buf_varint(buf, i):
    num = 0
    for k in range(5):
        v = buf[i]
        i += 1
        num |= (v & 0x7F) << (7 * k)
        if not v & 0x80:
            return num, i
    raise ValueError("zły VarInt")


def mc_ping(port, host="127.0.0.1", timeout=2.0):
    """Zapytanie o status serwera (Server List Ping) — działa w każdej wersji, niezależnie od formatu logów.
    Zwraca {"online": N, "max": M, "names": [...]} albo None."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as s:
            s.settimeout(timeout)
            hb = host.encode()
            hs = b"\x00" + _mc_varint(-1) + _mc_varint(len(hb)) + hb + int(port).to_bytes(2, "big") + _mc_varint(1)
            s.sendall(_mc_varint(len(hs)) + hs + b"\x01\x00")
            payload = _mc_recv(s, _mc_read_varint(s))
            _pid, i = _mc_buf_varint(payload, 0)
            slen, i = _mc_buf_varint(payload, i)
            data = json.loads(payload[i:i + slen].decode("utf-8", "replace"))
        pl = data.get("players") or {}
        return {"online": int(pl.get("online", 0)), "max": int(pl.get("max", 0)),
                "names": [str(x.get("name")) for x in (pl.get("sample") or []) if isinstance(x, dict) and x.get("name")]}
    except Exception:
        return None


# ═════════════════════ ULTRA: wiele serwerów działających jednocześnie ═════════════════════
RT_ATTRS = frozenset({
    "process", "players", "server_ready", "start_time", "stop_requested", "restart_pending", "crash_times",
    "last_save", "last_auto_backup", "last_daily_restart", "_res_prev", "hist_ram", "hist_cpu", "last_res",
    "lag_count", "run_log", "run_started", "pending_shelve", "ping_count", "_last_ping", "_ping_busy",
    "_silent_list_until", "_list_replies", "_list_polls", "_last_list", "task_base", "task_last",
})
RUNTIME_Q = queue.Queue()
RUNTIMES = {}
EVENTS = []


def profile_by_id(sid):
    return next((p for p in CONFIG.get("servers", []) if p.get("id") == sid), None)


class ServerRuntime:
    """Stan jednego serwera (proces, gracze, logi). Żyje poza oknem, więc przetrwa przeładowanie interfejsu."""

    def __init__(self, rid):
        self.id = rid
        self.process = None
        self.players = set()
        self.server_ready = False
        self.start_time = None
        self.stop_requested = False
        self.restart_pending = False
        self.crash_times = []
        self.last_save = time.time()
        self.last_auto_backup = time.time()
        self.last_daily_restart = ""
        self._res_prev = None
        self.hist_ram, self.hist_cpu = [], []
        self.last_res = None
        self.lag_count = 0
        self.run_log = []
        self.run_started = 0.0
        self.pending_shelve = []
        self.ping_count = None
        self._last_ping = 0.0
        self._ping_busy = False
        self._silent_list_until = 0.0
        self._list_replies = 0
        self._list_polls = 0
        self._last_list = 0.0
        self.task_base = time.time()
        self.task_last = {}
        self.state = "offline"
        self.port = 25565
        self.ram_gb = 0
        self.bore = BoreAgent()
        self.tunnel_on = False
        self.empty_since = None
        self.max_players = None
        self.join_times = {}
        self.kicked = {}
        self.sync_phase = None
        self.sync_deadline = 0.0
        self.sync_started = 0.0
        self.last_sync = time.time()
        self.saved_flag = False
        self.force_sync = False

    def running(self):
        return self.process is not None and self.process.poll() is None

    def display_name(self):
        p = profile_by_id(self.id)
        return p.get("name", self.id) if p else self.id


def runtime_for(sid):
    rt = RUNTIMES.get(sid)
    if rt is None:
        rt = RUNTIMES[sid] = ServerRuntime(sid)
    return rt


def running_runtimes():
    return [rt for rt in RUNTIMES.values() if rt.running()]


def fleet_event(name, text, kind="info"):
    EVENTS.append((time.strftime("%H:%M:%S"), name, text, kind))
    del EVENTS[:-300]


def ram_budget_gb():
    total = total_ram_gb()
    return max(1.0, total - max(2.0, total * 0.2))


def ram_used_gb():
    return sum(rt.ram_gb for rt in running_runtimes())


def profile_prop(p, key, default=None):
    try:
        with open(os.path.join(p["server_dir"], "server.properties"), "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip() == key:
                        return v.strip()
    except (OSError, KeyError):
        pass
    return default


def profile_port(p):
    v = profile_prop(p, "server-port")
    return int(v) if v and v.isdigit() else 25565


def set_server_property(server_dir, key, value):
    path = os.path.join(server_dir, "server.properties")
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    done = False
    for i, line in enumerate(lines):
        if line.strip() and not line.strip().startswith("#") and line.split("=", 1)[0].strip() == key:
            lines[i] = f"{key}={value}"
            done = True
    if not done:
        lines.append(f"{key}={value}")
    os.makedirs(server_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def port_busy(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            return s.connect_ex(("127.0.0.1", int(port))) == 0
    except OSError:
        return False


def next_free_port(exclude_id=None, start=25565):
    """Najmniejszy wolny port: nieużywany przez żaden profil, działający serwer ani inny program."""
    used = {profile_port(p) for p in CONFIG.get("servers", []) if p.get("id") != exclude_id and p.get("server_dir")}
    used |= {rt.port for rt in running_runtimes() if rt.id != exclude_id}
    port = start
    while port in used or port_busy(port):
        port += 1
    return port


def resolve_port(profile):
    """Jeśli port serwera zajmuje już inny DZIAŁAJĄCY serwer z tej aplikacji — przydziela wolny i zapisuje go."""
    port = profile_port(profile)
    used = {rt.port for rt in running_runtimes() if rt.id != profile.get("id")}
    if port not in used:
        return port, False
    new = next_free_port(profile.get("id"))
    set_server_property(profile["server_dir"], "server-port", str(new))
    return new, True


def check_launch(profile):
    """Sprawdza limit pamięci. Zwraca komunikat błędu albo None."""
    if CONFIG.get("ignore_ram_limit"):
        return None
    ram = int(profile.get("ram") or 2)
    others = [rt for rt in running_runtimes() if rt.id != profile.get("id")]
    used, budget = sum(rt.ram_gb for rt in others), ram_budget_gb()
    if used + ram > budget + 1e-6:
        names = ", ".join(f"{rt.display_name()} ({rt.ram_gb} GB)" for rt in others) or "—"
        return (f"Za mało wolnej pamięci RAM: ten serwer potrzebuje {ram} GB, a wolne jest "
                f"{max(0.0, budget - used):.1f} GB (limit dla serwerów: {budget:.1f} GB z {total_ram_gb():.1f} GB — "
                f"reszta zostaje dla systemu). Działają: {names}. Zatrzymaj inny serwer albo zmniejsz RAM tego serwera.")
    return None


def build_cmd(profile, ram):
    d = profile["server_dir"]
    jar = os.path.join(d, profile.get("jar_name") or "server.jar")
    jp = profile.get("java_path")
    java = jp if jp and os.path.exists(jp) else "java"
    flags = JVM_FLAGS if CONFIG.get("jvm_flags") else []
    launch = profile.get("launch_args")
    target = list(launch) if launch else ["-jar", jar]
    return [java, f"-Xmx{ram}G", f"-Xms{ram}G", *flags, *target, "nogui"]


def _runtime_reader(rid, proc):
    for line in iter(proc.stdout.readline, ""):
        RUNTIME_Q.put(("rline", (rid, line)))
    proc.wait()
    RUNTIME_Q.put(("rexit", (rid, proc)))


def reset_runtime_for_start(rt, proc, port, ram):
    rt.process, rt.port, rt.ram_gb = proc, port, ram
    rt.stop_requested = False
    rt.server_ready = False
    rt.players = set()
    rt.start_time = time.time()
    rt.state = "starting"
    rt.run_log = []
    rt.run_started = time.time()
    rt.ping_count = None
    rt._list_polls = rt._list_replies = 0
    rt._last_ping = 0.0
    rt.lag_count = 0
    rt.hist_ram, rt.hist_cpu, rt.last_res, rt._res_prev = [], [], None, None
    rt.last_save = rt.last_auto_backup = rt.task_base = time.time()
    rt.task_last = {}
    rt.empty_since = None
    rt.join_times, rt.kicked = {}, {}


def maybe_start_tunnel(rt, profile):
    if profile.get("tunnel_enabled") and bore_exe_path() and not rt.bore.running():
        try:
            rt.bore.start(rt.port)
            rt.tunnel_on = True
        except Exception:
            pass


def launch_profile(p):
    """Uruchamia serwer z profilu w tle (bez przełączania widoku). Zwraca (runtime, błąd)."""
    rt = runtime_for(p["id"])
    if rt.running():
        return rt, None
    jar = os.path.join(p.get("server_dir", ""), p.get("jar_name") or "")
    if not p.get("jar_name") or not os.path.exists(jar):
        return rt, f"Nie znaleziono pliku serwera: {jar}"
    ram = int(p.get("ram") or 2)
    err = check_launch(dict(p, ram=ram))
    if err:
        return rt, err
    port, changed = resolve_port(p)
    if CONFIG.get("enforce_player_cap", True) and not CONFIG.get("cap_allow_ops"):
        n_scrub = scrub_op_limit_bypass(p["server_dir"])
        if n_scrub:
            fleet_event(rt.display_name(), f"🔒 wyłączono obchodzenie limitu graczy dla {n_scrub} operatorów", "warn")
    try:
        proc = subprocess.Popen(build_cmd(p, ram), cwd=p["server_dir"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                errors="replace", creationflags=NO_WINDOW)
    except FileNotFoundError:
        return rt, "Nie znaleziono Javy (polecenie „java”). Zainstaluj Javę albo uruchom serwer raz z jego widoku."
    reset_runtime_for_start(rt, proc, port, ram)
    threading.Thread(target=_runtime_reader, args=(rt.id, proc), daemon=True).start()
    maybe_start_tunnel(rt, p)
    fleet_event(rt.display_name(), "▶ uruchamianie" + (f" (port zmieniony na {port})" if changed else ""), "info")
    return rt, None


def runtime_command(rt, cmd):
    if not rt.running():
        return False
    try:
        rt.process.stdin.write(cmd + "\n")
        rt.process.stdin.flush()
        return True
    except Exception:
        return False


def stop_runtime(rt):
    rt.stop_requested = True
    rt.state = "stopping"
    return runtime_command(rt, "stop")


def detect_server_folder(path):
    """Rozpoznaje typ i wersję istniejącego serwera w folderze. None, gdy to nie wygląda na serwer."""
    if not os.path.isdir(path):
        return None
    names = os.listdir(path)
    low = {n.lower() for n in names}

    def first(prefix):
        return next((n for n in sorted(names) if n.lower().startswith(prefix) and n.lower().endswith(".jar")), None)

    typ = jar = launch = None
    for vendor, t in (("net/neoforged/neoforge", "neoforge"), ("net/minecraftforge/forge", "forge")):
        args = _find_args_file(path, vendor)
        if args:
            rel = os.path.relpath(args, path).replace("\\", "/")
            launch = (["@user_jvm_args.txt"] if "user_jvm_args.txt" in low else []) + ["@" + rel]
            typ, jar = t, rel
            break
    if typ is None:
        for prefix, t in (("quilt-server-launch", "quilt"), ("fabric-server-launch", "fabric"), ("fabric-server", "fabric"),
                          ("purpur", "purpur"), ("paper", "paper"), ("spigot", "spigot"), ("craftbukkit", "spigot")):
            j = first(prefix)
            if j:
                typ, jar = t, j
                break
    if typ is None and "server.jar" in low:
        typ, jar = "vanilla", "server.jar"
    if typ is None:
        return None
    ver = detect_mc_version(path)
    if not ver:
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", jar) if typ not in ("neoforge", "forge", "fabric", "quilt") else None
        ver = m.group(1) if m else None
    if not ver and jar.endswith(".jar"):
        try:
            with zipfile.ZipFile(os.path.join(path, jar)) as z:
                if "version.json" in z.namelist():
                    ver = json.loads(z.read("version.json").decode("utf-8", "replace")).get("id")
        except Exception:
            pass
    return {"server_type": typ, "jar_name": jar, "launch_args": launch, "mc_version": ver}


def import_profile(path, name=None):
    """Dodaje istniejący folder serwera jako nowy profil (bez kopiowania plików)."""
    if len(CONFIG.get("servers", [])) >= MAX_SERVERS:
        raise RuntimeError(f"Osiągnięto limit {MAX_SERVERS} serwerów.")
    path = os.path.normpath(path)
    if any(p.get("server_dir") and _paths_overlap(p["server_dir"], path) for p in all_profiles()):
        raise RuntimeError("Ten folder jest już używany przez inny serwer z listy (albo leży wewnątrz/zawiera go).")
    info = detect_server_folder(path)
    if not info:
        raise RuntimeError("W tym folderze nie znalazłem serwera Minecraft (brak pliku serwera).")
    prof = {"id": new_profile_id(), "name": unique_server_name(name or os.path.basename(path) or None),
            "server_dir": path, "ram": 2, **info}
    CONFIG.setdefault("servers", []).append(prof)
    if profile_port(prof) in {profile_port(p) for p in CONFIG["servers"] if p is not prof and p.get("server_dir")}:
        set_server_property(path, "server-port", str(next_free_port(prof["id"])))
    save_config()
    return prof


def clone_profile(sid, new_name=None, progress=None):
    """Kopiuje cały serwer (świat, mody, ustawienia) do nowego folderu i dodaje jako osobny profil."""
    src = profile_by_id(sid)
    if src is None:
        raise RuntimeError("Nie ma takiego serwera.")
    if len(CONFIG.get("servers", [])) >= MAX_SERVERS:
        raise RuntimeError(f"Osiągnięto limit {MAX_SERVERS} serwerów.")
    rt = RUNTIMES.get(sid)
    if rt and rt.running():
        raise RuntimeError("Zatrzymaj serwer przed klonowaniem (kopiowanie działającego świata mogłoby go uszkodzić).")
    base = os.path.normpath(src["server_dir"]) + "-kopia"
    dst, n = base, 2
    while os.path.exists(dst) or any(_paths_overlap(p.get("server_dir", dst + "x"), dst) for p in all_profiles()
                                     if p.get("server_dir")):
        dst = f"{base}-{n}"
        n += 1
    if progress:
        progress(0.1, "Kopiowanie plików serwera…")
    shutil.copytree(src["server_dir"], dst, ignore=shutil.ignore_patterns("session.lock", "logs", "crash-reports"))
    prof = {k: v for k, v in src.items() if k not in ("id", "name", "server_dir", "peak_players")}
    prof.update(id=new_profile_id(), name=unique_server_name(new_name or f"{src.get('name', 'Serwer')} (kopia)"),
                server_dir=dst)
    CONFIG["servers"].append(prof)
    set_server_property(dst, "server-port", str(next_free_port(prof["id"])))
    save_config()
    if progress:
        progress(1.0, "Gotowe")
    return prof


# ═════════════════════ Synchronizacja z komputerem właściciela (Server.py) ═════════════════════
# Wpisz tu kod połączenia z okna Server.py, jeśli chcesz, aby aplikacja łączyła się sama (klienci nic nie wpisują):
SYNC_SERVER_CODE = ""
SYNC_EXCLUDE_DIRS = frozenset({"logs", "crash-reports", "cache", "backups", ".staging"})
SYNC_EXCLUDE_FILES = frozenset({"session.lock"})
SYNC_INTERVAL = 5 * 60
SYNC = {"client": None, "online": False, "gen": 0, "code": None}
SYNC_STATUS = {}
SYNC_REMOVED = []
SYNC_QUEUED = set()
SYNC_Q = queue.Queue()
SYNC_LOCK = threading.Lock()


class SyncError(Exception):
    def __init__(self, msg, code=0, data=None, net=False):
        super().__init__(msg)
        self.code, self.data, self.net = code, data or {}, net


def parse_sync_code(code):
    """„adres:port/odcisk/klucz” → słownik albo None."""
    code = (code or "").strip()
    if code.lower().startswith("mcsync://"):
        code = code[9:]
    parts = code.split("/")
    host, _, port = parts[0].rpartition(":")
    if not host or not port.isdigit() or not (1 <= int(port) <= 65535):
        return None
    fp = parts[1].lower() if len(parts) > 1 and parts[1] not in ("", "-") else None
    if fp and not re.fullmatch(r"[0-9a-f]{64}", fp):
        return None
    return {"host": host, "port": int(port), "fingerprint": fp, "key": parts[2] if len(parts) > 2 else ""}


def sync_code():
    return (CONFIG.get("sync_code") or SYNC_SERVER_CODE or "").strip()


def sync_configured():
    return parse_sync_code(sync_code()) is not None


class SyncClient:
    def __init__(self, host, port, fingerprint=None, key=""):
        self.host, self.port, self.fp, self.key = host, int(port), fingerprint, key
        self.conn = None
        self.token = self.user = self.verifier = None
        self.lock = threading.RLock()
        self.device = os.environ.get("COMPUTERNAME") or socket.gethostname()

    def _close(self):
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        self.conn = None

    def _connect(self):
        if self.fp:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            conn = http.client.HTTPSConnection(self.host, self.port, context=ctx, timeout=60)
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=60)
        conn.connect()
        if self.fp and hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest() != self.fp:
            conn.close()
            raise SyncError("Odcisk certyfikatu się nie zgadza — to nie jest Twój serwer synchronizacji "
                            "(albo kod połączenia jest nieaktualny).", code=-1)
        return conn

    def _roundtrip(self, method, path, body=None, headers=None):
        for attempt in (0, 1):
            try:
                if self.conn is None:
                    self.conn = self._connect()
                self.conn.request(method, path, body=body, headers=headers or {})
                return self.conn.getresponse()
            except SyncError:
                self._close()
                raise
            except (OSError, http.client.HTTPException) as e:
                self._close()
                if attempt:
                    raise SyncError(f"Brak połączenia z komputerem synchronizacji: {e}", net=True)

    def call(self, method, path, obj=None, auth=True, raw=None, headers=None, _retry=True):
        with self.lock:
            h = {"X-Device": self.device, **(headers or {})}
            if auth and self.token:
                h["Authorization"] = "Bearer " + self.token
            body = raw
            if obj is not None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                h["Content-Type"] = "application/json"
            resp = self._roundtrip(method, path, body, h)
            data = resp.read()
            if resp.status == 401 and auth and _retry and self.verifier and self.user:
                self.login(self.user, self.verifier)
                return self.call(method, path, obj, auth, raw, headers, _retry=False)
            try:
                js = json.loads(data.decode("utf-8")) if data else {}
            except ValueError:
                js = {}
            if resp.status >= 400:
                raise SyncError(js.get("error", f"Błąd {resp.status}"), code=resp.status, data=js)
            return js

    def ping(self):
        return self.call("GET", "/api/ping", auth=False)

    def salt(self, user):
        return self.call("POST", "/api/salt", {"user": user}, auth=False)

    def register_start(self, user, email, salt, iters, verifier):
        return self.call("POST", "/api/register_start", {"user": user, "email": email, "salt": salt, "iters": iters,
                                                          "verifier": verifier, "key": self.key}, auth=False)

    def register_verify(self, user, code):
        return self.call("POST", "/api/register_verify", {"user": user, "code": code}, auth=False)

    def register_resend(self, user):
        return self.call("POST", "/api/register_resend", {"user": user}, auth=False)

    def login(self, user, verifier):
        nonce = self.call("POST", "/api/challenge", {"user": user}, auth=False)["nonce"]
        proof = hmac.new(bytes.fromhex(verifier), nonce.encode(), hashlib.sha256).hexdigest()
        r = self.call("POST", "/api/login", {"user": user, "nonce": nonce, "proof": proof}, auth=False)
        self.token, self.user, self.verifier = r["token"], user, verifier
        return r

    def upload(self, session, rel, fullpath, sha=None):
        size = os.path.getsize(fullpath)
        with open(fullpath, "rb") as f:
            self.call("PUT", f"/api/push/file?session={session}&path={urllib.parse.quote(rel, safe='')}", raw=f,
                      headers={"Content-Length": str(size), **({"X-Sha256": sha} if sha else {})})

    def download(self, sid, rel, dest, expect_sha):
        with self.lock:
            h = {"Authorization": "Bearer " + (self.token or ""), "X-Device": self.device}
            resp = self._roundtrip("GET", f"/api/file?sid={urllib.parse.quote(sid)}&path={urllib.parse.quote(rel, safe='')}", None, h)
            if resp.status != 200:
                data = resp.read()
                try:
                    js = json.loads(data.decode())
                except ValueError:
                    js = {}
                raise SyncError(js.get("error", f"Błąd {resp.status}"), code=resp.status)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".sync-part"
            hh = hashlib.sha256()
            with open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    hh.update(chunk)
        if hh.hexdigest() != expect_sha:
            os.remove(tmp)
            raise SyncError("Pobrany plik jest uszkodzony (zła suma kontrolna).", code=422)
        os.replace(tmp, dest)


def sync_client():
    parsed = parse_sync_code(sync_code())
    if parsed is None:
        SYNC["client"], SYNC["code"] = None, None
        return None
    if SYNC["client"] is None or SYNC["code"] != sync_code():
        SYNC["client"] = SyncClient(parsed["host"], parsed["port"], parsed["fingerprint"], parsed["key"])
        SYNC["code"] = sync_code()
    return SYNC["client"]


# ── stan lokalny kopii ──
def sync_state_path(sid):
    return os.path.join(APP_DIR, "sync_state", f"{sid}.json")


def load_sync_state(sid):
    try:
        with open(sync_state_path(sid), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"rev": 0, "files": {}}


def save_sync_state(sid, state):
    p = sync_state_path(sid)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(p + ".tmp", p)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


SYNC_TRUST_EXT = (".jar",)


def scan_sync_dir(root, cache, trust_all=True):
    """Lista plików serwera: {ścieżka: [rozmiar, sha256]} oraz pamięć podręczna {ścieżka: [rozmiar, mtime_ns, sha256]}.
    trust_all=False (serwer działa): suma z pamięci podręcznej jest używana tylko dla plików .jar — Windows potrafi nie
    odświeżać daty i rozmiaru plików otwartych przez działający serwer, więc reszta jest liczona od nowa."""
    files, newcache = {}, {}
    if not os.path.isdir(root):
        return files, newcache
    for cur, dirs, names in os.walk(root):
        rel_dir = os.path.relpath(cur, root).replace("\\", "/")
        if rel_dir == ".":
            dirs[:] = [d for d in dirs if d not in SYNC_EXCLUDE_DIRS]
        for n in names:
            if n in SYNC_EXCLUDE_FILES or n.endswith(".sync-part"):
                continue
            full = os.path.join(cur, n)
            if os.path.islink(full):
                continue
            rel = n if rel_dir == "." else f"{rel_dir}/{n}"
            c = cache.get(rel)
            try:
                st = os.stat(full)
                if c and c[0] == st.st_size and c[1] == st.st_mtime_ns and (trust_all or n.lower().endswith(SYNC_TRUST_EXT)):
                    sha = c[2]
                else:
                    sha = sha256_of(full)
            except OSError:
                if c:  # plik chwilowo zablokowany — zostaje poprzednia wersja
                    files[rel] = [c[0], c[2]]
                    newcache[rel] = list(c)
                continue
            files[rel] = [st.st_size, sha]
            newcache[rel] = [st.st_size, st.st_mtime_ns, sha]
    return files, newcache


def sync_local_changed(sid, root):
    """Szybkie sprawdzenie (bez liczenia sum) czy lokalny folder różni się od ostatnio zsynchronizowanego."""
    cache = load_sync_state(sid).get("files", {})
    seen = set()
    for cur, dirs, names in os.walk(root):
        rel_dir = os.path.relpath(cur, root).replace("\\", "/")
        if rel_dir == ".":
            dirs[:] = [d for d in dirs if d not in SYNC_EXCLUDE_DIRS]
        for n in names:
            if n in SYNC_EXCLUDE_FILES or n.endswith(".sync-part"):
                continue
            rel = n if rel_dir == "." else f"{rel_dir}/{n}"
            try:
                st = os.stat(os.path.join(cur, n))
            except OSError:
                continue
            c = cache.get(rel)
            if not c or c[0] != st.st_size or c[1] != st.st_mtime_ns:
                return True
            seen.add(rel)
    return seen != set(cache)


SYNC_PROFILE_KEYS = ("name", "server_type", "mc_version", "jar_name", "launch_args", "ram", "tunnel_enabled")


def sync_profile_meta(p):
    return {k: p[k] for k in SYNC_PROFILE_KEYS if k in p}


def sync_push(client, profile, progress=None, running=False):
    """Wysyła zmiany serwera na komputer synchronizacji (tylko zmienione pliki). Zwraca słownik z wynikiem.
    Każdy plik jest najpierw kopiowany do pliku tymczasowego (jedno czytanie, suma liczona w trakcie), więc zmiana pliku
    przez działający serwer w trakcie wysyłki nie psuje kopii."""
    say = progress or (lambda m: None)
    sid, root = profile["id"], profile["server_dir"]
    if not os.path.isdir(root):
        raise SyncError("Folder serwera nie istnieje.")
    st = load_sync_state(sid)
    files, cache = scan_sync_dir(root, st.get("files", {}), trust_all=not running)
    prev = len(st.get("files", {}))
    if prev >= 6 and len(files) < 0.5 * prev:
        raise SyncError("Lokalny folder serwera wygląda na uszkodzony lub opróżniony — wysyłka wstrzymana, "
                        "żeby nie nadpisać dobrej kopii.", code=409, data={"error": "local_shrunk"})
    r = client.call("POST", "/api/push/begin", {"sid": sid, "base_rev": st.get("rev", 0), "profile": sync_profile_meta(profile),
                                                "files": files})
    if r.get("unchanged"):
        save_sync_state(sid, {"rev": r["rev"], "files": cache})
        return {"rev": r["rev"], "sent": 0, "unchanged": True}
    need = r["need"]
    tmpdir = os.path.join(APP_DIR, "sync_tmp", sid)
    os.makedirs(tmpdir, exist_ok=True)
    sent = 0
    try:
        for i, rel in enumerate(need, 1):
            say(f"Wysyłam {profile.get('name', sid)}: {i}/{len(need)} — {rel[-60:]}")
            src = os.path.join(root, *rel.split("/"))
            tmp = os.path.join(tmpdir, "f.part")
            try:
                before = os.stat(src)
                h, size = hashlib.sha256(), 0
                with open(src, "rb") as fi, open(tmp, "wb") as fo:
                    for chunk in iter(lambda: fi.read(1 << 20), b""):
                        h.update(chunk)
                        fo.write(chunk)
                        size += len(chunk)
            except OSError:
                client.call("POST", "/api/push/skip", {"session": r["session"], "path": rel})
                cache.pop(rel, None) if rel not in st.get("files", {}) else cache.__setitem__(rel, st["files"][rel])
                continue
            sha = h.hexdigest()
            client.upload(r["session"], rel, tmp, sha)
            cache[rel] = [size, before.st_mtime_ns, sha]
            sent += 1
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    res = client.call("POST", "/api/push/commit", {"session": r["session"]})
    save_sync_state(sid, {"rev": res["rev"], "files": cache})
    return {"rev": res["rev"], "sent": sent, "deleted": len(r["delete"]), "unchanged": False}


def sync_pull(client, sid, dest, progress=None):
    """Pobiera serwer z komputera synchronizacji do folderu dest (dokładna kopia). Zwraca manifest."""
    say = progress or (lambda m: None)
    mf = client.call("GET", f"/api/manifest?sid={urllib.parse.quote(sid)}")
    files = mf["files"]
    st = load_sync_state(sid)
    local, _ = scan_sync_dir(dest, st.get("files", {}))
    need = [p for p, v in files.items() if local.get(p) != v]
    name = mf.get("meta", {}).get("name", sid)
    for i, rel in enumerate(need, 1):
        say(f"Pobieram {name}: {i}/{len(need)} — {rel[-60:]}")
        for attempt in range(3):
            try:
                client.download(sid, rel, os.path.join(dest, *rel.split("/")), files[rel][1])
                break
            except SyncError as e:
                if attempt == 2 or e.net:
                    raise
    for rel in local:
        if rel not in files:
            try:
                os.remove(os.path.join(dest, *rel.split("/")))
            except OSError:
                pass
    os.makedirs(dest, exist_ok=True)
    _, cache = scan_sync_dir(dest, {})
    save_sync_state(sid, {"rev": mf["rev"], "files": cache})
    return mf


def sync_dest_dir(account_key_, name):
    base = CONFIG.get("sync_root") or os.path.join(os.path.expanduser("~"), "MinecraftServers")
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "serwer").strip(" .") or "serwer"
    path, n = os.path.join(base, account_key_, clean), 2
    while os.path.exists(path) and os.listdir(path) or any(_paths_overlap(p.get("server_dir", path + "x"), path) for p in all_profiles() if p.get("server_dir")):
        path = os.path.join(base, account_key_, f"{clean}-{n}")
        n += 1
    return path


def java_required_for(mc):
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", mc or "")
    if not m:
        return 21
    a, b, c = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if a == 1 and (b < 17):
        return 8
    if a == 1 and (b < 20 or (b == 20 and c < 5)):
        return 17
    return 21


def sync_pull_all(client, key, progress=None):
    """Po zalogowaniu: pobiera serwery konta, których nie ma na tym urządzeniu (albo są starsze). Zwraca podsumowanie."""
    say = progress or (lambda m: None)
    out = {"downloaded": [], "updated": [], "conflicts": [], "errors": [], "removed": []}
    sync_flush_deletes()  # najpierw usunięcia zapamiętane przy braku połączenia — żeby serwer nie wrócił
    resp = client.call("GET", "/api/servers")
    remote, removed = resp["servers"], set(resp.get("removed", []))
    pending = set(CONFIG.get("pending_deletes", {}).get(key, []))
    for sid in sorted(removed):
        local = profile_by_id(sid)
        if local is not None and not (RUNTIMES.get(sid) and RUNTIMES[sid].running()):
            sync_drop_local(sid)
            out["removed"].append((local.get("name", sid), local.get("server_dir", "")))
    for s in remote:
        sid, meta = s["sid"], s.get("profile", {})
        if sid in pending:
            continue
        local = profile_by_id(sid)
        try:
            if local is None:
                dest = sync_dest_dir(key, meta.get("name", sid))
                sync_pull(client, sid, dest, say)
                prof = {"id": sid, "owner": key, "server_dir": dest, **meta}
                prof.setdefault("ram", 2)
                prof.pop("java_path", None)
                CONFIG.setdefault("servers", []).append(prof)
                try:
                    prof["java_path"] = ensure_java(java_required_for(prof.get("mc_version")), lambda d, t: None, say)
                except Exception as e:
                    say(f"Nie udało się przygotować Javy: {e}")
                out["downloaded"].append(meta.get("name", sid))
            elif s["rev"] > load_sync_state(sid).get("rev", 0):
                root = local["server_dir"]
                if os.path.isdir(root) and sync_local_changed(sid, root):
                    aside = f"{root}_konflikt_{time.strftime('%Y%m%d-%H%M%S')}"
                    os.replace(root, aside)
                    save_sync_state(sid, {"rev": 0, "files": {}})
                    out["conflicts"].append((local.get("name", sid), aside))
                sync_pull(client, sid, root, say)
                for k in SYNC_PROFILE_KEYS:
                    if k in meta:
                        local[k] = meta[k]
                out["updated"].append(local.get("name", sid))
        except SyncError as e:
            out["errors"].append(f"{meta.get('name', sid)}: {e}")
    save_config()
    return out


def sync_drop_local(sid):
    """Zdejmuje serwer z listy tego urządzenia (pliki zostają na dysku). Zwraca True, gdy był to aktywny serwer."""
    servers = CONFIG.get("servers", [])
    p = profile_by_id(sid)
    if p is None:
        return False
    servers.remove(p)
    RUNTIMES.pop(sid, None)
    try:
        os.remove(sync_state_path(sid))
    except OSError:
        pass
    was_active = sid == CONFIG.get("active_server")
    if was_active:
        for k in SERVER_KEYS:
            CONFIG.pop(k, None)
        CONFIG["active_server"] = None
        if servers:
            activate_profile(servers[0]["id"])
            apply_paths()
    save_config()
    return was_active


def sync_request_delete(sid):
    """Serwer usunięty w aplikacji ma zniknąć także z komputera synchronizacji. Zapamiętujemy to, więc zadziała nawet
    bez połączenia (po powrocie połączenia albo przy następnym logowaniu)."""
    key = SESSION.get("user")
    if not key or not sync_configured():
        return
    lst = CONFIG.setdefault("pending_deletes", {}).setdefault(key, [])
    if sid not in lst:
        lst.append(sid)
    save_config()
    if SYNC["online"]:
        threading.Thread(target=sync_flush_deletes, daemon=True).start()


def sync_flush_deletes():
    key, client = SESSION.get("user"), SYNC["client"]
    if not (key and client and SYNC["online"]):
        return 0
    done = 0
    for sid in list(CONFIG.get("pending_deletes", {}).get(key, [])):
        try:
            client.call("POST", "/api/delete_server", {"sid": sid})
        except SyncError as e:
            if e.net:
                break
            if e.code != 404:
                continue  # inny błąd — spróbujemy ponownie później
        CONFIG["pending_deletes"][key] = [s for s in CONFIG["pending_deletes"].get(key, []) if s != sid]
        done += 1
        fleet_event("Konto", "☁ serwer usunięty także z komputera synchronizacji", "ok")
    if done:
        save_config()
    return done


def sync_set_status(sid, state, note=""):
    SYNC_STATUS[sid] = (state, time.time(), note)


def sync_push_profile(sid, progress=None):
    """Jedna wysyłka z obsługą błędów (używane przez kolejkę w tle i przy wylogowaniu). Zwraca True/False."""
    client, p = SYNC["client"], profile_by_id(sid)
    if client is None or not SYNC["online"] or p is None:
        return False
    sync_set_status(sid, "busy")
    rt = RUNTIMES.get(sid)
    running = bool(rt and rt.running())
    try:
        try:
            r = sync_push(client, p, progress, running)
        except SyncError as e:
            if e.code != 422:
                raise
            st = load_sync_state(sid)  # uszkodzenie w drodze — jedna powtórka z przeliczeniem wszystkiego od nowa
            save_sync_state(sid, {"rev": st.get("rev", 0), "files": {}})
            r = sync_push(client, p, progress, True)
        sync_set_status(sid, "ok", "bez zmian" if r["unchanged"] else f"wysłano {r['sent']} plików")
        if not r["unchanged"]:
            fleet_event(p.get("name", sid), f"☁ kopia zapisana na komputerze synchronizacji (rewizja {r['rev']}, plików: {r['sent']})", "ok")
        return True
    except SyncError as e:
        if e.net:
            sync_set_status(sid, "offline", str(e))
        elif e.code == 410:
            sync_set_status(sid, "removed", str(e))
            if sid not in SYNC_REMOVED:
                SYNC_REMOVED.append(sid)
            fleet_event(p.get("name", sid), "⚠ ten serwer został usunięty na komputerze synchronizacji — zniknie z listy (pliki zostają na dysku)", "warn")
        elif e.code == 409:
            sync_set_status(sid, "conflict", str(e))
            fleet_event(p.get("name", sid), f"⚠ synchronizacja wstrzymana: {e}", "warn")
        else:
            sync_set_status(sid, "error", str(e))
            fleet_event(p.get("name", sid), f"✖ synchronizacja nie powiodła się: {e}", "err")
    except Exception as e:
        sync_set_status(sid, "error", str(e))
        fleet_event(p.get("name", sid), f"✖ synchronizacja nie powiodła się: {e}", "err")
    return False


def _sync_worker(gen):
    while SYNC["gen"] == gen:
        try:
            sid, cb = SYNC_Q.get(timeout=1)
        except queue.Empty:
            continue
        try:
            ok = sync_push_profile(sid)
        finally:
            SYNC_QUEUED.discard(sid)
        if cb:
            try:
                cb(ok)
            except Exception:
                pass


def sync_start_worker():
    SYNC["gen"] += 1
    threading.Thread(target=_sync_worker, args=(SYNC["gen"],), daemon=True).start()


def sync_enqueue(sid, cb=None):
    if not SYNC["online"]:
        return False
    with SYNC_LOCK:
        if sid in SYNC_QUEUED:
            return False
        SYNC_QUEUED.add(sid)
    SYNC_Q.put((sid, cb))
    return True


def sync_enqueue_auto(sid, cb=None):
    """Wysyłka w tle tylko wtedy, gdy włączona jest automatyczna synchronizacja."""
    return bool(CONFIG.get("auto_sync", True)) and sync_enqueue(sid, cb)


def sync_push_all(progress=None):
    """Synchroniczna wysyłka wszystkich serwerów konta (przy wylogowaniu/zamknięciu)."""
    done = 0
    for p in list(CONFIG.get("servers", [])):
        rt = RUNTIMES.get(p["id"])
        if rt and rt.running():
            continue
        if os.path.isdir(p.get("server_dir", "")) and sync_push_profile(p["id"], progress):
            done += 1
    return done


def sync_stop():
    SYNC["gen"] += 1
    SYNC["online"] = False
    SYNC_STATUS.clear()
    SYNC_QUEUED.clear()
    while not SYNC_Q.empty():
        try:
            SYNC_Q.get_nowait()
        except queue.Empty:
            break


# ── logowanie przez komputer synchronizacji ──
def create_local_account(name, salt, iters, verifier, email=None):
    """Zapisuje lokalną kopię konta (do logowania offline) o dokładnie tych danych, które ma serwer."""
    key = account_key(name)
    acc = accounts().get(key)
    first = not accounts()
    if acc is None:
        acc = accounts()[key] = {"name": name.strip(), "created": time.strftime("%Y-%m-%d %H:%M"), "servers": [], "active_server": None}
        legacy = CONFIG.get("legacy_servers") or []
        if first and legacy:
            acc["servers"] = [dict(p, owner=key) for p in legacy]
            acc["active_server"] = acc["servers"][0].get("id")
            CONFIG["legacy_servers"] = []
    acc.update(salt=salt, iters=iters, hash=verifier, synced=True)
    if email:
        acc.update(email=email.strip().lower(), email_verified=True)
    save_config()
    return key


def sync_authenticate(ident, password, register=False, password2=None):
    """Logowanie (nazwą użytkownika albo e-mailem). Zwraca (klucz, błąd, tryb): 'online' (przez komputer synchronizacji),
    'offline' (z lokalnej kopii konta) albo 'local' (synchronizacja wyłączona)."""
    client = sync_client()
    if client is None:
        key, err = verify_login(ident, password)
        return key, err, "local"
    try:
        info = client.salt(ident)
        if info["exists"]:
            verifier = _hash_pw(password or "", bytes.fromhex(info["salt"]), info["iters"])
            r = client.login(ident.strip(), verifier)
            key = create_local_account(r.get("name") or ident, info["salt"], info["iters"], verifier, r.get("email"))
        else:
            lk, err = verify_login(ident, password)
            if err:
                return None, "Nieprawidłowa nazwa użytkownika lub hasło.", "online"
            if accounts()[lk].get("synced"):
                return None, "To konto zostało usunięte z komputera synchronizacji.", "online"
            return None, ("To konto istnieje tylko na tym urządzeniu i nie ma adresu e-mail. Wybierz „Nowe konto” i załóż je z tą "
                          "samą nazwą użytkownika oraz adresem e-mail — Twoje serwery zostaną zachowane."), "online"
    except SyncError as e:
        if e.net:
            key, err = verify_login(ident, password)
            return (key, err, "offline") if not err else (None, "Brak połączenia z komputerem synchronizacji, a konto "
                                                               "nie jest zapisane na tym urządzeniu.", "offline")
        if e.code == 401:
            return None, "Nieprawidłowa nazwa użytkownika lub hasło.", "online"
        return None, str(e), "online"
    SYNC["online"] = True
    sync_start_worker()
    return key, None, "online"


def sync_register_start(name, email, password, password2):
    """Krok 1 rejestracji: sprawdza dane i prosi komputer synchronizacji o wysłanie kodu e-mail. Zwraca (stan, błąd)."""
    err = validate_username(name) or validate_email(email) or validate_password(password, name)
    if err:
        return None, err
    if password != password2:
        return None, "Hasła nie są takie same."
    salt = os.urandom(16)
    verifier = _hash_pw(password, salt)
    try:
        sync_client().register_start(name.strip(), email.strip(), salt.hex(), PBKDF_ITERS, verifier)
    except SyncError as e:
        return None, str(e)
    return {"name": name.strip(), "email": email.strip().lower(), "salt": salt.hex(), "iters": PBKDF_ITERS, "verifier": verifier}, None


def sync_register_verify(state, code):
    """Krok 2: sprawdza kod; po sukcesie zakłada konto, loguje i zapisuje lokalną kopię. Zwraca (klucz, błąd, info)."""
    client = sync_client()
    try:
        client.register_verify(state["name"], code)
    except SyncError as e:
        return None, str(e), dict(e.data)
    try:
        client.login(state["name"], state["verifier"])
    except SyncError as e:
        return None, str(e), {}
    key = create_local_account(state["name"], state["salt"], state["iters"], state["verifier"], state["email"])
    SYNC["online"] = True
    sync_start_worker()
    return key, None, {}


def sync_register_resend(state):
    """Ponowne wysłanie kodu. Zwraca (sekundy do kolejnego kodu / wymagane oczekiwanie, błąd)."""
    try:
        r = sync_client().register_resend(state["name"])
    except SyncError as e:
        return e.data.get("wait"), str(e)
    return r.get("resend_after", 30), None


def sync_change_password(key, old, new, new2):
    """Zmiana hasła także na komputerze synchronizacji (gdy jest połączony). Zwraca błąd albo None."""
    acc = accounts().get(key)
    if acc is None:
        return "Nie ma takiego konta."
    if SYNC["online"] and SYNC["client"]:
        _k, err = verify_login(acc["name"], old)
        if err:
            return "Obecne hasło jest nieprawidłowe." if "Nieprawidłowa" in err else err
        err = validate_password(new, acc["name"])
        if err:
            return err
        if new != new2:
            return "Nowe hasła nie są takie same."
        salt = os.urandom(16)
        verifier = _hash_pw(new, salt)
        try:
            SYNC["client"].call("POST", "/api/passwd", {"salt": salt.hex(), "iters": PBKDF_ITERS, "verifier": verifier})
        except SyncError as e:
            return f"Nie udało się zmienić hasła na komputerze synchronizacji: {e}"
        acc.update(salt=salt.hex(), iters=PBKDF_ITERS, hash=verifier)
        SYNC["client"].verifier = verifier
        save_config()
        return None
    return change_password(key, old, new, new2)


def sync_resume(key):
    """Zapamiętany użytkownik: loguje do komputera synchronizacji zapisaną sumą hasła (bez pytania o hasło)."""
    client, acc = sync_client(), accounts().get(key)
    if client is None or acc is None:
        return False
    try:
        client.login(acc["name"], acc["hash"])
    except SyncError:
        return False
    SYNC["online"] = True
    sync_start_worker()
    return True


def sync_state_text():
    if SYNC["online"]:
        return "połączono z komputerem synchronizacji"
    return "brak połączenia (tryb offline)" if sync_configured() else "wyłączona (tryb lokalny)"


def sync_link_account(key):
    """Po wpisaniu kodu w oknie konta: loguje bieżące konto do komputera synchronizacji. Zwraca (stan, komunikat)."""
    client, acc = sync_client(), accounts().get(key)
    if client is None or acc is None:
        return "off", "Nieprawidłowy kod połączenia."
    try:
        info = client.salt(acc["name"])
        if not info["exists"]:
            return "missing", ("Połączono z komputerem synchronizacji, ale tego konta nie ma tam jeszcze. Wyloguj się i wybierz "
                               "„Nowe konto” z tą samą nazwą użytkownika oraz adresem e-mail (kod przyjdzie na e-mail) — "
                               "Twoje serwery zostaną zachowane.")
        client.login(acc["name"], acc["hash"])
    except SyncError as e:
        if e.net:
            return "net", f"Kod zapisany, ale nie udało się połączyć: {e}"
        if e.code == 401:
            return "password", ("Konto o tej nazwie istnieje na komputerze synchronizacji, ale z innym hasłem. Wyloguj się i zaloguj "
                                "ponownie (hasłem z komputera synchronizacji).")
        return "error", str(e)
    SYNC["online"] = True
    sync_start_worker()
    return "ok", "✔ Połączono z komputerem synchronizacji."


# ───────────────────────── Paleta kolorów ─────────────────────────
BG = "#0b1020"
SIDEBAR = "#0f1629"
CARD = "#151d33"
CARD_HOVER = "#1b2542"
BORDER = "#222d4a"
INPUT = "#0d1428"
TEXT = "#e2e8f0"
MUTED = "#8b97b3"
ACCENT = "#6366f1"
ACCENT_2 = "#38bdf8"
GREEN = "#22c55e"
RED = "#ef4444"
AMBER = "#f59e0b"
VIOLET = "#8b5cf6"
CONSOLE_BG = "#070b17"
BTN_GREY = "#26314d"

FONT = "Segoe UI"

STATUS = {
    "offline": ("●  OFFLINE", "#3b1219", "#f87171"),
    "starting": ("●  STARTOWANIE", "#33260a", "#fbbf24"),
    "online": ("●  ONLINE", "#0f2e1d", "#4ade80"),
    "stopping": ("●  ZATRZYMYWANIE", "#33260a", "#fbbf24"),
}

RE_JOIN = re.compile(r"\]: (\S+) joined the game")
RE_LEAVE = re.compile(r"\]: (\S+) left the game")
RE_LIST = re.compile(r"There are (\d+)(?: of a max of |/)(\d+) players online:\s*(.*)")

# Sekcje szybkich akcji: (tytuł, [(ikona, nazwa, komenda, kolor)])
QUICK_SECTIONS = [
    ("Czas i pogoda", [
        ("☀️", "Dzień", "time set day", "#eab308"),
        ("🌙", "Noc", "time set night", "#6366f1"),
        ("🕛", "Południe", "time set noon", "#f59e0b"),
        ("🌤", "Pogoda: Słońce", "weather clear", "#38bdf8"),
        ("🌧", "Pogoda: Deszcz", "weather rain", "#0284c7"),
        ("⛈", "Pogoda: Burza", "weather thunder", "#7c3aed"),
    ]),
    ("Świat", [
        ("💾", "Zapisz świat", "save-all", "#22c55e"),
        ("👥", "Lista graczy", "list", "#a855f7"),
        ("🌱", "Seed świata", "seed", "#10b981"),
        ("🧹", "Wyczyść itemy", "kill @e[type=item]", "#f97316"),
        ("🔒", "Wyłącz zapis", "save-off", "#64748b"),
        ("🔓", "Włącz zapis", "save-on", "#14b8a6"),
    ]),
    ("Poziom trudności", [
        ("🕊", "Peaceful", "difficulty peaceful", "#22c55e"),
        ("🙂", "Easy", "difficulty easy", "#84cc16"),
        ("😐", "Normal", "difficulty normal", "#eab308"),
        ("😈", "Hard", "difficulty hard", "#ef4444"),
    ]),
    ("Zasady gry (gamerule)", [
        ("🎒", "Keep inventory: ON", "gamerule keepInventory true", "#22c55e"),
        ("💀", "Keep inventory: OFF", "gamerule keepInventory false", "#ef4444"),
        ("💥", "Mob griefing: OFF", "gamerule mobGriefing false", "#f97316"),
        ("🧟", "Mob griefing: ON", "gamerule mobGriefing true", "#a855f7"),
        ("🌞", "Cykl dnia: ON", "gamerule doDaylightCycle true", "#eab308"),
        ("⏸", "Cykl dnia: OFF", "gamerule doDaylightCycle false", "#64748b"),
    ]),
    ("Serwer — odliczanie i konserwacja", [
        ("⏱", "Stop za 60 s", "@stop60", "#ef4444"),
        ("🔁", "Restart za 60 s", "@restart60", "#f59e0b"),
        ("✋", "Anuluj odliczanie", "@cancel", "#64748b"),
        ("🛠", "Konserwacja: ON", "@maint_on", "#f97316"),
        ("✅", "Konserwacja: OFF", "@maint_off", "#22c55e"),
    ]),
    ("Whitelist i bany", [
        ("📋", "Whitelist: lista", "whitelist list", "#38bdf8"),
        ("✅", "Whitelist: włącz", "whitelist on", "#22c55e"),
        ("⛔", "Whitelist: wyłącz", "whitelist off", "#ef4444"),
        ("🔄", "Przeładuj whitelist", "whitelist reload", "#6366f1"),
        ("🔨", "Lista banów", "banlist", "#dc2626"),
        ("📢", "Ogłoś restart", "say Serwer zostanie wkrótce zrestartowany!", "#f59e0b"),
    ]),
]

# Akcje na graczu: (etykieta, szablon komendy, kolor)
PLAYER_ACTIONS = [
    ("👢 Kick", "kick {p} {r}", AMBER),
    ("🔨 Ban", "ban {p} {r}", RED),
    ("👑 OP", "op {p}", VIOLET),
    ("☠ Zabij", "kill {p}", "#b91c1c"),
    ("🌱 Survival", "gamemode survival {p}", GREEN),
    ("🎨 Creative", "gamemode creative {p}", "#0ea5e9"),
    ("🧭 Adventure", "gamemode adventure {p}", "#ca8a04"),
    ("👻 Spectator", "gamemode spectator {p}", "#6366f1"),
    ("✅ Whitelist +", "whitelist add {p}", GREEN),
    ("❌ Whitelist −", "whitelist remove {p}", RED),
    ("❤ Ulecz", "effect give {p} minecraft:instant_health 1 10", "#ec4899"),
    ("🍗 Nakarm", "effect give {p} minecraft:saturation 1 10", "#f97316"),
    ("✉ Wiadomość", "tell {p} {r}", "#0ea5e9"),
    ("🎒 Zestaw startowy", "give {p} minecraft:stone_sword 1;;give {p} minecraft:stone_pickaxe 1;;give {p} minecraft:stone_axe 1;;give {p} minecraft:stone_shovel 1;;give {p} minecraft:cooked_beef 16;;give {p} minecraft:torch 32", "#84cc16"),
    ("💎 Zestaw diamentowy", "give {p} minecraft:diamond_sword 1;;give {p} minecraft:diamond_pickaxe 1;;give {p} minecraft:diamond_axe 1;;give {p} minecraft:diamond_shovel 1;;give {p} minecraft:diamond_helmet 1;;give {p} minecraft:diamond_chestplate 1;;give {p} minecraft:diamond_leggings 1;;give {p} minecraft:diamond_boots 1", "#06b6d4"),
]

# Pola edytora server.properties
PROP_TEXT = [
    ("motd", "Opis serwera (MOTD)", "A Minecraft Server"),
    ("max-players", "Maks. liczba graczy", "20"),
    ("server-port", "Port serwera", "25565"),
    ("view-distance", "Zasięg widzenia (chunki)", "10"),
    ("simulation-distance", "Zasięg symulacji (chunki)", "10"),
    ("spawn-protection", "Ochrona spawnu (bloki)", "16"),
    ("level-name", "Nazwa świata (folder)", "world"),
    ("level-seed", "Seed świata", ""),
]
PROP_COMBO = [
    ("difficulty", "Poziom trudności", ["peaceful", "easy", "normal", "hard"], "easy"),
    ("gamemode", "Domyślny tryb gry", ["survival", "creative", "adventure", "spectator"], "survival"),
]
PROP_BOOL = [
    ("pvp", "PvP", "true"),
    ("white-list", "Whitelist", "false"),
    ("allow-flight", "Zezwól na latanie", "false"),
    ("hardcore", "Hardcore", "false"),
    ("enable-command-block", "Command blocki", "false"),
    ("spawn-monsters", "Spawn potworów", "true"),
    ("spawn-animals", "Spawn zwierząt", "true"),
    ("allow-nether", "Nether", "true"),
]
PROP_NUMERIC = ["max-players", "server-port", "view-distance", "simulation-distance", "spawn-protection"]


# ───────────────────────── Pomocnicze funkcje ─────────────────────────
def mix(color, other="#ffffff", amount=0.15):
    c1 = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    c2 = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    res = [int(a + (b - a) * amount) for a, b in zip(c1, c2)]
    return "#%02x%02x%02x" % tuple(res)


def round_rect(canvas, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


def fmt_size(n):
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024:.0f} KB"


def make_entry(parent, width=24):
    wrap = tk.Frame(parent, bg=INPUT, highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT_2)
    entry = tk.Entry(wrap, width=width, font=(FONT, 10), bg=INPUT, fg=TEXT,
                     insertbackground="white", relief="flat", bd=0)
    entry.pack(fill="x", padx=10, pady=8)
    return wrap, entry


# ───────────────────────── Własne widżety ─────────────────────────
class RoundedButton(tk.Canvas):
    """Zaokrąglony przycisk z efektem hover."""

    def __init__(self, parent, text, command=None, bg=ACCENT, fg="white",
                 width=140, height=38, radius=10, font=(FONT, 10, "bold"),
                 parent_bg=None, disabled=False):
        parent_bg = parent_bg or parent.cget("bg")
        super().__init__(parent, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0)
        self.command = command
        self.base = bg
        self.fg = fg
        self.w, self.h, self.r = width, height, radius
        self.enabled = not disabled
        self.shape = round_rect(self, 1, 1, width - 1, height - 1, radius, fill=bg, outline="")
        self.label = self.create_text(width / 2, height / 2, text=text, fill=fg, font=font)
        self.bind("<Enter>", lambda e: self._paint(mix(self.base, "#ffffff", 0.15)))
        self.bind("<Leave>", lambda e: self._paint(self.base))
        self.bind("<ButtonPress-1>", lambda e: self._paint(mix(self.base, "#000000", 0.2)))
        self.bind("<ButtonRelease-1>", self._release)
        self._apply_state()

    def _paint(self, color):
        if self.enabled:
            self.itemconfig(self.shape, fill=color)

    def _release(self, event):
        if not self.enabled:
            return
        inside = 0 <= event.x <= self.w and 0 <= event.y <= self.h
        self._paint(mix(self.base, "#ffffff", 0.15) if inside else self.base)
        if inside and self.command:
            self.command()

    def _apply_state(self):
        if self.enabled:
            self.itemconfig(self.shape, fill=self.base)
            self.itemconfig(self.label, fill=self.fg)
            self.config(cursor="hand2")
        else:
            self.itemconfig(self.shape, fill="#1d2640")
            self.itemconfig(self.label, fill="#5b6785")
            self.config(cursor="arrow")

    def set_enabled(self, flag):
        self.enabled = flag
        self._apply_state()

    def set_text(self, text):
        self.itemconfig(self.label, text=text)


class ToggleSwitch(tk.Canvas):
    """Przełącznik w stylu iOS."""

    def __init__(self, parent, command=None, parent_bg=None, off_color="#f97316"):
        parent_bg = parent_bg or parent.cget("bg")
        super().__init__(parent, width=60, height=30, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self.command = command
        self.off_color = off_color
        self.value = False
        self.enabled = True
        self.bind("<Button-1>", self._click)
        self.draw()

    def draw(self):
        self.delete("all")
        if not self.enabled:
            track = "#1d2640"
        else:
            track = GREEN if self.value else self.off_color
        round_rect(self, 2, 3, 58, 27, 12, fill=track, outline="")
        x = 40 if self.value else 20
        self.create_oval(x - 10, 5, x + 10, 25, fill="white", outline="")

    def _click(self, _):
        if self.enabled and self.command:
            self.command()

    def set(self, value, enabled=True):
        self.value = bool(value)
        self.enabled = enabled
        self.draw()


class Stepper(tk.Frame):
    """Kontrolka  −  wartość  +  podpięta pod StringVar/IntVar."""

    def __init__(self, parent, var, lo, hi, step=1, suffix="", parent_bg=CARD):
        super().__init__(parent, bg=parent_bg)
        self.var, self.lo, self.hi, self.step = var, lo, hi, step
        RoundedButton(self, "−", lambda: self.bump(-1), bg=BTN_GREY, width=32, height=32, radius=8,
                      font=(FONT, 12, "bold"), parent_bg=parent_bg).pack(side="left")
        tk.Label(self, textvariable=var, bg=INPUT, fg=TEXT, width=5,
                 font=("Consolas", 11, "bold"), pady=5).pack(side="left", padx=4)
        RoundedButton(self, "+", lambda: self.bump(1), bg=BTN_GREY, width=32, height=32, radius=8,
                      font=(FONT, 12, "bold"), parent_bg=parent_bg).pack(side="left")
        if suffix:
            tk.Label(self, text=suffix, bg=parent_bg, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left", padx=(8, 0))

    def bump(self, direction):
        try:
            val = int(self.var.get())
        except ValueError:
            val = self.lo
        self.var.set(str(max(self.lo, min(self.hi, val + direction * self.step))))


class Card(tk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=CARD, highlightthickness=1,
                         highlightbackground=BORDER, highlightcolor=BORDER, **kw)


class ScrollFrame(tk.Frame):
    """Przewijana ramka (kółko myszy działa tylko nad aktywną stroną)."""

    def __init__(self, parent, bg=BG):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.bind_all("<MouseWheel>", self._on_wheel, add="+")

    def _on_wheel(self, e):
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except (tk.TclError, KeyError):
            return
        while w is not None:
            if w is self:
                if self.inner.winfo_reqheight() > self.canvas.winfo_height():
                    self.canvas.yview_scroll(int(-e.delta / 120), "units")
                return
            w = w.master


# ───────────────────────── Aplikacja ─────────────────────────
class AdvancedMinecraftManager:
    current_page = None
    reload_ui = None
    new_server_ui = None
    add_server_ui = None
    logout_ui = None

    def __getattr__(self, name):
        if name in RT_ATTRS:
            try:
                rt = object.__getattribute__(self, "rt")
            except AttributeError:
                raise AttributeError(name)
            return getattr(rt, name)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        if name in RT_ATTRS:
            d = self.__dict__
            if d.get("_in_init"):
                return  # inicjalizacja okna nie może zerować stanu działających serwerów
            if "rt" in d:
                setattr(d["rt"], name, value)
                return
        object.__setattr__(self, name, value)

    def __init__(self, root):
        object.__setattr__(self, "_in_init", True)
        object.__setattr__(self, "rt", runtime_for(CONFIG.get("active_server") or "default"))
        self.root = root
        self.root.title("Minecraft Server Manager ULTRA")
        self.root.geometry("1100x740")
        self.root.minsize(1040, 660)
        self.root.configure(bg=BG)

        self.process = None
        self.msg_queue = queue.Queue()
        self.start_time = None
        self.history = []
        self.history_idx = 0
        self.nav_items = {}
        self.pages = {}
        self.players = set()
        self.server_ready = False
        self.stop_requested = False
        self.restart_pending = False
        self.crash_times = []
        self.backup_busy = False
        self.last_save = time.time()
        self.last_auto_backup = time.time()
        self.public_ip = ""
        self.addr_labels = []
        self.alive = True
        self._cd_token = 0
        self.last_daily_restart = ""
        self._res_prev = None
        self.hist_len = 120
        self.hist_ram, self.hist_cpu = [], []
        self.last_res = None
        self.lag_count = 0
        self._last_lag_event = 0.0
        self._search_idx = "1.0"
        self._mp, self._mp_t = "?", 0.0
        self.task_base = time.time()
        self.task_last = {}
        self._disk_t = 0.0
        self.disk_warned = False
        self.run_log = []
        self.run_started = 0.0
        self.repair_dialog = None
        self.repair_ignored = set()
        self._ip_busy = False
        self._ip_fail = {}
        self._scan_pending = False
        self._last_scan = 0.0
        self.pending_shelve = []
        self._autofix_done = {}
        self.notice_dialog = None
        self.playit_dialog = None
        self.pending_playit = None
        self.servers_dlg = None
        self.account_dlg = None
        self._last_idle_scan = 0.0
        self._last_reconnect = 0.0
        self._reconnecting = False
        self.ping_count = None
        self._last_ping = 0.0
        self._ping_busy = False
        self._silent_list_until = 0.0
        self._list_replies = 0
        self._list_polls = 0
        self._last_list = 0.0
        self._last_addr_text = None

        # Ustawienia zapamiętywane między uruchomieniami
        self.settings = self.load_settings()
        self.ram_var = tk.StringVar(value=str(self.settings.get("ram", 2)))
        self.save_interval = tk.StringVar(value=str(self.settings.get("save_interval", 10)))
        self.backup_interval = tk.StringVar(value=str(self.settings.get("backup_interval", 30)))
        self.keep_backups = tk.StringVar(value=str(self.settings.get("keep_backups", 10)))
        self.restart_hour = tk.StringVar(value=str(self.settings.get("restart_hour", 4)))
        self.idle_minutes = tk.StringVar(value=str(self.settings.get("idle_minutes", 30)))
        self.welcome_text = tk.StringVar(value=self.settings.get("welcome_text", "Witaj na serwerze, {nick}! Miłej gry."))
        self.task_kind = tk.StringVar(value=TASK_KINDS[0])
        self.task_text = tk.StringVar(value="")
        self.task_every = tk.StringVar(value="15")
        self.tasks = self.load_tasks()
        self.opts = {k: bool(self.settings.get(k, False)) for k in ("auto_restart", "auto_save", "auto_backup", "daily_restart", "auto_upnp", "autostart", "announce", "backup_on_stop", "sound", "jvm_flags", "welcome", "upnp_on_ip_change", "idle_stop")}
        self.opts["self_repair"] = bool(self.settings.get("self_repair", True))
        self.opts["console_autofix"] = bool(self.settings.get("console_autofix", True))

        self.setup_style()
        self.build_layout()
        self.build_dashboard_tab()
        self.build_fleet_tab()
        self.build_console_tab()
        self.build_players_tab()
        self.build_players_extra()
        self.build_quick_tab()
        self.build_backup_tab()
        self.build_mods_tab()
        self.build_props_tab()
        self.build_server_tab()
        self.build_config_tab()
        self.show_page("dash")
        self.refresh_server_box()
        object.__setattr__(self, "_in_init", False)
        self.restore_runtime_ui()
        self.nav_order = list(self.nav_items)
        for i, k in enumerate(self.nav_order[:9], 1):
            self.root.bind_all(f"<Control-Key-{i}>", lambda e, kk=k: self.show_page(kk))
        self.root.bind_all("<F5>", lambda e: self.show_page(self.current_page))

        self.update_online_status()
        self.load_props_form()
        self.refresh_backups()
        self.refresh_mods()
        self.refresh_info()

        for var in (self.ram_var, self.save_interval, self.backup_interval, self.keep_backups, self.restart_hour, self.welcome_text,
                    self.idle_minutes):
            var.trace_add("write", lambda *a: self.save_settings())

        self.pump_queue()
        self.tick_uptime()
        self.automation_tick()
        self.root.after(8000, self.ip_watch_tick)
        self.root.after(4000, self.playit_autostart)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(50, self.dark_titlebar)
        if self.opts["autostart"]:
            self.root.after(2500, self.start_server)

    # ───────────────────────── Ustawienia aplikacji ─────────────────────────
    def load_settings(self):
        return CONFIG

    def save_settings(self):
        CONFIG.update({
            "ram": self._int(self.ram_var, 4),
            "save_interval": self._int(self.save_interval, 10),
            "backup_interval": self._int(self.backup_interval, 30),
            "keep_backups": self._int(self.keep_backups, 10),
            "restart_hour": self._int(self.restart_hour, 4),
            "idle_minutes": self._int(self.idle_minutes, 30),
            "welcome_text": self.welcome_text.get(),
            **self.opts,
        })
        save_config()

    @staticmethod
    def _int(var, default):
        try:
            return int(var.get())
        except (ValueError, tk.TclError):
            return default

    # ───────────────────────── Styl ─────────────────────────
    def setup_style(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Vertical.TScrollbar", background="#26314d", troughcolor=CONSOLE_BG,
                        bordercolor=CONSOLE_BG, arrowcolor=MUTED, lightcolor="#26314d",
                        darkcolor="#26314d", gripcount=0, relief="flat")
        style.map("Vertical.TScrollbar", background=[("active", "#34426a")])

        style.configure("Dark.Treeview", background=INPUT, fieldbackground=INPUT, foreground=TEXT,
                        rowheight=32, borderwidth=0, font=(FONT, 10))
        style.configure("Dark.Treeview.Heading", background=CARD, foreground=MUTED, relief="flat",
                        font=(FONT, 9, "bold"), padding=(8, 8))
        style.map("Dark.Treeview", background=[("selected", "#27346a")], foreground=[("selected", "white")])
        style.map("Dark.Treeview.Heading", background=[("active", CARD_HOVER)])
        style.layout("Dark.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

        style.configure("Dark.TCombobox", fieldbackground=INPUT, background=BTN_GREY, foreground=TEXT,
                        arrowcolor=TEXT, bordercolor=BORDER, lightcolor=INPUT, darkcolor=INPUT,
                        selectbackground=INPUT, selectforeground=TEXT, padding=6)
        style.map("Dark.TCombobox", fieldbackground=[("readonly", INPUT)], foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", INPUT)], selectforeground=[("readonly", TEXT)])
        style.configure("Wiz.Horizontal.TProgressbar", troughcolor=INPUT, background=ACCENT_2,
                        bordercolor=BORDER, lightcolor=ACCENT_2, darkcolor=ACCENT_2)
        self.root.option_add("*TCombobox*Listbox.background", INPUT)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "white")
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 10))

    def dark_titlebar(self):
        """Ciemny pasek tytułu na Windows 10/11 (jeśli dostępne)."""
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass

    # ───────────────────────── Layout ─────────────────────────
    def build_layout(self):
        sidebar = tk.Frame(self.root, bg=SIDEBAR, width=230)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        logo = tk.Frame(sidebar, bg=SIDEBAR)
        logo.pack(fill="x", padx=20, pady=(26, 22))
        tk.Label(logo, text="⚡", font=(FONT, 22), bg=SIDEBAR, fg=ACCENT_2).pack(side="left")
        names = tk.Frame(logo, bg=SIDEBAR)
        names.pack(side="left", padx=10)
        tk.Label(names, text="Minecraft", font=(FONT, 13, "bold"), bg=SIDEBAR, fg=TEXT).pack(anchor="w")
        tk.Label(names, text="Server Manager ULTRA", font=(FONT, 9), bg=SIDEBAR, fg=MUTED).pack(anchor="w")

        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill="x", padx=20, pady=(0, 10))
        tk.Label(sidebar, text="SERWER", font=(FONT, 8, "bold"), bg=SIDEBAR, fg=MUTED).pack(anchor="w", padx=22, pady=(0, 4))
        self.srv_var = tk.StringVar(value="")
        self.srv_combo = ttk.Combobox(sidebar, textvariable=self.srv_var, state="readonly", style="Dark.TCombobox",
                                      font=(FONT, 10), width=22)
        self.srv_combo.pack(anchor="w", padx=20, fill="x")
        self.srv_combo.bind("<<ComboboxSelected>>", self.on_srv_select)
        RoundedButton(sidebar, "🗂  Serwery…", self.servers_dialog, bg=BTN_GREY, width=190, height=32, radius=8,
                      font=(FONT, 9, "bold"), parent_bg=SIDEBAR).pack(anchor="w", padx=20, pady=(8, 10))
        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill="x", padx=20, pady=(0, 8))

        for key, icon, label in [("dash", "🏠", "Pulpit"),
                                 ("fleet", "🖧", "Flota"),
                                 ("console", "🖥", "Konsola Serwera"),
                                 ("players", "👥", "Gracze"),
                                 ("quick", "⚡", "Szybkie Akcje"),
                                 ("backup", "💾", "Backupy"),
                                 ("mods", "🧩", content_title()),
                                 ("server", "🔄", "Wersja serwera"),
                                 ("props", "📝", "Edytor Properties"),
                                 ("config", "⚙", "Ustawienia i Pliki")]:
            self.add_nav_item(sidebar, key, icon, label)

        footer = tk.Frame(sidebar, bg=SIDEBAR)
        footer.pack(side="bottom", fill="x", padx=20, pady=(8, 14))
        acc = current_account() or {}
        self.acc_lbl = tk.Label(footer, text=f"👤  {acc.get('name', '—')}", font=(FONT, 10, "bold"), bg=SIDEBAR,
                                fg=TEXT, anchor="w")
        self.acc_lbl.pack(anchor="w")
        arow = tk.Frame(footer, bg=SIDEBAR)
        arow.pack(anchor="w", pady=(6, 0))
        RoundedButton(arow, "⚙  Konto", self.account_dialog, bg=BTN_GREY, width=92, height=32, radius=8,
                      font=(FONT, 9, "bold"), parent_bg=SIDEBAR).pack(side="left", padx=(0, 6))
        RoundedButton(arow, "🚪  Wyloguj", self.logout, bg="#b91c1c", width=92, height=32, radius=8,
                      font=(FONT, 9, "bold"), parent_bg=SIDEBAR).pack(side="left")
        RoundedButton(footer, "❓  Samouczek", self.show_tutorial, bg=BTN_GREY, width=190, height=30, radius=8,
                      font=(FONT, 9, "bold"), parent_bg=SIDEBAR).pack(anchor="w", pady=(8, 0))

        right = tk.Frame(self.root, bg=BG)
        right.pack(side="left", fill="both", expand=True)

        header = tk.Frame(right, bg=BG)
        header.pack(fill="x", padx=28, pady=(24, 10))

        self.page_title = tk.Label(header, text="", font=(FONT, 18, "bold"), bg=BG, fg=TEXT)
        self.page_title.pack(side="left")

        self.status_badge = tk.Label(header, text=STATUS["offline"][0], font=(FONT, 10, "bold"),
                                     bg=STATUS["offline"][1], fg=STATUS["offline"][2], padx=14, pady=6)
        self.status_badge.pack(side="right")

        self.players_badge = tk.Label(header, text="👥 0", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT,
                                      padx=12, pady=6)
        self.players_badge.pack(side="right", padx=(0, 10))
        self.fleet_lbl = tk.Label(header, text="", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT, padx=12, pady=6)
        self.fleet_lbl.pack(side="right", padx=(0, 10))

        self.uptime_lbl = tk.Label(header, text="", font=("Consolas", 10), bg=BG, fg=MUTED)
        self.uptime_lbl.pack(side="right", padx=14)
        self.res_lbl = tk.Label(header, text="", font=("Consolas", 10), bg=BG, fg=MUTED)
        self.res_lbl.pack(side="right")

        self.content = tk.Frame(right, bg=BG)
        self.content.pack(fill="both", expand=True, padx=28, pady=(0, 24))
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

        self.tab_dash = tk.Frame(self.content, bg=BG)
        self.tab_fleet = tk.Frame(self.content, bg=BG)
        self.tab_console = tk.Frame(self.content, bg=BG)
        self.tab_players = tk.Frame(self.content, bg=BG)
        self.tab_quick = tk.Frame(self.content, bg=BG)
        self.tab_backup = tk.Frame(self.content, bg=BG)
        self.tab_mods = tk.Frame(self.content, bg=BG)
        self.tab_props = tk.Frame(self.content, bg=BG)
        self.tab_server = tk.Frame(self.content, bg=BG)
        self.tab_config = tk.Frame(self.content, bg=BG)
        self.pages = {"dash": (self.tab_dash, "Pulpit"),
                      "fleet": (self.tab_fleet, "Flota serwerów"),
                      "console": (self.tab_console, "Konsola Serwera"),
                      "players": (self.tab_players, "Gracze"),
                      "quick": (self.tab_quick, "Szybkie Akcje"),
                      "backup": (self.tab_backup, "Backupy"),
                      "mods": (self.tab_mods, content_title()),
                      "server": (self.tab_server, "Wersja serwera"),
                      "props": (self.tab_props, "Edytor server.properties"),
                      "config": (self.tab_config, "Ustawienia i Pliki")}
        for frame, _ in self.pages.values():
            frame.grid(row=0, column=0, sticky="nsew")

    def add_nav_item(self, parent, key, icon, label):
        row = tk.Frame(parent, bg=SIDEBAR, cursor="hand2")
        row.pack(fill="x", padx=12, pady=1)
        bar = tk.Frame(row, bg=SIDEBAR, width=4)
        bar.pack(side="left", fill="y")
        lbl = tk.Label(row, text=f"  {icon}   {label}", font=(FONT, 10, "bold"), bg=SIDEBAR,
                       fg=MUTED, anchor="w", padx=8, pady=6, cursor="hand2")
        lbl.pack(side="left", fill="x", expand=True)
        self.nav_items[key] = (row, bar, lbl)

        def enter(_):
            if self.current_page != key:
                for w in (row, lbl):
                    w.config(bg="#151d36")

        def leave(_):
            if self.current_page != key:
                for w in (row, lbl):
                    w.config(bg=SIDEBAR)

        for w in (row, lbl, bar):
            w.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)

    def show_page(self, key):
        self.current_page = key
        frame, title = self.pages[key]
        frame.tkraise()
        self.page_title.config(text=title)
        for k, (row, bar, lbl) in self.nav_items.items():
            if k == key:
                row.config(bg="#1a2347")
                lbl.config(bg="#1a2347", fg="white")
                bar.config(bg=ACCENT_2)
            else:
                row.config(bg=SIDEBAR)
                lbl.config(bg=SIDEBAR, fg=MUTED)
                bar.config(bg=SIDEBAR)
        if key == "backup":
            self.refresh_backups()
        elif key == "mods":
            self.refresh_mods()
        elif key == "server":
            self.refresh_server_info()
        elif key == "config" and self.public_ip is None:
            self.refresh_info()

    # ───────────────────────── Pomocnicze UI ─────────────────────────
    def switch_row(self, parent, text, desc="", initial=False, on_change=None):
        row = tk.Frame(parent, bg=CARD)
        sw = ToggleSwitch(row, parent_bg=CARD, off_color="#3a4666")
        sw.set(initial)

        def toggle():
            sw.set(not sw.value)
            if on_change:
                on_change(sw.value)

        sw.command = toggle
        sw.pack(side="left")
        tx = tk.Frame(row, bg=CARD)
        tx.pack(side="left", padx=14)
        tk.Label(tx, text=text, font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        if desc:
            tk.Label(tx, text=desc, font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=480,
                     justify="left").pack(anchor="w")
        return row, sw

    def make_tree(self, parent, columns, selectmode="browse"):
        wrap = tk.Frame(parent, bg=INPUT, highlightthickness=1, highlightbackground=BORDER)
        sb = ttk.Scrollbar(wrap, orient="vertical")
        tree = ttk.Treeview(wrap, style="Dark.Treeview", columns=[c[0] for c in columns],
                            show="headings", selectmode=selectmode, yscrollcommand=sb.set)
        sb.config(command=tree.yview)
        for key, title, width, anchor in columns:
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width, anchor=anchor, stretch=(key == columns[0][0]))
        sb.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return wrap, tree

    def is_running(self):
        return self.process is not None and self.process.poll() is None

    # ───────────────────────── Pliki properties ─────────────────────────
    def read_props(self):
        props = {}
        if os.path.exists(PROPS_FILE):
            with open(PROPS_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        props[k.strip()] = props_decode(v.strip())
        return props

    def get_prop(self, key, default=""):
        try:
            return self.read_props().get(key, default)
        except Exception:
            return default

    def write_props(self, updates):
        with open(PROPS_FILE, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        done = set()
        for i, line in enumerate(lines):
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k = s.split("=", 1)[0].strip()
                if k in updates:
                    lines[i] = f"{k}={props_encode(updates[k])}"
                    done.add(k)
        for k, v in updates.items():
            if k not in done:
                lines.append(f"{k}={props_encode(v)}")
        with open(PROPS_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    # ───────────────────────── Konsola ─────────────────────────
    def build_console_tab(self):
        top = Card(self.tab_console)
        top.pack(fill="x", pady=(0, 12))
        inner = tk.Frame(top, bg=CARD)
        inner.pack(fill="x", padx=14, pady=12)

        self.btn_start = RoundedButton(inner, "▶  Start", self.start_server, bg=GREEN, width=96, parent_bg=CARD)
        self.btn_start.pack(side="left", padx=(0, 8))
        self.btn_stop = RoundedButton(inner, "■  Stop", self.stop_server, bg=RED, width=96,
                                      parent_bg=CARD, disabled=True)
        self.btn_stop.pack(side="left", padx=(0, 8))
        self.btn_restart = RoundedButton(inner, "↻  Restart", self.restart_server, bg=AMBER, fg="#1a1204",
                                         width=106, parent_bg=CARD, disabled=True)
        self.btn_restart.pack(side="left", padx=(0, 16))

        tk.Frame(inner, bg=BORDER, width=1, height=30).pack(side="left", padx=(0, 16))

        tk.Label(inner, text="RAM", bg=CARD, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left", padx=(0, 8))
        Stepper(inner, self.ram_var, 2, 32, 1, "GB", CARD).pack(side="left")

        RoundedButton(inner, "🗑  Wyczyść", self.clear_log, bg=BTN_GREY, width=104,
                      parent_bg=CARD).pack(side="right")
        RoundedButton(inner, "💾  Zapisz log", self.save_log, bg=BTN_GREY, width=116,
                      parent_bg=CARD).pack(side="right", padx=(0, 8))

        fbar = tk.Frame(self.tab_console, bg=BG)
        fbar.pack(fill="x", pady=(0, 8))
        self.filter_btns = {}
        for key, label in (("all", "Wszystko"), ("warn", "⚠ Ostrzeżenia"), ("error", "✖ Błędy"), ("cmd", "› Komendy")):
            b = RoundedButton(fbar, label, lambda k=key: self.set_log_filter(k),
                              bg=ACCENT if key == "all" else BTN_GREY, width=118, height=30, radius=8,
                              font=(FONT, 9, "bold"), parent_bg=BG)
            b.pack(side="left", padx=(0, 6))
            self.filter_btns[key] = b
        RoundedButton(fbar, "↓", self.search_log, bg=BTN_GREY, width=36, height=30, radius=8,
                      parent_bg=BG).pack(side="right")
        sw = tk.Frame(fbar, bg=INPUT, highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT_2)
        sw.pack(side="right", padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: setattr(self, "_search_idx", "1.0"))
        tk.Label(sw, text=" 🔍", bg=INPUT, fg=MUTED, font=(FONT, 9)).pack(side="left")
        se = tk.Entry(sw, textvariable=self.search_var, width=22, font=(FONT, 10), bg=INPUT, fg=TEXT,
                      insertbackground="white", relief="flat", bd=0)
        se.pack(side="left", padx=6, pady=5)
        se.bind("<Return>", lambda e: self.search_log())
        self.search_lbl = tk.Label(fbar, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self.search_lbl.pack(side="right", padx=8)

        console_box = tk.Frame(self.tab_console, bg=CONSOLE_BG, highlightthickness=1,
                               highlightbackground=BORDER)
        console_box.pack(fill="both", expand=True)

        scroll = ttk.Scrollbar(console_box, orient="vertical")
        self.log_area = tk.Text(console_box, bg=CONSOLE_BG, fg="#94a3b8", font=("Consolas", 10),
                                insertbackground="white", relief="flat", bd=0, padx=14, pady=10,
                                wrap="word", state="disabled", yscrollcommand=scroll.set,
                                selectbackground="#2a3a66", spacing1=2)
        scroll.config(command=self.log_area.yview)
        scroll.pack(side="right", fill="y")
        self.log_area.pack(side="left", fill="both", expand=True)

        self.log_area.tag_configure("info", foreground="#94a3b8")
        self.log_area.tag_configure("warn", foreground="#fbbf24")
        self.log_area.tag_configure("error", foreground="#f87171")
        self.log_area.tag_configure("cmd", foreground="#a78bfa", font=("Consolas", 10, "bold"))
        self.log_area.tag_configure("system", foreground=ACCENT_2, font=("Consolas", 10, "bold"))
        self.log_area.tag_configure("ok", foreground="#4ade80", font=("Consolas", 10, "bold"))
        self.log_area.tag_configure("found", background="#854d0e", foreground="white")
        self.log_area.tag_raise("found")

        cmd_bar = tk.Frame(self.tab_console, bg=BG)
        cmd_bar.pack(fill="x", pady=(12, 0))

        entry_wrap = tk.Frame(cmd_bar, bg=INPUT, highlightthickness=1, highlightbackground=BORDER,
                              highlightcolor=ACCENT_2)
        entry_wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))
        tk.Label(entry_wrap, text=" ›", bg=INPUT, fg=ACCENT_2, font=("Consolas", 14, "bold")).pack(side="left", padx=(8, 0))
        self.cmd_entry = tk.Entry(entry_wrap, font=("Consolas", 11), bg=INPUT, fg=TEXT,
                                  insertbackground="white", relief="flat", bd=0)
        self.cmd_entry.pack(side="left", fill="x", expand=True, padx=8, pady=10)
        self.cmd_entry.bind("<Return>", lambda e: self.send_command())
        self.cmd_entry.bind("<Up>", self.history_up)
        self.cmd_entry.bind("<Down>", self.history_down)
        self.cmd_entry.bind("<Tab>", self.tab_complete)

        RoundedButton(cmd_bar, "Wyślij  ➤", self.send_command, bg=ACCENT, width=120, height=42,
                      parent_bg=BG).pack(side="right")

    def clear_log(self):
        self.log_area.config(state="normal")
        self.log_area.delete("1.0", tk.END)
        self.log_area.config(state="disabled")

    def save_log(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("Plik tekstowy", "*.txt")],
            initialfile=f"log_{time.strftime('%Y-%m-%d_%H-%M-%S')}.txt", title="Zapisz log konsoli")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_area.get("1.0", tk.END))
            self.log(f"=== Zapisano log: {path} ===\n", "ok")
        except OSError as e:
            messagebox.showerror("Błąd", f"Nie udało się zapisać logu:\n{e}")

    def history_up(self, _):
        if self.history and self.history_idx > 0:
            self.history_idx -= 1
            self.cmd_entry.delete(0, tk.END)
            self.cmd_entry.insert(0, self.history[self.history_idx])
        return "break"

    def history_down(self, _):
        self.cmd_entry.delete(0, tk.END)
        if self.history_idx < len(self.history) - 1:
            self.history_idx += 1
            self.cmd_entry.insert(0, self.history[self.history_idx])
        else:
            self.history_idx = len(self.history)
        return "break"

    # ───────────────────────── Gracze ─────────────────────────
    def build_players_tab(self):
        self.pl_frames = {"online": tk.Frame(self.tab_players, bg=BG)}
        tab = self.pl_frames["online"]

        left = Card(tab, width=270)
        left.pack(side="left", fill="y", padx=(0, 12))
        left.pack_propagate(False)
        tk.Label(left, text="Gracze online", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w", padx=18, pady=(16, 0))
        self.players_count_lbl = tk.Label(left, text="0 graczy", font=(FONT, 9), bg=CARD, fg=MUTED)
        self.players_count_lbl.pack(anchor="w", padx=18)

        wrap = tk.Frame(left, bg=INPUT, highlightthickness=1, highlightbackground=BORDER)
        wrap.pack(fill="both", expand=True, padx=16, pady=12)
        self.player_list = tk.Listbox(wrap, bg=INPUT, fg=TEXT, font=(FONT, 11), bd=0, highlightthickness=0,
                                      selectbackground="#27346a", selectforeground="white",
                                      activestyle="none", exportselection=False)
        self.player_list.pack(fill="both", expand=True, padx=8, pady=8)
        self.player_list.bind("<<ListboxSelect>>", lambda e: self.sel_lbl.config(
            text=f"Wybrany: {self.selected_player() or '—'}"))
        RoundedButton(left, "↻  Odśwież (list)", lambda: self.send_quick_command("list"),
                      bg=BTN_GREY, width=236, parent_bg=CARD).pack(padx=16, pady=(0, 16))

        right = Card(tab)
        right.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(right, bg=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(inner, text="Akcje na graczu", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        self.sel_lbl = tk.Label(inner, text="Wybrany: —", font=(FONT, 10), bg=CARD, fg=ACCENT_2)
        self.sel_lbl.pack(anchor="w", pady=(2, 10))

        tk.Label(inner, text="Lub wpisz nick ręcznie (np. gracz offline) — ma pierwszeństwo:",
                 font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
        w1, self.manual_name = make_entry(inner, 30)
        w1.pack(fill="x", pady=(4, 10))
        tk.Label(inner, text="Powód (kick, ban) / treść wiadomości prywatnej:", font=(FONT, 9), bg=CARD,
                 fg=MUTED).pack(anchor="w")
        w2, self.reason_entry = make_entry(inner, 30)
        w2.pack(fill="x", pady=(4, 14))

        grid = tk.Frame(inner, bg=CARD)
        grid.pack(anchor="w")
        for i, (label, tpl, color) in enumerate(PLAYER_ACTIONS):
            RoundedButton(grid, label, lambda t=tpl: self.player_action(t), bg=color, width=148, height=38,
                          parent_bg=CARD).grid(row=i // 3, column=i % 3, padx=4, pady=4)

    def selected_player(self):
        sel = self.player_list.curselection()
        return self.player_list.get(sel[0]) if sel else ""

    def resolve_name(self, typed=""):
        name = typed.strip() or self.manual_name.get().strip() or self.selected_player()
        if not name:
            messagebox.showinfo("Gracze", "Wybierz gracza z listy lub wpisz nick.")
            return None
        return name

    def refresh_players_ui(self):
        sel = self.selected_player()
        self.player_list.delete(0, tk.END)
        for i, p in enumerate(sorted(self.players, key=str.lower)):
            self.player_list.insert(tk.END, p)
            if p == sel:
                self.player_list.selection_set(i)
        n = len(self.players)
        self.players_count_lbl.config(text=f"{n} {'gracz' if n == 1 else 'graczy'}")
        self.players_badge.config(text=f"👥 {n}")
        self.sel_lbl.config(text=f"Wybrany: {self.selected_player() or '—'}")

    # ───────────────────────── Szybkie akcje ─────────────────────────
    def build_quick_tab(self):
        sf = ScrollFrame(self.tab_quick)
        sf.pack(fill="both", expand=True)
        body = sf.inner

        tk.Label(body, text="Przydatne komendy jednym kliknięciem:", font=(FONT, 11),
                 bg=BG, fg=MUTED).pack(anchor="w", padx=2)

        for title, items in QUICK_SECTIONS:
            tk.Label(body, text=title.upper(), font=(FONT, 9, "bold"), bg=BG, fg=MUTED).pack(
                anchor="w", pady=(16, 6), padx=2)
            grid = tk.Frame(body, bg=BG)
            grid.pack(fill="x")
            for c in range(3):
                grid.grid_columnconfigure(c, weight=1, uniform="c")
            for i, (icon, t, cmd, color) in enumerate(items):
                self.make_action_card(grid, icon, t, cmd, color).grid(
                    row=i // 3, column=i % 3, sticky="ew", padx=4, pady=4)

        tk.Label(body, text="NARZĘDZIA Z PARAMETRAMI", font=(FONT, 9, "bold"), bg=BG, fg=MUTED).pack(
            anchor="w", pady=(18, 6), padx=2)
        tools = Card(body)
        tools.pack(fill="x", padx=4, pady=(0, 16))
        ti = tk.Frame(tools, bg=CARD)
        ti.pack(fill="x", padx=18, pady=16)

        def label(parent, text, width=16):
            return tk.Label(parent, text=text, font=(FONT, 10, "bold"), bg=CARD, fg=TEXT,
                            width=width, anchor="w")

        # Ogłoszenie
        r1 = tk.Frame(ti, bg=CARD)
        r1.pack(fill="x", pady=5)
        label(r1, "📢 Ogłoszenie").pack(side="left")
        w, self.say_entry = make_entry(r1, 40)
        w.pack(side="left", fill="x", expand=True, padx=10)
        RoundedButton(r1, "Wyślij", self.tool_say, bg=ACCENT, width=100, height=36, parent_bg=CARD).pack(side="left")

        # Give
        r2 = tk.Frame(ti, bg=CARD)
        r2.pack(fill="x", pady=5)
        label(r2, "🎁 Daj przedmiot").pack(side="left")
        w, self.give_player = make_entry(r2, 12)
        w.pack(side="left", padx=(10, 6))
        w, self.give_item = make_entry(r2, 20)
        w.pack(side="left", fill="x", expand=True, padx=6)
        self.give_item.insert(0, "minecraft:diamond")
        w, self.give_count = make_entry(r2, 4)
        w.pack(side="left", padx=6)
        self.give_count.insert(0, "1")
        RoundedButton(r2, "Daj", self.tool_give, bg=GREEN, width=100, height=36, parent_bg=CARD).pack(side="left")

        # Teleport
        r3 = tk.Frame(ti, bg=CARD)
        r3.pack(fill="x", pady=5)
        label(r3, "🧭 Teleport").pack(side="left")
        w, self.tp_from = make_entry(r3, 14)
        w.pack(side="left", padx=(10, 6))
        tk.Label(r3, text="→", bg=CARD, fg=MUTED, font=(FONT, 12)).pack(side="left")
        w, self.tp_to = make_entry(r3, 14)
        w.pack(side="left", padx=6)
        tk.Label(r3, text="(nick albo  x y z)", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=6)
        RoundedButton(r3, "Teleportuj", self.tool_tp, bg=VIOLET, width=100, height=36, parent_bg=CARD).pack(side="right")

        tk.Label(ti, text="Puste pole nicka = wybrany gracz z zakładki „Gracze”.",
                 font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w", pady=(8, 0))

    def tool_say(self):
        msg = self.say_entry.get().strip()
        if msg:
            if self.is_running():
                self.broadcast(msg, "gold")
                self.add_chat("srv", None, msg)
            else:
                messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
            self.say_entry.delete(0, tk.END)

    def tool_give(self):
        name = self.resolve_name(self.give_player.get())
        if not name:
            return
        item = self.give_item.get().strip() or "minecraft:diamond"
        count = self.give_count.get().strip() or "1"
        self.send_quick_command(f"give {name} {item} {count}")

    def tool_tp(self):
        who = self.resolve_name(self.tp_from.get())
        dest = self.tp_to.get().strip()
        if not who:
            return
        if not dest:
            messagebox.showinfo("Teleport", "Podaj cel: nick gracza albo współrzędne (x y z).")
            return
        self.send_quick_command(f"tp {who} {dest}")

    def make_action_card(self, parent, icon, title, cmd, color):
        card = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=BORDER, cursor="hand2")
        stripe = tk.Frame(card, bg=color, width=5)
        stripe.pack(side="left", fill="y")
        icon_lbl = tk.Label(card, text=icon, font=("Segoe UI Emoji", 16), bg=CARD, fg=color, padx=12, cursor="hand2")
        icon_lbl.pack(side="left", pady=10)
        txt = tk.Frame(card, bg=CARD, cursor="hand2")
        txt.pack(side="left", fill="x", expand=True)
        t1 = tk.Label(txt, text=title, font=(FONT, 10, "bold"), bg=CARD, fg=TEXT, anchor="w", cursor="hand2")
        t1.pack(anchor="w")
        if cmd.startswith("@"):
            shown = {"@cancel": "anuluj odliczanie", "@maint_on": "tylko operatorzy",
                     "@maint_off": "wpuść wszystkich"}.get(cmd, "odliczanie + komunikat")
        else:
            short = cmd if len(cmd) <= 26 else cmd[:25] + "…"
            shown = f"/{short}"
        t2 = tk.Label(txt, text=shown, font=("Consolas", 8), bg=CARD, fg=MUTED, anchor="w", cursor="hand2")
        t2.pack(anchor="w")

        bg_widgets = (card, icon_lbl, txt, t1, t2)

        def enter(_):
            for w in bg_widgets:
                w.config(bg=CARD_HOVER)
            card.config(highlightbackground=color)

        def leave(_):
            for w in bg_widgets:
                w.config(bg=CARD)
            card.config(highlightbackground=BORDER)

        for w in bg_widgets + (stripe,):
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<Button-1>", lambda e, c=cmd: self.run_quick(c))
        return card

    # ───────────────────────── Backupy ─────────────────────────
    def build_backup_tab(self):
        tab = self.tab_backup

        top = Card(tab)
        top.pack(fill="x", pady=(0, 12))
        ti = tk.Frame(top, bg=CARD)
        ti.pack(fill="x", padx=16, pady=14)
        RoundedButton(ti, "💾  Utwórz backup teraz", self.start_backup, bg=GREEN, width=200, height=40,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(ti, "📂  Otwórz folder", self.open_backups, bg=BTN_GREY, width=150, height=40,
                      parent_bg=CARD).pack(side="left", padx=10)
        self.backup_status = tk.Label(ti, text="Gotowy", font=(FONT, 10), bg=CARD, fg=MUTED)
        self.backup_status.pack(side="left", padx=10)

        auto = Card(tab)
        auto.pack(fill="x", pady=(0, 12))
        ai = tk.Frame(auto, bg=CARD)
        ai.pack(fill="x", padx=16, pady=14)
        row, _ = self.switch_row(ai, "Automatyczny backup",
                                 "Działa tylko, gdy serwer jest uruchomiony.",
                                 self.opts["auto_backup"], lambda v: self.set_opt("auto_backup", v))
        row.pack(side="left")
        # kolejność pack liczy się od prawej strony
        Stepper(ai, self.keep_backups, 1, 100, 1, "szt.", CARD).pack(side="right")
        tk.Label(ai, text="Przechowuj", bg=CARD, fg=MUTED, font=(FONT, 9, "bold")).pack(side="right", padx=(0, 8))
        Stepper(ai, self.backup_interval, 5, 720, 5, "min", CARD).pack(side="right", padx=(0, 22))
        tk.Label(ai, text="Co", bg=CARD, fg=MUTED, font=(FONT, 9, "bold")).pack(side="right", padx=(0, 8))

        mir = Card(tab)
        mir.pack(fill="x", pady=(0, 12))
        mrow = tk.Frame(mir, bg=CARD)
        mrow.pack(fill="x", padx=16, pady=14)
        tk.Label(mrow, text="Dodatkowa kopia (dysk zewnętrzny, OneDrive…)", font=(FONT, 10, "bold"),
                 bg=CARD, fg=TEXT).pack(side="left")
        RoundedButton(mrow, "✖", self.clear_mirror, bg=BTN_GREY, width=40, height=32, radius=8,
                      parent_bg=CARD).pack(side="right")
        RoundedButton(mrow, "📁  Wybierz folder", self.choose_mirror, bg=VIOLET, width=150, height=32, radius=8,
                      parent_bg=CARD).pack(side="right", padx=(0, 8))
        self.mirror_lbl = tk.Label(mrow, text="", font=("Consolas", 9), bg=CARD, fg=MUTED)
        self.mirror_lbl.pack(side="right", padx=12)
        self.update_mirror_label()

        lst = Card(tab)
        lst.pack(fill="both", expand=True)
        li = tk.Frame(lst, bg=CARD)
        li.pack(fill="both", expand=True, padx=16, pady=14)

        tk.Label(li, text="Twoje backupy — zaznacz plik na liście, potem wybierz akcję:",
                 font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(li, text="Przywracanie wymaga zatrzymanego serwera; obecny świat zostanie zachowany jako kopia "
                          "„…_before_restore_…”.", font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=700,
                 justify="left").pack(anchor="w", pady=(2, 0))
        btns = tk.Frame(li, bg=CARD)
        btns.pack(fill="x", pady=(10, 10))
        RoundedButton(btns, "♻  Przywróć zaznaczony", self.restore_backup, bg=AMBER, fg="#1a1204", width=220,
                      height=38, parent_bg=CARD).pack(side="left")
        RoundedButton(btns, "🗑  Usuń zaznaczony", self.delete_backup, bg=RED, width=190, height=38,
                      parent_bg=CARD).pack(side="left", padx=10)
        RoundedButton(btns, "↻  Odśwież listę", self.refresh_backups, bg=BTN_GREY, width=150, height=38,
                      parent_bg=CARD).pack(side="right")

        wrap, self.backup_tree = self.make_tree(li, [
            ("name", "Plik backupu", 380, "w"), ("size", "Rozmiar", 100, "w"), ("date", "Data utworzenia", 170, "w")])
        wrap.pack(fill="both", expand=True)

    def set_opt(self, key, value):
        self.opts[key] = value
        self.save_settings()

    def list_backups(self):
        if not os.path.isdir(BACKUP_DIR):
            return []
        files = [os.path.join(BACKUP_DIR, f) for f in os.listdir(BACKUP_DIR) if f.lower().endswith(".zip")]
        return sorted(files, key=os.path.getmtime, reverse=True)

    def refresh_backups(self):
        for i in self.backup_tree.get_children():
            self.backup_tree.delete(i)
        for path in self.list_backups():
            self.backup_tree.insert("", "end", iid=os.path.basename(path), values=(
                os.path.basename(path), fmt_size(os.path.getsize(path)),
                time.strftime("%Y-%m-%d  %H:%M:%S", time.localtime(os.path.getmtime(path)))))

    def open_backups(self):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        os.startfile(BACKUP_DIR)

    def prune_backups(self):
        keep = max(1, self._int(self.keep_backups, 10))
        for path in self.list_backups()[keep:]:
            try:
                os.remove(path)
            except OSError:
                pass

    def start_backup(self, auto=False):
        if self.backup_busy:
            return
        world = self.get_prop("level-name", "world")
        world_dir = os.path.join(SERVER_DIR, world)
        if not os.path.isdir(world_dir):
            msg = f"Nie znaleziono folderu świata: {world_dir}"
            if auto:
                self.log(f"[Backup] {msg}\n", "warn")
            else:
                messagebox.showerror("Błąd", msg)
            return
        self.backup_busy = True
        self.backup_status.config(text="⏳ Tworzenie backupu...", fg=AMBER)
        threading.Thread(target=self._backup_worker, args=(world, world_dir), daemon=True).start()

    def _raw_send(self, cmd):
        """Wysyłanie komendy z wątku tła (log trafia do kolejki)."""
        if self.is_running():
            try:
                self.process.stdin.write(cmd + "\n")
                self.process.stdin.flush()
                self.msg_queue.put(("tagged", (f"> {cmd}\n", "cmd")))
            except Exception:
                pass

    def _backup_worker(self, world, world_dir):
        running = self.is_running()
        try:
            if running:
                self._raw_send("save-off")
                self._raw_send("save-all flush")
                time.sleep(5)
            os.makedirs(BACKUP_DIR, exist_ok=True)
            path = os.path.join(BACKUP_DIR, f"{world}_{time.strftime('%Y-%m-%d_%H-%M-%S')}.zip")
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                for folder, _, files in os.walk(world_dir):
                    for fn in files:
                        if fn == "session.lock":
                            continue
                        full = os.path.join(folder, fn)
                        try:
                            z.write(full, os.path.relpath(full, SERVER_DIR))
                        except (PermissionError, OSError):
                            continue
            result = ("ok", path)
        except Exception as e:
            result = ("err", str(e))
        finally:
            if running:
                self._raw_send("save-on")
        self.msg_queue.put(("backup_done", result))

    def delete_backup(self):
        sel = self.backup_tree.selection()
        if not sel:
            messagebox.showinfo("Backupy", "Zaznacz backup na liście.")
            return
        if messagebox.askyesno("Usuń backup", f"Na pewno usunąć {sel[0]}?"):
            try:
                os.remove(os.path.join(BACKUP_DIR, sel[0]))
            except OSError as e:
                messagebox.showerror("Błąd", str(e))
            self.refresh_backups()

    def restore_backup(self):
        sel = self.backup_tree.selection()
        if not sel:
            messagebox.showinfo("Backupy", "Zaznacz backup na liście.")
            return
        if self.is_running():
            messagebox.showwarning("Uwaga", "Zatrzymaj serwer przed przywróceniem backupu.")
            return
        if self.backup_busy:
            return
        name = sel[0]
        if not messagebox.askyesno(
                "Przywróć backup",
                f"Przywrócić {name}?\n\nObecny świat nie zostanie usunięty — zmieni nazwę na "
                f"„…_before_restore_…”."):
            return
        self.backup_busy = True
        self.backup_status.config(text="⏳ Przywracanie backupu...", fg=AMBER)
        threading.Thread(target=self._restore_worker, args=(name,), daemon=True).start()

    def _restore_worker(self, name):
        try:
            ts = time.strftime("%Y-%m-%d_%H-%M-%S")
            with zipfile.ZipFile(os.path.join(BACKUP_DIR, name)) as z:
                tops = {n.split("/")[0] for n in z.namelist() if n.strip("/")}
                for top in tops:
                    target = os.path.join(SERVER_DIR, top)
                    if os.path.isdir(target):
                        shutil.move(target, f"{target}_before_restore_{ts}")
                z.extractall(SERVER_DIR)
            result = ("ok", name)
        except Exception as e:
            result = ("err", str(e))
        self.msg_queue.put(("restore_done", result))

    # ───────────────────────── Mody ─────────────────────────
    def build_mods_tab(self):
        tab = self.tab_mods
        if content_kind() == "none":
            tk.Label(tab, text="ℹ  Ten serwer jest typu Vanilla — nie obsługuje modów ani pluginów. "
                               "Zmień typ serwera w zakładce 🔄 Wersja serwera (np. Paper, Fabric, Forge).",
                     font=(FONT, 9, "bold"), bg="#33260a", fg="#fbbf24", padx=14, pady=10,
                     wraplength=700, justify="left", anchor="w").pack(fill="x", pady=(0, 12))

        top = Card(tab)
        top.pack(fill="x", pady=(0, 12))
        ti = tk.Frame(top, bg=CARD)
        ti.pack(fill="x", padx=16, pady=14)
        RoundedButton(ti, "➕  Dodaj mod", self.add_mods, bg=GREEN, width=130, parent_bg=CARD).pack(side="left")
        RoundedButton(ti, "⏯  Włącz / Wyłącz", self.toggle_mods, bg=ACCENT, width=150,
                      parent_bg=CARD).pack(side="left", padx=8)
        RoundedButton(ti, "🗑  Usuń", self.delete_mods, bg=RED, width=100, parent_bg=CARD).pack(side="left")
        RoundedButton(ti, "📂  Folder Mods", self.open_mods, bg=VIOLET, width=130,
                      parent_bg=CARD).pack(side="left", padx=8)
        RoundedButton(ti, "↻", self.refresh_mods, bg=BTN_GREY, width=44, parent_bg=CARD).pack(side="right")
        self.mods_count_lbl = tk.Label(ti, text="", font=(FONT, 10), bg=CARD, fg=MUTED)
        self.mods_count_lbl.pack(side="right", padx=12)
        ti2 = tk.Frame(top, bg=CARD)
        ti2.pack(fill="x", padx=16, pady=(0, 14))
        RoundedButton(ti2, "🔎  Szukaj modów online (Modrinth)", self.open_mod_browser, bg="#0ea5e9", width=300,
                      height=40, parent_bg=CARD).pack(side="left")
        tk.Label(ti2, text="Dobiera mody do Twojej wersji i pobiera wymagane zależności.", font=(FONT, 9),
                 bg=CARD, fg=MUTED).pack(side="left", padx=14)

        lst = Card(tab)
        lst.pack(fill="both", expand=True)
        li = tk.Frame(lst, bg=CARD)
        li.pack(fill="both", expand=True, padx=16, pady=14)
        wrap, self.mods_tree = self.make_tree(li, [
            ("name", "Mod", 420, "w"), ("status", "Status", 130, "w"), ("size", "Rozmiar", 100, "w")],
            selectmode="extended")
        wrap.pack(fill="both", expand=True)
        self.mods_tree.tag_configure("off", foreground=MUTED)
        tk.Label(li, text="Zmiany w modach obowiązują po restarcie serwera. Wyłączony mod = plik .jar.disabled.",
                 font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w", pady=(10, 0))

    def refresh_mods(self):
        for i in self.mods_tree.get_children():
            self.mods_tree.delete(i)
        count = active = 0
        if os.path.isdir(MODS_DIR):
            for fn in sorted(os.listdir(MODS_DIR), key=str.lower):
                low = fn.lower()
                if low.endswith(".jar") or low.endswith(".jar.disabled"):
                    disabled = low.endswith(".disabled")
                    name = fn[:-9] if disabled else fn
                    size = fmt_size(os.path.getsize(os.path.join(MODS_DIR, fn)))
                    self.mods_tree.insert("", "end", iid=fn, tags=("off",) if disabled else (),
                                          values=(name, "○ Wyłączony" if disabled else "● Włączony", size))
                    count += 1
                    active += 0 if disabled else 1
        self.mods_count_lbl.config(text=f"Mody: {count}   •   aktywne: {active}")

    def add_mods(self):
        files = filedialog.askopenfilenames(title="Wybierz mody", filetypes=[("Mody Fabric (.jar)", "*.jar")])
        if not files:
            return
        os.makedirs(MODS_DIR, exist_ok=True)
        for src in files:
            dst = os.path.join(MODS_DIR, os.path.basename(src))
            if os.path.exists(dst) and not messagebox.askyesno(
                    "Plik istnieje", f"{os.path.basename(src)} już istnieje. Nadpisać?"):
                continue
            try:
                shutil.copy2(src, dst)
            except OSError as e:
                messagebox.showerror("Błąd", str(e))
        self.refresh_mods()

    def toggle_mods(self):
        sel = self.mods_tree.selection()
        if not sel:
            messagebox.showinfo("Mody", "Zaznacz mod na liście.")
            return
        for fn in sel:
            path = os.path.join(MODS_DIR, fn)
            new = path[:-9] if fn.lower().endswith(".disabled") else path + ".disabled"
            try:
                os.rename(path, new)
            except OSError as e:
                messagebox.showerror("Błąd", f"Nie udało się zmienić {fn}:\n{e}")
        self.refresh_mods()

    def delete_mods(self):
        sel = self.mods_tree.selection()
        if not sel:
            messagebox.showinfo("Mody", "Zaznacz mod na liście.")
            return
        if messagebox.askyesno("Usuń mody", f"Na pewno usunąć zaznaczone mody ({len(sel)})?"):
            for fn in sel:
                try:
                    os.remove(os.path.join(MODS_DIR, fn))
                except OSError as e:
                    messagebox.showerror("Błąd", str(e))
            self.refresh_mods()

    # ───────────────────────── Edytor server.properties ─────────────────────────
    def build_props_tab(self):
        top = tk.Frame(self.tab_props, bg=BG)
        top.pack(fill="x", pady=(0, 10))
        RoundedButton(top, "💾  Zapisz zmiany", self.save_props_form, bg=GREEN, width=170, height=40,
                      parent_bg=BG).pack(side="left")
        RoundedButton(top, "↻  Wczytaj ponownie", self.load_props_form, bg=BTN_GREY, width=170, height=40,
                      parent_bg=BG).pack(side="left", padx=10)
        tk.Label(top, text="Zmiany zadziałają po restarcie serwera.", font=(FONT, 9), bg=BG,
                 fg=MUTED).pack(side="left", padx=10)

        sf = ScrollFrame(self.tab_props)
        sf.pack(fill="both", expand=True)
        card = Card(sf.inner)
        card.pack(fill="x", padx=(0, 4))
        form = tk.Frame(card, bg=CARD)
        form.pack(fill="x", padx=22, pady=18)
        form.grid_columnconfigure(0, weight=1, uniform="f")
        form.grid_columnconfigure(1, weight=1, uniform="f")

        self.prop_widgets = {}
        r = 0

        def section(title):
            nonlocal r
            tk.Label(form, text=title.upper(), font=(FONT, 9, "bold"), bg=CARD, fg=ACCENT_2).grid(
                row=r, column=0, columnspan=2, sticky="w", padx=8, pady=(12 if r else 0, 4))
            r += 1

        section("Podstawowe")
        for i, (key, label, default) in enumerate(PROP_TEXT):
            blk = tk.Frame(form, bg=CARD)
            blk.grid(row=r + i // 2, column=i % 2, sticky="ew", padx=8, pady=6)
            tk.Label(blk, text=label, font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
            w, e = make_entry(blk, 20)
            w.pack(fill="x", pady=(3, 0))
            self.prop_widgets[key] = ("entry", e, default)
        r += (len(PROP_TEXT) + 1) // 2

        section("Rozgrywka")
        for i, (key, label, values, default) in enumerate(PROP_COMBO):
            blk = tk.Frame(form, bg=CARD)
            blk.grid(row=r, column=i, sticky="ew", padx=8, pady=6)
            tk.Label(blk, text=label, font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
            var = tk.StringVar(value=default)
            ttk.Combobox(blk, textvariable=var, values=values, state="readonly", style="Dark.TCombobox",
                         font=(FONT, 10)).pack(fill="x", pady=(3, 0))
            self.prop_widgets[key] = ("combo", var, default)
        r += 1

        section("Opcje")
        for i, (key, label, default) in enumerate(PROP_BOOL):
            blk = tk.Frame(form, bg=CARD)
            blk.grid(row=r + i // 2, column=i % 2, sticky="w", padx=8, pady=7)
            _, sw = self.switch_row(blk, label)
            _.pack(anchor="w")
            self.prop_widgets[key] = ("bool", sw, default)

    def load_props_form(self):
        props = self.read_props()
        for key, (kind, widget, default) in self.prop_widgets.items():
            value = props.get(key, default)
            if kind == "entry":
                widget.delete(0, tk.END)
                widget.insert(0, value)
            elif kind == "combo":
                widget.set(value)
            else:
                widget.set(value.lower() == "true")

    def save_props_form(self):
        if not os.path.exists(PROPS_FILE):
            messagebox.showerror("Błąd", "Nie znaleziono pliku server.properties!")
            return
        updates = {}
        for key, (kind, widget, default) in self.prop_widgets.items():
            if kind == "entry":
                val = widget.get().strip()
                if key in PROP_NUMERIC and not val.isdigit():
                    messagebox.showerror("Błąd", f"Pole „{key}” musi być liczbą.")
                    return
                if key == "server-port" and not (1 <= int(val) <= 65535):
                    messagebox.showerror("Błąd", "Port musi być w zakresie 1–65535.")
                    return
                updates[key] = val
            elif kind == "combo":
                updates[key] = widget.get()
            else:
                updates[key] = "true" if widget.value else "false"
        try:
            self.write_props(updates)
        except OSError as e:
            messagebox.showerror("Błąd", f"Nie udało się zapisać pliku:\n{e}")
            return
        self.update_online_status()
        self.update_addr_labels()
        messagebox.showinfo("Sukces", "Zapisano server.properties!\nZmiany zadziałają po restarcie serwera.")

    # ───────────────────────── Ustawienia i pliki ─────────────────────────
    def build_config_tab(self):
        sf = ScrollFrame(self.tab_config)
        sf.pack(fill="both", expand=True)
        body = sf.inner

        # Karta: pliki
        files = Card(body)
        files.pack(fill="x", pady=(0, 14), padx=(0, 4))
        fi = tk.Frame(files, bg=CARD)
        fi.pack(fill="x", padx=22, pady=20)
        tk.Label(fi, text="Foldery serwera", font=(FONT, 12, "bold"),
                 bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(fi, text="Szybki dostęp do folderu serwera i folderu z modami.",
                 font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w", pady=(2, 14))
        btns = tk.Frame(fi, bg=CARD)
        btns.pack(anchor="w")
        RoundedButton(btns, "📁  Otwórz folder Mods", self.open_mods, bg=VIOLET, width=210,
                      height=42, parent_bg=CARD).pack(side="left", padx=(0, 12))
        RoundedButton(btns, "📂  Otwórz folder serwera", self.open_server_dir, bg="#0ea5e9", width=240,
                      height=42, parent_bg=CARD).pack(side="left")

        # Karta: tryb gry
        mode = Card(body)
        mode.pack(fill="x", pady=(0, 14), padx=(0, 4))
        mi = tk.Frame(mode, bg=CARD)
        mi.pack(fill="x", padx=22, pady=20)
        tk.Label(mi, text="Tryb gry", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(mi, text="Przełącz między kontami premium a non-premium (online-mode). Zmiana działa po restarcie serwera.",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=640, justify="left").pack(anchor="w", pady=(2, 16))

        row = tk.Frame(mi, bg=CARD)
        row.pack(fill="x")
        self.toggle_switch = ToggleSwitch(row, command=self.toggle_online_mode, parent_bg=CARD)
        self.toggle_switch.pack(side="left")
        self.lbl_online = tk.Label(row, text="Tryb gry: Sprawdzanie...", font=(FONT, 11, "bold"),
                                   bg=CARD, fg=TEXT)
        self.lbl_online.pack(side="left", padx=16)

        self.btn_toggle_online = RoundedButton(mi, "Przełącz Online-Mode (Premium / Non-Premium)",
                                               self.toggle_online_mode, bg=AMBER, fg="#1a1204",
                                               width=370, height=40, parent_bg=CARD)
        self.btn_toggle_online.pack(anchor="w", pady=(16, 0))

        # Karta: automatyzacja
        auto = Card(body)
        auto.pack(fill="x", pady=(0, 14), padx=(0, 4))
        ai = tk.Frame(auto, bg=CARD)
        ai.pack(fill="x", padx=22, pady=20)
        tk.Label(ai, text="Automatyzacja", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(ai, text="Ustawienia są zapamiętywane między uruchomieniami programu.",
                 font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w", pady=(2, 14))

        r1, _ = self.switch_row(ai, "Automatyczny restart po awarii",
                                "Gdy serwer zamknie się niespodziewanie, uruchomi się sam (maks. 3 razy na 10 minut).",
                                self.opts["auto_restart"], lambda v: self.set_opt("auto_restart", v))
        r1.pack(anchor="w", pady=6)

        r2 = tk.Frame(ai, bg=CARD)
        r2.pack(fill="x", pady=6)
        rr, _ = self.switch_row(r2, "Automatyczny zapis świata",
                                "Wysyła komendę save-all co wybrany czas.",
                                self.opts["auto_save"], lambda v: self.set_opt("auto_save", v))
        rr.pack(side="left")
        Stepper(r2, self.save_interval, 1, 120, 1, "min", CARD).pack(side="right")

        r3 = tk.Frame(ai, bg=CARD)
        r3.pack(fill="x", pady=6)
        rr3, _ = self.switch_row(r3, "Codzienny restart o stałej godzinie",
                                 "Ostrzeże graczy na czacie (60 s), zapisze świat i zrestartuje serwer.",
                                 self.opts["daily_restart"], lambda v: self.set_opt("daily_restart", v))
        rr3.pack(side="left")
        Stepper(r3, self.restart_hour, 0, 23, 1, "godz.", CARD).pack(side="right")

        r4, _ = self.switch_row(ai, "Otwieraj port automatycznie przy starcie serwera (UPnP)",
                                "Przydatne, gdy router czasem „zapomina” przekierowanie portu.",
                                self.opts["auto_upnp"], lambda v: self.set_opt("auto_upnp", v))
        r4.pack(anchor="w", pady=6)

        r5, _ = self.switch_row(ai, "Uruchom serwer razem z programem",
                                "Serwer wystartuje sam kilka sekund po otwarciu menedżera.",
                                self.opts["autostart"], lambda v: self.set_opt("autostart", v))
        r5.pack(anchor="w", pady=6)

        r6, _ = self.switch_row(ai, "Backup po zatrzymaniu serwera",
                                "Po zwykłym zatrzymaniu (przycisk Stop) powstanie kopia świata.",
                                self.opts["backup_on_stop"], lambda v: self.set_opt("backup_on_stop", v))
        r6.pack(anchor="w", pady=6)

        r7, _ = self.switch_row(ai, "Sygnał dźwiękowy",
                                "Krótki dźwięk, gdy gracz dołączy do gry lub serwer ulegnie awarii.",
                                self.opts["sound"], lambda v: self.set_opt("sound", v))
        r7.pack(anchor="w", pady=6)

        r8, _ = self.switch_row(ai, "Optymalizacja wydajności (flagi JVM)",
                                "Uruchamia serwer z zalecanymi ustawieniami pamięci (G1GC). "
                                "Wyłącz, jeśli serwer nie chce wystartować.",
                                self.opts["jvm_flags"], lambda v: self.set_opt("jvm_flags", v))
        r8.pack(anchor="w", pady=6)

        r10, _ = self.switch_row(ai, "Samo-naprawa: wykrywaj niekompatybilne mody i pluginy",
                                 "Gdy serwer się nie uruchomi z powodu modu/pluginu, pokaże się okno z przyczyną "
                                 "i przyciskiem „Napraw teraz” (pobiera zgodną wersję z Modrinth).",
                                 self.opts["self_repair"], lambda v: self.set_opt("self_repair", v))
        r10.pack(anchor="w", pady=6)

        r11, _ = self.switch_row(ai, "Automatyczna naprawa błędów z konsoli (bez pytania)",
                                 "Gdy w konsoli pojawi się czerwony błąd spowodowany modem lub pluginem, program sam "
                                 "znajdzie przyczynę, wymieni dodatek na zgodną wersję, dobierze zależności i "
                                 "powiadomi Cię, co zrobił. Stare pliki są zachowane.",
                                 self.opts["console_autofix"], lambda v: self.set_opt("console_autofix", v))
        r11.pack(anchor="w", pady=6)

        tk.Label(ai, text="📢  Cykliczne ogłoszenia i komendy (także kilka naraz) oraz wiadomość powitalna "
                          "ustawisz w zakładce Gracze → Cykliczne.", font=(FONT, 9, "bold"), bg=CARD, fg=ACCENT_2,
                 wraplength=640, justify="left").pack(anchor="w", pady=(10, 0))

        # Karta: adres do dołączenia
        info = Card(body)
        info.pack(fill="x", padx=(0, 4), pady=(0, 14))
        ii = tk.Frame(info, bg=CARD)
        ii.pack(fill="x", padx=22, pady=20)
        tk.Label(ii, text="Adres do dołączenia (z innej sieci / przez internet)", font=(FONT, 12, "bold"),
                 bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(ii, text="To Twój publiczny adres, wykrywany automatycznie. Podaj go znajomym spoza Twojej "
                          "sieci domowej — wpisują go w Minecraftcie: Multiplayer → Dodaj serwer → Adres serwera. "
                          "Na tym komputerze możesz użyć adresu: localhost",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=640, justify="left").pack(anchor="w", pady=(2, 12))
        arow = tk.Frame(ii, bg=CARD)
        arow.pack(anchor="w")
        self.addr_lbl = tk.Label(arow, text="Wykrywanie adresu…", font=("Consolas", 14, "bold"), bg=INPUT,
                                 fg=ACCENT_2, padx=16, pady=8)
        self.addr_lbl.pack(side="left")
        self.register_addr_label(self.addr_lbl)
        self.btn_copy = RoundedButton(arow, "📋  Kopiuj", None, bg=ACCENT, width=120, height=40, parent_bg=CARD)
        self.btn_copy.command = lambda: self.copy_address(self.btn_copy)
        self.btn_copy.pack(side="left", padx=10)
        RoundedButton(arow, "↻", self.refresh_info, bg=BTN_GREY, width=44, height=40,
                      parent_bg=CARD).pack(side="left")

        # Karta: połączenie z internetem
        net = Card(body)
        net.pack(fill="x", padx=(0, 4), pady=(0, 16))
        ni = tk.Frame(net, bg=CARD)
        ni.pack(fill="x", padx=22, pady=20)
        tk.Label(ni, text="Połączenie z internetem (żeby znajomi mogli wejść)", font=(FONT, 12, "bold"),
                 bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(ni, text="Router musi przekierować port serwera na ten komputer, a zapora Windows musi go "
                          "przepuszczać. Te dwa przyciski zrobią to za Ciebie (UPnP działa, jeśli router go obsługuje).",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=640, justify="left").pack(anchor="w", pady=(2, 12))
        nrow = tk.Frame(ni, bg=CARD)
        nrow.pack(anchor="w")
        RoundedButton(nrow, "🔓  Otwórz port automatycznie (UPnP)", self.open_port_upnp, bg=GREEN, width=300,
                      height=40, parent_bg=CARD).pack(side="left")
        RoundedButton(nrow, "🛡  Dodaj wyjątek w zaporze", self.open_firewall, bg="#0ea5e9", width=240,
                      height=40, parent_bg=CARD).pack(side="left", padx=10)
        nrow2 = tk.Frame(ni, bg=CARD)
        nrow2.pack(anchor="w", pady=(10, 0))
        RoundedButton(nrow2, "🌐  Sprawdź, czy znajomi mogą wejść (test z internetu)", self.check_connection,
                      bg=ACCENT, width=400, height=40, parent_bg=CARD).pack(side="left")
        RoundedButton(nrow2, "🛰  Tunel bore (gdy router nie ma UPnP)", self.show_playit_dialog, bg=VIOLET,
                      width=290, height=40, parent_bg=CARD).pack(side="left", padx=10)
        self.net_status = tk.Label(ni, text="", font=(FONT, 9, "bold"), bg=CARD, fg=MUTED, wraplength=640,
                                   justify="left")
        self.net_status.pack(anchor="w", pady=(10, 0))
        ipw, _ = self.switch_row(ni, "Otwieraj port automatycznie po zmianie adresu IP",
                                 "Co 5 minut sprawdzam publiczny adres IP tego komputera. Gdy się zmieni, port "
                                 "zostanie sam otwarty przez miniupnpc (do 3 prób dla każdego nowego adresu).",
                                 self.opts["upnp_on_ip_change"], self.set_ip_watch)
        ipw.pack(anchor="w", pady=(14, 0))

        cf = Card(body)
        cf.pack(fill="x", padx=(0, 4), pady=(0, 16))
        ci = tk.Frame(cf, bg=CARD)
        ci.pack(fill="x", padx=22, pady=20)
        tk.Label(ci, text="CurseForge (opcjonalnie)", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(ci, text="CurseForge wymaga własnego, darmowego klucza API. Po jego wpisaniu program szuka modów "
                          "także tam, rozpoznaje pliki z CurseForge i naprawia je tak samo jak te z Modrinth. "
                          "Bez klucza korzysta tylko z Modrinth.", font=(FONT, 9), bg=CARD, fg=MUTED,
                 wraplength=640, justify="left").pack(anchor="w", pady=(2, 12))
        self.cf_key_var = tk.StringVar(value=CONFIG.get("curseforge_key", ""))
        kw, ke = make_entry(ci, 50)
        ke.config(textvariable=self.cf_key_var, show="•")
        kw.pack(anchor="w", fill="x")
        krow = tk.Frame(ci, bg=CARD)
        krow.pack(anchor="w", pady=(12, 0))
        RoundedButton(krow, "💾  Zapisz klucz", self.save_cf_key, bg=GREEN, width=150, height=38,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(krow, "✔  Sprawdź klucz", self.check_cf_key, bg=ACCENT, width=150, height=38,
                      parent_bg=CARD).pack(side="left", padx=8)
        RoundedButton(krow, "🌐  Jak zdobyć klucz", lambda: webbrowser.open("https://console.curseforge.com/"),
                      bg=BTN_GREY, width=170, height=38, parent_bg=CARD).pack(side="left")
        krow2 = tk.Frame(ci, bg=CARD)
        krow2.pack(anchor="w", pady=(8, 0))
        RoundedButton(krow2, "🔑  Użyj uniwersalnego klucza API", self.use_universal_cf_key, bg=VIOLET, width=300,
                      height=38, parent_bg=CARD).pack(side="left")
        self.cf_status = tk.Label(ci, text="Klucz zapisany." if cf_enabled() else "Brak klucza — używany jest tylko Modrinth.",
                                  font=(FONT, 9, "bold"), bg=CARD, fg=GREEN if cf_enabled() else MUTED,
                                  wraplength=640, justify="left")
        self.cf_status.pack(anchor="w", pady=(10, 0))

    # ───────────────────────── Adres publiczny, port, samouczek ─────────────────────────
    def server_port(self):
        p = self.get_prop("server-port", "25565")
        return int(p) if p.isdigit() else 25565

    def address_text(self):
        pa = self.playit_addr()
        if pa:
            return pa
        if self.public_ip == "":
            return "Wykrywanie adresu…"
        if self.public_ip is None:
            return "Nie udało się wykryć (sprawdź internet)"
        return f"{self.public_ip}:{self.server_port()}"

    def register_addr_label(self, lbl):
        self.addr_labels.append(lbl)
        lbl.config(text=self.address_text())

    def update_addr_labels(self):
        text = self.address_text()
        alive = []
        for lbl in self.addr_labels:
            try:
                lbl.config(text=text)
                alive.append(lbl)
            except tk.TclError:
                pass
        self.addr_labels = alive

    def refresh_info(self):
        """Wykrywa publiczny adres IP w tle (nie blokuje okna)."""
        self.public_ip = ""
        self.update_addr_labels()

        def work():
            ip = get_public_ip()
            self.msg_queue.put(("call", lambda: self._set_public_ip(ip)))

        threading.Thread(target=work, daemon=True).start()

    def _set_public_ip(self, ip):
        self.public_ip = ip
        self.update_addr_labels()

    def copy_address(self, btn=None):
        if not (self.public_ip or self.playit_addr()):
            messagebox.showinfo("Adres", "Adres nie jest jeszcze wykryty. Poczekaj chwilę albo kliknij ↻.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.address_text())
        btn = btn or self.btn_copy
        btn.set_text("✔  Skopiowano")
        self.root.after(1500, lambda: btn.set_text("📋  Kopiuj"))

    def _set_net_status(self, text, color):
        try:
            self.net_status.config(text=text, fg=color)
        except tk.TclError:
            pass

    def open_port_upnp(self, done=None):
        port = self.server_port()
        self._set_net_status("⏳ Otwieram port przez miniupnpc…", AMBER)

        def work():
            ok, msg = upnp_open_port(port, log=lambda t: self.msg_queue.put(("tagged", (f"[UPnP] {t}\n", "system"))))

            def finish():
                self._set_net_status(("✔ " if ok else "✖ ") + msg, GREEN if ok else RED)
                if done:
                    done(ok, msg)
                if not ok:
                    if done:  # wywołane z samouczka — okno pokażemy po jego zamknięciu
                        self.pending_playit = msg
                    else:
                        self.show_playit_dialog(msg)

            self.msg_queue.put(("call", finish))

        threading.Thread(target=work, daemon=True).start()

    def open_firewall(self, done=None):
        port = self.server_port()
        ok = add_firewall_rule(port)
        msg = ("Wyjątek w zaporze dodany (potwierdź okno administratora, jeśli się pojawiło)." if ok
               else "Nie dodano wyjątku w zaporze (brak zgody administratora albo system inny niż Windows).")
        self._set_net_status(("✔ " if ok else "✖ ") + msg, GREEN if ok else RED)
        if done:
            done(ok, msg)

    def show_tutorial(self, first_run=False):
        def finished():
            CONFIG["tutorial_done"] = True
            save_config()
            if self.pending_playit:
                reason, self.pending_playit = self.pending_playit, None
                self.root.after(400, lambda: self.show_playit_dialog(reason))

        Tutorial(self, on_finish=finished)

    # ───────────────────────── Wersja serwera i konserwacja ─────────────────────────
    def build_server_tab(self):
        sf = ScrollFrame(self.tab_server)
        sf.pack(fill="both", expand=True)
        body = sf.inner
        self.srv_labels = {}

        card = Card(body)
        card.pack(fill="x", pady=(0, 14), padx=(0, 4))
        ci = tk.Frame(card, bg=CARD)
        ci.pack(fill="x", padx=22, pady=20)
        tk.Label(ci, text="Zainstalowany serwer", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        grid = tk.Frame(ci, bg=CARD)
        grid.pack(fill="x", pady=(12, 0))
        rows = [("type", "Typ serwera"), ("version", "Wersja Minecrafta"), ("latest", "Najnowsza wersja"),
                ("java", "Java"), ("dir", "Folder serwera"), ("world", "Rozmiar świata"),
                ("backups", "Rozmiar backupów"), ("total", "Cały folder serwera")]
        for r, (key, label) in enumerate(rows):
            tk.Label(grid, text=label, font=(FONT, 10), bg=CARD, fg=MUTED, anchor="w", width=22).grid(
                row=r, column=0, sticky="w", pady=3)
            lbl = tk.Label(grid, text="—", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT, anchor="w",
                           wraplength=520, justify="left")
            lbl.grid(row=r, column=1, sticky="w", pady=3)
            self.srv_labels[key] = lbl
        btns = tk.Frame(ci, bg=CARD)
        btns.pack(anchor="w", pady=(16, 0))
        RoundedButton(btns, "🔄  Zmień wersję serwera…", self.open_version_changer, bg=ACCENT, width=240,
                      height=42, parent_bg=CARD).pack(side="left")
        RoundedButton(btns, "📂  Otwórz folder serwera", self.open_server_dir, bg=VIOLET, width=210,
                      height=42, parent_bg=CARD).pack(side="left", padx=10)
        RoundedButton(btns, "📋  Kopiuj raport", self.copy_diagnostics, bg=BTN_GREY, width=170,
                      height=42, parent_bg=CARD).pack(side="left")
        btns2 = tk.Frame(ci, bg=CARD)
        btns2.pack(anchor="w", pady=(10, 0))
        RoundedButton(btns2, "🔧  Sprawdź zgodność modów / pluginów i napraw", self.manual_repair_check,
                      bg=AMBER, fg="#1a1204", width=400, height=42, parent_bg=CARD).pack(side="left")
        RoundedButton(btns2, "🆕  Nowy serwer…", self.new_server_dialog, bg="#dc2626", width=200, height=42,
                      parent_bg=CARD).pack(side="left", padx=10)
        tk.Label(ci, text="Zmiana wersji tworzy nowy serwer obok starego, przenosi świat, ustawienia i backupy, "
                          "a następnie automatycznie usuwa stary serwer. Przed zmianą powstaje kopia zapasowa świata.",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=680, justify="left").pack(anchor="w", pady=(12, 0))

        card2 = Card(body)
        card2.pack(fill="x", pady=(0, 16), padx=(0, 4))
        c2 = tk.Frame(card2, bg=CARD)
        c2.pack(fill="x", padx=22, pady=20)
        tk.Label(c2, text="Konserwacja", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(c2, text="Usuwa stare logi, raporty awarii (crash-reports) i zrzuty błędów Javy — odzyskasz miejsce "
                          "na dysku. Bieżący log (latest.log) zostaje.",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=680, justify="left").pack(anchor="w", pady=(2, 12))
        RoundedButton(c2, "🧹  Wyczyść stare logi i raporty awarii", self.clean_logs, bg="#0ea5e9", width=330,
                      height=40, parent_bg=CARD).pack(anchor="w")
        self.clean_status = tk.Label(c2, text="", font=(FONT, 9, "bold"), bg=CARD, fg=MUTED)
        self.clean_status.pack(anchor="w", pady=(10, 0))

    def refresh_server_info(self):
        ver = CONFIG.get("mc_version") or detect_mc_version(SERVER_DIR)
        if ver and not CONFIG.get("mc_version"):
            CONFIG["mc_version"] = ver
            save_config()
        l = self.srv_labels
        l["type"].config(text=type_info()["label"])
        l["version"].config(text=ver or "nieznana (uruchom serwer raz — wersja zostanie wykryta)")
        l["java"].config(text=CONFIG.get("java_path") or "systemowa (polecenie „java”)")
        l["dir"].config(text=SERVER_DIR)
        for k in ("latest", "world", "backups", "total"):
            l[k].config(text="liczenie…", fg=MUTED)
        world = self.get_prop("level-name", "world")

        def work():
            try:
                latest = http_json(MOJANG_MANIFEST)["latest"]["release"]
            except Exception:
                latest = None
            sizes = (folder_size(os.path.join(SERVER_DIR, world)), folder_size(BACKUP_DIR),
                     folder_size(SERVER_DIR))
            self.msg_queue.put(("call", lambda: self._show_server_info(latest, sizes)))

        threading.Thread(target=work, daemon=True).start()

    def _show_server_info(self, latest, sizes):
        cur = CONFIG.get("mc_version")
        if latest is None:
            text, color = "nie udało się sprawdzić (brak internetu?)", MUTED
        elif cur == latest:
            text, color = f"{latest} — masz najnowszą ✔", "#4ade80"
        elif cur:
            text, color = f"{latest} — dostępna nowsza wersja!", AMBER
        else:
            text, color = latest, TEXT
        l = self.srv_labels
        try:
            l["latest"].config(text=text, fg=color)
            l["world"].config(text=fmt_size(sizes[0]), fg=TEXT)
            l["backups"].config(text=fmt_size(sizes[1]), fg=TEXT)
            l["total"].config(text=fmt_size(sizes[2]), fg=TEXT)
        except tk.TclError:
            pass

    def open_version_changer(self):
        if self.is_running():
            messagebox.showwarning("Uwaga", "Zatrzymaj serwer przed zmianą wersji.")
            return
        if self.backup_busy:
            messagebox.showinfo("Uwaga", "Trwa backup — poczekaj, aż się zakończy.")
            return
        VersionChanger(self)

    def open_server_dir(self):
        os.makedirs(SERVER_DIR, exist_ok=True)
        os.startfile(SERVER_DIR)

    def clean_logs(self):
        targets = []
        logs = os.path.join(SERVER_DIR, "logs")
        if os.path.isdir(logs):
            targets += [os.path.join(logs, f) for f in os.listdir(logs) if f != "latest.log"]
        crash = os.path.join(SERVER_DIR, "crash-reports")
        if os.path.isdir(crash):
            targets += [os.path.join(crash, f) for f in os.listdir(crash)]
        if os.path.isdir(SERVER_DIR):
            targets += [os.path.join(SERVER_DIR, f) for f in os.listdir(SERVER_DIR) if f.startswith("hs_err_pid")]
        freed = count = 0
        for p in targets:
            if os.path.isfile(p):
                try:
                    size = os.path.getsize(p)
                    os.remove(p)
                    freed += size
                    count += 1
                except OSError:
                    pass
        self.clean_status.config(text=f"✔ Usunięto plików: {count}, odzyskano {fmt_size(freed)}.", fg=GREEN)

    # ───────────────────────── Odliczanie, zasoby, test połączenia ─────────────────────────
    def graceful(self, seconds, restart):
        """Stop/restart z ostrzeżeniami na czacie i zapisem świata."""
        self._cd_token += 1
        token = self._cd_token
        self.log(f"=== Odliczanie {'restartu' if restart else 'zatrzymania'}: {seconds} s ===\n", "system")
        self._countdown(seconds, restart, token)

    def _countdown(self, left, restart, token):
        if token != self._cd_token or not self.alive or not self.is_running():
            return
        if left <= 0:
            if restart:
                self.restart_server()
            else:
                self.stop_server()
            return
        verb = "zrestartowany" if restart else "zatrzymany"
        if left >= 60:
            self.broadcast(f"Serwer zostanie {verb} za minutę!", "red")
        elif left in (30, 10, 5, 3, 2, 1):
            self.broadcast(f"Serwer zostanie {verb} za {left} s!", "red")
        if left == 5:
            self.send_command_text("save-all")
        self.root.after(1000, lambda: self._countdown(left - 1, restart, token))

    def cancel_countdown(self):
        self._cd_token += 1
        if self.is_running():
            self.broadcast("Odliczanie zostało anulowane.", "green")
            self.log("=== Odliczanie anulowane ===\n", "system")

    def check_connection(self):
        if not (self.public_ip or self.playit_addr()):
            messagebox.showinfo("Adres", "Adres nie jest jeszcze wykryty. Poczekaj chwilę albo kliknij ↻.")
            return
        if not self.is_running() or not self.server_ready:
            messagebox.showwarning("Uwaga", "Najpierw uruchom serwer i poczekaj na status ONLINE.")
            return
        addr = self.playit_addr() or f"{self.public_ip}:{self.server_port()}"
        self._set_net_status("⏳ Sprawdzam, czy serwer jest widoczny z internetu… (do 30 s)", AMBER)

        def work():
            err = None
            online = None
            try:
                data = http_json(f"https://api.mcsrvstat.us/3/{addr}", timeout=30)
                online = bool(data.get("online"))
            except Exception as e:
                err = str(e)

            def finish():
                if online:
                    self._set_net_status(f"✔ Serwer jest widoczny z internetu — znajomi mogą wejść pod adresem {addr}",
                                         GREEN)
                elif online is False:
                    self._set_net_status("✖ Serwer nie jest widoczny z internetu. Użyj przycisków powyżej (UPnP i "
                                         "zapora) albo ustaw przekierowanie portu w routerze. Wynik zewnętrznego "
                                         "testu może być opóźniony do 5 minut.", RED)
                else:
                    self._set_net_status(f"✖ Nie udało się wykonać testu ({err}).", RED)

            self.msg_queue.put(("call", finish))

        threading.Thread(target=work, daemon=True).start()

    # ───────────────────────── Pulpit ─────────────────────────
    def build_dashboard_tab(self):
        tab = self.tab_dash
        self.dash = {}
        tiles = tk.Frame(tab, bg=BG)
        tiles.pack(fill="x")
        for c in range(4):
            tiles.grid_columnconfigure(c, weight=1, uniform="d")
        for i, (key, cap, init) in enumerate([("status", "STATUS", "OFFLINE"), ("players", "GRACZE ONLINE", "0"),
                                              ("uptime", "CZAS DZIAŁANIA", "—"), ("res", "ZASOBY SERWERA", "—")]):
            card = Card(tiles)
            card.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0 if i == 3 else 6))
            inner = tk.Frame(card, bg=CARD)
            inner.pack(fill="x", padx=18, pady=14)
            tk.Label(inner, text=cap, font=(FONT, 8, "bold"), bg=CARD, fg=MUTED).pack(anchor="w")
            lbl = tk.Label(inner, text=init, font=(FONT, 17, "bold"), bg=CARD, fg=TEXT)
            lbl.pack(anchor="w", pady=(4, 0))
            sub = tk.Label(inner, text=" ", font=(FONT, 9), bg=CARD, fg=MUTED)
            sub.pack(anchor="w")
            self.dash[key] = lbl
            self.dash[key + "_sub"] = sub
        self.dash["status"].config(fg="#f87171")

        mid = tk.Frame(tab, bg=BG)
        mid.pack(fill="x", pady=(12, 0))
        mid.grid_columnconfigure(0, weight=3, uniform="m")
        mid.grid_columnconfigure(1, weight=2, uniform="m")

        chart_card = Card(mid)
        chart_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        ci = tk.Frame(chart_card, bg=CARD)
        ci.pack(fill="both", expand=True, padx=18, pady=14)
        head = tk.Frame(ci, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="Obciążenie (ostatnie 2 minuty)", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(side="left")
        tk.Label(head, text="━ CPU", font=(FONT, 9, "bold"), bg=CARD, fg=AMBER).pack(side="right")
        tk.Label(head, text="━ RAM    ", font=(FONT, 9, "bold"), bg=CARD, fg=ACCENT_2).pack(side="right")
        self.chart = tk.Canvas(ci, height=150, bg=INPUT, highlightthickness=1, highlightbackground=BORDER)
        self.chart.pack(fill="x", pady=(10, 0))

        ctrl = Card(mid)
        ctrl.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        co = tk.Frame(ctrl, bg=CARD)
        co.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(co, text="Sterowanie", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        grid = tk.Frame(co, bg=CARD)
        grid.pack(anchor="w", pady=(10, 0))
        self.dash_start = RoundedButton(grid, "▶  Start", self.start_server, bg=GREEN, width=120, height=36, parent_bg=CARD)
        self.dash_start.grid(row=0, column=0, padx=(0, 6), pady=3)
        self.dash_stop = RoundedButton(grid, "■  Stop", self.stop_server, bg=RED, width=120, height=36,
                                       parent_bg=CARD, disabled=True)
        self.dash_stop.grid(row=0, column=1, pady=3)
        self.dash_restart = RoundedButton(grid, "↻  Restart", self.restart_server, bg=AMBER, fg="#1a1204",
                                          width=120, height=36, parent_bg=CARD, disabled=True)
        self.dash_restart.grid(row=1, column=0, padx=(0, 6), pady=3)
        self.dash_copy = RoundedButton(grid, "📋  Kopiuj adres", None, bg=ACCENT, width=120, height=36, parent_bg=CARD)
        self.dash_copy.command = lambda: self.copy_address(self.dash_copy)
        self.dash_copy.grid(row=1, column=1, pady=3)
        tk.Label(co, text="Adres dla znajomych", font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w", pady=(12, 3))
        self.dash_addr = tk.Label(co, text="…", font=("Consolas", 11, "bold"), bg=INPUT, fg=ACCENT_2, padx=10, pady=6)
        self.dash_addr.pack(anchor="w")
        self.register_addr_label(self.dash_addr)

        bot = tk.Frame(tab, bg=BG)
        bot.pack(fill="both", expand=True, pady=(12, 0))
        bot.grid_columnconfigure(0, weight=3, uniform="b")
        bot.grid_columnconfigure(1, weight=2, uniform="b")
        bot.grid_rowconfigure(0, weight=1)

        fc = Card(bot)
        fc.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        fi = tk.Frame(fc, bg=CARD)
        fi.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(fi, text="Ostatnia aktywność", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        self.feed = tk.Text(fi, bg=INPUT, fg=TEXT, font=(FONT, 9), relief="flat", bd=0, padx=10, pady=8,
                            height=6, wrap="word", state="disabled", spacing1=2)
        self.feed.pack(fill="both", expand=True, pady=(8, 0))
        self.feed.tag_configure("time", foreground=MUTED, font=("Consolas", 9))
        self.feed.tag_configure("info", foreground=TEXT)
        self.feed.tag_configure("ok", foreground="#4ade80")
        self.feed.tag_configure("warn", foreground="#fbbf24")
        self.feed.tag_configure("err", foreground="#f87171")

        tc = Card(bot)
        tc.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ti = tk.Frame(tc, bg=CARD)
        ti.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(ti, text="Zaplanowane zadania", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        self.tasks_lbl = tk.Label(ti, text="", font=(FONT, 10), bg=CARD, fg=TEXT, justify="left", anchor="nw",
                                  wraplength=300)
        self.tasks_lbl.pack(anchor="w", pady=(8, 0), fill="x")
        self.disk_lbl = tk.Label(ti, text="", font=(FONT, 9), bg=CARD, fg=MUTED, anchor="w")
        self.disk_lbl.pack(anchor="w", pady=(12, 0))
        self.add_event("Program uruchomiony", "info")

    def add_event(self, text, kind="info"):
        fleet_event(self.rt.display_name(), text, kind)
        if not hasattr(self, "feed"):
            return
        try:
            self.feed.config(state="normal")
            self.feed.insert("1.0", time.strftime("%H:%M:%S") + "  ", "time", text + "\n", kind)
            if int(self.feed.index("end-1c").split(".")[0]) > 200:
                self.feed.delete("150.0", tk.END)
            self.feed.config(state="disabled")
        except tk.TclError:
            pass

    def tasks_text(self):
        now = time.time()
        running = self.is_running() and self.server_ready
        lines = []

        def left(interval_min, last):
            if not running:
                return "po starcie serwera"
            m = int(max(0, interval_min * 60 - (now - last)) // 60)
            return f"za {m} min" if m else "za chwilę"

        if self.opts["auto_save"]:
            lines.append(f"💾  Zapis świata — {left(self._int(self.save_interval, 10), self.last_save)}")
        if self.opts["auto_backup"]:
            lines.append(f"📦  Backup — {left(self._int(self.backup_interval, 30), self.last_auto_backup)}")
        active = sum(1 for t in self.tasks if t.get("enabled", True))
        if self.opts["announce"] and active:
            lines.append(f"📢  Zadania cykliczne — aktywnych: {active}")
        if self.opts["daily_restart"]:
            lines.append(f"🔁  Restart — codziennie o {self._int(self.restart_hour, 4):02d}:00")
        if self.opts["backup_on_stop"]:
            lines.append("🛑  Backup po zatrzymaniu serwera")
        if not lines:
            return "Brak aktywnych zadań. Włącz je w Ustawienia → Automatyzacja."
        return "\n".join(lines)

    def draw_chart(self):
        c = self.chart
        try:
            w = max(c.winfo_width(), 200)
            h = max(c.winfo_height(), 100)
            c.delete("all")
        except tk.TclError:
            return
        for frac in (0.25, 0.5, 0.75):
            y = h - frac * h
            c.create_line(0, y, w, y, fill="#18223d")

        def line(data, color):
            if len(data) < 2:
                return
            step = w / (self.hist_len - 1)
            pts = []
            for i, v in enumerate(data):
                pts += [w - (len(data) - 1 - i) * step, h - 6 - (h - 12) * min(max(v, 0), 100) / 100]
            c.create_line(*pts, fill=color, width=2, smooth=True)

        line(self.hist_ram, ACCENT_2)
        line(self.hist_cpu, AMBER)
        if not self.hist_ram:
            c.create_text(w / 2, h / 2, text="Wykres pojawi się po uruchomieniu serwera", fill=MUTED, font=(FONT, 10))

    def sync_dash(self):
        if not self.alive or not hasattr(self, "dash"):
            return
        try:
            d = self.dash
            badge = self.status_badge
            d["status"].config(text=badge.cget("text").replace("●", "").strip(), fg=badge.cget("fg"))
            d["players"].config(text=str(len(self.players)))
            if time.time() - self._mp_t > 30:
                self._mp, self._mp_t = self.get_prop("max-players", "?"), time.time()
            d["players_sub"].config(text=f"maks. {self._mp}  •  rekord {CONFIG.get('peak_players', 0)}")
            if self.start_time:
                s = int(time.time() - self.start_time)
                d["uptime"].config(text=f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}")
            else:
                d["uptime"].config(text="—")
            d["uptime_sub"].config(text=f"⚠ lagi: {self.lag_count}" if self.lag_count else " ")
            if self.is_running() and self.last_res:
                d["res"].config(text=self.last_res[0])
                d["res_sub"].config(text=self.last_res[1])
            else:
                d["res"].config(text="—")
                d["res_sub"].config(text=" ")
            for b, src in ((self.dash_start, self.btn_start), (self.dash_stop, self.btn_stop),
                           (self.dash_restart, self.btn_restart)):
                if b.enabled != src.enabled:
                    b.set_enabled(src.enabled)
            self.tasks_lbl.config(text=self.tasks_text())
            if time.time() - self._disk_t > 30:
                self._disk_t = time.time()
                self._update_disk()
            self.draw_chart()
        except tk.TclError:
            pass

    # ───────────────────────── Gracze: listy i czat ─────────────────────────
    def build_players_extra(self):
        root_tab = self.tab_players
        seg = tk.Frame(root_tab, bg=BG)
        seg.pack(fill="x", pady=(0, 10))
        self.pl_btns = {}
        self.pl_lists = {}
        self.pl_targets = {}
        specs = self.list_specs()
        for key, label in (("online", "👥  Online"), ("whitelist", "✅  Whitelist"), ("ops", "👑  OP"),
                           ("bans", "🔨  Bany"), ("chat", "💬  Czat"), ("tasks", "📢  Cykliczne")):
            b = RoundedButton(seg, label, lambda k=key: self.show_pl_tab(k), bg=BTN_GREY, width=112, height=36,
                              radius=9, parent_bg=BG)
            b.pack(side="left", padx=(0, 6))
            self.pl_btns[key] = b
        for key, spec in specs.items():
            self.build_list_tab(key, spec)
        self.build_chat_tab()
        self.build_tasks_tab()
        self.refresh_tasks()
        self.show_pl_tab("online")

    def show_pl_tab(self, key):
        for k, fr in self.pl_frames.items():
            fr.pack_forget()
        self.pl_frames[key].pack(fill="both", expand=True)
        for k, b in self.pl_btns.items():
            b.base = ACCENT if k == key else BTN_GREY
            b._apply_state()
        if key in self.pl_lists:
            self.refresh_list(key)
        elif key == "tasks":
            self.refresh_tasks()

    def list_specs(self):
        return {
            "whitelist": {"columns": [("name", "Nick", 260, "w"), ("uuid", "UUID", 360, "w")],
                          "add": "whitelist add {n}", "rm": "whitelist remove {n}",
                          "hint": "Gracze, którzy mogą wejść, gdy Whitelist jest włączony (Edytor Properties → "
                                  "Whitelist). Dodawanie wymaga działającego serwera."},
            "ops": {"columns": [("name", "Nick", 220, "w"), ("level", "Poziom", 80, "w"), ("uuid", "UUID", 360, "w")],
                    "add": "op {n}", "rm": "deop {n}",
                    "hint": "Operatorzy mają uprawnienia administratora. Dodawanie wymaga działającego serwera."},
            "bans": {"columns": [("target", "Nick / IP", 240, "w"), ("kind", "Typ", 80, "w"),
                                 ("reason", "Powód", 260, "w"), ("exp", "Do kiedy", 140, "w")],
                     "add": "ban {n}", "rm": "pardon {n}",
                     "hint": "Wpisz nick (ban gracza) albo adres IP (ban IP). Dodawanie wymaga działającego serwera."},
        }

    def build_list_tab(self, key, spec):
        frame = tk.Frame(self.tab_players, bg=BG)
        self.pl_frames[key] = frame
        card = Card(frame)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=18, pady=16)
        top = tk.Frame(inner, bg=CARD)
        top.pack(fill="x")
        w, entry = make_entry(top, 24)
        w.pack(side="left", padx=(0, 10))
        entry.bind("<Return>", lambda e, k=key: self.list_add(k))
        RoundedButton(top, "➕  Dodaj", lambda k=key: self.list_add(k), bg=GREEN, width=110, height=36,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(top, "➖  Usuń zaznaczone", lambda k=key: self.list_remove(k), bg=RED, width=170, height=36,
                      parent_bg=CARD).pack(side="left", padx=10)
        RoundedButton(top, "↻", lambda k=key: self.refresh_list(k), bg=BTN_GREY, width=44, height=36,
                      parent_bg=CARD).pack(side="right")
        wrap, tree = self.make_tree(inner, spec["columns"], selectmode="extended")
        wrap.pack(fill="both", expand=True, pady=(12, 0))
        tk.Label(inner, text=spec["hint"], font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=720,
                 justify="left").pack(anchor="w", pady=(10, 0))
        self.pl_lists[key] = {"entry": entry, "tree": tree, **spec}
        self.pl_targets[key] = {}

    def read_json_list(self, name):
        try:
            with open(os.path.join(SERVER_DIR, name), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def refresh_list(self, key):
        info = self.pl_lists.get(key)
        if not info:
            return
        tree = info["tree"]
        for i in tree.get_children():
            tree.delete(i)
        targets = {}
        rows = []
        if key == "whitelist":
            for e in self.read_json_list("whitelist.json"):
                rows.append(((e.get("name", "?"), e.get("uuid", "")), ("player", e.get("name", ""))))
        elif key == "ops":
            for e in self.read_json_list("ops.json"):
                rows.append(((e.get("name", "?"), e.get("level", ""), e.get("uuid", "")), ("player", e.get("name", ""))))
        else:
            for e in self.read_json_list("banned-players.json"):
                rows.append(((e.get("name", "?"), "Gracz", e.get("reason", ""), e.get("expires", "forever")),
                             ("player", e.get("name", ""))))
            for e in self.read_json_list("banned-ips.json"):
                rows.append(((e.get("ip", "?"), "IP", e.get("reason", ""), e.get("expires", "forever")),
                             ("ip", e.get("ip", ""))))
        for i, (values, target) in enumerate(rows):
            iid = str(i)
            tree.insert("", "end", iid=iid, values=values)
            targets[iid] = target
        self.pl_targets[key] = targets

    def list_add(self, key):
        info = self.pl_lists[key]
        name = info["entry"].get().strip()
        if not name:
            messagebox.showinfo("Lista", "Wpisz nick (lub adres IP dla banów).")
            return
        if not self.is_running():
            messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony — dodawanie wymaga działającego serwera.")
            return
        if key == "bans":
            cmd = f"ban-ip {name}" if RE_IP.match(name) else f"ban {name}"
        else:
            cmd = info["add"].replace("{n}", name)
        self.send_command_text(cmd)
        info["entry"].delete(0, tk.END)
        self.root.after(1500, lambda: self.refresh_list(key))

    def list_remove(self, key):
        info = self.pl_lists[key]
        sel = info["tree"].selection()
        if not sel:
            messagebox.showinfo("Lista", "Zaznacz wpisy do usunięcia.")
            return
        picked = [self.pl_targets[key][i] for i in sel if i in self.pl_targets[key]]
        if self.is_running():
            for kind, target in picked:
                if key == "bans":
                    self.send_command_text(f"pardon-ip {target}" if kind == "ip" else f"pardon {target}")
                else:
                    self.send_command_text(info["rm"].replace("{n}", target))
            self.root.after(1500, lambda: self.refresh_list(key))
            return
        # serwer wyłączony — edycja plików JSON bezpośrednio
        files = {"whitelist": [("whitelist.json", "name", "player")], "ops": [("ops.json", "name", "player")],
                 "bans": [("banned-players.json", "name", "player"), ("banned-ips.json", "ip", "ip")]}[key]
        try:
            for fname, field, kind in files:
                names = {t.lower() for k, t in picked if k == kind}
                if not names:
                    continue
                data = self.read_json_list(fname)
                data = [e for e in data if str(e.get(field, "")).lower() not in names]
                with open(os.path.join(SERVER_DIR, fname), "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
        except OSError as e:
            messagebox.showerror("Błąd", f"Nie udało się zapisać pliku:\n{e}")
        self.refresh_list(key)

    def build_chat_tab(self):
        frame = tk.Frame(self.tab_players, bg=BG)
        self.pl_frames["chat"] = frame
        box = tk.Frame(frame, bg=CONSOLE_BG, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(box, orient="vertical")
        self.chat_area = tk.Text(box, bg=CONSOLE_BG, fg=TEXT, font=(FONT, 10), relief="flat", bd=0, padx=14,
                                 pady=10, wrap="word", state="disabled", yscrollcommand=sb.set, spacing1=3,
                                 selectbackground="#2a3a66")
        sb.config(command=self.chat_area.yview)
        sb.pack(side="right", fill="y")
        self.chat_area.pack(side="left", fill="both", expand=True)
        self.chat_area.tag_configure("time", foreground=MUTED, font=("Consolas", 9))
        self.chat_area.tag_configure("nick", foreground=ACCENT_2, font=(FONT, 10, "bold"))
        self.chat_area.tag_configure("sys", foreground=MUTED, font=(FONT, 9, "italic"))
        self.chat_area.tag_configure("srv", foreground="#fbbf24", font=(FONT, 10, "bold"))
        bar = tk.Frame(frame, bg=BG)
        bar.pack(fill="x", pady=(10, 0))
        wrap = tk.Frame(bar, bg=INPUT, highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT_2)
        wrap.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.chat_entry = tk.Entry(wrap, font=(FONT, 11), bg=INPUT, fg=TEXT, insertbackground="white", relief="flat", bd=0)
        self.chat_entry.pack(fill="x", padx=12, pady=10)
        self.chat_entry.bind("<Return>", lambda e: self.send_chat())
        RoundedButton(bar, "📢  Wyślij jako serwer", self.send_chat, bg=ACCENT, width=190, height=42,
                      parent_bg=BG).pack(side="right")

    def add_chat(self, kind, nick, text):
        if not hasattr(self, "chat_area"):
            return
        try:
            self.chat_area.config(state="normal")
            ts = time.strftime("%H:%M")
            if kind == "chat":
                self.chat_area.insert(tk.END, ts + "  ", "time", nick, "nick", f":  {text}\n")
            elif kind == "srv":
                self.chat_area.insert(tk.END, ts + "  ", "time", f"[Serwer]  {text}\n", "srv")
            else:
                self.chat_area.insert(tk.END, ts + "  ", "time", f"{text}\n", "sys")
            if int(self.chat_area.index("end-1c").split(".")[0]) > 1000:
                self.chat_area.delete("1.0", "200.0")
            self.chat_area.see(tk.END)
            self.chat_area.config(state="disabled")
        except tk.TclError:
            pass

    def send_chat(self):
        msg = self.chat_entry.get().strip()
        if not msg:
            return
        if not self.is_running():
            messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
            return
        self.broadcast(msg, "gold")
        self.add_chat("srv", None, msg)
        self.chat_entry.delete(0, tk.END)

    def beep_if(self, key):
        if not self.opts.get(key):
            return
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            try:
                self.root.bell()
            except tk.TclError:
                pass

    def _player_joined(self, name):
        if name in self.players:
            return
        self.players.add(name)
        self.rt.join_times[name] = time.time()
        if self.enforce_cap(self.rt, name):
            return  # gracz ponad limit został wyrzucony
        self.refresh_players_ui()
        self.add_event(f"➕ {name} dołączył do gry", "ok")
        self.add_chat("sys", None, f"{name} dołączył do gry")
        self.beep_if("sound")
        if len(self.players) > CONFIG.get("peak_players", 0):
            CONFIG["peak_players"] = len(self.players)
            save_config()
        self.welcome_player(name)

    def _player_left(self, name):
        if name not in self.players:
            return
        self.players.discard(name)
        self.refresh_players_ui()
        self.add_event(f"➖ {name} opuścił grę", "info")
        self.add_chat("sys", None, f"{name} opuścił grę")

    def parse_line(self, line):
        msg = log_message(line)
        m = MSG_CHAT.match(msg)
        if m:
            self.add_chat("chat", m.group(1), m.group(2).strip())
            return
        m = MSG_JOIN.match(msg) or MSG_LOGIN.match(msg)
        if m:
            self._player_joined(m.group(1))
            return
        m = MSG_LEAVE.match(msg) or MSG_LOST.match(msg)
        if m:
            self._player_left(m.group(1))
            return
        m = MSG_SAY.match(msg)
        if m:
            self.add_chat("srv", None, m.group(1).strip())
            return
        m = RE_LIST.search(msg)
        if m:
            self.players = {n.strip() for n in m.group(3).split(",") if n.strip()}
            self.refresh_players_ui()
            return
        if "Done (" in msg and "For help" in msg:
            self.server_ready = True
            self.set_status("online")
            self.add_event("✅ Serwer uruchomiony i gotowy do gry", "ok")
            if content_kind() != "none":
                self.root.after(3000, self.check_plugin_issues)
            return
        if re.search(r"\bsaved\b", msg, re.I):
            self.rt.saved_flag = True
        if "Can't keep up!" in msg:
            self.lag_count += 1
            if time.time() - self._last_lag_event > 30:
                self._last_lag_event = time.time()
                self.add_event("⚠ Serwer nie nadąża (lag) — rozważ więcej RAM lub mniejszy zasięg widzenia", "warn")

    def _ping_players(self):
        if self._ping_busy:
            return
        self._ping_busy = True
        self._last_ping = time.time()
        port = self.server_port()

        def work():
            res = mc_ping(port)
            self.msg_queue.put(("call", lambda: self._on_ping(res)))

        threading.Thread(target=work, daemon=True).start()

    def _on_ping(self, res):
        """Liczba i nazwy graczy ze statusu serwera — pewne nawet wtedy, gdy format logów jest nietypowy."""
        self._ping_busy = False
        if not self.alive or not self.is_running():
            return
        if res is None:
            self.ping_count = None
            return
        if not self.server_ready:
            self.server_ready = True
            self.set_status("online")
            self.add_event("✅ Serwer odpowiada — gotowy do gry", "ok")
        online = res["online"]
        names = [n for n in res["names"] if n.lower() != "anonymous player"]
        self.ping_count = online
        before = set(self.players)
        if online == 0:
            self.players = set()
        elif names and len(names) >= online:
            self.players = set(names)
        elif names:
            self.players |= set(names)
        if self.players != before:
            for n in sorted(self.players - before):
                self.add_event(f"➕ {n} dołączył do gry", "ok")
                self.add_chat("sys", None, f"{n} dołączył do gry")
                self.welcome_player(n)
            for n in sorted(before - self.players):
                self.add_event(f"➖ {n} opuścił grę", "info")
                self.add_chat("sys", None, f"{n} opuścił grę")
            if len(self.players) > CONFIG.get("peak_players", 0):
                CONFIG["peak_players"] = len(self.players)
                save_config()
            self.refresh_players_ui()
        if (online != len(self.players) and time.time() - self._last_list > 30
                and (self._list_replies > 0 or self._list_polls < 3)):
            self._poll_list()

    def _poll_list(self):
        """Cicha komenda „list” (bez wpisu w konsoli), gdy sama liczba graczy nie daje nazw."""
        self._last_list = time.time()
        self._list_polls += 1
        try:
            self.process.stdin.write("list\n")
            self.process.stdin.flush()
            self._silent_list_until = time.time() + 4
        except Exception:
            pass


    # ───────────────────────── Konsola: filtr, szukanie, uzupełnianie ─────────────────────────
    def set_log_filter(self, mode):
        allowed = {"all": None, "warn": {"warn", "error"}, "error": {"error"}, "cmd": {"cmd", "system"}}[mode]
        for tag in ("info", "warn", "error", "cmd", "system", "ok"):
            self.log_area.tag_configure(tag, elide=(allowed is not None and tag not in allowed))
        for k, b in self.filter_btns.items():
            b.base = ACCENT if k == mode else BTN_GREY
            b._apply_state()
        self.log_area.see(tk.END)

    def search_log(self):
        term = self.search_var.get()
        self.log_area.tag_remove("found", "1.0", tk.END)
        if not term:
            self.search_lbl.config(text="")
            return
        count = 0
        idx = "1.0"
        while True:
            idx = self.log_area.search(term, idx, stopindex=tk.END, nocase=True)
            if not idx:
                break
            end = f"{idx}+{len(term)}c"
            self.log_area.tag_add("found", idx, end)
            count += 1
            idx = end
        nxt = (self.log_area.search(term, self._search_idx, stopindex=tk.END, nocase=True)
               or self.log_area.search(term, "1.0", stopindex=tk.END, nocase=True))
        if nxt:
            self.log_area.see(nxt)
            self._search_idx = f"{nxt}+{len(term)}c"
        self.search_lbl.config(text=f"trafień: {count}")

    def tab_complete(self, event):
        text = self.cmd_entry.get()
        parts = text.split(" ")
        last = parts[-1]
        pool = COMMANDS if len(parts) == 1 else sorted(self.players, key=str.lower)
        matches = [c for c in pool if c.lower().startswith(last.lower())]
        if matches:
            prefix = os.path.commonprefix([m.lower() for m in matches]) if len(matches) > 1 else matches[0]
            if len(matches) == 1:
                new = matches[0] + " "
            else:
                new = next((m for m in matches if m.lower() == prefix), prefix)
                self.log("   " + "  ".join(matches[:24]) + "\n", "info")
            self.cmd_entry.delete(0, tk.END)
            self.cmd_entry.insert(0, " ".join(parts[:-1] + [new]))
        return "break"

    # ───────────────────────── Backupy: dodatkowa kopia, raport, port, mody ─────────────────────────
    def update_mirror_label(self):
        d = CONFIG.get("backup_mirror")
        self.mirror_lbl.config(text=d if d else "wyłączona", fg=TEXT if d else MUTED)

    def choose_mirror(self):
        d = filedialog.askdirectory(title="Wybierz folder na dodatkową kopię backupów")
        if d:
            CONFIG["backup_mirror"] = os.path.normpath(d)
            save_config()
            self.update_mirror_label()

    def clear_mirror(self):
        CONFIG.pop("backup_mirror", None)
        save_config()
        self.update_mirror_label()

    def mirror_backup(self, path):
        d = CONFIG.get("backup_mirror")
        if not d or not os.path.isdir(d):
            return

        def work():
            try:
                shutil.copy2(path, os.path.join(d, os.path.basename(path)))
                self.msg_queue.put(("tagged", (f"=== Kopia backupu zapisana także w: {d} ===\n", "ok")))
            except Exception as e:
                self.msg_queue.put(("tagged", (f"[Backup] Nie udało się skopiować do {d}: {e}\n", "error")))

        threading.Thread(target=work, daemon=True).start()

    def copy_diagnostics(self):
        sysj = find_system_java()
        head = [
            f"Minecraft Server Manager — raport diagnostyczny ({time.strftime('%Y-%m-%d %H:%M:%S')})",
            f"System: {sys.platform}   Python: {sys.version.split()[0]}",
            f"Serwer: {CONFIG.get('server_type')} {CONFIG.get('mc_version')}",
            f"Folder: {SERVER_DIR}",
            f"Java programu: {java_exe()}   Java systemowa: {sysj[1] if sysj else 'brak'}",
            f"RAM serwera: {self.ram_var.get()} GB   Port: {self.server_port()}",
            f"Opcje: {self.opts}",
            "", "--- Ostatnie linie konsoli ---",
        ]
        tail = self.log_area.get("1.0", tk.END).strip().splitlines()[-60:]
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(head + tail))
        messagebox.showinfo("Raport", "Skopiowano raport diagnostyczny do schowka.\n"
                                      "Możesz go wkleić komuś, kto pomaga w naprawie problemu "
                                      "(raport nie zawiera Twojego adresu IP).")

    def port_in_use(self, port):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                return s.connect_ex(("127.0.0.1", port)) == 0
        except OSError:
            return False

    def update_resources(self):
        if not self.is_running():
            self.res_lbl.config(text="")
            self.last_res = None
            self._res_prev = None
            return
        mem = process_memory_mb(self.process)
        cpu_s = process_cpu_seconds(self.process)
        if mem is None:
            self.res_lbl.config(text="")
            self.last_res = None
            return
        now = time.time()
        cpu = None
        if self._res_prev and cpu_s is not None:
            dt = now - self._res_prev[0]
            if dt > 0:
                cpu = min(100.0, max(0.0, (cpu_s - self._res_prev[1]) / dt / (os.cpu_count() or 1) * 100))
        self._res_prev = (now, cpu_s) if cpu_s is not None else None
        txt = f"RAM {mem / 1024:.1f} GB" if mem >= 1024 else f"RAM {mem:.0f} MB"
        if cpu is not None:
            txt += f"  •  CPU {cpu:.0f}%"
        self.res_lbl.config(text=txt)

        limit = max(1, self._int(self.ram_var, 4)) * 1024
        self.hist_ram.append(min(100.0, mem / limit * 100))
        self.hist_cpu.append(min(100.0, cpu) if cpu is not None else 0.0)
        del self.hist_ram[:-self.hist_len]
        del self.hist_cpu[:-self.hist_len]
        big = f"{mem / 1024:.1f} GB" if mem >= 1024 else f"{mem:.0f} MB"
        self.last_res = (big, f"CPU {cpu:.0f}%  •  limit {limit // 1024} GB" if cpu is not None
                         else f"limit {limit // 1024} GB")

    # ───────────────────────── Zadania cykliczne, powitanie, komunikaty ─────────────────────────
    def load_tasks(self):
        tasks = CONFIG.get("announcements")
        if not isinstance(tasks, list):  # migracja ze starego, pojedynczego ogłoszenia
            old = CONFIG.get("announce_text")
            tasks = [{"kind": "say", "text": old, "every": CONFIG.get("announce_interval", 15),
                      "enabled": True}] if old else []
        out = []
        for i, t in enumerate(tasks, 1):
            if not isinstance(t, dict) or not t.get("text"):
                continue
            try:
                every = max(1, int(t.get("every", 15)))
            except (TypeError, ValueError):
                every = 15
            out.append({"id": i, "kind": "cmd" if t.get("kind") == "cmd" else "say", "text": str(t["text"]),
                        "every": every, "enabled": bool(t.get("enabled", True))})
        return out

    def save_tasks(self):
        CONFIG["announcements"] = self.tasks
        save_config()

    def broadcast(self, text, color="yellow"):
        """Komunikat do wszystkich graczy (tellraw — bezpieczny dla polskich znaków)."""
        self.send_command_text("tellraw @a " + json.dumps({"text": text, "color": color}))

    def run_task(self, t):
        if t["kind"] == "cmd":
            self.send_command_text(t["text"].lstrip("/"))
        else:
            self.broadcast(t["text"], "gold")

    def welcome_player(self, nick):
        if not self.opts.get("welcome") or not re.fullmatch(r"\w{1,16}", nick):
            return
        text = self.welcome_text.get().replace("{nick}", nick).strip()
        if not text:
            return
        payload = json.dumps({"text": text, "color": "yellow"})
        self.root.after(2000, lambda: self.send_command_text(f"tellraw {nick} {payload}"))

    def build_tasks_tab(self):
        frame = tk.Frame(self.tab_players, bg=BG)
        self.pl_frames["tasks"] = frame
        sf = ScrollFrame(frame)
        sf.pack(fill="both", expand=True)
        body = sf.inner

        card = Card(body)
        card.pack(fill="x", padx=(0, 4), pady=(0, 12))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=20, pady=16)
        tk.Label(inner, text="Zadania cykliczne", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        row, _ = self.switch_row(inner, "Zadania cykliczne włączone",
                                 "Ogłoszenia i komendy wysyłane automatycznie, gdy serwer działa. "
                                 "Każde zadanie ma własny odstęp czasu.",
                                 self.opts["announce"], lambda v: self.set_opt("announce", v))
        row.pack(anchor="w", pady=(10, 12))

        form = tk.Frame(inner, bg=CARD)
        form.pack(fill="x")
        ttk.Combobox(form, textvariable=self.task_kind, values=TASK_KINDS, state="readonly",
                     style="Dark.TCombobox", font=(FONT, 10), width=24).pack(side="left", padx=(0, 10))
        w, e = make_entry(form, 30)
        e.config(textvariable=self.task_text)
        e.bind("<Return>", lambda ev: self.task_add())
        w.pack(side="left", fill="x", expand=True, padx=(0, 10))
        tk.Label(form, text="co", bg=CARD, fg=MUTED, font=(FONT, 9, "bold")).pack(side="left", padx=(0, 6))
        Stepper(form, self.task_every, 1, 1440, 5, "min", CARD).pack(side="left")

        btns = tk.Frame(inner, bg=CARD)
        btns.pack(fill="x", pady=(12, 0))
        RoundedButton(btns, "➕  Dodaj nowe", self.task_add, bg=GREEN, width=130, height=36,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(btns, "💾  Zapisz zmiany", self.task_update, bg=ACCENT, width=150, height=36,
                      parent_bg=CARD).pack(side="left", padx=8)
        RoundedButton(btns, "⏯  Włącz / Wyłącz", self.task_toggle, bg=AMBER, fg="#1a1204", width=150, height=36,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(btns, "📣  Wyślij teraz", self.task_send_now, bg="#0ea5e9", width=140, height=36,
                      parent_bg=CARD).pack(side="left", padx=8)
        RoundedButton(btns, "🗑  Usuń", self.task_delete, bg=RED, width=100, height=36,
                      parent_bg=CARD).pack(side="left")

        wrap, self.task_tree = self.make_tree(inner, [
            ("text", "Treść / komenda", 360, "w"), ("kind", "Typ", 180, "w"),
            ("every", "Co ile", 80, "w"), ("on", "Aktywne", 80, "w")])
        self.task_tree.config(height=7)
        self.task_tree.tag_configure("off", foreground=MUTED)
        self.task_tree.bind("<<TreeviewSelect>>", self.on_task_select)
        wrap.pack(fill="x", pady=(14, 0))
        tk.Label(inner, text="Kliknij zadanie na liście, aby je edytować. Typ „Komenda serwera” wykonuje wpisaną komendę, "
                             "np. kill @e[type=item] (sprzątanie przedmiotów) albo save-all.",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=700, justify="left").pack(anchor="w", pady=(10, 0))

        wc = Card(body)
        wc.pack(fill="x", padx=(0, 4), pady=(0, 16))
        wi = tk.Frame(wc, bg=CARD)
        wi.pack(fill="x", padx=20, pady=16)
        tk.Label(wi, text="Wiadomość powitalna", font=(FONT, 12, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        row2, _ = self.switch_row(wi, "Wita każdego gracza po dołączeniu",
                                  "Prywatna wiadomość tylko dla dołączającego gracza. "
                                  "Wpisz {nick}, aby wstawić jego nazwę.",
                                  self.opts["welcome"], lambda v: self.set_opt("welcome", v))
        row2.pack(anchor="w", pady=(10, 8))
        ww, we = make_entry(wi, 60)
        we.config(textvariable=self.welcome_text)
        ww.pack(fill="x")

    def refresh_tasks(self):
        tree = self.task_tree
        for i in tree.get_children():
            tree.delete(i)
        for t in self.tasks:
            tree.insert("", "end", iid=str(t["id"]), tags=() if t["enabled"] else ("off",),
                        values=(t["text"], TASK_KINDS[1 if t["kind"] == "cmd" else 0], f'{t["every"]} min',
                                "✔ tak" if t["enabled"] else "○ nie"))

    def task_selected(self):
        sel = self.task_tree.selection()
        if not sel:
            return None
        return next((t for t in self.tasks if str(t["id"]) == sel[0]), None)

    def on_task_select(self, event=None):
        t = self.task_selected()
        if t:
            self.task_kind.set(TASK_KINDS[1 if t["kind"] == "cmd" else 0])
            self.task_text.set(t["text"])
            self.task_every.set(str(t["every"]))

    def task_form(self):
        text = self.task_text.get().strip()
        if not text:
            messagebox.showinfo("Zadania cykliczne", "Wpisz treść ogłoszenia lub komendę.")
            return None
        kind = "cmd" if self.task_kind.get() == TASK_KINDS[1] else "say"
        return kind, text, max(1, self._int(self.task_every, 15))

    def task_add(self):
        vals = self.task_form()
        if not vals:
            return
        kind, text, every = vals
        new_id = max([t["id"] for t in self.tasks], default=0) + 1
        self.tasks.append({"id": new_id, "kind": kind, "text": text, "every": every, "enabled": True})
        self.task_text.set("")
        self.save_tasks()
        self.refresh_tasks()

    def task_update(self):
        t = self.task_selected()
        if not t:
            messagebox.showinfo("Zadania cykliczne", "Zaznacz zadanie na liście, aby zapisać w nim zmiany.")
            return
        vals = self.task_form()
        if not vals:
            return
        t["kind"], t["text"], t["every"] = vals
        self.save_tasks()
        self.refresh_tasks()

    def task_toggle(self):
        t = self.task_selected()
        if not t:
            messagebox.showinfo("Zadania cykliczne", "Zaznacz zadanie na liście.")
            return
        t["enabled"] = not t["enabled"]
        self.save_tasks()
        self.refresh_tasks()

    def task_delete(self):
        t = self.task_selected()
        if not t:
            messagebox.showinfo("Zadania cykliczne", "Zaznacz zadanie na liście.")
            return
        self.tasks.remove(t)
        self.save_tasks()
        self.refresh_tasks()

    def task_send_now(self):
        t = self.task_selected()
        if not t:
            messagebox.showinfo("Zadania cykliczne", "Zaznacz zadanie na liście.")
            return
        if not self.is_running():
            messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
            return
        self.run_task(t)

    # ───────────────────────── Szybkie akcje specjalne, tryb konserwacji, dysk ─────────────────────────
    def run_quick(self, cmd):
        if cmd.startswith("@"):
            if cmd == "@cancel":
                self.cancel_countdown()
            elif cmd in ("@maint_on", "@maint_off"):
                self.maintenance(cmd == "@maint_on")
            elif self.is_running():
                self.graceful(60, restart=(cmd == "@restart60"))
            else:
                messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
        elif cmd.startswith("say "):
            if self.is_running():
                self.broadcast(cmd[4:], "gold")
            else:
                messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
        else:
            self.send_quick_command(cmd)

    def maintenance(self, on):
        if not self.is_running():
            messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
            return
        ops = [e.get("name") for e in self.read_json_list("ops.json") if e.get("name")]
        if on:
            if not ops:
                messagebox.showwarning("Tryb konserwacji",
                                       "Nikt nie jest operatorem — po włączeniu trybu nie mógłbyś wejść na serwer.\n"
                                       "Najpierw nadaj sobie OP (w konsoli: op TwójNick).")
                return
            if not messagebox.askyesno("Tryb konserwacji",
                                       "Włączyć tryb konserwacji?\n\nWszyscy gracze oprócz operatorów zostaną "
                                       "wyrzuceni za 10 sekund, a wejść będą mogli tylko operatorzy "
                                       "(włączy się whitelist).", icon="warning"):
                return
            for n in ops:
                self.send_command_text(f"whitelist add {n}")
            self.send_command_text("whitelist on")
            self.broadcast("Za 10 sekund rozpocznie się konserwacja serwera. Prosimy o wylogowanie.", "red")
            self.add_event("🛠 Tryb konserwacji włączony", "warn")

            def kick_all():
                for p in sorted(self.players):
                    if p not in ops:
                        self.send_command_text(f"kick {p} Trwa konserwacja serwera")

            self.root.after(10000, kick_all)
        else:
            self.send_command_text("whitelist off")
            self.broadcast("Konserwacja zakończona — serwer jest znów otwarty dla wszystkich.", "green")
            self.add_event("✅ Tryb konserwacji wyłączony", "ok")

    def _update_disk(self):
        try:
            path = SERVER_DIR if os.path.isdir(SERVER_DIR) else os.path.expanduser("~")
            free = shutil.disk_usage(path).free / 1024 ** 3
        except OSError:
            return
        color = "#f87171" if free < 3 else AMBER if free < 10 else MUTED
        self.disk_lbl.config(text=f"💽  Wolne miejsce na dysku: {free:.1f} GB" + ("   ⚠ mało!" if free < 3 else ""),
                             fg=color)
        if free < 3 and not self.disk_warned:
            self.disk_warned = True
            self.add_event("⚠ Mało wolnego miejsca na dysku (poniżej 3 GB)", "err")

    def player_action(self, template):
        name = self.resolve_name()
        if not name:
            return
        reason = self.reason_entry.get().strip()
        if template.startswith("tell ") and not reason:
            messagebox.showinfo("Wiadomość", "Wpisz treść wiadomości w polu powyżej („Powód / treść wiadomości”).")
            return
        if not self.is_running():
            messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")
            return
        for part in template.replace("{p}", name).replace("{r}", reason).split(";;"):
            part = part.strip()
            if part:
                self.send_command_text(part)

    # ───────────────────────── Samo-naprawa: diagnoza i okno naprawy ─────────────────────────
    def collect_failure_text(self):
        text = self.text_since_mark(3000)
        try:
            cr = os.path.join(SERVER_DIR, "crash-reports")
            files = [os.path.join(cr, f) for f in os.listdir(cr) if f.endswith(".txt")]
            files = [f for f in files if os.path.getmtime(f) >= self.run_started - 5]
            if files:
                with open(max(files, key=os.path.getmtime), encoding="utf-8", errors="replace") as fh:
                    text += "\n" + fh.read()[:60000]
        except OSError:
            pass
        return text

    def _diagnose_worker(self, text, fatal=True, manual=False):
        try:
            mc = CONFIG.get("mc_version") or detect_mc_version(SERVER_DIR) or ""
            typ, kind = server_type(), content_kind()
            jars = scan_jars(MODS_DIR) if kind != "none" else []
            diag = analyze_failure(text, mc, jars)
            diag.update(fatal=fatal, mc=mc, typ=typ, full_check=bool(fatal or manual),
                        raw_tail="\n".join(text.splitlines()[-80:]))

            def known():
                return {x.lower() for p in diag["problems"] for x in (p.get("id"), p.get("name"), p.get("file")) if x}

            def merge(extra):
                k = known()
                for p in extra:
                    if not any((x or "").lower() in k for x in (p.get("id"), p.get("name"), p.get("file"))):
                        diag["problems"].append(p)
                        k = known()

            has_err = bool(re.search(r"ERROR|Exception|\tat |Error:", text))
            if jars and (fatal or manual or has_err):
                try:
                    merge(local_check(jars, mc, typ))
                except Exception:
                    pass
                if re.fullmatch(r"\d+(\.\d+)+", mc or ""):
                    try:
                        probs, lookup = deep_check(jars, mc, typ)
                        merge(probs)
                        diag["lookup"] = lookup
                    except Exception as e:
                        if manual:
                            diag["info"].append(f"Nie udało się sprawdzić zgodności w Modrinth ({e}).")
            diag["unknown"] = bool(fatal and not manual and not diag["problems"] and not diag["java"]
                                   and not diag["ram"] and not diag["eula"] and not diag["info"])
            fixable_probs = any(p["action"] in ("replace", "install", "remove") for p in diag["problems"])
            if (not fatal and not manual and self.opts.get("console_autofix") and not diag.get("eula")
                    and fixable_probs):
                self.msg_queue.put(("call", lambda: self.start_auto_repair(diag)))
            else:
                self.msg_queue.put(("call", lambda: self.show_repair(diag, manual)))
        except Exception as e:
            self.msg_queue.put(("tagged", (f"[Naprawa] Nie udało się przeanalizować błędu: {e}\n", "warn")))

    def show_repair(self, diag, manual=False):
        fatal = diag.get("fatal", True)
        if not fatal and not diag["problems"]:
            return
        desc = describe_diag(diag)
        if desc is None:
            if manual:
                messagebox.showinfo("Sprawdzanie zgodności",
                                    "Nie znalazłem żadnych niezgodności — wszystko wygląda w porządku ✔")
            return
        sig = "|".join(sorted(f"{p['action']}:{p.get('id') or p.get('name')}" for p in diag["problems"]))
        sig += f"|{diag.get('java')}|{diag.get('ram')}|{diag.get('eula')}|{len(diag.get('info', []))}"
        if (not manual and not fatal and sig in self.repair_ignored) or self.repair_dialog:
            return  # po nieudanym starcie okno pokazuje się zawsze
        diag["sig"] = sig
        self.repair_dialog = RepairDialog(self, diag, desc)
        self.add_event("⚠ Serwer nie wystartował — okno naprawy" if fatal else
                       "⚠ Wykryto niekompatybilny dodatek — okno naprawy", "warn")
        self.beep_if("sound")

    def check_plugin_issues(self):
        if not self.opts.get("self_repair") or content_kind() == "none" or not self.is_running():
            return
        threading.Thread(target=self._diagnose_worker, args=(self.text_since_mark(3000), False), daemon=True).start()

    def manual_repair_check(self):
        if content_kind() == "none":
            messagebox.showinfo("Sprawdzanie zgodności",
                                "Ten serwer jest typu Vanilla — nie ma modów ani pluginów do sprawdzenia.")
            return
        if self.is_running():
            messagebox.showwarning("Uwaga", "Zatrzymaj serwer przed sprawdzaniem i naprawą.")
            return
        text = ""
        try:
            with open(os.path.join(SERVER_DIR, "logs", "latest.log"), encoding="utf-8", errors="replace") as fh:
                text = fh.read()[-300000:]
        except OSError:
            pass
        self.add_event("🔧 Sprawdzam zgodność modów/pluginów…", "info")
        threading.Thread(target=self._diagnose_worker, args=(text, True, True), daemon=True).start()

    def open_mod_browser(self):
        info = type_info()
        ver = CONFIG.get("mc_version") or detect_mc_version(SERVER_DIR)
        if info["kind"] == "none":
            messagebox.showinfo("Mody i pluginy",
                                "Ten serwer jest typu Vanilla — nie obsługuje modów ani pluginów. Zmień typ serwera "
                                "w zakładce 🔄 Wersja serwera (np. na Paper, Fabric, Forge lub NeoForge).")
            return
        if not ver:
            messagebox.showinfo("Mody i pluginy",
                                "Nie znam wersji Minecrafta tego serwera. Uruchom serwer raz albo zainstaluj "
                                "wersję w zakładce 🔄 Wersja serwera.")
            return
        ModBrowser(self, ver)

    # ───────────────────────── Automatyczne otwieranie portu po zmianie adresu IP ─────────────────────────
    def set_ip_watch(self, value):
        self.set_opt("upnp_on_ip_change", value)
        if value:
            self._ip_fail.clear()
            self.ip_watch_check()

    def ip_watch_tick(self):
        if not self.alive:
            return
        if self.opts.get("upnp_on_ip_change"):
            self.ip_watch_check()
        self.root.after(300000, self.ip_watch_tick)  # sprawdzanie co 5 minut

    def ip_watch_check(self):
        if self._ip_busy:
            return
        self._ip_busy = True

        def work():
            ip = get_public_ip()
            self.msg_queue.put(("call", lambda: self._on_ip_checked(ip)))

        threading.Thread(target=work, daemon=True).start()

    def _on_ip_checked(self, ip):
        self._ip_busy = False
        if not ip or not self.opts.get("upnp_on_ip_change"):
            return  # brak internetu albo przełącznik wyłączony — spróbujemy przy następnym sprawdzeniu
        self.public_ip = ip
        self.update_addr_labels()
        last = CONFIG.get("last_public_ip")
        if last == ip or self._ip_fail.get(ip, 0) >= 3:
            return
        self.add_event(f"🌐 Zmienił się publiczny adres IP ({last or 'brak poprzedniego'} → {ip}) — otwieram port",
                       "warn")
        self._ip_busy = True
        port = self.server_port()

        def work():
            ok, msg = upnp_open_port(port, log=lambda t: self.msg_queue.put(("tagged", (f"[UPnP] {t}\n", "system"))))
            self.msg_queue.put(("call", lambda: self._after_auto_open(ip, ok, msg)))

        threading.Thread(target=work, daemon=True).start()

    def _after_auto_open(self, ip, ok, msg):
        self._ip_busy = False
        if ok:
            CONFIG["last_public_ip"] = ip
            save_config()
            self._ip_fail.pop(ip, None)
            self.add_event(f"✔ Port otwarty automatycznie dla adresu {ip}", "ok")
            self._set_net_status("✔ " + msg, GREEN)
            self.log(f"=== Port otwarty automatycznie po zmianie adresu IP ({ip}) ===\n", "ok")
        else:
            n = self._ip_fail.get(ip, 0) + 1
            self._ip_fail[ip] = n
            self.add_event(f"✖ Nie udało się otworzyć portu po zmianie IP (próba {n}/3)", "err")
            self._set_net_status("✖ " + msg, RED)
            self.log(f"[UPnP] Automatyczne otwarcie portu nie powiodło się (próba {n}/3): {msg}\n", "error")

    # ───────────────────────── Automatyczna naprawa błędów z konsoli ─────────────────────────
    def text_since_mark(self, n=3000):
        lines = self.run_log[-n:]
        if REPAIR_MARK in lines:
            lines = lines[len(lines) - lines[::-1].index(REPAIR_MARK):]
        return "\n".join(lines)

    def _schedule_error_scan(self):
        if self._scan_pending or content_kind() == "none":
            return
        self._scan_pending = True
        delay = max(5000, int((self._last_scan + 15 - time.time()) * 1000))
        self.root.after(delay, self._run_error_scan)  # chwila na zebranie całego komunikatu błędu

    def _run_error_scan(self):
        self._scan_pending = False
        if not self.alive or not self.is_running() or content_kind() == "none":
            return
        self._last_scan = time.time()
        threading.Thread(target=self._diagnose_worker, args=(self.text_since_mark(500), False), daemon=True).start()

    def start_auto_repair(self, diag):
        sig = "|".join(sorted(f"{p['action']}:{p.get('id') or p.get('name')}" for p in diag["problems"]))
        now = time.time()
        if now - self._autofix_done.get(sig, 0) < 1800 or self.repair_dialog:
            return
        self._autofix_done[sig] = now
        running = self.is_running()
        mc, typ = diag.get("mc") or CONFIG.get("mc_version") or "", server_type()
        d = dict(diag)
        if running:  # w trakcie gry nie ruszamy Javy ani RAM — i tak działają dopiero po restarcie
            d.update(java=None, ram=None, eula=False)
        self.add_event("🔧 Wykryto błąd w konsoli — naprawiam automatycznie…", "warn")

        def work():
            try:
                res = repair_content(d, mc, typ, lambda f, m: None,
                                     lambda t: self.msg_queue.put(("tagged", (f"[Naprawa] {t}\n", "system"))),
                                     running=running)
                self.msg_queue.put(("call", lambda: self._finish_auto_repair(res, running, None)))
            except Exception as e:
                err = str(e)
                self.msg_queue.put(("call", lambda: self._finish_auto_repair(None, running, err)))

        threading.Thread(target=work, daemon=True).start()

    def _finish_auto_repair(self, res, running, err):
        self.run_log.append(REPAIR_MARK)
        self.refresh_mods()
        if err or res is None:
            self.add_event("✖ Automatyczna naprawa nie powiodła się", "err")
            NoticeDialog(self, "⚠", "Automatyczna naprawa nie powiodła się",
                         "Wykryłem błąd w konsoli, ale nie udało się go naprawić samodzielnie.",
                         [f"✖  {err or 'nieznany błąd'}"], [("OK", None, BTN_GREY, 140)], AMBER)
            return
        self.pending_shelve.extend(res.get("pending", []))
        changed = bool(res["replaced"] or res["installed"] or res["disabled"])
        self.add_event("🔧 Błąd naprawiony automatycznie" if changed else "🔧 Sprawdziłem błąd — nic do zmiany",
                       "ok" if changed else "warn")
        for line in repair_summary_lines(res):
            self.log(f"[Naprawa] {line}\n", "ok" if line.startswith("✔") else "system")
        buttons = []
        if changed:
            buttons.append(("↻  Zrestartuj serwer teraz" if running else "▶  Uruchom serwer",
                            self.restart_server if running else self.start_server, GREEN, 240))
        buttons.append(("OK", None, BTN_GREY, 140))
        summary = ("Wykryłem błąd w konsoli serwera, znalazłem przyczynę i naprawiłem ją automatycznie. "
                   + ("Zrestartuj serwer, aby zmiany zadziałały." if running else "Możesz uruchomić serwer."))
        NoticeDialog(self, "🔧" if changed else "ℹ", "Naprawiłem błąd automatycznie" if changed else "Sprawdziłem błąd",
                     summary if changed else "Nie znalazłem niczego, co dałoby się naprawić samodzielnie.",
                     repair_summary_lines(res), buttons, GREEN if changed else AMBER)
        self.beep_if("sound")

    def apply_pending_shelve(self):
        left = []
        for path, dst in self.pending_shelve:
            try:
                if os.path.exists(path):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.move(path, dst)
            except OSError:
                left.append((path, dst))
        if len(left) < len(self.pending_shelve):
            self.log("[Naprawa] Odłożono stare pliki zastąpione podczas pracy serwera.\n", "system")
        self.pending_shelve = left

    # ───────────────────────── Nowy serwer ─────────────────────────
    def new_server_dialog(self):
        if self.is_running():
            messagebox.showwarning("Uwaga", "Zatrzymaj serwer przed utworzeniem nowego.")
            return
        if self.backup_busy:
            messagebox.showinfo("Uwaga", "Trwa backup — poczekaj, aż się zakończy.")
            return
        if not self.new_server_ui:
            return
        WipeConfirmDialog(self, self.new_server_ui)

    # ───────────────────────── CurseForge: klucz API ─────────────────────────
    def save_cf_key(self):
        key = self.cf_key_var.get().strip()
        if key:
            CONFIG["curseforge_key"] = key
        else:
            CONFIG.pop("curseforge_key", None)
        save_config()
        self.cf_status.config(text="Klucz zapisany. Kliknij „Sprawdź klucz”, aby go przetestować." if key
                              else "Klucz usunięty — używany jest tylko Modrinth.", fg=GREEN if key else MUTED)

    def check_cf_key(self):
        if not self.cf_key_var.get().strip():
            self.cf_status.config(text="Najpierw wpisz klucz API.", fg=AMBER)
            return
        self.save_cf_key()
        self.cf_status.config(text="⏳ Sprawdzam klucz…", fg=AMBER)

        def work():
            try:
                cf_request(f"/games/{CF_GAME}")
                ok, msg = True, "✔ Klucz działa — CurseForge jest włączony."
            except Exception as e:
                ok, msg = False, f"✖ Nie udało się: {e}"
            self.msg_queue.put(("call", lambda: self.cf_status.config(text=msg, fg=GREEN if ok else RED)))

        threading.Thread(target=work, daemon=True).start()

    # ───────────────────────── Playit.gg ─────────────────────────
    def tunnel_sync(self):
        """Odświeża etykiety z adresem, gdy zmieni się adres tunelu (np. nowy port bore)."""
        cur = self.address_text()
        if cur != self._last_addr_text:
            self._last_addr_text = cur
            self.update_addr_labels()

    def use_universal_cf_key(self):
        self.cf_key_var.set(CF_UNIVERSAL_KEY)
        self.check_cf_key()

    # ───────────────────────── Wiele serwerów ─────────────────────────
    def refresh_server_box(self):
        p = active_profile()
        name = p["name"] if p else "—"
        try:
            self.srv_var.set(name)
            self.srv_combo["values"] = [x.get("name", "?") for x in CONFIG.get("servers", [])]
            self.root.title(f"Minecraft Server Manager ULTRA — {name}")
        except tk.TclError:
            pass

    def on_srv_select(self, event=None):
        name = self.srv_var.get()
        p = next((x for x in CONFIG.get("servers", []) if x.get("name") == name), None)
        if p and p["id"] != CONFIG.get("active_server"):
            if not self.switch_server(p["id"]):
                self.refresh_server_box()  # odmowa — przywracamy nazwę aktywnego serwera

    def servers_dialog(self):
        if self.servers_dlg or self.repair_dialog:
            return
        self.servers_dlg = ServersDialog(self)

    def _busy_block(self, what):
        if self.backup_busy:
            messagebox.showinfo("Uwaga", "Trwa backup — poczekaj, aż się zakończy.")
            return True
        return False

    def switch_server(self, sid):
        if sid == CONFIG.get("active_server"):
            return False
        if self._busy_block("przełącz na inny"):
            return False
        sync_active_profile()
        if not activate_profile(sid):
            return False
        save_config()
        apply_paths()
        if self.reload_ui:
            self.root.after(30, self.reload_ui)
        return True

    def add_server(self):
        if len(CONFIG.get("servers", [])) >= MAX_SERVERS:
            messagebox.showinfo("Limit serwerów", f"Możesz mieć najwyżej {MAX_SERVERS} serwerów. "
                                                  "Usuń któryś, aby dodać nowy.")
            return False
        if self._busy_block("dodaj nowy"):
            return False
        if not self.add_server_ui:
            return False
        self.add_server_ui()
        return True

    def rename_server(self, sid, name):
        """Zwraca komunikat błędu albo None, gdy się udało."""
        name = (name or "").strip()
        if not name:
            return "Nazwa nie może być pusta."
        if len(name) > 30:
            return "Nazwa może mieć najwyżej 30 znaków."
        if any(p["id"] != sid and p.get("name", "").strip().lower() == name.lower() for p in CONFIG.get("servers", [])):
            return "Serwer o takiej nazwie już istnieje."
        p = next((x for x in CONFIG.get("servers", []) if x["id"] == sid), None)
        if p is None:
            return "Nie ma takiego serwera."
        p["name"] = name
        save_config()
        self.refresh_server_box()
        return None

    def delete_server(self, sid, wipe):
        """Zwraca (ok, komunikat). Serwer znika z konta, a przy włączonej synchronizacji także z komputera synchronizacji."""
        servers = CONFIG.get("servers", [])
        p = next((x for x in servers if x["id"] == sid), None)
        if p is None:
            return False, "Nie ma takiego serwera."
        active = sid == CONFIG.get("active_server")
        rt_del = RUNTIMES.get(sid)
        if rt_del and rt_del.running():
            return False, "Najpierw zatrzymaj ten serwer — działa teraz."
        if active and self._busy_block("usuń go"):
            return False, "Poczekaj na zakończenie backupu."
        path = p.get("server_dir")
        servers.remove(p)
        RUNTIMES.pop(sid, None)
        try:
            os.remove(sync_state_path(sid))
        except OSError:
            pass
        if active:
            if servers:
                activate_profile(servers[0]["id"])
            else:
                for k in SERVER_KEYS:
                    CONFIG.pop(k, None)
                CONFIG["active_server"] = None
            apply_paths()
        save_config()
        sync_request_delete(sid)
        msg = f"Serwer „{p.get('name')}” usunięty z listy (pliki zostały na dysku)."
        if wipe and path:
            if not _safe_to_wipe(path):
                msg = f"Usunięto z listy. Folder „{path}” nie wygląda na serwer, więc go nie kasuję."
            elif rmtree_retry(path):
                msg = f"Serwer „{p.get('name')}” usunięty razem z plikami."
            else:
                msg = f"Usunięto z listy, ale nie wszystkie pliki udało się skasować (są w użyciu). Usuń ręcznie: {path}"
        if sync_configured():
            msg += " Serwer zostanie też usunięty z komputera synchronizacji."
        if not servers:
            msg += " To był ostatni serwer — otwieram kreator nowego."
            cb = self.add_server_ui or self.reload_ui
            if cb:
                self.root.after(30, cb)
        elif active and self.reload_ui:
            self.root.after(30, self.reload_ui)
        else:
            self.refresh_server_box()
        return True, msg

    # ═════════════════════ ULTRA: flota serwerów ═════════════════════
    def restore_runtime_ui(self):
        """Po przeładowaniu widoku: odtwarza konsolę i przyciski dla serwera, który mógł już działać w tle."""
        rt = self.rt
        for line in rt.run_log[-1500:]:
            self.log(line)
        running = rt.running()
        self.btn_start.set_enabled(not running)
        self.btn_stop.set_enabled(running)
        self.btn_restart.set_enabled(running)
        self.set_status(rt.state if running and rt.state in STATUS else ("online" if running else "offline"))
        self.refresh_players_ui()

    def reconcile_selected(self):
        running = self.rt.running()
        if running == self.btn_start.enabled:  # niezgodność przycisków ze stanem procesu (np. start z Floty)
            self.btn_start.set_enabled(not running)
            self.btn_stop.set_enabled(running)
            self.btn_restart.set_enabled(running)
            self.set_status(self.rt.state if running and self.rt.state in STATUS else ("starting" if running else "offline"))

    def bg_line(self, rid, line):
        rt = RUNTIMES.get(rid)
        if rt is None:
            return
        rt.run_log.append(line)
        del rt.run_log[:-4000]
        msg = log_message(line)
        m = MSG_JOIN.match(msg) or MSG_LOGIN.match(msg)
        if m:
            if m.group(1) not in rt.players:
                rt.players.add(m.group(1))
                rt.join_times[m.group(1)] = time.time()
                fleet_event(rt.display_name(), f"➕ {m.group(1)} dołączył do gry", "ok")
                self.enforce_cap(rt, m.group(1))
            return
        m = MSG_LEAVE.match(msg) or MSG_LOST.match(msg)
        if m:
            if m.group(1) in rt.players:
                rt.players.discard(m.group(1))
                fleet_event(rt.display_name(), f"➖ {m.group(1)} opuścił grę", "info")
            return
        m = RE_LIST.search(msg)
        if m:
            rt.players = {n.strip() for n in m.group(3).split(",") if n.strip()}
            return
        if "Done (" in msg and "For help" in msg:
            rt.server_ready = True
            rt.state = "online"
            fleet_event(rt.display_name(), "✅ gotowy do gry", "ok")
        elif re.search(r"\bsaved\b", msg, re.I):
            rt.saved_flag = True
        elif "Can't keep up!" in msg:
            rt.lag_count += 1

    def bg_exit(self, rt):
        rc = getattr(rt.process, "returncode", None)
        crashed = (not rt.stop_requested) and (not rt.server_ready or rc not in (0, None))
        was_stop = rt.stop_requested
        rt.state = "offline"
        rt.start_time = None
        rt.server_ready = False
        rt.players = set()
        rt.empty_since = None
        rt.bore.stop()
        rt.sync_phase = None
        sync_enqueue_auto(rt.id)
        name = rt.display_name()
        if rt.restart_pending:
            rt.restart_pending = False
            fleet_event(name, "↻ restart", "info")
            self.root.after(1500, lambda: self._bg_restart(rt.id))
        elif crashed:
            fleet_event(name, "💥 awaria serwera", "err")
            self.beep_if("sound")
            now = time.time()
            rt.crash_times = [t for t in rt.crash_times if now - t < 600] + [now]
            if self.opts.get("auto_restart") and len(rt.crash_times) <= 3:
                fleet_event(name, "🔁 automatyczny restart za 5 s", "warn")
                self.root.after(5000, lambda: self._bg_restart(rt.id))
        else:
            fleet_event(name, "■ zatrzymany" if was_stop else "■ zakończył pracę", "info")
        rt.stop_requested = False

    def _bg_restart(self, rid):
        p = profile_by_id(rid)
        if p is None:
            return
        rt, err = launch_profile(p)
        if err:
            fleet_event(rt.display_name(), f"✖ nie udało się uruchomić: {err[:80]}", "err")

    def _bg_ping_worker(self, rt, port):
        res = mc_ping(port)
        self.msg_queue.put(("call", lambda: self._apply_bg_ping(rt, res)))

    def _apply_bg_ping(self, rt, res):
        rt._ping_busy = False
        if res is None or not rt.running():
            return
        if not rt.server_ready:
            rt.server_ready = True
            rt.state = "online"
            fleet_event(rt.display_name(), "✅ odpowiada — gotowy do gry", "ok")
        rt.max_players = res["max"]
        rt.ping_count = res["online"]
        names = [n for n in res["names"] if n.lower() != "anonymous player"]
        if res["online"] == 0:
            rt.players = set()
        elif names and len(names) >= res["online"]:
            rt.players = set(names)
        elif names:
            rt.players |= set(names)

    def _rt_stats(self, rt):
        mem = process_memory_mb(rt.process)
        cpu_s = process_cpu_seconds(rt.process)
        if mem is None:
            rt.last_res = None
            return
        now, cpu = time.time(), None
        if rt._res_prev and cpu_s is not None:
            dt = now - rt._res_prev[0]
            if dt > 0:
                cpu = min(100.0, max(0.0, (cpu_s - rt._res_prev[1]) / dt / (os.cpu_count() or 1) * 100))
        rt._res_prev = (now, cpu_s) if cpu_s is not None else None
        big = f"{mem / 1024:.1f} GB" if mem >= 1024 else f"{mem:.0f} MB"
        rt.last_res = (big, f"CPU {cpu:.0f}%" if cpu is not None else "")

    def fleet_tick(self, now):
        """Co 5 s: statusy graczy serwerów w tle, zapis świata i usypianie pustych serwerów."""
        idle_min = self._int(self.idle_minutes, 30)
        self.sync_tick(now)
        for rt in running_runtimes():
            self.enforce_cap(rt)
            if rt.id != self.rt.id:
                if rt.start_time and now - rt.start_time >= 8 and now - rt._last_ping >= 10 and not rt._ping_busy:
                    rt._ping_busy = True
                    rt._last_ping = now
                    threading.Thread(target=self._bg_ping_worker, args=(rt, rt.port), daemon=True).start()
                if (self.opts.get("auto_save") and rt.server_ready
                        and now - rt.last_save >= self._int(self.save_interval, 10) * 60):
                    rt.last_save = now
                    runtime_command(rt, "save-all")
            if rt.server_ready and not rt.players:
                rt.empty_since = rt.empty_since or now
            else:
                rt.empty_since = None
            if (self.opts.get("idle_stop") and rt.empty_since and not rt.stop_requested
                    and now - rt.empty_since >= idle_min * 60):
                rt.empty_since = None
                fleet_event(rt.display_name(), f"💤 pusty od {idle_min} min — zatrzymuję, aby zwolnić RAM", "warn")
                if rt.id == self.rt.id:
                    self.stop_server()
                else:
                    stop_runtime(rt)

    # ── strona „Flota” ──
    def build_fleet_tab(self):
        self._fleet_ids = []
        self.fleet_cards = {}
        self._fleet_events_seen = -1
        sf = ScrollFrame(self.tab_fleet)
        sf.pack(fill="both", expand=True)
        body = sf.inner
        top = Card(body)
        top.pack(fill="x", padx=(0, 4), pady=(0, 10))
        ti = tk.Frame(top, bg=CARD)
        ti.pack(fill="x", padx=18, pady=14)
        self.fleet_ram_lbl = tk.Label(ti, text="", font=(FONT, 11, "bold"), bg=CARD, fg=TEXT)
        self.fleet_ram_lbl.pack(anchor="w")
        self.fleet_bar = tk.Canvas(ti, height=14, bg=INPUT, highlightthickness=0)
        self.fleet_bar.pack(fill="x", pady=(8, 6))
        tk.Label(ti, text="Pamięć dla serwerów = RAM komputera minus rezerwa dla systemu. Każdy serwer ma własny port; "
                          "po włączeniu tunelu — własny adres bore.pub:PORT.", font=(FONT, 9), bg=CARD, fg=MUTED,
                 wraplength=720, justify="left").pack(anchor="w")
        row = tk.Frame(ti, bg=CARD)
        row.pack(anchor="w", pady=(10, 0))
        RoundedButton(row, "▶  Start wszystkich", self.fleet_start_all, bg=GREEN, width=180, height=36,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(row, "⏹  Stop wszystkich", self.fleet_stop_all, bg=RED, width=170, height=36,
                      parent_bg=CARD).pack(side="left", padx=8)
        r2 = tk.Frame(ti, bg=CARD)
        r2.pack(anchor="w", pady=(10, 0), fill="x")
        rr, _ = self.switch_row(r2, "Zatrzymuj puste serwery po czasie (oszczędza RAM)", "", self.opts["idle_stop"],
                                lambda v: self.set_opt("idle_stop", v))
        rr.pack(side="left")
        Stepper(r2, self.idle_minutes, 1, 600, 5, "min", CARD).pack(side="right")
        r3, _ = self.switch_row(ti, "Ignoruj limit RAM (na własne ryzyko)", "", bool(CONFIG.get("ignore_ram_limit")),
                                lambda v: (CONFIG.__setitem__("ignore_ram_limit", bool(v)), save_config()))
        r3.pack(anchor="w", pady=(6, 0))
        r3b, _ = self.switch_row(ti, "Pilnuj limitu graczy z server.properties (wyrzucaj nadmiar)", "",
                                 bool(CONFIG.get("enforce_player_cap", True)),
                                 lambda v: (CONFIG.__setitem__("enforce_player_cap", bool(v)), save_config()))
        r3b.pack(anchor="w", pady=(6, 0))
        r3c, _ = self.switch_row(ti, "Operatorzy mogą wchodzić ponad limit", "", bool(CONFIG.get("cap_allow_ops")),
                                 lambda v: (CONFIG.__setitem__("cap_allow_ops", bool(v)), save_config()))
        r3c.pack(anchor="w", pady=(6, 0))
        rs = tk.Frame(ti, bg=CARD)
        rs.pack(fill="x", pady=(10, 0))
        RoundedButton(rs, "☁  Synchronizuj teraz", self.sync_now, bg=VIOLET, width=210, height=36, parent_bg=CARD).pack(side="left")
        self.sync_lbl = tk.Label(rs, text="", font=(FONT, 9, "bold"), bg=CARD, fg=MUTED)
        self.sync_lbl.pack(side="left", padx=12)
        r_auto, _ = self.switch_row(ti, "Automatyczna synchronizacja co 5 minut",
                                    "Kopie trafiają na komputer synchronizacji bez pytania. Wyłączone = tylko przycisk „Synchronizuj teraz”.",
                                    bool(CONFIG.get("auto_sync", True)), self.set_auto_sync)
        r_auto.pack(anchor="w", pady=(8, 0))
        r4 = tk.Frame(ti, bg=CARD)
        r4.pack(fill="x", pady=(10, 0))
        bw, self.bc_entry = make_entry(r4, 40)
        bw.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.bc_entry.bind("<Return>", lambda e: self.fleet_broadcast())
        RoundedButton(r4, "📢  Komunikat do wszystkich", self.fleet_broadcast, bg=ACCENT, width=230, height=38,
                      parent_bg=CARD).pack(side="left")
        self.fleet_list = tk.Frame(body, bg=BG)
        self.fleet_list.pack(fill="x", padx=(0, 4))
        fc = Card(body)
        fc.pack(fill="x", padx=(0, 4), pady=(10, 16))
        fi = tk.Frame(fc, bg=CARD)
        fi.pack(fill="x", padx=18, pady=14)
        tk.Label(fi, text="Aktywność wszystkich serwerów", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        self.fleet_feed = tk.Text(fi, bg=INPUT, fg=TEXT, font=(FONT, 9), relief="flat", bd=0, padx=10, pady=8, height=9,
                                  wrap="word", state="disabled", spacing1=2)
        self.fleet_feed.pack(fill="x", pady=(8, 0))
        for tag, col in (("time", MUTED), ("srv", ACCENT_2), ("info", TEXT), ("ok", "#4ade80"), ("warn", "#fbbf24"), ("err", "#f87171")):
            self.fleet_feed.tag_configure(tag, foreground=col)
        self.rebuild_fleet()

    def rebuild_fleet(self):
        for w in self.fleet_list.winfo_children():
            w.destroy()
        self.fleet_cards = {}
        for p in CONFIG.get("servers", []):
            sid = p["id"]
            card = Card(self.fleet_list)
            card.pack(fill="x", pady=5)
            inner = tk.Frame(card, bg=CARD)
            inner.pack(fill="x", padx=18, pady=12)
            head = tk.Frame(inner, bg=CARD)
            head.pack(fill="x")
            name = tk.Label(head, text=p.get("name", "?"), font=(FONT, 12, "bold"), bg=CARD, fg=TEXT)
            name.pack(side="left")
            state = tk.Label(head, text="", font=(FONT, 10, "bold"), bg=CARD, fg=MUTED)
            state.pack(side="right")
            info = tk.Label(inner, text="", font=(FONT, 9, "bold"), bg=CARD, fg=ACCENT_2)
            info.pack(anchor="w")
            line2 = tk.Frame(inner, bg=CARD)
            line2.pack(fill="x", pady=(4, 0))
            players = tk.Label(line2, text="", font=(FONT, 10), bg=CARD, fg=TEXT)
            players.pack(side="left")
            res = tk.Label(line2, text="", font=("Consolas", 9), bg=CARD, fg=MUTED)
            res.pack(side="left", padx=16)
            tunnel = tk.Label(line2, text="", font=("Consolas", 10, "bold"), bg=CARD, fg=ACCENT_2)
            tunnel.pack(side="right")
            syncl = tk.Label(inner, text="", font=(FONT, 9), bg=CARD, fg=MUTED)
            syncl.pack(anchor="w", pady=(2, 0))
            btns = tk.Frame(inner, bg=CARD)
            btns.pack(anchor="w", pady=(10, 0))
            b = {}
            for key, label, cmd, color, width in (
                    ("start", "▶  Start", lambda i=sid: self.fleet_start(i), GREEN, 100),
                    ("stop", "■  Stop", lambda i=sid: self.fleet_stop(i), RED, 100),
                    ("restart", "↻  Restart", lambda i=sid: self.fleet_restart(i), AMBER, 110),
                    ("open", "🎛  Otwórz", lambda i=sid: self.fleet_open(i), ACCENT, 110),
                    ("tunnel", "🌐  Tunel", lambda i=sid: self.fleet_tunnel(i), VIOLET, 100),
                    ("copy", "📋  Adres", lambda i=sid: self.fleet_copy(i), BTN_GREY, 100)):
                b[key] = RoundedButton(btns, label, cmd, bg=color, width=width, height=34, radius=8, parent_bg=CARD,
                                       font=(FONT, 9, "bold"))
                b[key].pack(side="left", padx=(0, 8))
            self.fleet_cards[sid] = {"card": card, "name": name, "state": state, "info": info, "players": players,
                                     "res": res, "tunnel": tunnel, "sync": syncl, **{"b_" + k: v for k, v in b.items()}}
        self._fleet_ids = [p["id"] for p in CONFIG.get("servers", [])]

    def sync_fleet(self):
        if not self.alive or not hasattr(self, "fleet_cards"):
            return
        try:
            profiles = CONFIG.get("servers", [])
            if [p["id"] for p in profiles] != self._fleet_ids:
                self.rebuild_fleet()
            used, budget = ram_used_gb(), ram_budget_gb()
            running = running_runtimes()
            self.fleet_ram_lbl.config(text=f"🖧  Działa serwerów: {len(running)}   •   RAM serwerów: {used:.0f} / {budget:.0f} GB   "
                                           f"•   wolne: {max(0.0, budget - used):.0f} GB")
            self.fleet_lbl.config(text=f"🖧 {len(running)} • RAM {used:.0f}/{budget:.0f} GB")
            self.sync_lbl.config(text=("☁ połączono z komputerem synchronizacji" + (" • auto co 5 min" if CONFIG.get("auto_sync", True) else "") if SYNC["online"] else
                                       ("☁ tryb offline" if sync_configured() else "☁ synchronizacja wyłączona (brak kodu)")),
                                 fg="#4ade80" if SYNC["online"] else MUTED)
            c = self.fleet_bar
            w = max(c.winfo_width(), 200)
            c.delete("all")
            frac = min(1.0, used / budget) if budget else 0
            c.create_rectangle(0, 0, w * frac, 14, fill="#ef4444" if frac > 0.9 else (AMBER if frac > 0.7 else GREEN), outline="")
            for p in profiles:
                refs = self.fleet_cards.get(p["id"])
                if not refs:
                    continue
                rt = RUNTIMES.get(p["id"])
                alive_ = bool(rt and rt.running())
                if alive_ and rt.id != self.rt.id:
                    self._rt_stats(rt)
                st = rt.state if alive_ else "offline"
                text, bg_, fg_ = STATUS.get(st, STATUS["offline"])
                refs["state"].config(text=text, fg=fg_)
                kind = SERVER_TYPES.get(p.get("server_type"), {}).get("title", "?")
                refs["info"].config(text=f"{kind}  •  Minecraft {p.get('mc_version') or '?'}  •  port {rt.port if alive_ else profile_port(p)}"
                                         f"  •  RAM {p.get('ram', 2)} GB")
                mx = (rt.max_players if alive_ and rt.max_players else None) or profile_prop(p, "max-players", "?")
                refs["players"].config(text=f"👥 {len(rt.players) if alive_ else 0} / {mx}")
                refs["res"].config(text=(f"{rt.last_res[0]}  {rt.last_res[1]}" if alive_ and rt.last_res else ""))
                addr = rt.bore.address if rt and rt.bore.running() else None
                refs["tunnel"].config(text=addr or "")
                refs["sync"].config(text=self.sync_status_text(p["id"]))
                refs["card"].config(highlightbackground=ACCENT_2 if p["id"] == CONFIG.get("active_server") else BORDER)
                refs["name"].config(text=p.get("name", "?"))
                for key, en in (("b_start", not alive_), ("b_stop", alive_), ("b_restart", alive_),
                                ("b_copy", bool(addr))):
                    if refs[key].enabled != en:
                        refs[key].set_enabled(en)
                refs["b_tunnel"].set_text("🌐  Wyłącz" if rt and rt.bore.running() else "🌐  Tunel")
            if len(EVENTS) != self._fleet_events_seen:
                self._fleet_events_seen = len(EVENTS)
                self.fleet_feed.config(state="normal")
                self.fleet_feed.delete("1.0", tk.END)
                for ts, srv, msg, kind in reversed(EVENTS[-60:]):
                    self.fleet_feed.insert(tk.END, ts + "  ", "time", f"[{srv}] ", "srv", msg + "\n", kind if kind in ("ok", "warn", "err") else "info")
                self.fleet_feed.config(state="disabled")
        except tk.TclError:
            pass

    def fleet_open(self, sid):
        if sid == CONFIG.get("active_server"):
            self.show_page("dash")
        else:
            self.switch_server(sid)

    def fleet_start(self, sid):
        p = profile_by_id(sid)
        if p is None:
            return
        if sid == CONFIG.get("active_server"):
            self.start_server()
            return
        rt, err = launch_profile(p)
        if err:
            messagebox.showwarning("Nie można uruchomić serwera", err)

    def fleet_stop(self, sid):
        rt = RUNTIMES.get(sid)
        if sid == CONFIG.get("active_server"):
            self.stop_server()
        elif rt and rt.running():
            stop_runtime(rt)

    def fleet_restart(self, sid):
        rt = RUNTIMES.get(sid)
        if sid == CONFIG.get("active_server"):
            self.restart_server()
        elif rt and rt.running():
            rt.restart_pending = True
            stop_runtime(rt)

    def fleet_tunnel(self, sid):
        rt = runtime_for(sid)
        if rt.bore.running():
            rt.bore.stop()
            rt.tunnel_on = False
            return
        if not bore_exe_path():
            if sid == CONFIG.get("active_server"):
                self.show_playit_dialog()
            else:
                messagebox.showinfo("Tunel", "Najpierw zainstaluj narzędzie bore: otwórz ten serwer i użyj przycisku "
                                             "„Tunel bore” w Ustawieniach (albo przycisku UPnP, gdy nie zadziała).")
            return
        p = profile_by_id(sid)
        try:
            rt.bore.start(rt.port if rt.running() else profile_port(p))
            rt.tunnel_on = True
        except Exception as e:
            messagebox.showwarning("Tunel", str(e))

    def fleet_copy(self, sid):
        rt = RUNTIMES.get(sid)
        if rt and rt.bore.address:
            self.root.clipboard_clear()
            self.root.clipboard_append(rt.bore.address)

    def fleet_start_all(self):
        started, skipped = [], []
        for p in CONFIG.get("servers", []):
            rt = RUNTIMES.get(p["id"])
            if rt and rt.running():
                continue
            rt, err = launch_profile(p)
            (skipped if err else started).append(p.get("name", "?") + (f" — {err[:70]}" if err else ""))
        msg = (f"Uruchomiono: {len(started)}." if started else "Nie uruchomiono żadnego serwera.")
        if skipped:
            msg += "\n\nPominięte:\n• " + "\n• ".join(skipped)
        messagebox.showinfo("Start wszystkich", msg)

    def fleet_stop_all(self):
        for rt in running_runtimes():
            stop_runtime(rt)

    def fleet_broadcast(self):
        text = self.bc_entry.get().strip()
        if not text:
            return
        payload = "tellraw @a " + json.dumps({"text": text, "color": "gold"})
        sent = sum(1 for rt in running_runtimes() if runtime_command(rt, payload))
        self.bc_entry.delete(0, tk.END)
        fleet_event("Wszystkie", f"📢 komunikat wysłany do {sent} serwerów: {text[:60]}", "ok")

    # ── klonowanie i import ──
    def clone_server(self, sid, done=None):
        def work():
            try:
                prof = clone_profile(sid)
                res = (True, f"Utworzono kopię „{prof['name']}” (własny folder i port).")
            except Exception as e:
                res = (False, str(e))
            self.msg_queue.put(("call", lambda: self._after_profiles_changed(res, done)))

        threading.Thread(target=work, daemon=True).start()

    def import_server(self, done=None):
        path = filedialog.askdirectory(title="Wskaż folder istniejącego serwera Minecraft")
        if not path:
            return
        try:
            prof = import_profile(path)
            res = (True, f"Zaimportowano serwer „{prof['name']}” ({SERVER_TYPES[prof['server_type']]['title']}, "
                         f"Minecraft {prof.get('mc_version') or '?'}).")
        except Exception as e:
            res = (False, str(e))
        self._after_profiles_changed(res, done)

    def _after_profiles_changed(self, res, done):
        (messagebox.showinfo if res[0] else messagebox.showwarning)("Serwery", res[1])
        self.refresh_server_box()
        if done:
            done()

    def playit_addr(self):
        """Adres tunelu bore wybranego serwera (każdy serwer ma własny)."""
        rt = self.rt
        return rt.bore.address if rt.bore.running() and rt.bore.address else None

    def show_playit_dialog(self, reason=None):
        if self.playit_dialog or self.repair_dialog:
            return
        self.playit_dialog = TunnelDialog(self, reason)

    def playit_autostart(self):
        for rt in running_runtimes():
            p = profile_by_id(rt.id)
            if p and p.get("tunnel_enabled") and bore_exe_path() and not rt.bore.running():
                try:
                    rt.bore.start(rt.port)
                except Exception:
                    pass

    def on_close(self):
        running = running_runtimes()
        if running:
            names = ", ".join(rt.display_name() for rt in running)
            if not messagebox.askyesno("Zamknij program", f"Działają serwery: {names}.\nZatrzymać je (z zapisem świata) "
                                                           "i zamknąć program?"):
                return
            for rt in running:
                stop_runtime(rt)
            self._wait_close(0)
        else:
            self.shutdown()

    def _wait_close(self, tries):
        if not running_runtimes() or tries > 100:
            self.shutdown()
        else:
            self.root.after(300, lambda: self._wait_close(tries + 1))

    def shutdown(self):
        for rt in RUNTIMES.values():
            rt.bore.stop()
        PLAYIT.stop()
        self.root.destroy()

    # ───────────────────────── Konto, wylogowanie, limit graczy ─────────────────────────
    def account_dialog(self):
        if self.account_dlg or self.repair_dialog:
            return
        self.account_dlg = AccountDialog(self)

    def logout(self, force=False):
        running = running_runtimes()
        if running and not force:
            names = ", ".join(rt.display_name() for rt in running)
            if not messagebox.askyesno("Wyloguj", f"Wylogowanie zatrzyma działające serwery: {names}.\n"
                                                  "Serwery zostaną zapisane i wyłączone. Kontynuować?"):
                return
            for rt in running:
                stop_runtime(rt)
            self._wait_logout(0)
        else:
            self._do_logout()

    def _wait_logout(self, tries):
        if not running_runtimes() or tries > 100:
            self._do_logout()
        else:
            self.root.after(300, lambda: self._wait_logout(tries + 1))

    def _do_logout(self):
        CONFIG.pop("remember_user", None)
        end_session()
        save_config()
        self.alive = False
        if self.logout_ui:
            self.root.after(30, self.logout_ui)

    def delete_account_flow(self, password, wipe):
        """Zwraca komunikat błędu albo None. Usunięcie wymaga zatrzymanych serwerów i hasła."""
        if running_runtimes():
            return "Najpierw zatrzymaj działające serwery (Flota → Stop wszystkich)."
        if sync_configured():
            if not SYNC["online"]:
                return "Brak połączenia z komputerem synchronizacji — konto można usunąć tylko online."
            _k, err = verify_login(current_account()["name"], password)
            if err:
                return "Hasło jest nieprawidłowe." if "Nieprawidłowa" in err else err
            try:
                SYNC["client"].call("POST", "/api/delete_account")
            except SyncError as e:
                return f"Nie udało się usunąć konta na komputerze synchronizacji: {e}"
        err = remove_account(SESSION.get("user"), password, wipe)
        if err:
            return err
        self.alive = False
        if self.account_dlg:
            self.account_dlg.close()
        if self.logout_ui:
            self.root.after(30, self.logout_ui)
        return None

    def enforce_cap(self, rt, name=None):
        """Wyrzuca graczy ponad limit z server.properties. Zwraca True, gdy wyrzucono wskazanego gracza."""
        p = profile_by_id(rt.id)
        if p is None:
            return False
        victims, limit = players_over_limit(rt, p)
        kicked_name = False
        for v in victims:
            rt.kicked[v] = time.time()
            reason = f"Serwer jest pelny (limit {limit} graczy)"
            cmd = f"kick {v} {reason}"
            if rt.id == self.rt.id:
                self.send_command_text(cmd)
            else:
                runtime_command(rt, cmd)
            fleet_event(rt.display_name(), f"🚫 {v} wyrzucony — przekroczono limit graczy ({limit})", "warn")
            kicked_name = kicked_name or (v == name)
        return kicked_name

    # ───────────────────────── Synchronizacja ─────────────────────────
    def drop_server_local(self, sid):
        """Zdejmuje z listy serwer usunięty na komputerze synchronizacji (pliki zostają na dysku)."""
        p = profile_by_id(sid)
        rt = RUNTIMES.get(sid)
        if p is None:
            return
        if rt and rt.running():
            SYNC_REMOVED.append(sid)  # dokończymy po zatrzymaniu serwera
            return
        name = p.get("name", sid)
        was_active = sync_drop_local(sid)
        fleet_event(name, "☁ serwer usunięty na komputerze synchronizacji — zdjęty z listy", "warn")
        self.refresh_server_box()
        if was_active:
            if CONFIG.get("server_dir") and self.reload_ui:
                self.root.after(30, self.reload_ui)
            elif self.add_server_ui:
                self.root.after(30, self.add_server_ui)

    def sync_tick(self, now):
        for sid in list(SYNC_REMOVED):
            SYNC_REMOVED.remove(sid)
            self.drop_server_local(sid)
        if SYNC["online"] and CONFIG.get("pending_deletes", {}).get(SESSION.get("user"), []) and int(now) % 30 < 5:
            threading.Thread(target=sync_flush_deletes, daemon=True).start()
        if not SYNC["online"]:
            # po chwilowym braku połączenia próbujemy wrócić sami (co minutę), bez ponownego logowania
            if sync_configured() and SESSION.get("user") and now - self._last_reconnect >= 60 and not self._reconnecting:
                self._last_reconnect, self._reconnecting = now, True
                threading.Thread(target=self._reconnect_worker, args=(SESSION["user"],), daemon=True).start()
            return
        auto = bool(CONFIG.get("auto_sync", True))
        try:
            interval = max(1, int(CONFIG.get("sync_minutes", 5))) * 60
        except (TypeError, ValueError):
            interval = SYNC_INTERVAL
        for rt in running_runtimes():
            ph = rt.sync_phase
            if ph is None:
                due = (auto and now - rt.last_sync >= interval) or rt.force_sync
                if due and rt.server_ready and rt.id not in SYNC_QUEUED:
                    rt.force_sync = False
                    runtime_command(rt, "save-off")
                    runtime_command(rt, "save-all flush")
                    rt.sync_phase, rt.sync_deadline, rt.saved_flag = "saving", now + 30, False
            elif ph == "saving" and (rt.saved_flag or now > rt.sync_deadline):
                rt.sync_phase, rt.sync_started = "uploading", now
                if not sync_enqueue(rt.id, lambda ok, rid=rt.id: self.msg_queue.put(("call", lambda: self._sync_done(rid)))):
                    self._sync_done(rt.id, retry=True)  # kolejka zajęta — nie zostawiamy serwera z wyłączonym zapisem
            elif ph == "uploading" and now - rt.sync_started > 900:
                self._sync_done(rt.id)
        if not auto:
            return
        for p in CONFIG.get("servers", []):
            rt = RUNTIMES.get(p["id"])
            if (not rt or not rt.running()) and os.path.isdir(p.get("server_dir", "")) and p["id"] not in SYNC_STATUS:
                sync_enqueue(p["id"])
        if now - self._last_idle_scan >= interval:
            self._last_idle_scan = now
            for p in CONFIG.get("servers", []):
                rt = RUNTIMES.get(p["id"])
                if (not rt or not rt.running()) and os.path.isdir(p.get("server_dir", "")):
                    sync_enqueue(p["id"])

    def _sync_done(self, rid, retry=False):
        rt = RUNTIMES.get(rid)
        if rt is None:
            return
        if rt.running() and rt.sync_phase:
            runtime_command(rt, "save-on")
        rt.sync_phase = None
        rt.last_sync = time.time() - (SYNC_INTERVAL - 30 if retry else 0)

    def _reconnect_worker(self, key):
        try:
            ok = sync_resume(key)
        except Exception:
            ok = False
        self.msg_queue.put(("call", lambda: self._reconnected(ok)))

    def _reconnected(self, ok):
        self._reconnecting = False
        if ok:
            fleet_event("Konto", "☁ połączono z komputerem synchronizacji", "ok")
            self.sync_now(silent=True)

    def sync_now(self, silent=False):
        if not SYNC["online"]:
            if not silent:
                messagebox.showinfo("Synchronizacja", "Synchronizacja jest wyłączona albo brak połączenia z komputerem "
                                                      "synchronizacji (zaloguj się ponownie, gdy będzie dostępny).")
            return
        for p in CONFIG.get("servers", []):
            rt = RUNTIMES.get(p["id"])
            if rt and rt.running():
                rt.force_sync = True
            else:
                SYNC_STATUS.pop(p["id"], None)
                sync_enqueue(p["id"])

    def set_auto_sync(self, value):
        """Przełącznik: automatyczna synchronizacja co 5 minut (domyślnie wyłączona)."""
        CONFIG["auto_sync"] = bool(value)
        save_config()
        if value:
            self.sync_now(silent=True)

    def sync_status_text(self, sid):
        if not SYNC["online"]:
            return "☁ brak połączenia z komputerem synchronizacji — próbuję połączyć ponownie" if sync_configured() else ""
        rt = RUNTIMES.get(sid)
        if rt and rt.sync_phase:
            return "☁ trwa kopia: zapis świata i wysyłka…" if rt.sync_phase == "saving" else "☁ wysyłam kopię…"
        st = SYNC_STATUS.get(sid)
        if st is None:
            return "☁ oczekuje na pierwszą kopię" if CONFIG.get("auto_sync", True) else "☁ bez kopii (automatyczna synchronizacja wyłączona)"
        state, ts, note = st
        base = {"ok": f"☁ zapisano {time.strftime('%H:%M', time.localtime(ts))}" + (f" ({note})" if note else ""), "busy": "☁ wysyłanie…",
                "conflict": "⚠ konflikt — kopia wstrzymana", "offline": "☁ offline — spróbuję później",
                "error": "✖ błąd synchronizacji" + (f": {note[:60]}" if note else "")}.get(state, "")
        if rt and rt.running() and CONFIG.get("auto_sync", True) and state != "busy":
            left = max(0, int(rt.last_sync + SYNC_INTERVAL - time.time()))
            base += f" • następna za {left // 60}:{left % 60:02d}"
        return base

    def link_sync_and_pull(self):
        """Po podłączeniu konta do komputera synchronizacji: pobiera brakujące serwery i odświeża widok."""
        key = SESSION.get("user")

        def work(say):
            return sync_pull_all(SYNC["client"], key, say)

        def done(res):
            for name in res.get("downloaded", []):
                fleet_event(name, "☁ pobrano z komputera synchronizacji", "ok")
            if not CONFIG.get("server_dir") and CONFIG.get("servers"):
                activate_profile(CONFIG["servers"][0]["id"])
            apply_paths()
            save_config()
            problems = [f"• {n}: kopia lokalna zapisana obok jako {a}" for n, a in res.get("conflicts", [])] + \
                       [f"• {e}" for e in res.get("errors", [])] + \
                       [f"• {n}: serwer usunięty na komputerze synchronizacji — zdjęty z listy (pliki zostały w {d})" for n, d in res.get("removed", [])]
            if problems:
                messagebox.showinfo("Synchronizacja", "Podczas pobierania:\n" + "\n".join(problems))
            if self.reload_ui:
                self.root.after(30, self.reload_ui)

        SyncScreen(self.root, "Pobieram Twoje serwery z komputera synchronizacji…", work, done)

    # ───────────────────────── Logika serwera ─────────────────────────
    def classify(self, text):
        low = text.lower()
        if "error" in low or "exception" in low or "fatal" in low or "\tat " in text:
            return "error"
        if "warn" in low:
            return "warn"
        if text.startswith("> "):
            return "cmd"
        if text.startswith("===") or text.startswith("\n==="):
            return "system"
        return "info"

    def log(self, text, tag=None):
        tag = tag or self.classify(text)
        self.log_area.config(state="normal")
        self.log_area.insert(tk.END, text, tag)
        if int(self.log_area.index("end-1c").split(".")[0]) > 5000:
            self.log_area.delete("1.0", "1000.0")
        self.log_area.see(tk.END)
        self.log_area.config(state="disabled")

    def set_status(self, state):
        self.rt.state = state
        text, bg, fg = STATUS[state]
        self.status_badge.config(text=text, bg=bg, fg=fg)

    def update_online_status(self):
        if os.path.exists(PROPS_FILE):
            with open(PROPS_FILE, "r", encoding="utf-8") as f:
                content = f.read()
            if "online-mode=true" in content:
                self.lbl_online.config(text="Status: PREMIUM ONLY (online-mode=true)", fg=ACCENT_2)
                self.toggle_switch.set(True)
            else:
                self.lbl_online.config(text="Status: NON-PREMIUM (online-mode=false)", fg="#f97316")
                self.toggle_switch.set(False)
        else:
            self.lbl_online.config(text="Brak pliku server.properties", fg=RED)
            self.toggle_switch.set(False, enabled=False)

    def toggle_online_mode(self):
        if not os.path.exists(PROPS_FILE):
            messagebox.showerror("Błąd", "Nie znaleziono pliku server.properties!")
            return
        with open(PROPS_FILE, "r", encoding="utf-8") as f:
            content = f.read()
        if "online-mode=true" in content:
            content = content.replace("online-mode=true", "online-mode=false")
        else:
            content = content.replace("online-mode=false", "online-mode=true")
        with open(PROPS_FILE, "w", encoding="utf-8") as f:
            f.write(content)
        self.update_online_status()
        messagebox.showinfo("Sukces", "Zmieniono tryb online-mode!")

    def open_mods(self):
        if not os.path.exists(MODS_DIR):
            os.makedirs(MODS_DIR)
        os.startfile(MODS_DIR)

    def start_server(self):
        if self.is_running():
            return
        if not os.path.exists(JAR_FILE):
            messagebox.showerror("Błąd", f"Nie znaleziono pliku {JAR_FILE}!")
            return

        prof = dict(active_profile() or {"id": self.rt.id}, ram=self._int(self.ram_var, 2))
        err = check_launch(prof)
        if err:
            messagebox.showwarning("Za mało pamięci RAM", err)
            return
        port, changed = resolve_port(prof) if prof.get("server_dir") else (self.server_port(), False)
        if changed:
            self.add_event(f"🔌 Port zmieniony na {port}, bo poprzedni zajmuje inny działający serwer", "warn")
        elif self.port_in_use(port):
            if not messagebox.askyesno("Port zajęty", f"Port {port} jest już zajęty przez inny program. "
                                                      "Uruchomić mimo to?", icon="warning"):
                return

        if CONFIG.get("enforce_player_cap", True) and not CONFIG.get("cap_allow_ops"):
            n_scrub = scrub_op_limit_bypass(SERVER_DIR)
            if n_scrub:
                self.add_event(f"🔒 Wyłączono obchodzenie limitu graczy dla {n_scrub} operatorów", "warn")
        ram = self.ram_var.get()
        flags = JVM_FLAGS if self.opts.get("jvm_flags") else []
        launch = CONFIG.get("launch_args")
        target = list(launch) if launch else ["-jar", JAR_FILE]
        cmd = [java_exe(), f"-Xmx{ram}G", f"-Xms{ram}G", *flags, *target, "nogui"]

        self.log(f"=== Uruchamianie serwera ({ram} GB RAM) ===\n", "system")

        try:
            self.process = subprocess.Popen(
                cmd, cwd=SERVER_DIR,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1, errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        except FileNotFoundError:
            self.log("[Błąd] Nie znaleziono Javy (polecenie „java”). Zainstaluj Javę i dodaj ją do PATH.\n", "error")
            messagebox.showerror("Błąd", "Nie znaleziono Javy. Zainstaluj ją i dodaj do PATH.")
            return

        self.rt.port, self.rt.ram_gb = port, int(ram)
        self.stop_requested = False
        self.server_ready = False
        self.players.clear()
        self.refresh_players_ui()
        self.btn_start.set_enabled(False)
        self.btn_stop.set_enabled(True)
        self.btn_restart.set_enabled(True)
        self.set_status("starting")
        self.start_time = time.time()
        self.last_save = time.time()
        self.last_auto_backup = time.time()
        self._res_prev = None
        self.hist_ram.clear()
        self.hist_cpu.clear()
        self.run_log = []
        self.run_started = time.time()
        self.ping_count = None
        self._list_polls = 0
        self._list_replies = 0
        self._last_ping = 0.0
        self.last_res = None
        self.lag_count = 0
        self.task_base = time.time()
        self.task_last = {}
        self.add_event("▶ Uruchamianie serwera…", "info")
        if self.opts.get("auto_upnp"):
            self.open_port_upnp()

        threading.Thread(target=_runtime_reader, args=(self.rt.id, self.process), daemon=True).start()
        maybe_start_tunnel(self.rt, prof)

    def read_output(self, proc):
        # Wątek tła: tylko wkłada dane do kolejki, GUI aktualizuje wątek główny
        for line in iter(proc.stdout.readline, ""):
            self.msg_queue.put(("line", line))
        proc.wait()
        self.msg_queue.put(("exit", None))

    def pump_queue(self):
        if not self.alive:
            return
        try:
            for _ in range(200):
                try:
                    kind, payload = RUNTIME_Q.get_nowait()
                except queue.Empty:
                    try:
                        kind, payload = self.msg_queue.get_nowait()
                    except queue.Empty:
                        break
                try:
                    self._handle_msg(kind, payload)
                except Exception:
                    traceback.print_exc()  # jeden błędny komunikat nie może zatrzymać całej pętli
        finally:
            self.root.after(50, self.pump_queue)

    def _handle_msg(self, kind, payload):
        if kind == "rline":
            rid, line = payload
            if rid == self.rt.id:
                self._handle_msg("line", line)
            else:
                self.bg_line(rid, line)
            return
        if kind == "rexit":
            rid, proc = payload
            rt = RUNTIMES.get(rid)
            if rt is None or rt.process is not proc:
                return  # zakończenie starego procesu
            if rid == self.rt.id:
                self.on_server_exit()
            else:
                self.bg_exit(rt)
            return
        if kind == "line":
            if time.time() < self._silent_list_until and RE_LIST.search(log_message(payload)):
                self._silent_list_until = 0.0  # odpowiedź na naszą cichą komendę „list” — nie śmiecimy konsoli
                self._list_replies += 1
            else:
                self.log(payload)
                self.run_log.append(payload)
                del self.run_log[:-4000]
            try:
                self.parse_line(payload)
            except Exception:
                traceback.print_exc()
            if self.opts.get("self_repair") and self.classify(payload) == "error":
                self._schedule_error_scan()
        elif kind == "tagged":
            self.log(payload[0], payload[1])
        elif kind == "call":
            payload()
        elif kind == "exit":
            self.on_server_exit()
        elif kind == "backup_done":
            self.on_backup_done(payload)
        elif kind == "restore_done":
            self.on_restore_done(payload)

    def on_server_exit(self):
        self.log("\n=== Serwer został wyłączony ===\n", "system")
        self.add_event("■ Serwer został wyłączony", "warn")
        self.apply_pending_shelve()
        self.rt.bore.stop()
        self.rt.sync_phase = None
        sync_enqueue_auto(self.rt.id)
        was_ready = self.server_ready
        startup_failed = bool(self.opts.get("self_repair")) and not was_ready and not self.stop_requested \
            and not self.restart_pending
        if self.opts.get("self_repair") and not self.stop_requested and not self.restart_pending:
            rc = getattr(self.process, "returncode", None)
            if startup_failed or rc not in (0, None):
                threading.Thread(target=self._diagnose_worker, args=(self.collect_failure_text(), True),
                                 daemon=True).start()
        if self.opts.get("backup_on_stop") and self.stop_requested and not self.restart_pending:
            self.root.after(1500, lambda: self.start_backup(auto=True))
        self.btn_start.set_enabled(True)
        self.btn_stop.set_enabled(False)
        self.btn_restart.set_enabled(False)
        self.set_status("offline")
        self.start_time = None
        self.server_ready = False
        self.uptime_lbl.config(text="")
        self.res_lbl.config(text="")
        self._res_prev = None
        self.players.clear()
        self.refresh_players_ui()

        if self.restart_pending:
            self.restart_pending = False
            self.root.after(1500, self.start_server)
        elif self.opts["auto_restart"] and not self.stop_requested and not startup_failed:
            now = time.time()
            self.crash_times = [t for t in self.crash_times if now - t < 600] + [now]
            if len(self.crash_times) > 3:
                self.log("=== Zbyt wiele awarii pod rząd — automatyczny restart wstrzymany ===\n", "error")
            else:
                self.log("=== Wykryto awarię — restart za 5 sekund ===\n", "warn")
                self.add_event("💥 Wykryto awarię serwera — automatyczny restart", "err")
                self.beep_if("sound")
                self.root.after(5000, self.start_server)

    def on_backup_done(self, payload):
        self.backup_busy = False
        status, res = payload
        if status == "ok":
            name = os.path.basename(res)
            self.backup_status.config(text=f"✔ Ostatni backup: {name}", fg=GREEN)
            self.log(f"=== Backup utworzony: {name} ===\n", "ok")
            self.add_event(f"💾 Backup utworzony: {name}", "ok")
            self.prune_backups()
            self.mirror_backup(res)
        else:
            self.backup_status.config(text="✖ Błąd backupu", fg=RED)
            self.log(f"[Backup] Błąd: {res}\n", "error")
        self.refresh_backups()

    def on_restore_done(self, payload):
        self.backup_busy = False
        status, res = payload
        if status == "ok":
            self.backup_status.config(text=f"✔ Przywrócono: {res}", fg=GREEN)
            self.log(f"=== Przywrócono backup: {res} ===\n", "ok")
            messagebox.showinfo("Sukces", "Backup został przywrócony. Możesz uruchomić serwer.")
        else:
            self.backup_status.config(text="✖ Błąd przywracania", fg=RED)
            self.log(f"[Backup] Błąd przywracania: {res}\n", "error")
            messagebox.showerror("Błąd", f"Nie udało się przywrócić backupu:\n{res}")
        self.refresh_backups()

    def tick_uptime(self):
        if not self.alive:
            return
        if self.start_time:
            s = int(time.time() - self.start_time)
            self.uptime_lbl.config(text=f"⏱ {s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}")
            # zabezpieczenie: jeśli nie wykryto „Done”, po 2 min uznaj serwer za działający
            if not self.server_ready and s > 120 and self.is_running():
                self.server_ready = True
                self.set_status("online")
            self.update_resources()
        self.sync_dash()
        self.tunnel_sync()
        self.sync_fleet()
        self.reconcile_selected()
        self.root.after(1000, self.tick_uptime)

    def automation_tick(self):
        if not self.alive:
            return
        try:
            self._automation_tick_body()
        except Exception as e:
            fleet_event("Program", f"✖ błąd w zadaniach cyklicznych: {e}", "err")
        finally:
            self.root.after(5000, self.automation_tick)

    def _automation_tick_body(self):
        now = time.time()
        if self.is_running() and self.start_time and now - self.start_time >= 8 and now - self._last_ping >= 10:
            self._ping_players()
        self.fleet_tick(now)
        if self.is_running() and self.server_ready:
            if self.opts["auto_save"] and now - self.last_save >= self._int(self.save_interval, 10) * 60:
                self.last_save = now
                self.send_command_text("save-all")
            if self.opts["auto_backup"] and now - self.last_auto_backup >= self._int(self.backup_interval, 30) * 60:
                self.last_auto_backup = now
                self.start_backup(auto=True)
            if self.opts["announce"]:
                for t in self.tasks:
                    if not t.get("enabled", True) or not t.get("text"):
                        continue
                    last = self.task_last.get(t["id"], self.task_base)
                    if now - last >= max(1, int(t.get("every", 15))) * 60:
                        self.task_last[t["id"]] = now
                        self.run_task(t)
            if self.opts["daily_restart"]:
                lt = time.localtime(now)
                today = time.strftime("%Y-%m-%d", lt)
                target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, self._int(self.restart_hour, 4),
                                      0, 0, 0, 0, -1))
                if target - 60 <= now < target + 30 and self.last_daily_restart != today:
                    self.last_daily_restart = today
                    self.graceful(max(5, int(target - now)) if target > now else 5, restart=True)

    def stop_server(self):
        if self.is_running():
            self.stop_requested = True
            self.set_status("stopping")
            self.send_command_text("stop")

    def restart_server(self):
        if self.is_running():
            self.restart_pending = True
            self.stop_requested = True
            self.set_status("stopping")
            self.send_command_text("stop")
        else:
            self.start_server()

    def send_command(self):
        cmd = self.cmd_entry.get()
        if cmd:
            self.history.append(cmd)
            self.history_idx = len(self.history)
            self.send_command_text(cmd)
            self.cmd_entry.delete(0, tk.END)

    def send_quick_command(self, cmd_text):
        if self.is_running():
            self.send_command_text(cmd_text)
        else:
            messagebox.showwarning("Uwaga", "Serwer nie jest uruchomiony!")

    def send_command_text(self, cmd_text):
        if self.is_running():
            try:
                self.process.stdin.write(cmd_text + "\n")
                self.process.stdin.flush()
                self.log(f"> {cmd_text}\n", "cmd")
            except Exception as e:
                self.log(f"[Błąd wysyłania komendy]: {e}\n", "error")



# ───────────────────────── Kreator instalacji (pierwsze uruchomienie) ─────────────────────────
class SetupWizard:
    STEPS = ["Witaj", "Folder serwera", "Wersja Minecrafta", "Ustawienia", "Instalacja"]

    def __init__(self, root, on_done, new_server=False, old_dir=None, on_cancel=None, add_mode=False):
        self.root = root
        self.on_done = on_done
        self.new_server = new_server
        self.add_mode = add_mode
        self.has_cancel = new_server or add_mode or bool(on_cancel)
        self.old_dir = old_dir
        self.on_cancel = on_cancel
        self.q = queue.Queue()
        self.alive = True
        self.step = 0
        self.installing = False
        self.versions = None
        self.versions_loading = False
        self.versions_error = None
        self.version_map = {}
        self.type_versions = {}
        self._fetching = set()
        self.type_cards = {}
        self.online_mode = True
        self.eula = False
        self.snap_switch = None
        self.cmb_version = None
        self.version_status = None

        ram = total_ram_gb()
        self.total_ram = ram
        self.rec_ram = 2 if ram < 6 else 4 if ram < 12 else 6 if ram < 24 else 8

        self.v_folder = tk.StringVar(value=next_free_server_dir() if self.add_mode else (CONFIG.get("server_dir") or DEFAULT_SERVER_DIR))
        self.v_type = tk.StringVar(value="vanilla")
        self.v_version = tk.StringVar()
        self.v_motd = tk.StringVar(value="Mój serwer Minecraft")
        self.v_max = tk.StringVar(value="10")
        self.v_gm = tk.StringVar(value="survival")
        self.v_diff = tk.StringVar(value="normal")
        self.v_ram = tk.StringVar(value="2")

        AdvancedMinecraftManager.setup_style(self)
        ttk.Style().configure("Wiz.Horizontal.TProgressbar", troughcolor=INPUT, background=ACCENT_2,
                              bordercolor=BORDER, lightcolor=ACCENT_2, darkcolor=ACCENT_2)
        self.build_frame()
        self.show_step(0)
        self.root.after(100, self.poll)

    # ── szkielet okna ──
    def build_frame(self):
        sidebar = tk.Frame(self.root, bg=SIDEBAR, width=250)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        logo = tk.Frame(sidebar, bg=SIDEBAR)
        logo.pack(fill="x", padx=20, pady=(26, 22))
        tk.Label(logo, text="⚡", font=(FONT, 22), bg=SIDEBAR, fg=ACCENT_2).pack(side="left")
        names = tk.Frame(logo, bg=SIDEBAR)
        names.pack(side="left", padx=10)
        tk.Label(names, text="Minecraft", font=(FONT, 13, "bold"), bg=SIDEBAR, fg=TEXT).pack(anchor="w")
        tk.Label(names, text="Kreator serwera", font=(FONT, 9), bg=SIDEBAR, fg=MUTED).pack(anchor="w")
        tk.Frame(sidebar, bg=BORDER, height=1).pack(fill="x", padx=20, pady=(0, 14))

        self.step_labels = []
        for i, name in enumerate(self.STEPS):
            lbl = tk.Label(sidebar, text=f"  {i + 1}   {name}", font=(FONT, 10, "bold"), bg=SIDEBAR,
                           fg=MUTED, anchor="w", padx=14, pady=11)
            lbl.pack(fill="x", padx=12, pady=1)
            self.step_labels.append(lbl)

        right = tk.Frame(self.root, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self.title_lbl = tk.Label(right, text="", font=(FONT, 20, "bold"), bg=BG, fg=TEXT)
        self.title_lbl.pack(anchor="w", padx=36, pady=(30, 2))
        self.sub_lbl = tk.Label(right, text="", font=(FONT, 10), bg=BG, fg=MUTED)
        self.sub_lbl.pack(anchor="w", padx=36)
        self.body = tk.Frame(right, bg=BG)
        self.body.pack(fill="both", expand=True, padx=36, pady=16)
        nav = tk.Frame(right, bg=BG)
        nav.pack(fill="x", padx=36, pady=(0, 28))
        self.btn_back = RoundedButton(nav, "←  Wstecz", self.go_back, bg=BTN_GREY, width=130, height=42, parent_bg=BG)
        self.btn_back.pack(side="left")
        if self.has_cancel:
            self.btn_cancel = RoundedButton(nav, "✖  Anuluj", self.cancel, bg="#7f1d1d", width=110, height=42,
                                            parent_bg=BG)
            self.btn_cancel.pack(side="left", padx=(10, 0))
        self.btn_next = RoundedButton(nav, "Dalej  →", self.go_next, bg=ACCENT, width=190, height=42, parent_bg=BG)
        self.btn_next.pack(side="right")

    def show_step(self, i):
        self.step = i
        for j, lbl in enumerate(self.step_labels):
            name = self.STEPS[j]
            if j < i:
                lbl.config(text=f"  ✔   {name}", fg="#4ade80", bg=SIDEBAR)
            elif j == i:
                lbl.config(text=f"  {j + 1}   {name}", fg="white", bg="#1a2347")
            else:
                lbl.config(text=f"  {j + 1}   {name}", fg=MUTED, bg=SIDEBAR)
        for w in self.body.winfo_children():
            w.destroy()
        self.snap_switch = None
        self.cmb_version = None
        self.version_status = None

        titles = [
            ("Witaj w kreatorze serwera!", "Przeprowadzę Cię przez całą instalację krok po kroku."),
            ("Gdzie zainstalować serwer?", "Wybierz folder, w którym znajdą się pliki serwera i świat gry."),
            ("Jaką wersję Minecrafta chcesz?", "Możesz wybrać dowolną wersję dostępną w Minecrafcie."),
            ("Ustawienia serwera", "Wszystko da się później zmienić w zakładce „Edytor Properties”."),
            ("Instalacja", "Pobieram i przygotowuję wszystko, czego potrzebujesz…"),
        ]
        if self.add_mode:
            titles[0] = ("Dodaj serwer", "Stworzę kolejny, osobny serwer. Pozostałe serwery zostają bez zmian.")
        if self.new_server:
            titles[0] = ("Nowy serwer", "Stworzę zupełnie nowy serwer. Obecny zostanie całkowicie usunięty po udanej "
                                        "instalacji.")
        self.title_lbl.config(text=titles[i][0])
        self.sub_lbl.config(text=titles[i][1])
        [self.page_welcome, self.page_folder, self.page_version, self.page_settings, self.page_install][i]()

        self.btn_back.set_enabled(0 < i < 4)
        self.btn_next.command = self.go_next
        self.btn_next.set_text("Zainstaluj  ➤" if i == 3 else "Dalej  →")
        self.btn_next.set_enabled(i < 4)
        if i == 4:
            self.btn_back.set_enabled(False)
            self.btn_next.set_text("Instalowanie…")

    # ── strony ──
    def page_welcome(self):
        card = Card(self.body)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=26, pady=24)
        if self.new_server:
            tk.Label(inner, text="⚠  Obecny serwer (świat, mody, pluginy, backupy, ustawienia) zostanie bezpowrotnie "
                                 "usunięty — dopiero po udanym utworzeniu nowego.", font=(FONT, 10, "bold"),
                     bg=CARD, fg="#f87171", wraplength=640, justify="left").pack(anchor="w", pady=(0, 12))
        if self.add_mode:
            tk.Label(inner, text="ℹ  Dodajesz kolejny serwer. Obecne serwery zostają nietknięte — każdy ma własny folder, "
                                 "świat, mody i ustawienia. Naraz działa tylko jeden.", font=(FONT, 10, "bold"),
                     bg=CARD, fg=ACCENT_2, wraplength=640, justify="left").pack(anchor="w", pady=(0, 12))
        tk.Label(inner, text="Nowy serwer 🆕" if self.new_server else "Cześć! 👋", font=(FONT, 14, "bold"),
                 bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(inner, text="Ten kreator zrobi za Ciebie wszystko, co potrzebne do postawienia własnego "
                             "serwera Minecraft:", font=(FONT, 10), bg=CARD, fg=MUTED, wraplength=640,
                 justify="left").pack(anchor="w", pady=(4, 14))
        for icon, text in [
            ("☕", "Sprawdzę Javę — jeśli jej nie masz, pobiorę ją automatycznie (bez instalatora i bez praw administratora)."),
            ("⛏", "Pobiorę oficjalny serwer w wersji Minecrafta, którą wybierzesz."),
            ("⚙", "Ustawię nazwę serwera, tryb gry, liczbę graczy i resztę."),
            ("🌍", "Pokażę Ci Twój adres, który podasz znajomym, i pomogę otworzyć port."),
        ]:
            row = tk.Frame(inner, bg=CARD)
            row.pack(fill="x", pady=5)
            tk.Label(row, text=icon, font=("Segoe UI Emoji", 16), bg=CARD, fg=ACCENT_2, width=3).pack(side="left")
            tk.Label(row, text=text, font=(FONT, 10), bg=CARD, fg=TEXT, wraplength=600,
                     justify="left").pack(side="left")
        tk.Label(inner, text="Potrzebujesz tylko połączenia z internetem. Całość zajmie kilka minut.",
                 font=(FONT, 10, "bold"), bg=CARD, fg="#4ade80").pack(anchor="w", pady=(16, 0))

    def page_folder(self):
        card = Card(self.body)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=26, pady=24)
        tk.Label(inner, text="Folder serwera", font=(FONT, 11, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(inner, text="Domyślnie zalecamy folder w Twoim katalogu użytkownika. Potrzeba około 1 GB "
                             "wolnego miejsca (świat gry rośnie z czasem).",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=640, justify="left").pack(anchor="w", pady=(2, 12))
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x")
        w, e = make_entry(row, 50)
        e.config(textvariable=self.v_folder)
        w.pack(side="left", fill="x", expand=True)
        RoundedButton(row, "📂  Wybierz…", self.browse_folder, bg=VIOLET, width=130, height=38,
                      parent_bg=CARD).pack(side="left", padx=(10, 0))

    def browse_folder(self):
        path = filedialog.askdirectory(title="Wybierz folder serwera", initialdir=os.path.expanduser("~"))
        if path:
            self.v_folder.set(os.path.normpath(os.path.join(path, "MinecraftServer"))
                              if os.listdir(path) else os.path.normpath(path))

    def page_version(self):
        row = tk.Frame(self.body, bg=BG)
        row.pack(fill="x")
        for c in range(4):
            row.grid_columnconfigure(c, weight=1, uniform="t")
        for r in range(2):
            row.grid_rowconfigure(r, weight=1, uniform="r")
        self.type_cards = {}
        for i, key in enumerate(TYPE_ORDER):
            info = SERVER_TYPES[key]
            card = tk.Frame(row, bg=CARD, highlightthickness=2, highlightbackground=BORDER, cursor="hand2")
            card.grid(row=i // 4, column=i % 4, sticky="nsew", padx=4, pady=4)
            icon_l = tk.Label(card, text=info["icon"], font=("Segoe UI Emoji", 16), bg=CARD, cursor="hand2")
            icon_l.pack(anchor="w", padx=12, pady=(8, 0))
            t_l = tk.Label(card, text=info["title"], font=(FONT, 10, "bold"), bg=CARD, fg=TEXT, cursor="hand2")
            t_l.pack(anchor="w", padx=12)
            d_l = tk.Label(card, text=info["desc"], font=(FONT, 8), bg=CARD, fg=MUTED, wraplength=150,
                           justify="left", anchor="nw", cursor="hand2")
            d_l.pack(anchor="w", padx=12, pady=(0, 8))
            self.type_cards[key] = (card, (icon_l, t_l, d_l))
            for w in (card, icon_l, t_l, d_l):
                w.bind("<Button-1>", lambda e, k=key: self.pick_type(k))
        self.refresh_type_cards()

        vcard = Card(self.body)
        vcard.pack(fill="x", pady=(10, 0))
        vi = tk.Frame(vcard, bg=CARD)
        vi.pack(fill="x", padx=22, pady=14)
        tk.Label(vi, text="Wersja Minecrafta", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        self.cmb_version = ttk.Combobox(vi, textvariable=self.v_version, state="readonly",
                                        style="Dark.TCombobox", font=(FONT, 11), width=44)
        self.cmb_version.pack(anchor="w", pady=(6, 8), fill="x")
        srow, self.snap_switch = AdvancedMinecraftManager.switch_row(
            self, vi, "Pokaż wersje testowe (snapshoty)", "", False, lambda v: self.refresh_version_list())
        srow.pack(anchor="w")
        self.version_status = tk.Label(vi, text="", font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=660,
                                       justify="left")
        self.version_status.pack(anchor="w", pady=(8, 0))

        if self.versions is None:
            self.load_versions()
        else:
            self.refresh_version_list()

    def pick_type(self, key):
        self.v_type.set(key)
        self.refresh_type_cards()
        self.refresh_version_list()

    def refresh_type_cards(self):
        for key, (card, widgets) in self.type_cards.items():
            selected = self.v_type.get() == key
            bg = CARD_HOVER if selected else CARD
            card.config(bg=bg, highlightbackground=ACCENT_2 if selected else BORDER)
            for w in widgets:
                w.config(bg=bg)

    def load_versions(self):
        if self.versions_loading:
            return
        self.versions_loading = True
        self.versions_error = None
        if self.version_status:
            self.version_status.config(text="⏳ Pobieranie listy wersji z serwerów Mojang…", fg=AMBER)

        def work():
            try:
                self.q.put(("versions", fetch_version_lists()))
            except Exception as e:
                self.q.put(("versions_err", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def fetch_type(self, typ):
        if typ in self._fetching:
            return
        self._fetching.add(typ)

        def work():
            try:
                self.q.put(("type_versions", (typ, fetch_type_versions(typ, self.versions))))
            except Exception as e:
                self.q.put(("type_err", (typ, str(e))))

        threading.Thread(target=work, daemon=True).start()

    def refresh_version_list(self):
        if self.cmb_version is None or not self.versions:
            return
        typ = self.v_type.get()
        items = self.type_versions.get(typ)
        if items is None:
            self.cmb_version["values"] = []
            self.v_version.set("")
            if self.version_status:
                self.version_status.config(text=f"⏳ Pobieranie listy wersji ({SERVER_TYPES[typ]['title']})…", fg=AMBER)
            self.fetch_type(typ)
            return
        snaps = self.snap_switch.value if self.snap_switch else False
        labels = build_version_labels(items, snaps)
        previous = self.version_map.get(self.v_version.get())
        self.version_map = {lab: vid for lab, vid in labels}
        values = [lab for lab, _ in labels]
        self.cmb_version["values"] = values
        if not values:
            self.v_version.set("")
            if self.version_status:
                self.version_status.config(text="Brak dostępnych wersji tego typu. Wybierz inny typ serwera.", fg=RED)
            return
        self.v_version.set(next((lab for lab, vid in labels if vid == previous), values[0]))
        if self.version_status:
            note = SERVER_TYPES[typ]["note"]
            self.version_status.config(
                text=f"Dostępnych wersji: {len(values)}. Wersja gry w launcherze musi być taka sama jak wersja "
                     f"serwera." + (f"\n{note}" if note else ""), fg=MUTED)

    def page_settings(self):
        card = Card(self.body)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=24, pady=18)
        inner.grid_columnconfigure(0, weight=1, uniform="s")
        inner.grid_columnconfigure(1, weight=1, uniform="s")

        def block(r, c, label, span=1):
            blk = tk.Frame(inner, bg=CARD)
            blk.grid(row=r, column=c, columnspan=span, sticky="ew", padx=8, pady=7)
            tk.Label(blk, text=label, font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
            return blk

        b = block(0, 0, "Nazwa serwera (widoczna na liście w grze)", 2)
        w, e = make_entry(b, 40)
        e.config(textvariable=self.v_motd)
        w.pack(fill="x", pady=(3, 0))

        b = block(1, 0, "Maksymalna liczba graczy")
        Stepper(b, self.v_max, 1, 200, 1, "", CARD).pack(anchor="w", pady=(3, 0))
        b = block(1, 1, "Pamięć RAM dla serwera")
        Stepper(b, self.v_ram, 1, 32, 1, "GB", CARD).pack(anchor="w", pady=(3, 0))
        tk.Label(b, text=f"Twój komputer ma ok. {self.total_ram:.0f} GB RAM — zalecane: {self.rec_ram} GB",
                 font=(FONT, 8), bg=CARD, fg=MUTED).pack(anchor="w", pady=(4, 0))

        b = block(2, 0, "Tryb gry")
        ttk.Combobox(b, textvariable=self.v_gm, values=["survival", "creative", "adventure", "spectator"],
                     state="readonly", style="Dark.TCombobox", font=(FONT, 10)).pack(fill="x", pady=(3, 0))
        b = block(2, 1, "Poziom trudności")
        ttk.Combobox(b, textvariable=self.v_diff, values=["peaceful", "easy", "normal", "hard"],
                     state="readonly", style="Dark.TCombobox", font=(FONT, 10)).pack(fill="x", pady=(3, 0))

        r1 = tk.Frame(inner, bg=CARD)
        r1.grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=(12, 4))
        row, _ = AdvancedMinecraftManager.switch_row(
            self, r1, "Tylko konta premium (online-mode)",
            "Włączone = wejdą tylko osoby z kupionym Minecraftem (zalecane, bezpieczniejsze).",
            self.online_mode, lambda v: setattr(self, "online_mode", v))
        row.pack(anchor="w")

        r2 = tk.Frame(inner, bg=CARD)
        r2.grid(row=4, column=0, columnspan=2, sticky="w", padx=8, pady=(8, 0))
        row, _ = AdvancedMinecraftManager.switch_row(
            self, r2, "Akceptuję Umowę licencyjną Minecrafta (EULA)",
            "Wymagane przez Mojang, aby uruchomić serwer.", self.eula,
            lambda v: setattr(self, "eula", v))
        row.pack(side="left")
        RoundedButton(r2, "Przeczytaj EULA", lambda: webbrowser.open("https://aka.ms/MinecraftEULA"),
                      bg=BTN_GREY, width=140, height=34, parent_bg=CARD).pack(side="left", padx=18)

    def page_install(self):
        card = Card(self.body)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=24, pady=20)
        self.status_lbl = tk.Label(inner, text="Start…", font=(FONT, 11, "bold"), bg=CARD, fg=TEXT)
        self.status_lbl.pack(anchor="w")
        self.progress = ttk.Progressbar(inner, style="Wiz.Horizontal.TProgressbar", maximum=100, length=400)
        self.progress.pack(fill="x", pady=(10, 14))
        box = tk.Frame(inner, bg=CONSOLE_BG, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="both", expand=True)
        self.install_log = tk.Text(box, bg=CONSOLE_BG, fg="#94a3b8", font=("Consolas", 9), relief="flat", bd=0,
                                   padx=12, pady=8, wrap="word", state="disabled", height=8)
        self.install_log.pack(fill="both", expand=True)
        self.start_install()

    def install_log_add(self, text):
        try:
            self.install_log.config(state="normal")
            self.install_log.insert(tk.END, text + "\n")
            self.install_log.see(tk.END)
            self.install_log.config(state="disabled")
        except tk.TclError:
            pass

    # ── nawigacja i walidacja ──
    def cancel(self):
        if self.installing:
            return
        self.alive = False
        if self.on_cancel:
            self.on_cancel()

    def go_back(self):
        if not self.installing and self.step > 0:
            self.show_step(self.step - 1)

    def go_next(self):
        if self.step == 1:
            folder = self.v_folder.get().strip()
            if not folder:
                messagebox.showerror("Błąd", "Podaj folder serwera.")
                return
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as e:
                messagebox.showerror("Błąd", f"Nie mogę utworzyć folderu:\n{e}")
                return
            norm = lambda p_: os.path.normcase(os.path.normpath(p_ or ""))
            active_id = CONFIG.get("active_server")
            clash = [p_ for p_ in all_profiles() if p_.get("server_dir")
                     and _paths_overlap(p_["server_dir"], folder) and (self.add_mode or p_.get("id") != active_id)]
            if clash:
                messagebox.showerror("Folder zajęty", f"Ten folder należy do serwera „{clash[0].get('name')}” albo "
                                                      "leży wewnątrz (lub zawiera) jego folder. Wybierz inny folder.")
                return
            if self.add_mode and os.listdir(folder):
                messagebox.showerror("Folder zajęty", "Dla nowego serwera wybierz pusty folder.")
                return
            if self.new_server and self.old_dir:
                old_n, new_n = os.path.normpath(self.old_dir), os.path.normpath(folder)
                try:
                    inside_old = os.path.commonpath([os.path.abspath(old_n), os.path.abspath(new_n)]) == os.path.abspath(old_n)
                except ValueError:
                    inside_old = False
                if inside_old and old_n.lower() != new_n.lower():
                    messagebox.showerror("Zły folder", "Nowy serwer nie może być wewnątrz folderu obecnego serwera "
                                                      "(zostałby usunięty razem z nim).")
                    return
                if os.listdir(folder) and old_n.lower() != new_n.lower():
                    messagebox.showerror("Folder zajęty", "Wybierz pusty folder albo ten sam, w którym jest obecny "
                                                         "serwer (zostanie zastąpiony).")
                    return
            if os.listdir(folder) and not os.path.exists(os.path.join(folder, "server.properties")):
                if not messagebox.askyesno("Folder nie jest pusty",
                                           "Wybrany folder zawiera już jakieś pliki. Zainstalować serwer mimo to?"):
                    return
        elif self.step == 2:
            if not self.version_map.get(self.v_version.get()):
                messagebox.showinfo("Wersja", "Poczekaj na listę wersji i wybierz jedną z nich.")
                return
        elif self.step == 3:
            if not self.eula:
                messagebox.showinfo("EULA", "Aby kontynuować, zaakceptuj umowę licencyjną Minecrafta (EULA).")
                return
            if not self.v_motd.get().strip():
                self.v_motd.set("Mój serwer Minecraft")
        self.show_step(self.step + 1)

    # ── instalacja ──
    def start_install(self):
        self.installing = True
        self.btn_back.set_enabled(False)
        if self.has_cancel:
            self.btn_cancel.set_enabled(False)
        self.btn_next.set_enabled(False)
        self.btn_next.set_text("Instalowanie…")
        self.progress["value"] = 0
        cfg = {
            "folder": self.v_folder.get().strip(),
            "type": self.v_type.get(),
            "version": self.version_map[self.v_version.get()],
            "motd": self.v_motd.get().strip(),
            "max_players": max(1, int(self.v_max.get() or 10)),
            "gamemode": self.v_gm.get(),
            "difficulty": self.v_diff.get(),
            "online_mode": self.online_mode,
            "ram": max(1, int(self.v_ram.get() or 4)),
        }

        def work():
            try:
                prog = lambda f, m: self.q.put(("progress", (f, m)))
                logf = lambda t: self.q.put(("log", t))
                result = (create_new_server(cfg, self.old_dir, prog, logf) if self.new_server
                          else install_server(cfg, prog, logf))
                self.q.put(("done", result))
            except Exception as e:
                self.q.put(("fail", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if not self.alive:
            return
        try:
            while True:
                kind, payload = self.q.get_nowait()
                try:
                    self.handle(kind, payload)
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def handle(self, kind, payload):
        if kind == "versions":
            self.versions, self.versions_loading = payload, False
            if self.step == 2:
                self.refresh_version_list()
        elif kind == "type_versions":
            typ, items = payload
            self._fetching.discard(typ)
            self.type_versions[typ] = items
            if self.step == 2 and typ == self.v_type.get():
                self.refresh_version_list()
        elif kind == "type_err":
            typ, err = payload
            self._fetching.discard(typ)
            if self.step == 2 and self.version_status and typ == self.v_type.get():
                self.version_status.config(text=f"✖ Nie udało się pobrać wersji ({err}). Wybierz inny typ "
                                                "serwera albo sprawdź internet.", fg=RED)
        elif kind == "versions_err":
            self.versions_loading = False
            if self.step == 2 and self.version_status:
                self.version_status.config(
                    text=f"✖ Nie udało się pobrać listy wersji ({payload}). Sprawdź internet i kliknij „Dalej”, "
                         "aby spróbować ponownie.", fg=RED)
                self.versions = None
                self.btn_next.command = self.retry_versions
        elif kind == "progress":
            frac, msg = payload
            self.progress["value"] = frac * 100
            self.status_lbl.config(text=msg)
        elif kind == "log":
            self.install_log_add(payload)
        elif kind == "done":
            if self.add_mode:
                begin_new_profile()
            CONFIG.update(payload)
            if self.new_server:
                CONFIG.pop("peak_players", None)
            save_config()
            apply_paths()
            self.installing = False
            self.progress["value"] = 100
            self.status_lbl.config(text=("✔ Nowy serwer gotowy — stary został usunięty!" if self.new_server else "✔ Serwer zainstalowany i gotowy do uruchomienia!"), fg="#4ade80")
            self.install_log_add(f"Folder serwera: {payload['server_dir']}")
            self.btn_next.set_text("Zakończ i uruchom menedżer  ✔")
            self.btn_next.command = self.finish
            self.btn_next.set_enabled(True)
        elif kind == "fail":
            self.installing = False
            self.status_lbl.config(text="✖ Instalacja nie powiodła się" + (" — stary serwer został nietknięty" if self.new_server else ""), fg=RED)
            if self.has_cancel:
                self.btn_cancel.set_enabled(True)
            self.install_log_add(f"BŁĄD: {payload}")
            self.btn_back.set_enabled(True)
            self.btn_next.set_text("Spróbuj ponownie  ↻")
            self.btn_next.command = lambda: self.show_step(4)
            self.btn_next.set_enabled(True)

    def retry_versions(self):
        self.btn_next.command = self.go_next
        self.load_versions()

    def finish(self):
        self.alive = False
        self.on_done()


# ───────────────────────── Samouczek (pokazywany raz) ─────────────────────────
class Tutorial:
    def __init__(self, app, on_finish):
        self.app = app
        self.root = app.root
        self.on_finish = on_finish
        self.i = 0
        self.net_lbl = None

        win = self.win = tk.Toplevel(self.root)
        win.title("Samouczek")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(self.root)
        w, h = 900, 680
        self.root.update_idletasks()
        x = self.root.winfo_x() + max(0, (self.root.winfo_width() - w) // 2)
        y = self.root.winfo_y() + max(0, (self.root.winfo_height() - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.protocol("WM_DELETE_WINDOW", self.win.destroy)

        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=36, pady=(26, 6))
        self.icon_lbl = tk.Label(head, text="", font=("Segoe UI Emoji", 34), bg=BG, fg=ACCENT_2)
        self.icon_lbl.pack(side="left")
        self.title_lbl = tk.Label(head, text="", font=(FONT, 19, "bold"), bg=BG, fg=TEXT)
        self.title_lbl.pack(side="left", padx=16)

        self.body = tk.Frame(win, bg=BG)
        self.body.pack(fill="both", expand=True, padx=36, pady=(6, 10))

        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", padx=36, pady=(0, 24))
        skip = tk.Label(foot, text="Pomiń samouczek", font=(FONT, 9, "underline"), bg=BG, fg=MUTED, cursor="hand2")
        skip.pack(side="left")
        skip.bind("<Button-1>", lambda e: self.skip())
        self.btn_next = RoundedButton(foot, "Dalej  →", self.next, bg=ACCENT, width=200, height=42, parent_bg=BG)
        self.btn_next.pack(side="right")
        self.btn_back = RoundedButton(foot, "←  Wstecz", self.back, bg=BTN_GREY, width=120, height=42, parent_bg=BG)
        self.btn_back.pack(side="right", padx=10)
        self.dots = tk.Label(foot, text="", font=(FONT, 10), bg=BG, fg=ACCENT_2)
        self.dots.pack(side="right", padx=20)

        self.steps = self.make_steps()
        self.show(0)
        try:
            win.wait_visibility()
            win.grab_set()
        except tk.TclError:
            pass
        win.focus_set()

    # ── treść ──
    def make_steps(self):
        typ_ = server_type()
        fabric = typ_ in ("fabric", "quilt", "forge", "neoforge")
        ver = CONFIG.get("mc_version", "wybranej wersji")
        ram = CONFIG.get("ram", 4)
        port = self.app.server_port()
        return [
            ("👋", "Witaj w Menedżerze Serwera!",
             "Twój serwer Minecraft jest już zainstalowany i gotowy. Ten krótki samouczek (około 2 minut) "
             "pokaże Ci, jak go uruchomić, jak wejść do gry i jak zaprosić znajomych.\n\n"
             "Po lewej stronie okna masz menu z zakładkami:\n"
             "🏠  Pulpit — podgląd serwera na żywo: status, gracze, zasoby i wykres\n"
             "🖧  Flota — wiele serwerów naraz (limit RAM), osobne porty i tunele, masowy start/stop\n"
             "🗂  Serwery — pole w lewym górnym rogu: do 5 osobnych serwerów i szybkie przełączanie\n"
             "🖥  Konsola — start/stop, komendy (Tab je uzupełnia), filtr i wyszukiwarka logów\n"
             "👥  Gracze — lista online, whitelist, OP, bany, czat, cykliczne ogłoszenia, powitanie, zestawy\n"
             "⚡  Szybkie Akcje — dzień/noc, pogoda, trudność i inne komendy jednym kliknięciem\n"
             "💾  Backupy — kopie zapasowe świata (także automatyczne)\n"
             "🧩  Mody — wyszukiwarka modów (Modrinth), dodawanie i wyłączanie (serwer Fabric)\n"
             "📝  Edytor Properties — ustawienia serwera w formularzu\n"
             "🔄  Wersja serwera — zmiana wersji Minecrafta, rozmiary, sprzątanie\n"
             "⚙  Ustawienia — adres dla znajomych, automatyczny restart i zapis\n\n"
             "Samouczek pokazuje się tylko ten jeden raz. Możesz go otworzyć ponownie przyciskiem "
             "❓ w lewym dolnym rogu.", None),
            ("▶", "Uruchom serwer",
             "1.  Wejdź do zakładki 🖥 Konsola Serwera.\n"
             "2.  Kliknij zielony przycisk ▶ Start.\n"
             "3.  Poczekaj, aż plakietka w prawym górnym rogu zmieni się na zielone ONLINE.\n\n"
             "Pierwsze uruchomienie trwa dłużej — serwer generuje świat"
             + (" i pobiera potrzebne pliki modloadera" if fabric else "") + ". Kolejne starty są dużo szybsze.\n\n"
             "■ Stop wyłącza serwer bezpiecznie (z zapisem świata), a ↻ Restart uruchamia go ponownie. "
             f"Ilość RAM ustawiasz przyciskami − / + obok (u Ciebie teraz: {ram} GB).", None),
            ("🎮", "Wejdź na własny serwer",
             f"1.  Uruchom Minecraft w wersji {ver}"
             + (f" z zainstalowanym {type_info()['title']} po stronie klienta (te same mody co na serwerze)" if fabric else "") + ".\n"
             "2.  Wybierz Gra wieloosobowa (Multiplayer) → Dodaj serwer.\n"
             "3.  W polu „Adres serwera” wpisz:  localhost\n"
             "4.  Kliknij Gotowe i dołącz do gry.\n\n"
             "Wersja gry musi być taka sama jak wersja serwera — inaczej Minecraft nie pozwoli Ci wejść.", None),
            ("👑", "Zostań operatorem",
             "Operator (OP) ma pełne uprawnienia administratora. Gdy serwer działa:\n\n"
             "1.  Wejdź do Konsoli Serwera.\n"
             "2.  Wpisz w polu na dole:  op TwójNick  i naciśnij Enter.\n\n"
             "Od tej chwili możesz w grze używać komend (np. /gamemode creative), a w zakładce 👥 Gracze "
             "nadawać OP, wyrzucać (kick) i banować innych jednym kliknięciem.\n\n"
             "Komendy na skróty (czas, pogoda, trudność, zasady gry) znajdziesz w ⚡ Szybkich Akcjach.", None),
            ("🌍", "Zaproś znajomych",
             "Znajomi spoza Twojej sieci łączą się pod Twoim publicznym adresem (wykrytym automatycznie):",
             self.build_share),
            ("🛡", "Bezpieczeństwo i porządek",
             "Zalecamy trzy rzeczy:\n\n"
             "•  Whitelist — w 📝 Edytor Properties włącz „Whitelist”, a graczy dodawaj w 👥 Gracze "
             "(Whitelist +). Wtedy wejdą tylko osoby, które wskażesz.\n\n"
             "•  Backupy — w 💾 Backupy włącz automatyczny backup. Gdy coś się zepsuje, przywrócisz świat "
             "jednym kliknięciem.\n\n"
             "•  Automatyczny restart — w ⚙ Ustawienia włącz restart po awarii i automatyczny zapis świata.\n\n"
             "Uwaga: gdy zamykasz program przy działającym serwerze, zostaniesz zapytany, czy zatrzymać go "
             "z zapisem świata — odpowiedz Tak, żeby nic się nie uszkodziło.", None),
            ("🎉", "Gotowe!",
             "To wszystko! Teraz możesz uruchomić serwer i grać.\n\n"
             "Przydatne:\n"
             "•  Wersję Minecrafta zmienisz w zakładce 🔄 Wersja serwera (stary serwer usunie się sam).\n"
             "•  Ten samouczek otworzysz ponownie przyciskiem ❓ Samouczek w lewym dolnym rogu.\n"
             "•  Kreator instalacji i samouczek nie pokażą się już przy kolejnych uruchomieniach programu.\n\n"
             "Miłej gry! ⛏", None),
        ]

    def build_share(self, frame):
        port = self.app.server_port()
        card = Card(frame)
        card.pack(fill="x", pady=(10, 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=18, pady=16)
        row = tk.Frame(inner, bg=CARD)
        row.pack(anchor="w")
        lbl = tk.Label(row, text="…", font=("Consolas", 14, "bold"), bg=INPUT, fg=ACCENT_2, padx=16, pady=8)
        lbl.pack(side="left")
        self.app.register_addr_label(lbl)
        copy = RoundedButton(row, "📋  Kopiuj", None, bg=ACCENT, width=120, height=40, parent_bg=CARD)
        copy.command = lambda: self.app.copy_address(copy)
        copy.pack(side="left", padx=10)
        RoundedButton(row, "↻", self.app.refresh_info, bg=BTN_GREY, width=44, height=40,
                      parent_bg=CARD).pack(side="left")

        brow = tk.Frame(inner, bg=CARD)
        brow.pack(anchor="w", pady=(14, 0))
        RoundedButton(brow, "🔓  Otwórz port automatycznie (UPnP)",
                      lambda: self.app.open_port_upnp(self.set_net), bg=GREEN, width=300, height=40,
                      parent_bg=CARD).pack(side="left")
        RoundedButton(brow, "🛡  Dodaj wyjątek w zaporze", lambda: self.app.open_firewall(self.set_net),
                      bg="#0ea5e9", width=240, height=40, parent_bg=CARD).pack(side="left", padx=10)
        self.net_lbl = tk.Label(inner, text="", font=(FONT, 9, "bold"), bg=CARD, fg=MUTED, wraplength=760,
                                justify="left")
        self.net_lbl.pack(anchor="w", pady=(10, 0))

        tk.Label(frame, text=f"Żeby to działało, router musi przekierować port {port} (TCP) na ten komputer, "
                             "a zapora Windows musi go przepuszczać — pomogą dwa przyciski powyżej. "
                             f"Jeśli UPnP się nie uda, wejdź do panelu routera (zwykle 192.168.0.1 lub 192.168.1.1) "
                             f"i ustaw przekierowanie portu TCP {port} na adres IP tego komputera. "
                             "Gdy nic nie pomaga, operator internetu może blokować połączenia przychodzące — "
                             "wtedy użyj np. Radmin VPN albo Playit.gg. Adres może się zmienić po restarcie routera — w Ustawieniach możesz włączyć automatyczne otwieranie portu po każdej zmianie adresu IP.",
                 font=(FONT, 9), bg=BG, fg=MUTED, wraplength=800, justify="left").pack(anchor="w", pady=(14, 0))

    def set_net(self, ok, msg):
        if self.net_lbl is not None:
            try:
                self.net_lbl.config(text=("✔ " if ok else "✖ ") + msg, fg="#4ade80" if ok else "#f87171")
            except tk.TclError:
                pass

    # ── nawigacja ──
    def show(self, i):
        self.i = i
        icon, title, text, builder = self.steps[i]
        self.icon_lbl.config(text=icon)
        self.title_lbl.config(text=title)
        for w in self.body.winfo_children():
            w.destroy()
        self.net_lbl = None
        tk.Label(self.body, text=text, font=(FONT, 10), bg=BG, fg=TEXT, wraplength=820,
                 justify="left", anchor="w").pack(anchor="w")
        if builder:
            builder(self.body)
        n = len(self.steps)
        self.dots.config(text="  ".join("●" if j == i else "○" for j in range(n)))
        self.btn_back.set_enabled(i > 0)
        last = i == n - 1
        self.btn_next.set_text("✔  Zakończ samouczek" if last else "Dalej  →")

    def next(self):
        if self.i >= len(self.steps) - 1:
            self.finish()
        else:
            self.show(self.i + 1)

    def back(self):
        if self.i > 0:
            self.show(self.i - 1)

    def skip(self):
        if messagebox.askyesno("Pomiń samouczek",
                               "Pominąć samouczek? Nie pokaże się już ponownie "
                               "(otworzysz go przyciskiem ❓ w lewym dolnym rogu).", parent=self.win):
            self.finish()

    def finish(self):
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()
        self.on_finish()


# ───────────────────────── Zmiana wersji serwera ─────────────────────────
class VersionChanger:
    def __init__(self, app):
        self.app = app
        self.q = queue.Queue()
        self.alive = True
        self.busy = False
        self.versions = None
        self.version_map = {}
        self.type_versions = {}
        self._fetching = set()
        self.snap = None
        self.keep_world = True
        self.update_content = True
        self.v_type = tk.StringVar(value=CONFIG.get("server_type", "vanilla"))
        self.v_version = tk.StringVar()

        win = self.win = tk.Toplevel(app.root)
        win.title("Zmień wersję serwera")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(app.root)
        w, h = 820, 930
        app.root.update_idletasks()
        x = app.root.winfo_x() + max(0, (app.root.winfo_width() - w) // 2)
        y = app.root.winfo_y() + max(0, (app.root.winfo_height() - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.protocol("WM_DELETE_WINDOW", self.close)

        tk.Label(win, text="🔄  Zmień wersję serwera", font=(FONT, 18, "bold"), bg=BG, fg=TEXT).pack(
            anchor="w", padx=32, pady=(24, 2))
        cur_type = type_info()["title"]
        tk.Label(win, text=f"Obecnie zainstalowane: {cur_type}  •  Minecraft {CONFIG.get('mc_version') or 'nieznana'}",
                 font=(FONT, 10), bg=BG, fg=MUTED).pack(anchor="w", padx=32)

        # typ serwera
        c1 = Card(win)
        c1.pack(fill="x", padx=32, pady=(16, 0))
        i1 = tk.Frame(c1, bg=CARD)
        i1.pack(fill="x", padx=20, pady=16)
        tk.Label(i1, text="Typ serwera", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        grid = tk.Frame(i1, bg=CARD)
        grid.pack(anchor="w", pady=(8, 0))
        self.btn_type = {}
        for i, key in enumerate(TYPE_ORDER):
            info = SERVER_TYPES[key]
            b = RoundedButton(grid, f"{info['icon']}  {info['title']}", lambda k=key: self.pick_type(k),
                              bg=BTN_GREY, width=172, height=38, parent_bg=CARD, font=(FONT, 9, "bold"))
            b.grid(row=i // 4, column=i % 4, padx=(0, 8), pady=(0, 8))
            self.btn_type[key] = b
        self.type_note = tk.Label(i1, text="", font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=720, justify="left")
        self.type_note.pack(anchor="w")

        # wersja
        c2 = Card(win)
        c2.pack(fill="x", padx=32, pady=(12, 0))
        i2 = tk.Frame(c2, bg=CARD)
        i2.pack(fill="x", padx=20, pady=16)
        tk.Label(i2, text="Nowa wersja Minecrafta", font=(FONT, 10, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        self.cmb = ttk.Combobox(i2, textvariable=self.v_version, state="readonly", style="Dark.TCombobox",
                                font=(FONT, 11), width=46)
        self.cmb.pack(anchor="w", pady=(6, 10), fill="x")
        srow, self.snap = app.switch_row(i2, "Pokaż wersje testowe (snapshoty)", "", False,
                                         lambda v: self.refresh_list())
        srow.pack(anchor="w")
        self.ver_status = tk.Label(i2, text="⏳ Pobieranie listy wersji…", font=(FONT, 9), bg=CARD, fg=AMBER,
                                   wraplength=700, justify="left")
        self.ver_status.pack(anchor="w", pady=(10, 0))

        # opcje
        c3 = Card(win)
        c3.pack(fill="x", padx=32, pady=(12, 0))
        i3 = tk.Frame(c3, bg=CARD)
        i3.pack(fill="x", padx=20, pady=16)
        r3, _ = app.switch_row(i3, "Zachowaj mój świat (zalecane)",
                               "Świat, ustawienia, listy graczy (whitelist/OP/bany) i backupy zostaną przeniesione "
                               "do nowego serwera. Przed zmianą powstanie kopia zapasowa świata.",
                               True, lambda v: setattr(self, "keep_world", v))
        r3.pack(anchor="w")
        r3b, _ = app.switch_row(i3, "Zaktualizuj mody i pluginy do nowej wersji (zalecane)",
                                "Do każdego moda/pluginu dobiorę zgodną wersję z Modrinth (także dla innego loadera, "
                                "np. Fabric → NeoForge) i pobiorę wszystko, czego te dodatki potrzebują.",
                                True, lambda v: setattr(self, "update_content", v))
        r3b.pack(anchor="w", pady=(10, 0))
        tk.Label(i3, text="Po utworzeniu nowego serwera stary zostanie automatycznie usunięty. Kopie starych modów "
                          "zostaną w folderze „…_poprzednie”, a nowe wersje trafią do serwera.",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=700, justify="left").pack(anchor="w", pady=(12, 0))

        # postęp
        self.status_lbl = tk.Label(win, text="", font=(FONT, 10, "bold"), bg=BG, fg=MUTED, wraplength=720,
                                   justify="left")
        self.status_lbl.pack(anchor="w", padx=32, pady=(16, 4))
        self.progress = ttk.Progressbar(win, style="Wiz.Horizontal.TProgressbar", maximum=100)
        self.progress.pack(fill="x", padx=32)

        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", padx=32, pady=(18, 0))
        self.btn_cancel = RoundedButton(foot, "Anuluj", self.close, bg=BTN_GREY, width=120, height=42, parent_bg=BG)
        self.btn_cancel.pack(side="left")
        self.btn_go = RoundedButton(foot, "Zmień wersję  ➤", self.start, bg=ACCENT, width=220, height=42,
                                    parent_bg=BG)
        self.btn_go.pack(side="right")

        self.pick_type(self.v_type.get(), refresh=False)
        threading.Thread(target=self._load, daemon=True).start()
        win.after(100, self.poll)
        try:
            win.wait_visibility()
            win.grab_set()
        except tk.TclError:
            pass
        win.focus_set()

    def _load(self):
        try:
            self.q.put(("versions", fetch_version_lists()))
        except Exception as e:
            self.q.put(("versions_err", str(e)))

    def _fetch_type(self, typ):
        if typ in self._fetching:
            return
        self._fetching.add(typ)

        def work():
            try:
                self.q.put(("type_versions", (typ, fetch_type_versions(typ, self.versions))))
            except Exception as e:
                self.q.put(("type_err", (typ, str(e))))

        threading.Thread(target=work, daemon=True).start()

    def pick_type(self, key, refresh=True):
        self.v_type.set(key)
        for k, b in self.btn_type.items():
            b.base = ACCENT if k == key else BTN_GREY
            b._apply_state()
        self.type_note.config(text=SERVER_TYPES[key]["note"])
        if refresh:
            self.refresh_list()

    def refresh_list(self):
        if not self.versions:
            return
        typ = self.v_type.get()
        items = self.type_versions.get(typ)
        if items is None:
            self.cmb["values"] = []
            self.v_version.set("")
            self.ver_status.config(text=f"⏳ Pobieranie listy wersji ({SERVER_TYPES[typ]['title']})…", fg=AMBER)
            self._fetch_type(typ)
            return
        labels = build_version_labels(items, self.snap.value if self.snap else False, CONFIG.get("mc_version"))
        previous = self.version_map.get(self.v_version.get())
        self.version_map = {lab: vid for lab, vid in labels}
        values = [lab for lab, _ in labels]
        self.cmb["values"] = values
        if not values:
            self.v_version.set("")
            self.ver_status.config(text="Brak dostępnych wersji tego typu. Wybierz inny typ serwera.", fg=RED)
            return
        self.v_version.set(next((lab for lab, vid in labels if vid == previous), values[0]))
        self.ver_status.config(text=f"Dostępnych wersji: {len(values)}.", fg=MUTED)

    def poll(self):
        if not self.alive:
            return
        try:
            while True:
                kind, payload = self.q.get_nowait()
                try:
                    self.handle(kind, payload)
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        self.win.after(100, self.poll)

    def handle(self, kind, payload):
        if kind == "versions":
            self.versions = payload
            self.refresh_list()
        elif kind == "type_versions":
            typ, items = payload
            self._fetching.discard(typ)
            self.type_versions[typ] = items
            if typ == self.v_type.get():
                self.refresh_list()
        elif kind == "type_err":
            typ, err = payload
            self._fetching.discard(typ)
            if typ == self.v_type.get():
                self.ver_status.config(text=f"✖ Nie udało się pobrać wersji ({err}). Wybierz inny typ serwera.", fg=RED)
        elif kind == "versions_err":
            self.ver_status.config(text=f"✖ Nie udało się pobrać listy wersji ({payload}). Sprawdź internet.", fg=RED)
        elif kind == "progress":
            frac, msg = payload
            self.progress["value"] = frac * 100
            self.status_lbl.config(text=msg, fg=TEXT)
        elif kind == "log":
            self.app.log(f"[Zmiana wersji] {payload}\n", "system")
        elif kind == "done":
            payload.pop("note", None)
            extra = format_content_report(payload.pop("content_report", None))
            CONFIG.update(payload)
            save_config()
            apply_paths()
            self.busy = False
            self.progress["value"] = 100
            messagebox.showinfo("Gotowe",
                                f"Serwer został zmieniony na Minecraft {payload['mc_version']} "
                                f"({SERVER_TYPES.get(payload['server_type'], {}).get('title', '')}).\n"
                                "Stary serwer został usunięty. Możesz go teraz uruchomić." + extra, parent=self.win)
            self.close()
            if self.app.reload_ui:
                self.app.reload_ui()
        elif kind == "fail":
            self.busy = False
            self.status_lbl.config(text="✖ Zmiana wersji nie powiodła się", fg=RED)
            self.btn_go.set_enabled(True)
            self.btn_cancel.set_enabled(True)
            messagebox.showerror("Błąd", f"Nie udało się zmienić wersji:\n{payload}", parent=self.win)

    def start(self):
        if self.busy:
            return
        if self.app.is_running():
            messagebox.showwarning("Uwaga", "Zatrzymaj serwer przed zmianą wersji.", parent=self.win)
            return
        vid = self.version_map.get(self.v_version.get())
        if not vid:
            messagebox.showinfo("Wersja", "Poczekaj na listę wersji i wybierz jedną z nich.", parent=self.win)
            return
        typ = self.v_type.get()
        cur = CONFIG.get("mc_version")
        if vid == cur and typ == CONFIG.get("server_type"):
            messagebox.showinfo("Ta sama wersja", "Ta wersja jest już zainstalowana.", parent=self.win)
            return
        msg = (f"Zmienić serwer na: {SERVER_TYPES[typ]['title']} {vid}?\n\n"
               "• Nowy serwer zostanie utworzony, a stary automatycznie usunięty.\n")
        if self.keep_world:
            msg += "• Świat, ustawienia i backupy zostaną przeniesione (z kopią zapasową świata przed zmianą)."
        else:
            msg += "• ŚWIAT ZOSTANIE USUNIĘTY razem ze starym serwerem — powstanie nowy, pusty świat."
        a, b = version_key(vid), version_key(cur)
        if self.keep_world and a and b and a < b:
            msg += ("\n\n⚠ Wybrana wersja jest STARSZA niż obecna. Świat zapisany w nowszej wersji może nie "
                    "otworzyć się w starszej. W razie problemów użyj kopii z folderu backups.")
        old_t = CONFIG.get("server_type", "vanilla")
        if typ != old_t:
            msg += (f"\n\n• Zmieniasz rodzaj serwera: {SERVER_TYPES[old_t]['title']} → {SERVER_TYPES[typ]['title']}. "
                    "Serwer sam dostosuje strukturę świata, a kopia zapasowa powstanie przed zmianą.")
            if not (content_kind() == "plugins" and SERVER_TYPES[typ]["kind"] == "plugins"):
                msg += ("\n• Dotychczasowe mody/pluginy trafią do folderu „…_poprzednie” — nowy rodzaj serwera "
                        "ich nie wczyta (nowe znajdziesz w wyszukiwarce modów).")
        if not messagebox.askyesno("Zmiana wersji", msg, parent=self.win, icon="warning"):
            return

        self.busy = True
        self.btn_go.set_enabled(False)
        self.btn_cancel.set_enabled(False)
        self.progress["value"] = 0
        self.status_lbl.config(text="Start…", fg=TEXT)
        cfg = {"type": typ, "version": vid, "keep_world": self.keep_world, "update_content": self.update_content,
               "ram": self.app._int(self.app.ram_var, 4)}

        def work():
            try:
                res = switch_server_version(cfg, lambda f, m: self.q.put(("progress", (f, m))),
                                            lambda t: self.q.put(("log", t)))
                self.q.put(("done", res))
            except Exception as e:
                self.q.put(("fail", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def close(self):
        if self.busy:
            messagebox.showinfo("Trwa zmiana wersji", "Poczekaj, aż zmiana wersji się zakończy.", parent=self.win)
            return
        self.alive = False
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        self.win.destroy()


# ───────────────────────── Wyszukiwarka modów (Modrinth) ─────────────────────────
class ModBrowser:
    def __init__(self, app, mc_version):
        self.app = app
        self.ver = mc_version
        self.q = queue.Queue()
        self.alive = True
        self.busy = False
        self.source = "modrinth"

        win = self.win = tk.Toplevel(app.root)
        win.title("Wyszukiwarka modów")
        win.configure(bg=BG)
        win.transient(app.root)
        w, h = 940, 680
        app.root.update_idletasks()
        x = app.root.winfo_x() + max(0, (app.root.winfo_width() - w) // 2)
        y = app.root.winfo_y() + max(0, (app.root.winfo_height() - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.minsize(820, 560)
        win.protocol("WM_DELETE_WINDOW", self.close)

        tk.Label(win, text=f"🔎  Wyszukiwarka: {content_title().lower()}", font=(FONT, 18, "bold"), bg=BG, fg=TEXT).pack(
            anchor="w", padx=28, pady=(22, 2))
        tk.Label(win, text=f"Serwer {type_info()['title']}  •  Minecraft {mc_version}  •  źródło: Modrinth. "
                           "Pokazuję tylko dodatki zgodne z Twoją wersją; wymagane zależności pobiorą się same.",
                 font=(FONT, 9), bg=BG, fg=MUTED, wraplength=860, justify="left").pack(anchor="w", padx=28)

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=28, pady=(14, 8))
        wrap, self.entry = make_entry(row, 34)
        wrap.pack(side="left", padx=(0, 10))
        self.entry.bind("<Return>", lambda e: self.search())
        RoundedButton(row, "🔍  Szukaj", self.search, bg=ACCENT, width=110, height=38, parent_bg=BG).pack(side="left")
        self.src_btns = {}
        for key, label in (("modrinth", "Modrinth"), ("curseforge", "CurseForge")):
            b = RoundedButton(row, label, lambda k=key: self.set_source(k),
                              bg=ACCENT if key == "modrinth" else BTN_GREY, width=104, height=38, parent_bg=BG)
            b.pack(side="left", padx=(8, 0))
            self.src_btns[key] = b
        if server_type() in ("fabric", "quilt"):
            RoundedButton(row, "⭐  Zainstaluj Fabric API", self.install_fabric_api, bg="#0ea5e9", width=210,
                          height=38, parent_bg=BG).pack(side="right")

        box = tk.Frame(win, bg=BG)
        box.pack(fill="both", expand=True, padx=28)
        wrap2, self.tree = self.app.make_tree(box, [
            ("name", "Plugin" if content_kind() == "plugins" else "Mod", 230, "w"), ("author", "Autor", 130, "w"),
            ("dl", "Pobrania", 90, "w"), ("desc", "Opis", 420, "w")])
        wrap2.pack(fill="both", expand=True)

        self.status = tk.Label(win, text="⏳ Wczytuję popularne pozycje…", font=(FONT, 10, "bold"), bg=BG, fg=AMBER,
                               wraplength=860, justify="left")
        self.status.pack(anchor="w", padx=28, pady=(10, 0))
        foot = tk.Frame(win, bg=BG)
        foot.pack(fill="x", padx=28, pady=(10, 22))
        RoundedButton(foot, "Zamknij", self.close, bg=BTN_GREY, width=110, height=42, parent_bg=BG).pack(side="left")
        self.btn_install = RoundedButton(foot, "⬇  Zainstaluj zaznaczony mod", self.install_selected, bg=GREEN,
                                         width=260, height=42, parent_bg=BG)
        self.btn_install.pack(side="right")

        win.after(100, self.poll)
        self.search()

    def set_source(self, key):
        if key == "curseforge" and not cf_enabled():
            self.status.config(text="CurseForge wymaga własnego, darmowego klucza API — wpisz go w Ustawieniach "
                                    "(karta „CurseForge”).", fg=AMBER)
            return
        self.source = key
        for k, b in self.src_btns.items():
            b.base = ACCENT if k == key else BTN_GREY
            b._apply_state()
        self.search()

    def search(self):
        query = self.entry.get().strip()
        self.status.config(text="⏳ Szukam…", fg=AMBER)

        def work():
            try:
                self.q.put(("hits", curseforge_search(query, self.ver) if self.source == "curseforge"
                            else modrinth_search(query, self.ver)))
            except Exception as e:
                self.q.put(("err", f"Nie udało się wyszukać modów: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def selected_project(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def install_selected(self):
        pid = self.selected_project()
        if not pid:
            messagebox.showinfo("Mody", "Zaznacz mod na liście.", parent=self.win)
            return
        self.install(pid)

    def install_fabric_api(self):
        self.install("fabric-api")

    def install(self, project):
        if self.busy:
            return
        self.busy = True
        self.btn_install.set_enabled(False)
        self.status.config(text="⏳ Pobieranie moda i zależności…", fg=AMBER)

        def work():
            try:
                done = install_modrinth_project(project, self.ver, lambda t: self.q.put(("log", t)))
                self.q.put(("installed", done))
            except Exception as e:
                self.q.put(("err", f"Instalacja nie powiodła się: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if not self.alive:
            return
        try:
            while True:
                kind, payload = self.q.get_nowait()
                try:
                    self.handle(kind, payload)
                except tk.TclError:
                    pass
        except queue.Empty:
            pass
        self.win.after(100, self.poll)

    def handle(self, kind, payload):
        if kind == "hits":
            for i in self.tree.get_children():
                self.tree.delete(i)
            for h in payload:
                desc = (h.get("description") or "").replace("\n", " ")
                self.tree.insert("", "end", iid=h.get("slug") or h.get("project_id"),
                                 values=(h.get("title", "?"), h.get("author", "?"), fmt_num(h.get("downloads")), desc))
            self.status.config(text=(f"Znaleziono: {len(payload)}. Zaznacz jeden i kliknij „Zainstaluj”."
                                     if payload else "Brak wyników dla tej wersji Minecrafta."), fg=MUTED)
        elif kind == "log":
            self.app.log(f"[Mody] {payload}\n", "system")
        elif kind == "installed":
            self.busy = False
            self.btn_install.set_enabled(True)
            self.app.refresh_mods()
            if payload:
                self.status.config(text="✔ Zainstalowano: " + ", ".join(payload) +
                                        ". Zrestartuj serwer, aby wczytać zmiany.", fg="#4ade80")
                self.app.add_event(f"🧩 Zainstalowano mody: {len(payload)}", "ok")
            else:
                self.status.config(text="✔ Wszystko już było zainstalowane.", fg="#4ade80")
        elif kind == "err":
            self.busy = False
            self.btn_install.set_enabled(True)
            self.status.config(text="✖ " + payload, fg=RED)

    def close(self):
        self.alive = False
        self.win.destroy()


class TunnelDialog:
    """Tunel bore dla WYBRANEGO serwera: każdy serwer dostaje własny adres bore.pub:PORT."""

    def __init__(self, app, reason=None):
        self.app = app
        self.alive = True
        self.downloading = False
        self.dl_text = ""
        self.err = None
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=ACCENT_2)
        card.place(relx=0.5, rely=0.5, anchor="center", width=800)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=20)
        tk.Label(inner, text=f"🌐  Tunel dla serwera „{app.rt.display_name()}”", font=(FONT, 15, "bold"), bg=CARD,
                 fg=TEXT, wraplength=740, justify="left").pack(anchor="w")
        if reason:
            tk.Label(inner, text=f"Router nie obsługuje UPnP albo odrzucił prośbę ({reason[:140]}). Użyj tunelu.",
                     font=(FONT, 10, "bold"), bg=CARD, fg=AMBER, wraplength=740, justify="left").pack(anchor="w", pady=(6, 0))
        tk.Label(inner, text="Każdy serwer ma własny tunel i własny adres bore.pub:PORT (osobny port na przekaźniku), "
                             "więc znajomi wchodzą na właściwy serwer. Uwaga: to osobne PORTY pod jednym adresem "
                             "bore.pub — prawdziwie osobne adresy IP wymagałyby osobnych łączy internetowych. Tunel "
                             "korzysta z darmowego przekaźnika bore.pub (bez gwarancji dostępności); adres zmienia się "
                             "przy każdym uruchomieniu tunelu.", font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=740,
                 justify="left").pack(anchor="w", pady=(6, 10))

        def step(title):
            fr = tk.Frame(inner, bg=INPUT, highlightthickness=1, highlightbackground=BORDER)
            fr.pack(fill="x", pady=4)
            top = tk.Frame(fr, bg=INPUT)
            top.pack(fill="x", padx=14, pady=(8, 0))
            tk.Label(top, text=title, font=(FONT, 10, "bold"), bg=INPUT, fg=TEXT).pack(side="left")
            st = tk.Label(top, text="", font=(FONT, 9, "bold"), bg=INPUT, fg=MUTED)
            st.pack(side="right")
            body = tk.Frame(fr, bg=INPUT)
            body.pack(fill="x", padx=14, pady=(6, 10))
            return st, body

        def btn(parent, text, cmd, color=BTN_GREY, width=170):
            b = RoundedButton(parent, text, cmd, bg=color, width=width, height=34, radius=8, parent_bg=INPUT,
                              font=(FONT, 9, "bold"))
            b.pack(side="left", padx=(0, 8))
            return b

        self.s1, b1 = step("1.  Instalacja narzędzia bore (mały program, bez konta)")
        self.b_install = btn(b1, "⬇  Zainstaluj automatycznie", self.install, GREEN, 230)
        self.b_pick = btn(b1, "📁  Wskaż plik…", self.pick)
        self.s2, b2 = step("2.  Tunel tego serwera")
        self.b_start = btn(b2, "▶  Uruchom tunel", self.start_tunnel, GREEN, 170)
        self.b_stop = btn(b2, "⏹  Zatrzymaj", self.stop_tunnel, "#b91c1c", 130)
        self.b_all = btn(b2, "🌐  Tunele wszystkich działających", self.all_tunnels, ACCENT, 270)
        self.addr = tk.Label(b2.master, text="", font=("Consolas", 13, "bold"), bg=INPUT, fg=ACCENT_2)
        self.addr.pack(anchor="w", padx=14, pady=(0, 4))
        row = tk.Frame(b2.master, bg=INPUT)
        row.pack(fill="x", padx=14, pady=(0, 8))
        self.b_copy = btn(row, "📋  Kopiuj adres", self.copy, ACCENT, 170)
        foot = tk.Frame(inner, bg=CARD)
        foot.pack(fill="x", pady=(10, 0))
        sw, _ = app.switch_row(foot, "Uruchamiaj tunel automatycznie razem z tym serwerem", "",
                               bool(CONFIG.get("tunnel_enabled")), self.set_auto)
        sw.pack(side="left")
        RoundedButton(foot, "Zamknij", self.close, bg=BTN_GREY, width=130, height=40, parent_bg=CARD).pack(side="right")
        self.refresh()

    def set_auto(self, value):
        CONFIG["tunnel_enabled"] = bool(value)
        save_config()

    def install(self):
        if self.downloading:
            return
        self.downloading, self.err, self.dl_text = True, None, "pobieranie…"

        def prog(done, total):
            self.dl_text = (f"pobieranie {done / 1048576:.1f} / {total / 1048576:.1f} MB" if total
                            else f"pobieranie {done / 1048576:.1f} MB")

        def work():
            try:
                bore_install(prog)
            except Exception as e:
                self.err = str(e)
            self.downloading = False
            self.dl_text = ""

        threading.Thread(target=work, daemon=True).start()

    def pick(self):
        path = filedialog.askopenfilename(title="Wskaż plik bore", filetypes=[("Program", "*.exe"), ("Wszystkie pliki", "*.*")])
        if path:
            CONFIG["bore_exe"] = path
            save_config()

    def start_tunnel(self):
        try:
            self.app.rt.bore.start(self.app.server_port())
            self.app.rt.tunnel_on = True
            self.err = None
        except Exception as e:
            self.err = str(e)

    def stop_tunnel(self):
        self.app.rt.bore.stop()
        self.app.rt.tunnel_on = False
        self.app.update_addr_labels()

    def all_tunnels(self):
        for rt in running_runtimes():
            p = profile_by_id(rt.id)
            if p and not rt.bore.running():
                try:
                    rt.bore.start(rt.port)
                    rt.tunnel_on = True
                except Exception as e:
                    self.err = str(e)

    def copy(self):
        a = self.app.rt.bore.address
        if a:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(a)

    def close(self):
        self.alive = False
        self.app.playit_dialog = None
        try:
            self.back.destroy()
        except tk.TclError:
            pass

    def refresh(self):
        if not self.alive:
            return
        try:
            rt = self.app.rt
            exe, running = bore_exe_path(), rt.bore.running()
            self.s1.config(text=("✔ zainstalowany" if exe else (f"⏳ {self.dl_text}" if self.downloading else "○ nie zainstalowany")),
                           fg="#4ade80" if exe else (AMBER if self.downloading else MUTED))
            if self.err:
                self.s1.config(text="✖ " + self.err[:90], fg=RED)
            self.b_install.set_enabled(not exe and not self.downloading)
            self.b_start.set_enabled(bool(exe) and not running)
            self.b_stop.set_enabled(running)
            self.b_all.set_enabled(bool(exe))
            self.b_copy.set_enabled(bool(rt.bore.address))
            self.s2.config(text=("✔ tunel działa" if rt.bore.address else ("⏳ łączę z bore.pub…" if running else "○ tunel nie działa")),
                           fg="#4ade80" if rt.bore.address else (AMBER if running else MUTED))
            self.addr.config(text=(f"Adres dla znajomych:  {rt.bore.address}" if rt.bore.address else ""))
        except tk.TclError:
            return
        self.app.root.after(800, self.refresh)


class RenameDialog:
    """Zmiana nazwy serwera (okno na środku aplikacji)."""

    def __init__(self, app, current, on_ok):
        self.app, self.on_ok = app, on_ok
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=ACCENT_2)
        card.place(relx=0.5, rely=0.5, anchor="center", width=520)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=22)
        tk.Label(inner, text="✏  Zmień nazwę serwera", font=(FONT, 14, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        w, self.entry = make_entry(inner, 30)
        w.pack(fill="x", pady=(12, 0))
        self.entry.insert(0, current)
        self.entry.bind("<Return>", lambda e: self.save())
        self.err = tk.Label(inner, text="", font=(FONT, 9, "bold"), bg=CARD, fg=RED, wraplength=460, justify="left")
        self.err.pack(anchor="w", pady=(6, 0))
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x", pady=(14, 0))
        RoundedButton(row, "💾  Zapisz", self.save, bg=GREEN, width=140, height=42, parent_bg=CARD).pack(side="left")
        RoundedButton(row, "Anuluj", self.close, bg=BTN_GREY, width=120, height=42, parent_bg=CARD).pack(side="left", padx=10)

    def save(self):
        err = self.on_ok(self.entry.get())
        if err:
            self.err.config(text=err)
        else:
            self.close()

    def close(self):
        try:
            self.back.destroy()
        except tk.TclError:
            pass


class DeleteServerDialog:
    """Usuwanie serwera: tylko z listy albo razem z plikami (drugie wymaga ponownego kliknięcia)."""

    def __init__(self, app, profile, on_done):
        self.app, self.profile, self.on_done = app, profile, on_done
        self.armed = False
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=RED)
        card.place(relx=0.5, rely=0.5, anchor="center", width=700)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=22)
        tk.Label(inner, text=f"🗑  Usunąć serwer „{profile.get('name', '?')}”?", font=(FONT, 14, "bold"), bg=CARD,
                 fg=TEXT, wraplength=640, justify="left").pack(anchor="w")
        tk.Label(inner, text=f"Folder:\n{profile.get('server_dir', '')}", font=("Consolas", 9), bg=CARD, fg=AMBER,
                 justify="left", wraplength=640).pack(anchor="w", pady=(10, 2))
        self.size_lbl = tk.Label(inner, text="Liczę rozmiar…", font=(FONT, 9), bg=CARD, fg=MUTED)
        self.size_lbl.pack(anchor="w")
        tk.Label(inner, text="„Usuń tylko z listy” zostawia pliki na dysku (możesz je później dodać ręcznie). "
                             "„Usuń razem z plikami” kasuje świat, mody, pluginy i backupy tego serwera bezpowrotnie. Przy włączonej synchronizacji serwer "
                             "zniknie też z komputera synchronizacji — w obu przypadkach.",
                 font=(FONT, 10), bg=CARD, fg=TEXT, wraplength=640, justify="left").pack(anchor="w", pady=(10, 14))
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x")
        RoundedButton(row, "Usuń tylko z listy", self.unlist, bg=AMBER, fg="#1a1204", width=190, height=44,
                      parent_bg=CARD).pack(side="left")
        self.btn_wipe = RoundedButton(row, "🗑  Usuń razem z plikami", self.wipe, bg=RED, width=300, height=44,
                                      parent_bg=CARD)
        self.btn_wipe.pack(side="left", padx=10)
        RoundedButton(row, "Anuluj", self.close, bg=BTN_GREY, width=110, height=44, parent_bg=CARD).pack(side="left")
        path = profile.get("server_dir", "")

        def work():
            size = folder_size(path) if path and os.path.isdir(path) else 0
            app.msg_queue.put(("call", lambda: self._set_size(size)))

        threading.Thread(target=work, daemon=True).start()

    def _set_size(self, size):
        try:
            self.size_lbl.config(text=f"Rozmiar plików: {fmt_size(size)}")
        except tk.TclError:
            pass

    def unlist(self):
        self._run(False)

    def wipe(self):
        if not self.armed:
            self.armed = True
            self.btn_wipe.set_text("⚠  Kliknij ponownie — usunie bezpowrotnie")
            self.app.root.after(5000, self._disarm)
            return
        self._run(True)

    def _disarm(self):
        self.armed = False
        try:
            self.btn_wipe.set_text("🗑  Usuń razem z plikami")
        except tk.TclError:
            pass

    def _run(self, wipe):
        ok, msg = self.app.delete_server(self.profile["id"], wipe)
        self.close()
        (messagebox.showinfo if ok else messagebox.showwarning)("Usuwanie serwera", msg)
        self.on_done()

    def close(self):
        try:
            self.back.destroy()
        except tk.TclError:
            pass


class ServersDialog:
    """Lista serwerów: podgląd stanu każdego, start/stop, przełączanie, nazwa, klon, import, usuwanie."""

    def __init__(self, app):
        self.app = app
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=ACCENT_2)
        card.place(relx=0.5, rely=0.5, anchor="center", width=900)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=20)
        tk.Label(inner, text=f"🗂  Twoje serwery (maks. {MAX_SERVERS})", font=(FONT, 15, "bold"), bg=CARD,
                 fg=TEXT).pack(anchor="w")
        tk.Label(inner, text="Serwery mogą działać jednocześnie, dopóki starcza pamięci RAM (limit pokazuje zakładka "
                             "Flota). Każdy ma własny folder, świat, mody lub pluginy, port i ustawienia.",
                 font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=840, justify="left").pack(anchor="w", pady=(4, 10))
        self.list_frame = tk.Frame(inner, bg=CARD)
        self.list_frame.pack(fill="x")
        self.foot = tk.Frame(inner, bg=CARD)
        self.foot.pack(fill="x", pady=(12, 0))
        self.btn_add = RoundedButton(self.foot, "➕  Dodaj serwer", self.add, bg=GREEN, width=170, height=42, parent_bg=CARD)
        self.btn_add.pack(side="left")
        self.btn_import = RoundedButton(self.foot, "📥  Importuj folder…", self.import_folder, bg=VIOLET, width=190,
                                        height=42, parent_bg=CARD)
        self.btn_import.pack(side="left", padx=8)
        self.note = tk.Label(self.foot, text="", font=(FONT, 9, "bold"), bg=CARD, fg=AMBER)
        self.note.pack(side="left", padx=8)
        RoundedButton(self.foot, "Zamknij", self.close, bg=BTN_GREY, width=130, height=42, parent_bg=CARD).pack(side="right")
        self.rebuild()

    def rebuild(self):
        try:
            for w in self.list_frame.winfo_children():
                w.destroy()
            profiles = CONFIG.get("servers", [])
            for p in profiles:
                sid = p["id"]
                active = sid == CONFIG.get("active_server")
                rt = RUNTIMES.get(sid)
                running = bool(rt and rt.running())
                row = tk.Frame(self.list_frame, bg=INPUT, highlightthickness=2,
                               highlightbackground=ACCENT_2 if active else BORDER)
                row.pack(fill="x", pady=4)
                left = tk.Frame(row, bg=INPUT)
                left.pack(side="left", fill="x", expand=True, padx=14, pady=8)
                head = tk.Frame(left, bg=INPUT)
                head.pack(anchor="w")
                tk.Label(head, text=p.get("name", "?"), font=(FONT, 12, "bold"), bg=INPUT, fg=TEXT).pack(side="left")
                tk.Label(head, text=("   ● działa" if running else "   ○ zatrzymany") + ("   • otwarty" if active else ""),
                         font=(FONT, 9, "bold"), bg=INPUT, fg="#4ade80" if running else MUTED).pack(side="left")
                kind = SERVER_TYPES.get(p.get("server_type"), {}).get("title", "?")
                tk.Label(left, text=f"{kind}  •  Minecraft {p.get('mc_version') or '?'}  •  port {profile_port(p)}  •  "
                                    f"RAM {p.get('ram', 2)} GB", font=(FONT, 9, "bold"), bg=INPUT, fg=ACCENT_2).pack(anchor="w")
                tk.Label(left, text=p.get("server_dir", ""), font=("Consolas", 8), bg=INPUT, fg=MUTED).pack(anchor="w")
                right = tk.Frame(row, bg=INPUT)
                right.pack(side="right", padx=10)
                RoundedButton(right, "■ Stop" if running else "▶ Start",
                              (lambda i=sid: self.stop(i)) if running else (lambda i=sid: self.start(i)),
                              bg=RED if running else GREEN, width=90, height=34, parent_bg=INPUT).pack(side="left", padx=2)
                RoundedButton(right, "Otwórz", lambda i=sid: self.switch(i), bg=ACCENT, width=80, height=34,
                              parent_bg=INPUT, disabled=active).pack(side="left", padx=2)
                RoundedButton(right, "✏", lambda i=sid: self.rename(i), bg=BTN_GREY, width=40, height=34, parent_bg=INPUT).pack(side="left", padx=2)
                RoundedButton(right, "⧉", lambda i=sid: self.clone(i), bg=BTN_GREY, width=40, height=34, parent_bg=INPUT).pack(side="left", padx=2)
                RoundedButton(right, "🗑", lambda i=sid: self.delete(i), bg=RED, width=40, height=34, parent_bg=INPUT).pack(side="left", padx=2)
            full = len(profiles) >= MAX_SERVERS
            self.btn_add.set_enabled(not full)
            self.btn_import.set_enabled(not full)
            self.note.config(text=f"Osiągnięto limit {MAX_SERVERS} serwerów." if full else "")
        except tk.TclError:
            pass

    def start(self, sid):
        self.app.fleet_start(sid)
        self.rebuild()

    def stop(self, sid):
        self.app.fleet_stop(sid)
        self.rebuild()

    def switch(self, sid):
        if self.app.switch_server(sid):
            self.close()

    def rename(self, sid):
        p = profile_by_id(sid)
        if p:
            RenameDialog(self.app, p.get("name", ""), lambda new: self._renamed(sid, new))

    def _renamed(self, sid, new):
        err = self.app.rename_server(sid, new)
        if not err:
            self.rebuild()
        return err

    def clone(self, sid):
        self.app.clone_server(sid, self.rebuild)

    def import_folder(self):
        self.app.import_server(self.rebuild)

    def delete(self, sid):
        p = profile_by_id(sid)
        if p is None:
            return
        DeleteServerDialog(self.app, p, self.rebuild)

    def add(self):
        if self.app.add_server():
            self.close()

    def close(self):
        self.app.servers_dlg = None
        try:
            self.back.destroy()
        except tk.TclError:
            pass


class AuthScreen:
    """Ekran logowania (nazwa użytkownika lub e-mail), zakładania konta (z e-mailem) i potwierdzania kodu z e-maila."""

    RESEND_SECONDS = 30

    def __init__(self, root, on_success):
        self.root, self.on_success = root, on_success
        self.mode = "login" if (accounts() or sync_configured()) else "register"
        self.pending = None
        self.busy = False
        self.aq = queue.Queue()
        self.resend_at = 0.0
        self.show_pw = False
        self.err = None
        self.frame = tk.Frame(root, bg=BG)
        self.frame.pack(fill="both", expand=True)
        left = tk.Frame(self.frame, bg=SIDEBAR, width=360)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="⚡", font=(FONT, 40), bg=SIDEBAR, fg=ACCENT_2).pack(anchor="w", padx=36, pady=(80, 0))
        tk.Label(left, text="Minecraft Server\nManager ULTRA", font=(FONT, 22, "bold"), bg=SIDEBAR, fg=TEXT,
                 justify="left").pack(anchor="w", padx=36, pady=(6, 14))
        tk.Label(left, text="• wiele serwerów jednocześnie\n• osobne porty i tunele bore\n• limit RAM i limit graczy\n"
                            "• każdy serwer przypisany do Twojego konta", font=(FONT, 10), bg=SIDEBAR, fg=MUTED,
                 justify="left").pack(anchor="w", padx=36)
        right = tk.Frame(self.frame, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self.card = Card(right)
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=460)
        self.build()

    # ── pomocnicze ──
    def _field(self, parent, label, secret=False):
        tk.Label(parent, text=label, font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
        w, e = make_entry(parent, 30)
        if secret:
            e.config(show="" if self.show_pw else "•")
        w.pack(fill="x", pady=(3, 10))
        e.bind("<Return>", lambda ev: self.submit() if self.mode != "verify" else self.verify())
        return e

    def _switch(self, parent, text, initial, on_change):
        row = tk.Frame(parent, bg=CARD)
        row.pack(anchor="w", pady=2)
        sw = ToggleSwitch(row, parent_bg=CARD, off_color="#3a4666")
        sw.set(initial)

        def toggle():
            sw.set(not sw.value)
            if on_change:
                on_change(sw.value)

        sw.command = toggle
        sw.pack(side="left")
        tk.Label(row, text=text, font=(FONT, 9, "bold"), bg=CARD, fg=TEXT).pack(side="left", padx=10)
        return sw

    def _status(self, text, color=None):
        if self.err is not None:
            self.err.config(text=text, fg=color or RED)

    def _run(self, func, then, threaded):
        if self.busy:
            return
        self.busy = True
        if not threaded:
            self.busy = False
            then(func())
            return
        self._status("⏳ Łączę z komputerem synchronizacji…", AMBER)

        def work():
            try:
                res = func()
            except Exception as e:
                res = e
            self.aq.put((then, res))

        threading.Thread(target=work, daemon=True).start()
        self._poll_auth()

    def _poll_auth(self):
        try:
            then, res = self.aq.get_nowait()
        except queue.Empty:
            self.root.after(100, self._poll_auth)
            return
        self.busy = False
        if isinstance(res, Exception):
            self._status(f"Błąd: {res}")
            return
        then(res)

    # ── widok ──
    def build(self):
        for w in self.card.winfo_children():
            w.destroy()
        inner = tk.Frame(self.card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=30, pady=26)
        self.err = None
        if self.mode == "verify":
            self._build_verify(inner)
            return
        login = self.mode == "login"
        tk.Label(inner, text="Zaloguj się" if login else "Utwórz konto", font=(FONT, 18, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tabs = tk.Frame(inner, bg=CARD)
        tabs.pack(anchor="w", pady=(10, 14))
        for key, label in (("login", "Mam konto"), ("register", "Nowe konto")):
            RoundedButton(tabs, label, lambda k=key: self.set_mode(k), bg=ACCENT if self.mode == key else BTN_GREY,
                          width=130, height=34, radius=8, parent_bg=CARD, font=(FONT, 9, "bold")).pack(side="left", padx=(0, 8))
        self.e_user = self._field(inner, "Nazwa użytkownika lub e-mail" if login else "Nazwa użytkownika")
        self.e_email = None if login else self._field(inner, "Adres e-mail")
        self.e_pw = self._field(inner, "Hasło", secret=True)
        self.e_pw2 = None if login else self._field(inner, "Powtórz hasło", secret=True)
        self.sw_show = self._switch(inner, "Pokaż hasło", self.show_pw, self.toggle_show)
        self.sw_remember = self._switch(inner, "Zapamiętaj mnie na tym komputerze", False, None)
        self.err = tk.Label(inner, text="", font=(FONT, 9, "bold"), bg=CARD, fg=RED, wraplength=390, justify="left")
        self.err.pack(anchor="w", pady=(8, 0))
        label = "Zaloguj" if login else ("Dalej — wyślij kod na e-mail" if sync_configured() else "Utwórz konto i zaloguj")
        RoundedButton(inner, label, self.submit, bg=GREEN, width=400, height=44, parent_bg=CARD).pack(pady=(10, 0))
        if login:
            note = "Zaloguj się nazwą użytkownika albo adresem e-mail. Konta są przechowywane na komputerze właściciela, a hasła zapisywane wyłącznie jako skrót."
        elif sync_configured():
            note = "Na podany adres wyślemy 6-cyfrowy kod weryfikacyjny. Hasło: min. 6 znaków."
        else:
            note = "Hasło: min. 6 znaków. Bez komputera synchronizacji adres e-mail zostanie zapisany, ale nie da się go zweryfikować kodem."
        tk.Label(inner, text=note, font=(FONT, 8), bg=CARD, fg=MUTED, wraplength=390, justify="left").pack(anchor="w", pady=(10, 0))
        srow = tk.Frame(inner, bg=CARD)
        srow.pack(fill="x", pady=(10, 0))
        RoundedButton(srow, "⚙  Serwer synchronizacji…", self.open_sync, bg=BTN_GREY, width=210, height=32, radius=8,
                      font=(FONT, 9, "bold"), parent_bg=CARD).pack(side="left")
        tk.Label(srow, text="☁ podłączony" if sync_configured() else "tryb lokalny", font=(FONT, 9, "bold"), bg=CARD,
                 fg="#4ade80" if sync_configured() else MUTED).pack(side="left", padx=12)

    def _build_verify(self, inner):
        tk.Label(inner, text="✉  Potwierdź adres e-mail", font=(FONT, 18, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(inner, text=f"Wysłaliśmy 6-cyfrowy kod na adres {mask_email(self.pending['email'])}.\nWpisz go poniżej "
                             "(kod jest ważny 10 minut). Sprawdź też folder „Spam”.", font=(FONT, 10), bg=CARD, fg=MUTED,
                 wraplength=390, justify="left").pack(anchor="w", pady=(8, 16))
        self.code_wrap, self.e_code = make_entry(inner, 10)
        self.e_code.config(font=("Consolas", 24, "bold"), justify="center")
        self.code_wrap.pack(fill="x", pady=(0, 6))
        self.e_code.bind("<KeyRelease>", self._on_code_key)
        self.e_code.bind("<Return>", lambda ev: self.verify())
        self.err = tk.Label(inner, text="", font=(FONT, 9, "bold"), bg=CARD, fg=RED, wraplength=390, justify="left")
        self.err.pack(anchor="w", pady=(2, 0))
        RoundedButton(inner, "Potwierdź", self.verify, bg=GREEN, width=400, height=44, parent_bg=CARD).pack(pady=(12, 0))
        self.btn_resend = RoundedButton(inner, "Wyślij kod ponownie", self.resend, bg=BTN_GREY, width=400, height=40, parent_bg=CARD)
        self.btn_resend.pack(pady=(8, 0))
        RoundedButton(inner, "←  Zmień dane", self.back, bg=CARD, width=400, height=34, radius=8, parent_bg=CARD,
                      font=(FONT, 9, "bold")).pack(pady=(6, 0))
        self._tick_resend()

    def _tick_resend(self):
        if self.mode != "verify" or not getattr(self, "btn_resend", None):
            return
        left = int(self.resend_at - time.time()) + (1 if self.resend_at > time.time() else 0)
        try:
            if left > 0:
                self.btn_resend.set_text(f"Wyślij kod ponownie ({left} s)")
                self.btn_resend.set_enabled(False)
                self.root.after(1000, self._tick_resend)
            else:
                self.btn_resend.set_text("Wyślij kod ponownie")
                self.btn_resend.set_enabled(True)
        except tk.TclError:
            pass

    def _code_error(self, msg):
        self._status(msg, "#f87171")
        self.code_wrap.config(highlightbackground=RED, highlightcolor=RED, highlightthickness=2)
        self.e_code.config(fg="#f87171")

    def _code_normal(self):
        self.code_wrap.config(highlightbackground=BORDER, highlightcolor=ACCENT_2, highlightthickness=1)
        self.e_code.config(fg=TEXT)

    def _on_code_key(self, _ev=None):
        digits = "".join(c for c in self.e_code.get() if c.isdigit())[:6]
        if digits != self.e_code.get():
            self.e_code.delete(0, tk.END)
            self.e_code.insert(0, digits)
        self._code_normal()

    # ── akcje ──
    def toggle_show(self, value):
        self.show_pw = bool(value)
        for e in (getattr(self, "e_pw", None), getattr(self, "e_pw2", None)):
            if e is not None:
                e.config(show="" if value else "•")

    def set_mode(self, mode):
        self.mode = mode
        self.pending = None
        self.build()

    def back(self):
        self.set_mode("register")

    def submit(self):
        if self.busy or self.mode == "verify":
            return
        pw = self.e_pw.get()
        if self.mode == "login":
            ident = self.e_user.get().strip()
            self._run(lambda: sync_authenticate(ident, pw), self._login_done, sync_configured())
            return
        name, email, pw2 = self.e_user.get().strip(), self.e_email.get().strip(), self.e_pw2.get()
        if sync_configured():
            self._run(lambda: sync_register_start(name, email, pw, pw2), self._register_started, True)
        else:
            self._run(lambda: register_account(name, pw, pw2, email), self._local_register_done, False)

    def _login_done(self, res):
        key, err, mode = res
        self._finish(key, err, mode)

    def _local_register_done(self, res):
        key, err = res
        self._finish(key, err, "local")

    def _register_started(self, res):
        state, err = res
        if err:
            self._status(err)
            return
        self.pending = state
        self.mode = "verify"
        self.resend_at = time.time() + self.RESEND_SECONDS
        self.build()

    def verify(self):
        if self.busy or self.mode != "verify":
            return
        code = self.e_code.get().strip()
        if not (len(code) == 6 and code.isdigit()):
            self._code_error("Wpisz 6 cyfr z wiadomości e-mail.")
            return
        state = self.pending
        self._run(lambda: sync_register_verify(state, code), self._verified, True)

    def _verified(self, res):
        key, err, info = res
        if err:
            if info.get("bad_code") or info.get("no_attempts") or info.get("expired"):
                self._code_error(err)
            else:
                self._status(err)
            return
        self._finish(key, None, "online")

    def resend(self):
        if self.busy or self.mode != "verify" or time.time() < self.resend_at:
            return
        state = self.pending
        self._run(lambda: sync_register_resend(state), self._resent, True)

    def _resent(self, res):
        wait, err = res
        if err:
            if wait:
                self.resend_at = time.time() + wait
                self._tick_resend()
            self._status(err)
            return
        self.resend_at = time.time() + (wait or self.RESEND_SECONDS)
        self.e_code.delete(0, tk.END)
        self._code_normal()
        self._status("✔ Wysłaliśmy nowy kod — poprzedni przestał działać.", "#4ade80")
        self._tick_resend()

    def _finish(self, key, err, mode):
        if err:
            self._status(err)
            return
        if mode == "offline":
            fleet_event("Konto", "☁ brak połączenia z komputerem synchronizacji — tryb offline (zmiany zsynchronizują się po ponownym zalogowaniu)", "warn")
        remember = self.sw_remember.value if getattr(self, "sw_remember", None) is not None and self.mode != "verify" else False
        self.frame.destroy()
        self.on_success(key, remember)

    def open_sync(self):
        SyncSettingsDialog(self.root, on_close=self.build)


class AccountDialog:
    """Konto użytkownika: informacje, zmiana hasła, wylogowanie, usunięcie konta."""

    def __init__(self, app):
        self.app = app
        self.back = tk.Frame(app.root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        self.card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=ACCENT_2)
        self.card.place(relx=0.5, rely=0.5, anchor="center", width=540)
        self.body = tk.Frame(self.card, bg=CARD)
        self.body.pack(fill="both", expand=True, padx=28, pady=24)
        self.show("main")

    def _entry(self, label, secret=True):
        tk.Label(self.body, text=label, font=(FONT, 9), bg=CARD, fg=MUTED).pack(anchor="w")
        w, e = make_entry(self.body, 30)
        if secret:
            e.config(show="•")
        w.pack(fill="x", pady=(3, 10))
        return e

    def show(self, mode):
        for w in self.body.winfo_children():
            w.destroy()
        acc = current_account() or {}
        self.err = None
        if mode == "main":
            tk.Label(self.body, text=f"👤  {acc.get('name', '—')}", font=(FONT, 16, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
            tk.Label(self.body, text=f"E-mail: {acc.get('email') or '—'}\nKonto utworzone: {acc.get('created', '?')}\nSerwery przypisane do konta: "
                                     f"{len(CONFIG.get('servers', []))}\nSynchronizacja: {sync_state_text()}", font=(FONT, 10), bg=CARD, fg=MUTED,
                     justify="left").pack(anchor="w", pady=(6, 16))
            for label, color, cmd in (("🔑  Zmień hasło", ACCENT, lambda: self.show("password")),
                                      ("☁  Kod synchronizacji…", VIOLET, lambda: self.show("sync")),
                                      ("🚪  Wyloguj", AMBER, self.logout),
                                      ("🗑  Usuń konto…", RED, lambda: self.show("delete"))):
                RoundedButton(self.body, label, cmd, bg=color, fg="#1a1204" if color == AMBER else "white", width=470,
                              height=42, parent_bg=CARD).pack(pady=4)
            RoundedButton(self.body, "Zamknij", self.close, bg=BTN_GREY, width=470, height=40, parent_bg=CARD).pack(pady=(10, 0))
            return
        if mode == "password":
            tk.Label(self.body, text="🔑  Zmiana hasła", font=(FONT, 15, "bold"), bg=CARD, fg=TEXT).pack(anchor="w", pady=(0, 12))
            self.e_old = self._entry("Obecne hasło")
            self.e_new = self._entry("Nowe hasło (min. 6 znaków)")
            self.e_new2 = self._entry("Powtórz nowe hasło")
            self.err = tk.Label(self.body, text="", font=(FONT, 9, "bold"), bg=CARD, fg=RED, wraplength=470, justify="left")
            self.err.pack(anchor="w")
            row = tk.Frame(self.body, bg=CARD)
            row.pack(fill="x", pady=(12, 0))
            RoundedButton(row, "💾  Zapisz", self.save_password, bg=GREEN, width=150, height=42, parent_bg=CARD).pack(side="left")
            RoundedButton(row, "Wstecz", lambda: self.show("main"), bg=BTN_GREY, width=120, height=42,
                          parent_bg=CARD).pack(side="left", padx=10)
            return
        if mode == "sync":
            tk.Label(self.body, text="☁  Kod synchronizacji", font=(FONT, 15, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
            tk.Label(self.body, text="Wklej kod połączenia z okna programu Server.py (adres:port/odcisk/klucz). Po zapisaniu program połączy "
                                     "to konto z komputerem synchronizacji i pobierze Twoje serwery. Pusty kod wyłącza synchronizację.",
                     font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=470, justify="left").pack(anchor="w", pady=(6, 10))
            self.e_sync = self._entry("Kod połączenia", secret=False)
            self.e_sync.insert(0, CONFIG.get("sync_code", ""))
            self.err = tk.Label(self.body, text="Stan: " + sync_state_text(), font=(FONT, 9, "bold"), bg=CARD,
                                fg="#4ade80" if SYNC["online"] else MUTED, wraplength=470, justify="left")
            self.err.pack(anchor="w", pady=(2, 0))
            row = tk.Frame(self.body, bg=CARD)
            row.pack(fill="x", pady=(12, 0))
            RoundedButton(row, "🔌  Testuj", self.sync_test, bg=ACCENT, width=110, height=42, parent_bg=CARD).pack(side="left")
            RoundedButton(row, "💾  Zapisz i połącz", self.sync_save, bg=GREEN, width=170, height=42,
                          parent_bg=CARD).pack(side="left", padx=8)
            RoundedButton(row, "Wstecz", lambda: self.show("main"), bg=BTN_GREY, width=110, height=42, parent_bg=CARD).pack(side="left")
            self._sync_poll()
            return
        tk.Label(self.body, text="🗑  Usuwanie konta", font=(FONT, 15, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(self.body, text="Konto zostanie usunięte, a serwery znikną z programu. Domyślnie pliki serwerów "
                                 "zostają na dysku. Działające serwery trzeba najpierw zatrzymać.", font=(FONT, 9),
                 bg=CARD, fg=MUTED, wraplength=470, justify="left").pack(anchor="w", pady=(6, 12))
        self.e_del = self._entry("Podaj hasło, aby potwierdzić")
        wipe_row = tk.Frame(self.body, bg=CARD)
        wipe_row.pack(anchor="w", pady=2)
        self.sw_wipe = ToggleSwitch(wipe_row, parent_bg=CARD, off_color="#3a4666")
        self.sw_wipe.set(False)
        self.sw_wipe.command = lambda: self.sw_wipe.set(not self.sw_wipe.value)
        self.sw_wipe.pack(side="left")
        tk.Label(wipe_row, text="Usuń też pliki serwerów tego konta (nieodwracalne)", font=(FONT, 9, "bold"), bg=CARD,
                 fg="#f87171").pack(side="left", padx=10)
        self.err = tk.Label(self.body, text="", font=(FONT, 9, "bold"), bg=CARD, fg=RED, wraplength=470, justify="left")
        self.err.pack(anchor="w", pady=(8, 0))
        row = tk.Frame(self.body, bg=CARD)
        row.pack(fill="x", pady=(12, 0))
        RoundedButton(row, "🗑  Usuń konto", self.delete, bg=RED, width=170, height=42, parent_bg=CARD).pack(side="left")
        RoundedButton(row, "Wstecz", lambda: self.show("main"), bg=BTN_GREY, width=120, height=42,
                      parent_bg=CARD).pack(side="left", padx=10)

    def _sync_msg(self, text, color):
        if self.err is not None:
            self.err.config(text=text, fg=color)

    def _sync_run(self, work):
        self._sq = getattr(self, "_sq", queue.Queue())
        threading.Thread(target=lambda: self._sq.put(work()), daemon=True).start()

    def _sync_poll(self):
        q = getattr(self, "_sq", None)
        if q is not None:
            try:
                res = q.get_nowait()
                self._sync_result(res)
            except queue.Empty:
                pass
        try:
            if self.back.winfo_exists():
                self.app.root.after(150, self._sync_poll)
        except tk.TclError:
            pass

    def _sync_result(self, res):
        kind = res[0]
        if kind == "test":
            self._sync_msg(res[2], "#4ade80" if res[1] else RED)
        elif kind == "link":
            state, msg = res[1], res[2]
            self._sync_msg(msg, "#4ade80" if state == "ok" else (AMBER if state in ("missing", "password", "net") else RED))
            if state == "ok":
                self.close()
                self.app.link_sync_and_pull()

    def sync_test(self):
        parsed = parse_sync_code(self.e_sync.get())
        if parsed is None:
            self._sync_msg("Nieprawidłowy kod — wzór: adres:port/odcisk/klucz", RED)
            return
        self._sync_msg("⏳ Łączę…", AMBER)

        def work():
            try:
                info = SyncClient(parsed["host"], parsed["port"], parsed["fingerprint"], parsed["key"]).ping()
                return ("test", True, "✔ Połączono — połączenie szyfrowane (TLS)" if info.get("tls") and parsed["fingerprint"]
                        else "✔ Połączono, ale BEZ szyfrowania (w kodzie brak odcisku certyfikatu)")
            except Exception as e:
                return ("test", False, f"✖ {e}")

        self._sync_run(work)

    def sync_save(self):
        code = self.e_sync.get().strip()
        if code and parse_sync_code(code) is None:
            self._sync_msg("Nieprawidłowy kod — wzór: adres:port/odcisk/klucz", RED)
            return
        SYNC["client"], SYNC["code"] = None, None
        if not code:
            CONFIG.pop("sync_code", None)
            sync_stop()
            save_config()
            self._sync_msg("Synchronizacja wyłączona — konto działa lokalnie.", MUTED)
            return
        CONFIG["sync_code"] = code
        save_config()
        self._sync_msg("⏳ Łączę z komputerem synchronizacji…", AMBER)
        key = SESSION.get("user")
        self._sync_run(lambda: ("link",) + sync_link_account(key))

    def save_password(self):
        err = sync_change_password(SESSION.get("user"), self.e_old.get(), self.e_new.get(), self.e_new2.get())
        if err:
            self.err.config(text=err)
        else:
            self.close()
            messagebox.showinfo("Konto", "Hasło zostało zmienione.")

    def delete(self):
        err = self.app.delete_account_flow(self.e_del.get(), self.sw_wipe.value)
        if err:
            self.err.config(text=err)

    def logout(self):
        self.close()
        self.app.logout()

    def close(self):
        self.app.account_dlg = None
        try:
            self.back.destroy()
        except tk.TclError:
            pass


class SyncScreen:
    """Nakładka z postępem synchronizacji (pobieranie po zalogowaniu, zapis przy wylogowaniu/zamknięciu)."""

    def __init__(self, root, title, worker, on_done):
        self.root, self.on_done = root, on_done
        self.q = queue.Queue()
        self.back = tk.Frame(root, bg=BG)
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = Card(self.back)
        card.place(relx=0.5, rely=0.5, anchor="center", width=640)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=30, pady=28)
        tk.Label(inner, text="☁", font=(FONT, 30), bg=CARD, fg=ACCENT_2).pack(anchor="w")
        tk.Label(inner, text=title, font=(FONT, 15, "bold"), bg=CARD, fg=TEXT, wraplength=560, justify="left").pack(anchor="w", pady=(4, 10))
        self.msg = tk.Label(inner, text="Łączę…", font=("Consolas", 9), bg=CARD, fg=MUTED, wraplength=560, justify="left")
        self.msg.pack(anchor="w")
        tk.Label(inner, text="Nie zamykaj programu — to potrwa tylko chwilę. Przy większych serwerach pierwsza synchronizacja "
                             "może trwać dłużej.", font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=560, justify="left").pack(anchor="w", pady=(12, 0))
        threading.Thread(target=self._run, args=(worker,), daemon=True).start()
        self._poll()

    def _run(self, worker):
        try:
            res = worker(lambda m: self.q.put(("msg", m)))
        except Exception as e:
            res = {"errors": [str(e)]}
        self.q.put(("done", res))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "msg":
                    self.msg.config(text=str(payload)[:200])
                else:
                    try:
                        self.back.destroy()
                    except tk.TclError:
                        pass
                    self.on_done(payload)
                    return
        except queue.Empty:
            pass
        self.root.after(100, self._poll)


class SyncSettingsDialog:
    """Kod połączenia z komputerem synchronizacji (z okna Server.py)."""

    def __init__(self, root, on_close=None):
        self.root, self.on_close = root, on_close
        self.q = queue.Queue()
        self.back = tk.Frame(root, bg="#04060d")
        self.back.place(x=0, y=0, relwidth=1, relheight=1)
        self.back.lift()
        card = tk.Frame(self.back, bg=CARD, highlightthickness=2, highlightbackground=ACCENT_2)
        card.place(relx=0.5, rely=0.5, anchor="center", width=620)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=22)
        tk.Label(inner, text="☁  Komputer synchronizacji", font=(FONT, 15, "bold"), bg=CARD, fg=TEXT).pack(anchor="w")
        tk.Label(inner, text="Wklej kod połączenia z okna programu Server.py (adres:port/odcisk/klucz). Dzięki temu Twoje konto "
                             "i serwery będą automatycznie zapisywane na komputerze właściciela i dostępne na każdym urządzeniu. "
                             "Pusty kod = tryb lokalny (bez synchronizacji).", font=(FONT, 9), bg=CARD, fg=MUTED, wraplength=560,
                 justify="left").pack(anchor="w", pady=(6, 10))
        w, self.entry = make_entry(inner, 40)
        w.pack(fill="x")
        self.entry.insert(0, CONFIG.get("sync_code", ""))
        self.status = tk.Label(inner, text="", font=(FONT, 9, "bold"), bg=CARD, fg=MUTED, wraplength=560, justify="left")
        self.status.pack(anchor="w", pady=(8, 0))
        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x", pady=(14, 0))
        RoundedButton(row, "🔌  Testuj", self.test, bg=ACCENT, width=120, height=40, parent_bg=CARD).pack(side="left")
        RoundedButton(row, "💾  Zapisz", self.save, bg=GREEN, width=120, height=40, parent_bg=CARD).pack(side="left", padx=8)
        RoundedButton(row, "Zamknij", self.close, bg=BTN_GREY, width=110, height=40, parent_bg=CARD).pack(side="left")
        self._poll()

    def test(self):
        parsed = parse_sync_code(self.entry.get())
        if parsed is None:
            self.status.config(text="Nieprawidłowy kod — wzór: adres:port/odcisk/klucz", fg=RED)
            return
        self.status.config(text="⏳ Łączę…", fg=AMBER)

        def work():
            try:
                c = SyncClient(parsed["host"], parsed["port"], parsed["fingerprint"], parsed["key"])
                info = c.ping()
                self.q.put((True, "✔ Połączono — połączenie szyfrowane (TLS)" if info.get("tls") and parsed["fingerprint"]
                            else "✔ Połączono, ale BEZ szyfrowania (w kodzie brak odcisku certyfikatu)"))
            except SyncError as e:
                self.q.put((False, f"✖ {e}"))
            except Exception as e:
                self.q.put((False, f"✖ {e}"))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            ok, msg = self.q.get_nowait()
            self.status.config(text=msg, fg="#4ade80" if ok else RED)
        except queue.Empty:
            pass
        try:
            if self.back.winfo_exists():
                self.root.after(150, self._poll)
        except tk.TclError:
            pass

    def save(self):
        code = self.entry.get().strip()
        if code and parse_sync_code(code) is None:
            self.status.config(text="Nieprawidłowy kod — wzór: adres:port/odcisk/klucz", fg=RED)
            return
        if code:
            CONFIG["sync_code"] = code
        else:
            CONFIG.pop("sync_code", None)
        SYNC["client"], SYNC["code"] = None, None
        save_config()
        self.close()

    def close(self):
        try:
            self.back.destroy()
        except tk.TclError:
            pass
        if self.on_close:
            self.on_close()


# ───────────────────────── Start programu ─────────────────────────
def main():
    root = tk.Tk()
    root.title("Minecraft Server Manager ULTRA")
    root.geometry("1100x780")
    root.minsize(1040, 720)
    root.configure(bg=BG)
    current = {"app": None}

    def clear():
        for w in root.winfo_children():
            w.destroy()

    def start_manager(show_tutorial=True):
        if current["app"] is not None:
            current["app"].alive = False
        clear()
        apply_paths()
        app = AdvancedMinecraftManager(root)
        app.reload_ui = lambda: start_manager(False)
        app.new_server_ui = start_new_server
        app.add_server_ui = start_add_server
        app.logout_ui = show_auth
        current["app"] = app
        if show_tutorial and not CONFIG.get("tutorial_done"):
            root.after(500, lambda: app.show_tutorial(first_run=True))

    def start_add_server():
        if current["app"] is not None:
            current["app"].alive = False
        clear()
        SetupWizard(root, on_done=lambda: start_manager(False), add_mode=True,
                    on_cancel=lambda: start_manager(False) if CONFIG.get("server_dir") else show_auth())

    def start_new_server():
        if current["app"] is not None:
            current["app"].alive = False
        old = CONFIG.get("server_dir") or ""
        clear()
        SetupWizard(root, on_done=lambda: start_manager(False), new_server=True, old_dir=old,
                    on_cancel=lambda: start_manager(False))

    def after_login():
        apply_paths()
        if CONFIG.get("server_dir") and os.path.exists(JAR_FILE):
            start_manager()
            return
        if CONFIG.get("server_dir"):
            messagebox.showwarning("Brak plików serwera", "Nie znaleziono plików aktywnego serwera (mogły zostać "
                                                          "usunięte). Utwórz nowy serwer.")
        clear()
        SetupWizard(root, on_done=start_manager, on_cancel=show_auth)

    def run_pull(key):
        def work(say):
            return sync_pull_all(SYNC["client"], key, say)

        def done(res):
            for name in res.get("downloaded", []):
                fleet_event(name, "☁ pobrano z komputera synchronizacji", "ok")
            if not CONFIG.get("server_dir") and CONFIG.get("servers"):
                activate_profile(CONFIG["servers"][0]["id"])
            apply_paths()
            save_config()
            problems = [f"• {n}: kopia lokalna zapisana obok jako {a}" for n, a in res.get("conflicts", [])] + \
                       [f"• {e}" for e in res.get("errors", [])] + \
                       [f"• {n}: serwer usunięty na komputerze synchronizacji — zdjęty z listy (pliki zostały w {d})" for n, d in res.get("removed", [])]
            if problems:
                messagebox.showinfo("Synchronizacja", "Podczas pobierania:\n" + "\n".join(problems))
            after_login()

        SyncScreen(root, "Pobieram Twoje serwery z komputera synchronizacji…", work, done)

    def on_auth(key, remember):
        if remember:
            CONFIG["remember_user"] = key
        else:
            CONFIG.pop("remember_user", None)
        begin_session(key)
        save_config()
        if SYNC["online"] and SYNC["client"]:
            run_pull(key)
        else:
            after_login()

    def show_auth():
        if current["app"] is not None:
            current["app"].alive = False
        if SESSION.get("user"):
            end_session()
            save_config()
        clear()
        AuthScreen(root, on_auth)

    remembered = CONFIG.get("remember_user")
    if remembered and remembered in accounts():
        if sync_configured():
            sync_resume(remembered)
        on_auth(remembered, True)
    else:
        show_auth()
    root.mainloop()


if __name__ == "__main__":
    main()
