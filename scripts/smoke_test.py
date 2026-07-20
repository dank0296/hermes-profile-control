#!/usr/bin/env python3
"""Smoke test Profile Control without printing secrets."""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

PORT = int(os.environ.get("PROFILE_CONTROL_PORT", "4871"))
BASE = f"http://127.0.0.1:{PORT}"


def main() -> int:
    health = urllib.request.urlopen(f"{BASE}/api/health", timeout=5).read()
    print("health", health.decode()[:120])

    # Optional authenticated inventory if credentials provided via env
    user = os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_USERNAME", "")
    pw = os.environ.get("HERMES_DASHBOARD_BASIC_AUTH_PASSWORD", "")
    if user and pw:
        req = urllib.request.Request(
            f"{BASE}/api/login",
            data=json.dumps({"username": user, "password": pw}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=10)
        # cookie jar not used; rely on proxy header for local smoke
        req = urllib.request.Request(
            f"{BASE}/api/inventory",
            headers={"X-Hermes-Plugin-Proxy": "1"},
        )
        inv = json.loads(urllib.request.urlopen(req, timeout=30).read())
        stats = inv.get("stats") or {}
        print(
            "inventory",
            "profiles=",
            stats.get("profile_count"),
            "caps=",
            stats.get("capability_count"),
            "skills=",
            stats.get("skill_count"),
        )
    else:
        req = urllib.request.Request(
            f"{BASE}/api/inventory",
            headers={"X-Hermes-Plugin-Proxy": "1"},
        )
        inv = json.loads(urllib.request.urlopen(req, timeout=30).read())
        stats = inv.get("stats") or {}
        print(
            "inventory",
            "profiles=",
            stats.get("profile_count"),
            "caps=",
            stats.get("capability_count"),
            "skills=",
            stats.get("skill_count"),
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print("FAIL", e, file=sys.stderr)
        raise SystemExit(1)
