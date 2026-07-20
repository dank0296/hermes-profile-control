#!/usr/bin/env python3
"""Hermes Profile Control — live inventory + mobile PWA server."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
DATA = ROOT / "data"
DB_PATH = DATA / "control.db"
INV_PATH = DATA / "inventory.json"
META_PATH = DATA / "meta.json"
HERMES_HOME = Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
AUTH_FILE = HERMES_HOME / ".dashboard_auth"
HOST = os.environ.get("PROFILE_CONTROL_HOST", "0.0.0.0")
PORT = int(os.environ.get("PROFILE_CONTROL_PORT", "4871"))
CACHE_TTL = float(os.environ.get("PROFILE_CONTROL_TTL", "20"))
SESSION_TTL = 60 * 60 * 24 * 30  # 30 days

_lock = threading.RLock()
_cache: dict = {"ts": 0.0, "inventory": None}
_sessions: dict[str, float] = {}


# ── helpers ──────────────────────────────────────────────────────────────────

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return default


def safe_yaml_simple(text: str) -> dict:
    """Tiny YAML subset parser for config keys we care about (no PyYAML required)."""
    out: dict = {}

    def top_block(key: str) -> str:
        # IMPORTANT: do not use DOTALL — '.' must not cross newlines or we
        # swallow the rest of the file after the first indented line.
        m = re.search(rf"(?m)^{re.escape(key)}:\n((?:[ \t]+[^\n]+\n)*)", text)
        return m.group(1) if m else ""

    model_block = top_block("model")
    if model_block:
        md = re.search(r"(?m)^[ \t]+default:\s*[\"']?([^\"'\n#]+)", model_block)
        mp = re.search(r"(?m)^[ \t]+provider:\s*[\"']?([^\"'\n#]+)", model_block)
        out["model"] = {
            "default": (md.group(1).strip() if md else ""),
            "provider": (mp.group(1).strip() if mp else ""),
        }

    # top-level toolsets list only
    ts_block = top_block("toolsets")
    if ts_block:
        out["toolsets"] = re.findall(r"(?m)^[ \t]+-\s+([^\n#]+)", ts_block)
        out["toolsets"] = [t.strip().strip("\"'") for t in out["toolsets"] if t.strip()]

    # mcp_servers map
    ms_block = top_block("mcp_servers")
    if ms_block:
        servers: dict = {}
        current = None
        for line in ms_block.splitlines():
            key = re.match(r"^[ \t]{2}([A-Za-z0-9_.-]+):\s*(.*)$", line)
            if key and not line.startswith("    "):
                current = key.group(1)
                servers[current] = {}
                rest = key.group(2).strip()
                if rest and rest not in {"|", ">", ">-", "|-"}:
                    servers[current]["_"] = rest.strip("\"'")
                continue
            if current is None:
                continue
            sub = re.match(r"^[ \t]{4}([A-Za-z0-9_.-]+):\s*(.*)$", line)
            if sub:
                k, v = sub.group(1), sub.group(2).strip().strip("\"'")
                if k == "headers":
                    continue
                servers[current][k] = v
        out["mcp_servers"] = servers

    # platform_toolsets: { platform: [tools...] }
    pt_block = top_block("platform_toolsets")
    if pt_block:
        ptools: dict[str, list[str]] = {}
        current = None
        for line in pt_block.splitlines():
            km = re.match(r"^[ \t]{2}([A-Za-z0-9_.-]+):\s*$", line)
            if km:
                current = km.group(1)
                ptools[current] = []
                continue
            item = re.match(r"^[ \t]{4}-\s+([^\n#]+)", line)
            if item and current:
                ptools[current].append(item.group(1).strip().strip("\"'"))
        out["platform_toolsets"] = ptools

    # known_plugin_toolsets
    kp_block = top_block("known_plugin_toolsets")
    if kp_block:
        plugins: dict[str, list[str]] = {}
        current = None
        for line in kp_block.splitlines():
            km = re.match(r"^[ \t]{2}([A-Za-z0-9_.-]+):\s*$", line)
            if km:
                current = km.group(1)
                plugins[current] = []
                continue
            item = re.match(r"^[ \t]{4}-\s+([^\n#]+)", line)
            if item and current:
                plugins[current].append(item.group(1).strip().strip("\"'"))
        out["known_plugin_toolsets"] = plugins

    return out


def load_auth() -> tuple[str, str]:
    user, pw = "admin", ""
    if AUTH_FILE.exists():
        for line in AUTH_FILE.read_text().splitlines():
            if line.startswith("username="):
                user = line.split("=", 1)[1].strip()
            elif line.startswith("password="):
                pw = line.split("=", 1)[1].strip()
    if not pw:
        pw = os.environ.get("PROFILE_CONTROL_PASSWORD", secrets.token_urlsafe(18))
    return user, pw


AUTH_USER, AUTH_PASS = load_auth()


def check_basic(auth_header: str | None) -> bool:
    if not auth_header or not auth_header.startswith("Basic "):
        return False
    try:
        raw = base64.b64decode(auth_header.split(" ", 1)[1]).decode("utf-8")
        u, p = raw.split(":", 1)
        return secrets.compare_digest(u, AUTH_USER) and secrets.compare_digest(p, AUTH_PASS)
    except Exception:
        return False


def check_session(cookie: str | None) -> bool:
    if not cookie:
        return False
    for part in cookie.split(";"):
        part = part.strip()
        if part.startswith("pc_session="):
            tok = part.split("=", 1)[1].strip()
            exp = _sessions.get(tok)
            if exp and exp > time.time():
                return True
            if exp:
                _sessions.pop(tok, None)
    return False


def new_session() -> str:
    tok = secrets.token_urlsafe(32)
    _sessions[tok] = time.time() + SESSION_TTL
    return tok


# ── DB / meta ────────────────────────────────────────────────────────────────

def db() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS profile_meta (
            id TEXT PRIMARY KEY,
            display_name TEXT,
            group_name TEXT DEFAULT 'OWNED',
            status_note TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 100,
            color TEXT DEFAULT '',
            is_pinned INTEGER DEFAULT 0,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS capability_meta (
            id TEXT PRIMARY KEY,
            profile_id TEXT,
            class TEXT,
            capability TEXT,
            mcp TEXT DEFAULT '',
            approval_gate TEXT DEFAULT '',
            state TEXT DEFAULT 'verified',
            enabled INTEGER DEFAULT 1,
            notes TEXT DEFAULT '',
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            kind TEXT,
            message TEXT
        )
        """
    )
    conn.commit()
    return conn


def seed_meta_if_empty(conn: sqlite3.Connection, inventory: dict) -> None:
    n = conn.execute("SELECT COUNT(*) AS c FROM profile_meta").fetchone()["c"]
    if n:
        return
    defaults = [
        ("default", "Default", "OWNED", "Primary Hermes home (gateway)", 10, 1),
        ("coding", "Coding", "OWNED", "Optional coding profile", 20, 1),
    ]
    # Keep room for fleet labels the user may add later
    for pid, name, group, note, order, pin in defaults:
        conn.execute(
            "INSERT OR IGNORE INTO profile_meta(id, display_name, group_name, status_note, sort_order, is_pinned, updated_at) VALUES (?,?,?,?,?,?,?)",
            (pid, name, group, note, order, pin, utc_now()),
        )
    # Seed capabilities from inventory
    for cap in inventory.get("capabilities", []):
        conn.execute(
            """
            INSERT OR IGNORE INTO capability_meta
            (id, profile_id, class, capability, mcp, approval_gate, state, enabled, notes, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                cap["id"],
                cap["profile_id"],
                cap["class"],
                cap["capability"],
                cap.get("mcp", ""),
                cap.get("approval_gate", ""),
                cap.get("state", "verified"),
                1,
                "",
                utc_now(),
            ),
        )
    conn.execute(
        "INSERT INTO events(ts, kind, message) VALUES (?,?,?)",
        (utc_now(), "boot", "Profile Control database seeded from live inventory"),
    )
    conn.commit()


# ── inventory scanner ────────────────────────────────────────────────────────

def discover_profile_roots() -> list[tuple[str, Path, bool]]:
    """Return (id, path, is_active_default)."""
    found: list[tuple[str, Path, bool]] = []
    # Active default = HERMES_HOME itself when it has config.yaml
    if (HERMES_HOME / "config.yaml").exists():
        found.append(("default", HERMES_HOME, True))
    profiles_dir = HERMES_HOME / "profiles"
    if profiles_dir.is_dir():
        for child in sorted(profiles_dir.iterdir()):
            if child.is_dir() and (child / "config.yaml").exists():
                found.append((child.name, child, False))
    # Dedup by id
    seen = set()
    out = []
    for item in found:
        if item[0] in seen:
            continue
        seen.add(item[0])
        out.append(item)
    return out


def count_skills(root: Path) -> tuple[int, list[dict]]:
    skills_dir = root / "skills"
    items = []
    if not skills_dir.is_dir():
        return 0, items
    for skill_md in skills_dir.rglob("SKILL.md"):
        rel = skill_md.relative_to(skills_dir)
        parts = rel.parts
        if len(parts) >= 2:
            category = parts[0] if len(parts) > 2 or parts[0] != skill_md.parent.name else ""
            name = skill_md.parent.name
            if len(parts) == 2 and parts[0] == "SKILL.md":
                name = skills_dir.name
        else:
            category = ""
            name = skill_md.parent.name
        # Prefer category/name when nested
        try:
            parent = skill_md.parent
            if parent.parent == skills_dir:
                category = ""
                name = parent.name
            else:
                category = parent.parent.name
                name = parent.name
        except Exception:
            pass
        text = read_text(skill_md)[:800]
        desc = ""
        dm = re.search(r"(?m)^description:\s*[\"']?(.+?)[\"']?\s*$", text)
        if dm:
            desc = dm.group(1).strip()[:180]
        items.append(
            {
                "name": name,
                "category": category,
                "path": str(skill_md),
                "description": desc,
            }
        )
    items.sort(key=lambda x: (x["category"], x["name"]))
    return len(items), items


def scan_gateway_state() -> dict:
    p = HERMES_HOME / "gateway_state.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def make_cap_id(profile_id: str, cls: str, name: str) -> str:
    h = hashlib.sha1(f"{profile_id}:{cls}:{name}".encode()).hexdigest()[:6].upper()
    return f"HPC-{h}"


def build_inventory() -> dict:
    gw = scan_gateway_state()
    platforms_live = gw.get("platforms") or {}
    profiles = []
    capabilities = []
    skill_index = []

    for pid, root, is_default in discover_profile_roots():
        cfg_text = read_text(root / "config.yaml")
        cfg = safe_yaml_simple(cfg_text)
        profile_yaml = read_text(root / "profile.yaml")
        desc = ""
        dm = re.search(r'(?m)^description:\s*["\']?(.*?)["\']?\s*$', profile_yaml)
        if dm:
            desc = dm.group(1).strip()
        model = (cfg.get("model") or {}).get("default") or ""
        provider = (cfg.get("model") or {}).get("provider") or ""
        skill_count, skills = count_skills(root)
        mcp_servers = cfg.get("mcp_servers") or {}
        toolsets = cfg.get("toolsets") or []
        platform_toolsets = cfg.get("platform_toolsets") or {}
        known_plugin_toolsets = cfg.get("known_plugin_toolsets") or {}
        # sessions count
        sessions_dir = root / "sessions"
        session_count = 0
        if sessions_dir.is_dir():
            session_count = sum(1 for _ in sessions_dir.glob("*") if _.is_file() or _.is_dir())
        # plugins dir
        plugins = []
        plug_dir = root / "plugins"
        if plug_dir.is_dir():
            plugins = [p.name for p in plug_dir.iterdir() if p.is_dir() or p.suffix in {".py", ".js"}]
        # also surface known_plugin_toolsets names
        for _plat, names in known_plugin_toolsets.items():
            for n in names:
                if n not in plugins:
                    plugins.append(n)
        # cron jobs
        cron_dir = root / "cron"
        cron_count = 0
        if cron_dir.is_dir():
            cron_count = sum(1 for _ in cron_dir.rglob("*") if _.is_file())

        gateway_running = bool(is_default and gw.get("gateway_state") == "running")
        if not is_default:
            # non-default profiles: mark stopped unless we know better
            gateway_running = False

        # flatten enabled tools from platform_toolsets for summary
        enabled_tools = sorted({t for tools in platform_toolsets.values() for t in tools})

        profile = {
            "id": pid,
            "path": str(root),
            "is_default": is_default,
            "description": desc,
            "model": model,
            "provider": provider,
            "skill_count": skill_count,
            "session_count": session_count,
            "cron_files": cron_count,
            "toolsets": toolsets,
            "enabled_tools": enabled_tools,
            "mcp_servers": list(mcp_servers.keys()),
            "plugins": plugins,
            "platforms": platforms_live if is_default else {},
            "gateway_state": "running" if gateway_running else ("running" if is_default and platforms_live else "stopped"),
            "updated_at": utc_now(),
            "has_env": (root / ".env").exists(),
            "has_soul": (root / "SOUL.md").exists(),
        }
        profiles.append(profile)

        # Capability rows — MCP
        for mcp_name, mcp_cfg in mcp_servers.items():
            enabled = str(mcp_cfg.get("enabled", "true")).lower() not in {"false", "0", "no"}
            capabilities.append(
                {
                    "id": make_cap_id(pid, "MCP", mcp_name),
                    "profile_id": pid,
                    "class": "MCP",
                    "capability": mcp_name,
                    "mcp": str(mcp_cfg.get("url", ""))[:120],
                    "approval_gate": "Configured MCP server. Tools require active connection and schema-valid calls.",
                    "state": "verified" if enabled else "deactivated",
                    "source": "config",
                }
            )

        # Capability rows — toolsets
        for ts in toolsets:
            capabilities.append(
                {
                    "id": make_cap_id(pid, "Toolset", ts),
                    "profile_id": pid,
                    "class": "Toolset",
                    "capability": ts,
                    "mcp": "",
                    "approval_gate": "Built-in Hermes toolset bundle. Available when profile agent runs.",
                    "state": "verified",
                    "source": "config",
                }
            )

        # Capability rows — individual enabled tools
        for tool in enabled_tools:
            capabilities.append(
                {
                    "id": make_cap_id(pid, "Tool", tool),
                    "profile_id": pid,
                    "class": "Tool",
                    "capability": tool,
                    "mcp": "platform_toolsets",
                    "approval_gate": "Enabled tool from platform_toolsets. Subject to agent tool policy.",
                    "state": "verified",
                    "source": "config",
                }
            )

        # Capability rows — plugins
        for pl in plugins:
            capabilities.append(
                {
                    "id": make_cap_id(pid, "Plugin", pl),
                    "profile_id": pid,
                    "class": "Plugin",
                    "capability": pl,
                    "mcp": "",
                    "approval_gate": "Plugin / known plugin toolset.",
                    "state": "verified",
                    "source": "fs",
                }
            )

        # Platforms as capabilities for default
        if is_default:
            for pname, pstate in platforms_live.items():
                st = (pstate or {}).get("state", "unknown")
                state = "verified" if st == "connected" else ("blocked" if st == "error" else "deactivated")
                capabilities.append(
                    {
                        "id": make_cap_id(pid, "Platform", pname),
                        "profile_id": pid,
                        "class": "Platform",
                        "capability": pname,
                        "mcp": "",
                        "approval_gate": f"Messaging platform adapter. Live state: {st}.",
                        "state": state,
                        "source": "gateway",
                    }
                )

        # Sample top skill categories as skill-bundle capabilities
        cats: dict[str, int] = {}
        for s in skills:
            c = s["category"] or "uncategorized"
            cats[c] = cats.get(c, 0) + 1
        top_cats = sorted(cats.items(), key=lambda x: -x[1])[:12]
        for cat, count in top_cats:
            capabilities.append(
                {
                    "id": make_cap_id(pid, "SkillBundle", cat),
                    "profile_id": pid,
                    "class": "SkillBundle",
                    "capability": cat,
                    "mcp": f"{count} skills",
                    "approval_gate": f"Skill category bundle ({count} skills). Loaded on demand by agent.",
                    "state": "verified",
                    "source": "skills",
                }
            )

        for s in skills:
            skill_index.append({**s, "profile_id": pid})

    inventory = {
        "scanned_at": utc_now(),
        "hermes_home": str(HERMES_HOME),
        "gateway": {
            "state": gw.get("gateway_state", "unknown"),
            "active_agents": gw.get("active_agents"),
            "platforms": platforms_live,
            "updated_at": gw.get("updated_at"),
        },
        "profiles": profiles,
        "capabilities": capabilities,
        "skills": skill_index,
        "stats": {
            "profile_count": len(profiles),
            "capability_count": len(capabilities),
            "skill_count": len(skill_index),
            "running_profiles": sum(1 for p in profiles if p.get("gateway_state") == "running"),
        },
    }
    return inventory


def get_inventory(force: bool = False) -> dict:
    with _lock:
        now = time.time()
        if not force and _cache["inventory"] and (now - _cache["ts"]) < CACHE_TTL:
            return _cache["inventory"]
        inv = build_inventory()
        _cache["inventory"] = inv
        _cache["ts"] = now
        try:
            INV_PATH.write_text(json.dumps(inv, indent=2), encoding="utf-8")
        except Exception:
            pass
        conn = db()
        try:
            seed_meta_if_empty(conn, inv)
            # upsert any new capabilities discovered
            for cap in inv.get("capabilities", []):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO capability_meta
                    (id, profile_id, class, capability, mcp, approval_gate, state, enabled, notes, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        cap["id"],
                        cap["profile_id"],
                        cap["class"],
                        cap["capability"],
                        cap.get("mcp", ""),
                        cap.get("approval_gate", ""),
                        cap.get("state", "verified"),
                        1,
                        "",
                        utc_now(),
                    ),
                )
            conn.execute(
                "INSERT INTO events(ts, kind, message) VALUES (?,?,?)",
                (utc_now(), "scan", f"Scanned {inv['stats']['profile_count']} profiles / {inv['stats']['capability_count']} capabilities"),
            )
            # keep last 200 events
            conn.execute(
                "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 200)"
            )
            conn.commit()
        finally:
            conn.close()
        return inv


def merge_view(inventory: dict) -> dict:
    conn = db()
    try:
        pmeta = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM profile_meta")}
        cmeta = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM capability_meta")}
        events = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 30")]
    finally:
        conn.close()

    profiles = []
    for p in inventory["profiles"]:
        m = pmeta.get(p["id"], {})
        profiles.append(
            {
                **p,
                "display_name": m.get("display_name") or p["id"],
                "group_name": m.get("group_name") or "OWNED",
                "status_note": m.get("status_note") or p.get("description") or "",
                "sort_order": m.get("sort_order") if m.get("sort_order") is not None else 100,
                "is_pinned": bool(m.get("is_pinned", 0)),
                "color": m.get("color") or "",
            }
        )
    profiles.sort(key=lambda x: (x.get("sort_order", 100), x["display_name"]))

    caps = []
    for c in inventory["capabilities"]:
        m = cmeta.get(c["id"], {})
        caps.append(
            {
                **c,
                "approval_gate": m.get("approval_gate") or c.get("approval_gate") or "",
                "state": m.get("state") or c.get("state") or "verified",
                "enabled": bool(m.get("enabled", 1)) if m else True,
                "notes": m.get("notes") or "",
            }
        )

    # groups
    groups: dict[str, list] = {}
    for p in profiles:
        groups.setdefault(p["group_name"], []).append(p)

    return {
        **inventory,
        "profiles": profiles,
        "capabilities": caps,
        "groups": groups,
        "events": events,
        "meta_profiles": list(pmeta.values()),
    }


# ── HTTP ─────────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "HermesProfileControl/1.0"

    def log_message(self, fmt, *args):
        # quieter logs
        if any(x in str(args[:1]) for x in ("/api/health", "/sw.js", "manifest")):
            return
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {self.address_string()} {fmt % args}")

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", "*"))
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS")

    def _json(self, code: int, payload: dict | list):
        body = json.dumps(payload, indent=None, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _text(self, code: int, text: str, content_type: str = "text/plain; charset=utf-8"):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path):
        if not path.exists() or not path.is_file():
            self._text(404, "Not found")
            return
        # prevent path escape
        try:
            path.resolve().relative_to(PUBLIC.resolve())
        except Exception:
            self._text(403, "Forbidden")
            return
        data = path.read_bytes()
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix == ".webmanifest":
            ctype = "application/manifest+json"
        if path.name == "sw.js":
            ctype = "application/javascript; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if path.name == "sw.js":
            self.send_header("Service-Worker-Allowed", "/")
            self.send_header("Cache-Control", "no-cache")
        elif path.suffix in {".html", ".js", ".css"}:
            self.send_header("Cache-Control", "no-store, max-age=0")
        else:
            self.send_header("Cache-Control", "public, max-age=3600")
        self._cors()
        self.end_headers()
        self.wfile.write(data)

    def _authed(self) -> bool:
        # Trusted reverse-proxy from local Hermes dashboard plugin
        if self.headers.get("X-Hermes-Plugin-Proxy") == "1":
            # only honor when request is local (dashboard plugin → 4871)
            client = self.client_address[0] if self.client_address else ""
            if client in {"127.0.0.1", "::1", "localhost"}:
                return True
        if check_session(self.headers.get("Cookie")):
            return True
        if check_basic(self.headers.get("Authorization")):
            return True
        return False

    def _require_auth(self) -> bool:
        if self._authed():
            return True
        # API → 401 JSON; pages → redirect to cookie login (PWA-friendly)
        if self.path.startswith("/api/"):
            self._json(401, {"error": "unauthorized"})
        else:
            self.send_response(302)
            self.send_header("Location", "/login")
            self.send_header("Content-Length", "0")
            self.end_headers()
        return False

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        # public health (no auth) for uptime checks
        if path == "/api/health":
            self._json(200, {"status": "ok", "service": "hermes-profile-control", "time": utc_now()})
            return

        # public shell assets needed before login (PWA + login page)
        # app.js is public so a logged-in dashboard session can boot the shell
        # even if the PC cookie isn't present; API routes still require auth.
        public_exact = {
            "/login",
            "/login.html",
            "/styles.css",
            "/app.js",
            "/manifest.webmanifest",
            "/sw.js",
            "/icons/icon.svg",
            "/icons/icon-192.png",
            "/icons/icon-512.png",
            "/icons/icon-512-maskable.png",
            "/icons/apple-touch-icon.png",
        }
        if path in public_exact or path.startswith("/icons/"):
            if path in {"/login", "/login.html"}:
                self._file(PUBLIC / "login.html")
            else:
                self._file(PUBLIC / path.lstrip("/"))
            return

        if not self._require_auth():
            return

        if path.startswith("/api/"):
            self.handle_api_get(path, parsed)
            return

        # static
        if path == "/" or path == "":
            self._file(PUBLIC / "index.html")
            return
        rel = path.lstrip("/")
        self._file(PUBLIC / rel)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            body = {}

        if path == "/api/login":
            u = str(body.get("username", ""))
            p = str(body.get("password", ""))
            if secrets.compare_digest(u, AUTH_USER) and secrets.compare_digest(p, AUTH_PASS):
                tok = new_session()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header(
                    "Set-Cookie",
                    f"pc_session={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}",
                )
                self._cors()
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            else:
                self._json(401, {"error": "invalid credentials"})
            return

        if not self._require_auth():
            return

        if path == "/api/refresh":
            inv = get_inventory(force=True)
            self._json(200, {"ok": True, "stats": inv["stats"], "scanned_at": inv["scanned_at"]})
            return

        if path == "/api/profile-meta":
            self.patch_profile_meta(body)
            return

        if path == "/api/capability-meta":
            self.patch_capability_meta(body)
            return

        if path == "/api/profiles":
            # create a tracked meta-only profile label (does not create hermes profile)
            pid = re.sub(r"[^a-z0-9_-]", "-", str(body.get("id", "")).lower()).strip("-")[:48]
            if not pid:
                self._json(400, {"error": "id required"})
                return
            conn = db()
            try:
                conn.execute(
                    """
                    INSERT INTO profile_meta(id, display_name, group_name, status_note, sort_order, is_pinned, updated_at)
                    VALUES (?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET
                      display_name=excluded.display_name,
                      group_name=excluded.group_name,
                      status_note=excluded.status_note,
                      updated_at=excluded.updated_at
                    """,
                    (
                        pid,
                        body.get("display_name") or pid,
                        body.get("group_name") or "OWNED",
                        body.get("status_note") or "",
                        int(body.get("sort_order") or 100),
                        1 if body.get("is_pinned") else 0,
                        utc_now(),
                    ),
                )
                conn.execute(
                    "INSERT INTO events(ts, kind, message) VALUES (?,?,?)",
                    (utc_now(), "meta", f"Upserted tracked profile label '{pid}'"),
                )
                conn.commit()
            finally:
                conn.close()
            self._json(200, {"ok": True, "id": pid})
            return

        self._json(404, {"error": "not found"})

    def do_PATCH(self):
        self.do_POST()

    def handle_api_get(self, path: str, parsed):
        qs = parse_qs(parsed.query)
        try:
            if path == "/api/inventory":
                force = qs.get("force", ["0"])[0] in {"1", "true", "yes"}
                inv = get_inventory(force=force)
                self._json(200, merge_view(inv))
                return
            if path == "/api/profiles":
                inv = get_inventory()
                view = merge_view(inv)
                self._json(200, {"profiles": view["profiles"], "groups": view["groups"]})
                return
            if path.startswith("/api/profiles/"):
                pid = path.split("/")[-1]
                inv = get_inventory()
                view = merge_view(inv)
                for p in view["profiles"]:
                    if p["id"] == pid:
                        caps = [c for c in view["capabilities"] if c["profile_id"] == pid]
                        skills = [s for s in view["skills"] if s["profile_id"] == pid]
                        self._json(200, {**p, "capabilities": caps, "skills": skills})
                        return
                # meta-only label
                conn = db()
                try:
                    row = conn.execute("SELECT * FROM profile_meta WHERE id=?", (pid,)).fetchone()
                finally:
                    conn.close()
                if row:
                    self._json(200, {**dict(row), "virtual": True, "capabilities": [], "skills": []})
                    return
                self._json(404, {"error": "profile not found"})
                return
            if path == "/api/capabilities":
                inv = get_inventory()
                view = merge_view(inv)
                caps = view["capabilities"]
                # filters
                profile = qs.get("profile", [""])[0]
                cls = qs.get("class", [""])[0]
                state = qs.get("state", [""])[0]
                q = qs.get("q", [""])[0].lower()
                if profile and profile != "all":
                    caps = [c for c in caps if c["profile_id"] == profile]
                if cls and cls != "all":
                    caps = [c for c in caps if c["class"].lower() == cls.lower()]
                if state and state != "all":
                    caps = [c for c in caps if c["state"].lower() == state.lower()]
                if q:
                    caps = [
                        c
                        for c in caps
                        if q in c["capability"].lower()
                        or q in c.get("mcp", "").lower()
                        or q in c.get("approval_gate", "").lower()
                        or q in c["profile_id"].lower()
                    ]
                self._json(200, {"capabilities": caps, "total": len(caps)})
                return
            if path == "/api/events":
                view = merge_view(get_inventory())
                self._json(200, {"events": view["events"]})
                return
            if path == "/api/export":
                view = merge_view(get_inventory(force=True))
                self._json(200, view)
                return
            self._json(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            self._json(500, {"error": str(e)})

    def patch_profile_meta(self, body: dict):
        pid = str(body.get("id") or "").strip()
        if not pid:
            self._json(400, {"error": "id required"})
            return
        fields = []
        vals = []
        for key in ("display_name", "group_name", "status_note", "color"):
            if key in body:
                fields.append(f"{key}=?")
                vals.append(body[key])
        if "sort_order" in body:
            fields.append("sort_order=?")
            vals.append(int(body["sort_order"]))
        if "is_pinned" in body:
            fields.append("is_pinned=?")
            vals.append(1 if body["is_pinned"] else 0)
        fields.append("updated_at=?")
        vals.append(utc_now())
        vals.append(pid)
        conn = db()
        try:
            exists = conn.execute("SELECT id FROM profile_meta WHERE id=?", (pid,)).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO profile_meta(id, display_name, group_name, status_note, sort_order, is_pinned, updated_at) VALUES (?,?,?,?,?,?,?)",
                    (pid, body.get("display_name") or pid, body.get("group_name") or "OWNED", body.get("status_note") or "", int(body.get("sort_order") or 100), 1 if body.get("is_pinned") else 0, utc_now()),
                )
            else:
                conn.execute(f"UPDATE profile_meta SET {', '.join(fields)} WHERE id=?", vals)
            conn.execute(
                "INSERT INTO events(ts, kind, message) VALUES (?,?,?)",
                (utc_now(), "meta", f"Updated profile meta '{pid}'"),
            )
            conn.commit()
        finally:
            conn.close()
        self._json(200, {"ok": True})

    def patch_capability_meta(self, body: dict):
        cid = str(body.get("id") or "").strip()
        if not cid:
            self._json(400, {"error": "id required"})
            return
        conn = db()
        try:
            row = conn.execute("SELECT * FROM capability_meta WHERE id=?", (cid,)).fetchone()
            if not row:
                self._json(404, {"error": "capability not found — refresh inventory first"})
                return
            state = body.get("state", row["state"])
            enabled = body.get("enabled", row["enabled"])
            if isinstance(enabled, bool):
                enabled = 1 if enabled else 0
            gate = body.get("approval_gate", row["approval_gate"])
            notes = body.get("notes", row["notes"])
            conn.execute(
                "UPDATE capability_meta SET state=?, enabled=?, approval_gate=?, notes=?, updated_at=? WHERE id=?",
                (state, enabled, gate, notes, utc_now(), cid),
            )
            conn.execute(
                "INSERT INTO events(ts, kind, message) VALUES (?,?,?)",
                (utc_now(), "cap", f"Updated capability {cid} → {state}"),
            )
            conn.commit()
        finally:
            conn.close()
        self._json(200, {"ok": True})


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    PUBLIC.mkdir(parents=True, exist_ok=True)
    db().close()
    # warm cache
    try:
        get_inventory(force=True)
        print(f"[boot] inventory warm — profiles={_cache['inventory']['stats']['profile_count']}")
    except Exception as e:
        print(f"[boot] inventory warm failed: {e}")
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Hermes Profile Control listening on http://{HOST}:{PORT}")
    print(f"  auth user: {AUTH_USER}")
    print(f"  hermes home: {HERMES_HOME}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
        httpd.shutdown()


if __name__ == "__main__":
    main()
