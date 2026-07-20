# Hermes Profile Control

Live, mobile-first control panel for [Hermes Agent](https://github.com/NousResearch/hermes-agent) profiles.

Track profiles, capabilities, MCPs, platforms, plugins, and skills from one place — desktop or phone (PWA / Add to Home Screen).

![License: MIT](https://img.shields.io/badge/license-MIT-blue)

## Features

- **Living inventory** — rescans `HERMES_HOME` + `gateway_state.json` (auto ~30s, manual refresh)
- **Profiles** — default home + named profiles under `HERMES_HOME/profiles/`
- **Capabilities** — MCP servers, platforms, toolsets, plugins, skill bundles with editable approval gates / states
- **Skills** — searchable cross-profile skill index
- **Fleet labels** — sidebar groups (FRIENDLIES / OWNED / SCRUTINY / LEGACY) for optional tracked labels
- **Dashboard plugin** — optional reverse-proxy mount on the Hermes dashboard (port 4860)
- **PWA** — installable standalone shell for phone / tablet

## Requirements

- Python 3.10+
- A Hermes Agent install with `HERMES_HOME` set (default: `~/.hermes`)
- Optional: Hermes dashboard for plugin embedding

## Quick start (standalone)

```bash
git clone https://github.com/dank0296/hermes-profile-control.git
cd hermes-profile-control
export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
bash scripts/start.sh
```

Open:

- Local: `http://127.0.0.1:4871/`
- LAN / Tailscale: `http://<host-ip>:4871/`

### Auth

Uses the same basic-auth style credentials as the Hermes dashboard when present:

- `$HERMES_HOME/.dashboard_auth` (`username=` / `password=`), or
- env: `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` / `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD`, or
- defaults for local-only testing (change these before exposing the port)

Public (no auth): `GET /api/health`

## Install on phone / tablet

1. Open the URL in **Safari (iOS)** or **Chrome (Android)**
2. Sign in
3. **iOS:** Share → **Add to Home Screen**
4. **Android Chrome:** menu → **Install app** / **Add to Home Screen**
5. Launch from the home-screen icon (standalone)

## Dashboard plugin (optional)

If you already publish the Hermes dashboard (e.g. port 4860) and cannot expose 4871:

1. Copy `dashboard/` + `plugin.yaml` into your Hermes plugins directory as `profile-control/`
2. Enable the plugin in Hermes config
3. Keep `server.py` running on `127.0.0.1:4871`
4. Open the **Profile Control** tab in the dashboard

The plugin reverse-proxies the app under `/api/plugins/profile-control/` and rewrites asset paths for the plugin prefix.

## API

| Endpoint | Auth | Notes |
|----------|------|--------|
| `GET /api/health` | no | Liveness |
| `GET /api/inventory` | yes | Full merged view |
| `POST /api/refresh` | yes | Force rescan |
| `POST /api/profile-meta` | yes | Edit label / group / note |
| `POST /api/capability-meta` | yes | Edit gate / state |
| `POST /api/profiles` | yes | Add fleet label (sidebar only) |
| `POST /api/login` | no | Cookie session login |

## Configuration

| Env var | Default | Meaning |
|---------|---------|---------|
| `HERMES_HOME` | `~/.hermes` | Hermes data root to scan |
| `PROFILE_CONTROL_HOST` | `0.0.0.0` | Bind address |
| `PROFILE_CONTROL_PORT` | `4871` | Bind port |
| `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` | (file/default) | Basic auth user |
| `HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` | (file/default) | Basic auth password |

Data written by the app (local only, not committed):

- `data/control.db` — labels, capability overrides, events
- `data/inventory.json` — last scan cache

## Watchdog

```bash
# cron every minute
* * * * * /path/to/hermes-profile-control/scripts/watchdog.sh
```

## Project layout

```
.
├── server.py              # Inventory scanner + HTTP API + static server
├── public/                # PWA shell (HTML/CSS/JS)
├── scripts/               # start + watchdog helpers
├── dashboard/             # Optional Hermes dashboard plugin
│   ├── plugin_api.py      # Reverse proxy
│   ├── manifest.json
│   └── dist/index.js      # Tab iframe mount
└── plugin.yaml
```

## Security notes

- Do **not** expose port 4871 to the public internet without auth and TLS.
- Prefer binding to Tailscale / localhost and embedding via the dashboard plugin.
- Fleet labels are metadata only — they do not create Hermes profiles on disk.
- This repo contains **no** personal inventory dumps, session data, or credentials.

## License

MIT — see [LICENSE](LICENSE).

## Related

- [Hermes Agent](https://github.com/NousResearch/hermes-agent)
- Docs: https://hermes-agent.nousresearch.com/docs

## Privacy

This repository ships **code only**. It does not include:

- Hermes home directories or inventory dumps
- credentials, tokens, session cookies, or `.dashboard_auth`
- personal profile labels, chat IDs, IPs, or operator notes

Runtime data stays local under `./data/` (gitignored) on each install.

