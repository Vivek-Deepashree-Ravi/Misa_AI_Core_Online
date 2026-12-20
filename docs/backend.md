# Backend architecture

Misa runs as one Python desktop application in one Docker container. `bootstrap.py`
creates the shared state, Qt presentation adapter, Gemini provider, session manager,
and audio services. Qt runs on the main thread; an asyncio worker owns application
commands and sessions.

```text
misa_ai_core/
├── __main__.py
├── bootstrap.py
├── application/
│   ├── assistant.py
│   ├── session.py
│   ├── state.py
│   ├── events.py
│   └── briefing.py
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
│   ├── registry.py
│   ├── executor.py
│   ├── weather.py
│   ├── web_search.py
│   ├── market.py
│   ├── social.py
│   ├── home.py
│   ├── device.py
│   └── google_calendar.py
├── agents/
│   ├── files.py
│   ├── gmail.py
│   ├── history.py
│   ├── browser.py
│   └── whatsapp.py
├── tasks/
│   ├── repository.py
│   └── service.py
├── scheduling/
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
└── persona/
    └── system_prompt.txt
```

Every package also has an `__init__.py`.

## Component boundaries

| Component | Responsibility |
| --- | --- |
| `bootstrap.py` | Dependency wiring, Qt startup, worker lifecycle, PID cleanup, and SIGINT/SIGTERM handling |
| `application/assistant.py` | Conversation flow, command processing, instructions, and supervised audio/tool tasks |
| `application/session.py` | Connect, reconnect, discard closed connections, and cancel session work |
| `application/state.py` | Authoritative activity state, synchronized location, fresh clock context, and listening-state persistence |
| `application/events.py` | Plain command/event values and the presentation protocol |
| `application/briefing.py` | One-time personal welcome and optional local weather |
| `audio/` | Hardware capture/playback and stateful PCM resampling; no provider SDK or Qt imports |
| `providers/contracts.py` | Separate live-voice and text-generation interfaces plus normalized incoming events |
| `providers/gemini_live.py` | Gemini SDK configuration and audio/text/tool message translation |
| `providers/gemini_search.py` | Google-grounded search and Gemini social-question generation |
| `providers/openrouter.py` | Lazy helper client, text/JSON/vision calls, retries, and model fallback |
| `tools/registry.py` | Bind exposed schemas and application handlers together |
| `tools/executor.py` | Argument validation, response-suppression policy, concurrency limits, deadlines, and structured results |
| `tools/weather.py`, `web_search.py`, `market.py`, `social.py`, `home.py`, `device.py`, `desktop.py` | Existing integrations and bounded Linux desktop controls |
| `memory/repository.py` | Existing bounded JSON memory and prompt formatting |
| `tasks/repository.py` | Atomic JSON storage for tasks, projects, milestones, and draft plans |
| `tasks/service.py` | Recheck Google Calendar availability and activate approved time blocks |
| `scheduling/repository.py` | Atomic persistent storage for personal reminders and recurring schedules |
| `scheduling/service.py` | In-app reminder delivery and optional Calendar activation with explicit status |
| `tools/google_calendar.py` | PKCE desktop OAuth, private refresh-token storage, and Calendar API client |
| `agents/files.py` | File Agent restricted to configured workspace roots, backups, and a metadata-only audit log |
| `agents/gmail.py` | Gmail REST client with local PKCE OAuth, bounded reads, drafts, sends, and replies |
| `agents/browser.py` | Optional Playwright connection to an explicitly configured loopback Chromium DevTools endpoint |
| `agents/whatsapp.py` | WhatsApp Cloud API sending, contact resolution, signature-verified webhook and delivery metadata |
| `agents/history.py` | SQLite task/action history without tool arguments or message bodies |
| `memory/extraction.py` | Optional AI extraction, separate from storage; automatic extraction remains disabled |
| `config/` | Configuration and credential operations rooted at the project directory |
| `display/window.py`, `bridge.py` | Render Qt/WebEngine UI and translate commands/events across threads |

Provider SDK objects stay in provider adapters. The controller publishes plain
presentation events and accepts commands. The GUI's mute button queues a command;
the application persists it and publishes the resulting state. CLI updates use the
same persisted state file.

Tool requests run in managed session tasks, so a lookup does not pause reception
of incoming audio. Session cancellation cancels async tool tasks and obsolete
results are not delivered to a replacement connection. Cancelling a coroutine
waiting on a synchronous integration cannot stop that integration's running OS
thread or undo an action already sent. Completion after timeout is unverified;
there are no automatic retries of device actions.

## Docker and persistent data

The image still runs `python -u -m misa_ai_core`. `start_assistant.py` also invokes
`bootstrap.main()`. The launcher, desktop/audio mounts, host UID/GID, and environment
file remain supported. Compose uses an init process and allows 60 seconds for
cooperative shutdown before Docker enforces termination.

The root-level directories remain distinct from Python packages:

| Host directory | Container directory | Purpose |
| --- | --- | --- |
| `memory/` | `/app/memory` | Existing personal memory |
| `memory/tasks.json` | `/app/memory/tasks.json` | Projects, tasks, milestones, and pending plans |
| `memory/schedules.json` | `/app/memory/schedules.json` | Personal reminders, recurring schedules, and notification state |
| `config/` | `/app/config` | Existing local integration configuration |
| `config/google_calendar_token.json` | `/app/config/google_calendar_token.json` | Owner-only Google OAuth tokens |
| `runtime/` | `/app/runtime` | Listening state, process ID, and broker session |
| `workspace/` | `/app/workspace` | Writable root for File Agent operations |
| checkout | `/app/checkout` | Read/write project root available to File Agent |
| `config/gmail_token.json` | `/app/config/gmail_token.json` | Gmail OAuth token, mode 0600 |
| `config/whatsapp_contacts.json` | `/app/config/whatsapp_contacts.json` | Owner-maintained WhatsApp display-name to E.164 number mapping |
| `runtime/agent_tasks.sqlite3` | `/app/runtime/agent_tasks.sqlite3` | Local action history |
| `runtime/whatsapp_events.sqlite3` | `/app/runtime/whatsapp_events.sqlite3` | WhatsApp IDs, recipient metadata, and delivery status only |

## Agent configuration and boundaries

Set `MISA_FILE_ROOTS=/app/workspace:/app/checkout` to define File Agent roots.
The File Agent blocks common credential paths, writes atomically, keeps recovery
copies for replacement/deletion, and requires explicit confirmation for replacing
existing files, restoring over a file, and deleting. Backups and audit records are
stored below `runtime/`; the audit log records paths and operation outcomes, not
file contents.

For Gmail, enable Gmail API in a Google Cloud project, configure the OAuth consent
screen, and create a **Desktop app** OAuth client. Set `GOOGLE_OAUTH_CLIENT_ID`,
optional `GOOGLE_OAUTH_CLIENT_SECRET`, and
`GOOGLE_GMAIL_REDIRECT_URI=http://127.0.0.1:8766/gmail/oauth2callback`. Keep the
redirect URI aligned with the local callback configured here; Google supports the
loopback redirect flow for desktop clients. Misa requests `gmail.readonly` and
`gmail.compose`. The first connect action presents a consent URL; after consent,
Google redirects to the local callback. OAuth token storage is a local mode-0600
file, not encrypted at rest. Gmail send and reply actions require explicit approval.

For WhatsApp, copy `config/whatsapp_contacts.example.json` to
`config/whatsapp_contacts.json`, replace its placeholder with owner-approved
contacts, and set `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`,
`WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, and `WHATSAPP_GRAPH_API_VERSION`.
The webhook listens on loopback at `MISA_WHATSAPP_WEBHOOK_PORT` and expects
`/webhook/whatsapp`; expose it through a separately configured HTTPS reverse proxy.
Outgoing sends require explicit approval and use exact contact mappings. Incoming
webhooks retain message IDs/status metadata only; inbound text is not given to the
general-purpose assistant. Configure approved templates and respect Meta's
messaging windows and applicable business policies.

For browser control, launch a trusted Chromium instance with remote debugging bound
to loopback and set `MISA_BROWSER_CDP_URL` to its `/json/version` endpoint. Misa
does not start a browser or expose the DevTools port. When unset, browser DOM
automation reports unavailable and desktop OCR/control remains available.

The central model-facing router remains Gemini Live's existing tool selection and
`ToolExecutor` validation/deadline layer. Tool calls are individually logged in
SQLite; this release does not yet implement a durable multi-step planner, pause/
resume, or cancellation UI. Calendar continues to use the existing Calendar
integration and local schedules rather than introducing a second calendar store.

Moving `settings.py` into `misa_ai_core/config/` does not move `.env` or these data
files. Existing secrets and saved memory are not rewritten by the migration.

Rebuild to install the new source layout into the image:

```bash
docker compose up -d --build misa
```

The Angel CLI module is now `misa_ai_core.tools.market`. The public model-facing
tool name remains `angel_market`.

## Checks

Use Python 3.11, matching the Docker image. Install the formatter with
`python -m pip install -r requirements-dev.txt`, then run:

```bash
python -m ruff check misa_ai_core start_assistant.py setup.py assistantctl
python -m ruff check --select I misa_ai_core start_assistant.py setup.py assistantctl
python -m ruff format --check misa_ai_core start_assistant.py setup.py assistantctl
python -m unittest discover -s tests -v
docker compose config --quiet
```

The tests cover broker data, laptop controls, tool validation/deadlines, mute
persistence, ongoing receive processing during tool work, stale session results,
reconnect cleanup, audio resource cleanup, and optional SDK/Qt imports. SDK/Qt
checks skip when their dependencies are absent on the host; they run in the image.
No tests require a live provider request or physical audio device.

Existing limitations outside this migration include the broad voice-mute pattern,
credential-file rewriting that retains only selected settings, and fuzzy Home
Assistant targeting. Memory remains JSON storage; this migration does not replace
it with a database.
