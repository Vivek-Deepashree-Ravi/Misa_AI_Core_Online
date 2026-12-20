# Misa AI Core

**A personal voice assistant for Linux laptops, built with Python, Gemini Live, a Qt desktop interface, and Docker.**

Misa combines spoken conversation, typed messages, a live clock and weather HUD,
personal memory, and optional integrations for web search, social analytics,
market data, and Home Assistant.

The application runs in **one Docker container** and opens a native desktop
window on your laptop. Voice and AI requests use online providers; Docker packages
the application and its dependencies.

> Development status: the backend has been reorganized into application, audio,
> provider, tool, storage, configuration, and display modules. The current code
> passes 57 automated tests in the Python 3.11 Docker image. Live voice and
> desktop rendering still require verification on the target laptop.

## Contents

- [Features](#features)
- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Project structure](#project-structure)
- [Configuration](#configuration)
- [Tools and integrations](#tools-and-integrations)
- [Listening and audio controls](#listening-and-audio-controls)
- [Memory and persistent data](#memory-and-persistent-data)
- [Docker operations](#docker-operations)
- [Development and testing](#development-and-testing)
- [Troubleshooting](#troubleshooting)
- [Current limitations](#current-limitations)
- [Data handling](#data-handling)

## Features

- **Live voice conversation** through Gemini Live, with microphone capture and
  speaker playback.
- **Desktop interface** built with PyQt6 WebEngine, HTML, CSS, and JavaScript.
- **Text conversation** with a composer, conversation bubbles, and an animated orb.
- **Local context HUD** showing time, date, approximate location, and three days
  of forecast cards.
- **Weather data** from Open-Meteo, including current conditions, hourly data,
  seven-day forecast data, cached results, and forecast-derived notifications.
- **Sourced public-information lookup** using Gemini Google Search grounding,
  with DDGS fallback when grounding is unavailable or lacks usable sources.
- **Personal memory** saved locally and included in new conversation sessions.
- **Task and project dashboard** for priorities, deadlines, milestones, progress, and owner-approved project plans.
- **Google Calendar tools** for authorized event reads, availability checks, and routine scheduling with conflict checks.
- **Persistent personal reminders and recurring schedules** with configurable advance notices, clear pending Calendar status, and no unsupported phone-alarm claims.
- **Optional integrations** for Zernio analytics, read-only Angel One market data,
  and Home Assistant lights and switches.
- **Laptop audio controls** for the default PulseAudio/PipeWire output.
- **Voice-driven desktop control** for reading visible screen text with local OCR,
  then using the mouse, keyboard, and scrolling in the shared Linux X11 desktop.
- **File Agent** for approved-root file search, PDF/Excel/Word handling, edits,
  recovery copies, and operation audit metadata.
- **Gmail Agent** for read/search and explicitly approved sends/replies through
  Google's Gmail API.
- **WhatsApp Business Cloud API** for approved outgoing messages and documents,
  contact mappings, webhook verification, and delivery status metadata.
- **Optional browser automation** through a Chromium DevTools endpoint configured
  on loopback, plus an agent activity panel and desktop preview.
- **Managed session lifecycle** with reconnects, tool deadlines, and cooperative
  shutdown.

## Quick start

### Requirements

- A Linux laptop with a graphical desktop; the supplied deployment targets
  Ubuntu/Debian-style environments.
- Docker Engine and the Docker Compose plugin.
- X11, or a desktop session with working XWayland access through `DISPLAY`.
- PulseAudio, or PipeWire with PulseAudio compatibility.
- The `xhost` command on the host.
- A microphone, speakers, and internet access.
- A Gemini API key with access to a compatible Live model.

OpenRouter, Zernio, Home Assistant, and Angel One credentials are needed only for
features that use those services. Provider availability, limits, and costs depend
on your account and configured models.

### 1. Configure your checkout

Open a terminal in the project directory. For a fresh setup:

```bash
cp .env.example .env
chmod 600 .env
```

If `.env` already exists, edit that file instead of overwriting it.

Set the Gemini key and audio options:

```dotenv
GEMINI_API_KEY=your-gemini-api-key
GEMINI_LIVE_MODEL=gemini-3.1-flash-live-preview

MISA_INPUT_DEVICE=pulse
MISA_OUTPUT_DEVICE=pulse
MISA_INPUT_DEVICE_RATE=48000
MISA_OUTPUT_DEVICE_RATE=48000
```

The model ID is the repository's default, not a guarantee of current provider
availability. Use a Live-compatible model enabled for your account.

Fill in optional credentials only for integrations you use. Remove or empty
unused placeholder values in the copied example file.

Gmail and WhatsApp setup, OAuth redirect registration, approved file roots, and
the optional browser endpoint are documented in [docs/backend.md](docs/backend.md).
For WhatsApp, copy `config/whatsapp_contacts.example.json` to
`config/whatsapp_contacts.json` and populate it with exact, owner-approved contact
mappings. The webhook needs an HTTPS reverse proxy to reach the loopback listener.

### 2. Start from your laptop's desktop session

```bash
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
bash run-docker.sh
```

The launcher checks the display and audio socket, creates persistent directories,
derives your user/group IDs, grants the local user X11 access, and starts Compose
with a build. It runs in the foreground so you can see application logs.

Misa opens a fullscreen desktop window. Press **F11** to switch between fullscreen
and normal window modes.

The Compose service is **`misa`**, the image is **`misa-ai-core:latest`**, and the
container is **`misa-ai`**. This project does not expose a browser chat server or
application web port.

### 3. Check startup

In another terminal:

```bash
docker compose ps -a
docker compose logs --tail=100 misa
```

Connection and audio startup messages include:

```text
[Misa] Connected
[Audio] Mic stream open
[Audio] Playback started
```

A successful Qt bridge connection alone does not establish a working AI session.

## Architecture

Misa uses a **modular monolith**: one application and one container, with explicit
boundaries between conversation logic, providers, hardware, tools, and presentation.

```mermaid
flowchart TD
    subgraph Laptop[Linux laptop]
        Display[Display server]
        Sound[PulseAudio / PipeWire]
        Data[Persistent memory, config, runtime]
        subgraph Container[Docker container]
            UI[Qt window + web frontend]
            App[Assistant controller]
            Session[Session manager]
            Audio[Audio capture and playback]
            Providers[AI provider adapters]
            Tools[Tool registry and executor]
            Memory[Memory repository]
            UI <-->|Commands and events| App
            App --> Session
            Session --> Providers
            App <--> Audio
            App --> Tools
            App --> Memory
        end
        Display <--> UI
        Sound <--> Audio
        Data <--> Memory
    end
    Providers <--> AI[Gemini / OpenRouter]
    Tools --> Services[Search, weather, market, social, home, laptop controls]
```

- **Qt runs on the main thread.** The backend owns an asyncio event loop on a
  worker thread and communicates with the interface using commands and events.
- **The application owns assistant state.** UI, voice, and CLI listening controls
  use the same persisted state transition.
- **Provider adapters own SDK objects.** Application code uses plain audio, text,
  tool calls, and normalized events.
- **Tools run in supervised session tasks.** Slow lookups do not pause the receive
  loop. Results from an obsolete connection are discarded after reconnecting.
- **Shutdown is cooperative.** SIGINT/SIGTERM request cancellation and cleanup;
  Compose provides an init process and a 60-second shutdown grace period.
- **Desktop control is bounded.** It uses the shared X11 session to inspect
  visible screen text with local OCR, ask the desktop launcher to open an app by
  name, and perform mouse, keyboard, and scroll actions. App launching tries the host
  desktop's Super search and Alt+F2 launchers and checks for a matching window title.
  It does not identify icons or understand images. Screenshot pixels stay in the
  container, while OCR text is sent to the configured AI model as tool output.
  Misa asks before consequential actions such as sending, publishing, deleting,
  buying, or installing; passwords, payment details, and one-time codes must not
  be typed.

See [the backend guide](docs/backend.md) for component responsibilities and
[the frontend guide](docs/frontend.md) for assets and bridge behavior.

## Project structure

```text
Misa_AI_Core/
├── Dockerfile
├── compose.yaml
├── run-docker.sh
├── .env.example
├── requirements.txt
├── requirements-dev.txt
├── pyproject.toml
├── assistantctl
├── start_assistant.py
├── docs/
│   ├── backend.md
│   └── frontend.md
├── tests/
├── memory/                         # Persistent user data
├── config/                         # Persistent integration configuration
├── runtime/                        # Listening state, PID, broker session
└── misa_ai_core/
    ├── __main__.py
    ├── bootstrap.py                # Compose dependencies and start the app
    ├── application/
    │   ├── assistant.py            # Conversation and command coordination
    │   ├── session.py              # Connect, reconnect, and clean up sessions
    │   ├── state.py                # Shared state, clock, listening persistence
    │   ├── events.py               # Commands and presentation events
    │   └── briefing.py             # Personal welcome and optional weather
    ├── audio/
    │   ├── capture.py
    │   ├── playback.py
    │   └── resampling.py
    ├── providers/
    │   ├── contracts.py
    │   ├── gemini_live.py
    │   ├── gemini_search.py
    │   └── openrouter.py
    ├── tools/
    │   ├── registry.py             # Tool schemas and handler bindings
    │   ├── executor.py             # Validation, policy, deadlines, results
    │   ├── weather.py
    │   ├── web_search.py
    │   ├── market.py
    │   ├── social.py
    │   ├── home.py
    │   ├── device.py
    │   └── google_calendar.py
    ├── tasks/
    │   ├── repository.py
    │   └── service.py
    ├── memory/
    │   ├── repository.py
    │   └── extraction.py
    ├── config/
    │   ├── settings.py
    │   └── credentials.py
    ├── display/
    │   ├── window.py
    │   ├── bridge.py
    │   └── web/
    │       ├── index.html
    │       ├── app.js
    │       ├── style.css
    │       ├── hud.js
    │       └── hud.css
    └── persona/
        └── system_prompt.txt
```

Python packages also contain `__init__.py` files. The root-level `config/` and
`memory/` data directories are separate from the Python packages with those names.

## Configuration

Settings load from legacy `config/api_keys.json`, then nonempty `.env` values,
then supported nonempty process-environment overrides. Docker Compose supplies
`.env` values to the container environment.

| Variable | Purpose | Default / requirement |
| --- | --- | --- |
| `GEMINI_API_KEY` | Live voice and Gemini helper authentication | Required for voice |
| `GEMINI_LIVE_MODEL` | Gemini Live model | `gemini-3.1-flash-live-preview` |
| `GEMINI_SEARCH_MODEL` | Grounded search model | `gemini-3.8-flash` |
| `OPENROUTER_API_KEY` | Optional text/JSON/vision helpers | Required when those helpers are called |
| `MISA_TIMEZONE` | Clock fallback before IP timezone is available | `Asia/Kolkata` |
| `MISA_INPUT_DEVICE` | Microphone device name or numeric index | `pulse` |
| `MISA_OUTPUT_DEVICE` | Speaker device name or numeric index | `pulse` |
| `MISA_INPUT_DEVICE_RATE` | Input-device sample rate | `48000` |
| `MISA_OUTPUT_DEVICE_RATE` | Output-device sample rate | `48000` |
| `ZERNIO_API_KEY` | Instagram/TikTok analytics | Optional |
| `HOME_ASSISTANT_URL` | Home Assistant base URL | Optional |
| `HOME_ASSISTANT_TOKEN` | Home Assistant access token | Optional |
| `GOOGLE_OAUTH_CLIENT_ID` | Google Calendar desktop OAuth client ID | Optional |
| `GOOGLE_OAUTH_CLIENT_SECRET` | Desktop OAuth client secret, when supplied by Google | Optional |
| `GOOGLE_OAUTH_REDIRECT_URI` | Local OAuth callback URI | `http://127.0.0.1:8765/oauth2callback` |
| `ANGEL_API_KEY` | Angel One SmartAPI key | Optional |
| `ANGEL_CLIENT_CODE` | Broker account identifier | Required for Angel integration |
| `ANGEL_CLIENT_PUBLIC_IP` | Public IP sent with broker requests | Required for Angel integration |
| `ANGEL_CLIENT_LOCAL_IP` | Local IP sent with broker requests | `127.0.0.1` |

Use `default` for an audio device to select the system default. Input is resampled
to 16 kHz for Gemini; 24 kHz response audio is resampled to your output-device rate.

The voice is currently **Leda**, configured in
[`providers/gemini_live.py`](misa_ai_core/providers/gemini_live.py). A `MISA_VOICE`
setting is not implemented. OpenRouter model pools live in
[`providers/openrouter.py`](misa_ai_core/providers/openrouter.py).

Prefer manual `.env` editing: the existing credential-writing helper retains only
selected keys and can remove unrelated model/audio settings. Recreate the
container after environment changes.

## Tools and integrations

| Model-facing tool | Purpose | Backend |
| --- | --- | --- |
| `get_current_context` | Fresh time/date and approximate location | Application state + weather location |
| `get_current_weather` | Current weather with available forecast metadata | Open-Meteo |
| `web_search` | Current public facts, news, and source links | Gemini grounding → DDGS fallback |
| `social_insights` | Connected-account analytics | Zernio; Gemini for free-form questions |
| `angel_market` | Read-only broker snapshots and requested holdings | Angel One SmartAPI |
| `device_controls` | Listening mode, speaker mute, and default output volume | Application state + `pactl` |
| `home_control` | Light/switch status and supported actions | Home Assistant |
| `save_memory` | Durable personal facts and preferences | Local JSON repository |
| `task_planning` | Owner-approved project plans, task tracking, and progress | Local task JSON + Google Calendar |
| `calendar_management` | Calendar events, availability, scheduling, and reminders | Google Calendar API via local OAuth |
| `shutdown_misa` | Close the assistant | Application shutdown command |

Tool declarations and handlers are registered together in
[`tools/registry.py`](misa_ai_core/tools/registry.py). The executor validates
arguments, enforces response-suppression policy, limits concurrency, applies
per-tool deadlines, and returns structured success/failure results.

### Current information

Search requires usable source information from Gemini grounding. If that is
missing, DDGS is attempted. If both paths fail, the tool returns an explicit
failure. A retrieval timestamp identifies when data was fetched; it does not prove
an article or event is recent. Fresh clock context is separate from live research.

### Weather and startup briefing

Location is estimated through public-IP geolocation. Open-Meteo supplies current
conditions, hourly forecasts, and seven daily summaries; the HUD displays three
daily cards. A standalone `get_weather_forecast` model tool is not registered.

The startup welcome can include a brief local weather note. It is skipped if
Sonu starts a conversation or mutes the assistant while the lookup is running.
Weather notifications are forecast-derived heads-ups, not official emergency
alerts.

### Angel One

The integration supports symbol searches, quote/watchlist snapshots, historical
candles, and explicitly requested holdings. It does not support order placement.

Log in locally after configuring broker settings:

```bash
docker compose exec misa python -m misa_ai_core.tools.market login
```

PIN and TOTP are entered in the terminal. See [ANGEL-SETUP.md](ANGEL-SETUP.md) for
setup details and the read-only command reference.

### Laptop controls

Audio commands use the current PulseAudio/PipeWire environment and default output
sink. Fixed speaker addresses and the previous unused brightness-state controls
have been removed. General desktop automation and laptop screen-brightness control
are not implemented.

## Listening and audio controls

Use the microphone button, voice commands, or the CLI:

```bash
python3 assistantctl status
python3 assistantctl mute
python3 assistantctl unmute
```

The host CLI reads and writes the same `runtime/listening_state.json` file mounted
into the container. Listening starts unmuted on each process launch.

**Listening mute suppresses responses and most tools; microphone audio continues
to be sent to Gemini for wake recognition.** Stop the container or disable capture
at the operating-system/hardware level when you need microphone privacy.

Saying **“Misa”** while muted wakes the assistant through transcript detection.
Speaker mute is a separate action that affects audio output.

## Memory and persistent data

| Host path | Container path | Contents |
| --- | --- | --- |
| `memory/` | `/app/memory` | Personal memory and social follower snapshots |
| `config/` | `/app/config` | Local integration configuration |
| `runtime/` | `/app/runtime` | Listening state, PID, and broker session |

Personal facts are stored in `memory/long_term.json`. Values are bounded, and
older entries are trimmed when the serialized memory exceeds roughly 2,200
characters. Memory is included when a new AI session starts; saving a fact does
not automatically refresh an already-open session's system instructions.

Automatic OpenRouter conversation extraction remains disabled. Explicit
`save_memory` calls remain available. Storage is a small JSON repository; no RAG
index or vector database is configured.

Bind-mounted data survives image rebuilds and container removal. Stop Misa before
copying these directories for a consistent backup.

Tasks and projects are stored in `memory/tasks.json`. Google OAuth refresh tokens
are stored in `config/google_calendar_token.json` with owner-only file permissions.
Create a Google OAuth **Desktop app** client, enable Google Calendar API, and set
the client ID and optional secret in `.env`. Then select **Tasks → Connect Google
Calendar**. Calendar reads, availability checks, and writes require OAuth consent.
Project plans remain drafts until you approve them. The dashboard shows a
copyable authorization URL; open it in your host browser to complete OAuth.

## Docker operations

Run commands from the project root:

```bash
# Check the container and follow logs.
docker compose ps -a
docker compose logs -f misa

# Restart the current container configuration.
docker compose restart misa

# Apply environment/Compose changes to an existing image.
docker compose up -d --force-recreate misa

# Rebuild after source or dependency changes.
docker compose up -d --build misa

# Stop and remove the container; bind-mounted data remains.
docker compose down
```

The restart policy is `"no"`; Misa does not automatically restart after the
container exits. A restart alone does not install changed source code or apply
new environment values.

The launcher derives your UID/GID. If using direct Compose commands with user IDs
that differ from the defaults, export the corresponding values in that shell:

```bash
export HOST_UID="$(id -u)"
export HOST_GID="$(id -g)"
export AUDIO_GID="$(getent group audio | cut -d: -f3)"
export AUDIO_GID="${AUDIO_GID:-$HOST_GID}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$HOST_UID}"
```

The image copies application source at build time. Source is not bind-mounted by
the normal Compose configuration.

## Development and testing

Python **3.11** is the application target, matching the Docker image. The PCM
converter currently uses `audioop`; Python 3.13+ compatibility is not implemented.

Install runtime and development dependencies in your development environment:

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Check backend code and run tests:

```bash
python -m ruff check misa_ai_core start_assistant.py setup.py assistantctl
python -m ruff check --select I misa_ai_core start_assistant.py setup.py assistantctl
python -m ruff format --check misa_ai_core start_assistant.py setup.py assistantctl
python -m unittest discover -s tests -v
docker compose config --quiet
```

To organize imports and apply formatting:

```bash
python -m ruff check --select I --fix misa_ai_core start_assistant.py setup.py assistantctl
python -m ruff format misa_ai_core start_assistant.py setup.py assistantctl
```

The current suite covers broker data, laptop audio commands, tool validation and
deadlines, mute persistence, receive-loop responsiveness during tool work, stale
session results, reconnect cleanup, and audio resource cleanup. SDK/Qt checks skip
when those dependencies are absent on the host.

The architecture refactor was also tested against the existing Docker image with
networking disabled, source mounted read-only, and no physical audio devices:

```bash
docker run --rm --network none --read-only --tmpfs /tmp \
  --mount type=bind,src="$PWD",dst=/app,readonly \
  --workdir /app --env PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python misa-ai-core:latest \
  -m unittest discover -s tests -v
```

All **36 tests passed** in that validation, including Google SDK configuration
and Qt imports. This does not establish live model access, physical audio quality,
or visual correctness in the desktop window.

For direct local startup with desktop/audio dependencies installed:

```bash
python -m misa_ai_core
```

### Where to make changes

| Change | Location |
| --- | --- |
| Personality and response instructions | `misa_ai_core/persona/system_prompt.txt` |
| Conversation behavior | `misa_ai_core/application/assistant.py` |
| Startup welcome | `misa_ai_core/application/briefing.py` |
| Connection/reconnect behavior | `misa_ai_core/application/session.py` |
| AI provider integration | `misa_ai_core/providers/` |
| Add or register a tool | `misa_ai_core/tools/registry.py` and the relevant handler |
| Interface markup and interactions | `misa_ai_core/display/web/index.html`, `app.js` |
| Orb/chat/control appearance | `misa_ai_core/display/web/style.css` |
| Clock/weather HUD | `misa_ai_core/display/web/hud.js`, `hud.css` |
| Qt bridge and window behavior | `misa_ai_core/display/bridge.py`, `window.py` |

## Troubleshooting

| Symptom | Checks |
| --- | --- |
| No desktop window | Run from the graphical session; check `DISPLAY`, `/tmp/.X11-unix`, and logs. Use the launcher for X11 authorization. |
| Missing microphone or speaker | Check the PulseAudio socket, configured device names/rates, and `/dev/snd` access. Run `docker compose exec misa python -m sounddevice`. |
| Repeated reconnects | Check Gemini credentials, configured Live model access, connectivity, and audio-device errors. |
| Wrong location or timezone | Location is approximate via IP and can differ under VPNs. `MISA_TIMEZONE` supplies the fallback clock zone, not a location override. |
| Search/weather unavailable | Check connectivity and provider logs. Failed retrieval does not establish verified current information. |
| Code changes do not appear | Rebuild the image with `docker compose up -d --build misa`. |
| Credential changes do not apply | Recreate the container; restarting it retains its previous environment. |
| Volume control fails | Check the PulseAudio/PipeWire connection. Audio helpers report failures instead of announcing success. |

## Current limitations

- Voice mute detection matches broad phrases; a speaker-mute request can also
  trigger assistant response suppression.
- Microphone input is gated during playback; seamless interruption is not
  implemented.
- Home Assistant fuzzy target matching can select multiple devices, and an empty
  target can select all lights. Review target names before using these controls.
- A tool deadline or cancelled async task cannot stop an already-running
  synchronous integration thread or undo an action already submitted. Completion
  after timeout is unverified; device actions are not automatically retried.
- Credential persistence through `write_env()` retains only selected keys.
- Runtime dependencies are not fully pinned, so later image builds can resolve
  different versions.
- OpenRouter retries across its model pool; invalid credentials can delay the
  final failure. Helper initialization is lazy and does not block application
  imports when no OpenRouter key is configured.
- There is no local inference fallback, general desktop automation, or connected
  Agents Office workflow in this repository.

## Data handling

Audio and relevant conversation context are sent to configured online providers.
Local memory can be included in AI prompts; storing it locally does not prevent
that context from leaving the laptop.

Keep `.env`, integration credentials, broker sessions, and personal memory out of
version control. The Docker build context excludes the configured secret/data
patterns. Logs can contain provider or integration details; inspect and redact
logs before sharing them.

The container uses host networking and desktop/audio access. Treat this checkout
and its dependencies as trusted application code with access to your user session.

## Attribution and license

Misa AI Core was adapted from
[Omarvscape / Jarvis](https://github.com/amrselim95/Omarvscape---Jarvis).

No standalone `LICENSE` file is present in this checkout. Review upstream terms
and establish the project's license before redistribution.
