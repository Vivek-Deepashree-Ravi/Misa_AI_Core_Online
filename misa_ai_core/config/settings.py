"""Load application configuration and persist supported provider credentials."""

import json
import os
import sys
from pathlib import Path


def base_dir() -> Path:
    """Return the project directory or the packaged executable directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[2]


BASE_DIR = base_dir()
ENV_FILE = BASE_DIR / ".env"
LEGACY_JSON_FILE = BASE_DIR / "config" / "api_keys.json"


KEY_ALIASES = {
    "ANGEL_API_KEY": "angel_api_key",
    "ANGEL_CLIENT_CODE": "angel_client_code",
    "ANGEL_CLIENT_PUBLIC_IP": "angel_client_public_ip",
    "ANGEL_CLIENT_LOCAL_IP": "angel_client_local_ip",
    "GEMINI_API_KEY": "gemini_api_key",
    "OPENROUTER_API_KEY": "openrouter_api_key",
    "ZERNIO_API_KEY": "zernio_api_key",
    "HOME_ASSISTANT_URL": "home_assistant_url",
    "HOME_ASSISTANT_TOKEN": "home_assistant_token",
    "OS_SYSTEM": "os_system",
}


def _parse_env_file(path: Path = ENV_FILE) -> dict:
    """Read simple key/value settings from the local environment file."""
    data = {}
    if not path.exists():
        return data
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        data[key] = value
    return data


def _load_legacy_json() -> dict:
    """Load legacy credentials, returning an empty mapping on failure."""
    if not LEGACY_JSON_FILE.exists():
        return {}
    try:
        return json.loads(LEGACY_JSON_FILE.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def get_config() -> dict:
    """Merge legacy settings, nonempty file values, and supported environment overrides."""
    config = {}
    legacy = _load_legacy_json()
    for env_key, legacy_key in KEY_ALIASES.items():
        if legacy.get(legacy_key):
            config[env_key] = str(legacy[legacy_key]).strip()

    env_file = _parse_env_file()
    config.update({k: v for k, v in env_file.items() if v})

    for env_key in set(KEY_ALIASES) | {
        "GEMINI_LIVE_MODEL",
        "GEMINI_SEARCH_MODEL",
        "MISA_TIMEZONE",
        "MISA_INPUT_DEVICE",
        "MISA_OUTPUT_DEVICE",
        "MISA_INPUT_DEVICE_RATE",
        "MISA_OUTPUT_DEVICE_RATE",
        "GOOGLE_OAUTH_CLIENT_ID",
        "GOOGLE_OAUTH_CLIENT_SECRET",
        "GOOGLE_OAUTH_REDIRECT_URI",
        "GOOGLE_GMAIL_REDIRECT_URI",
        "MISA_FILE_ROOTS",
        "MISA_BROWSER_CDP_URL",
        "WHATSAPP_ACCESS_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_APP_SECRET",
        "WHATSAPP_VERIFY_TOKEN",
        "WHATSAPP_GRAPH_API_VERSION",
        "MISA_WHATSAPP_WEBHOOK_PORT",
    }:
        if os.getenv(env_key):
            config[env_key] = os.environ[env_key].strip()

    return config


def get_secret(name: str, default: str = "") -> str:
    """Return a trimmed configuration value or the supplied default."""
    return str(get_config().get(name, default) or "").strip()


def require_secret(name: str) -> str:
    """Return a required credential or raise a configuration error."""
    value = get_secret(name)
    if not value:
        raise RuntimeError(
            f"{name} is not configured. Create a .env file from .env.example."
        )
    return value


def write_env(
    gemini_api_key: str, openrouter_api_key: str, zernio_api_key: str = ""
) -> None:
    """Rewrite credentials while retaining the explicitly supported integration keys."""
    existing = _parse_env_file()
    lines = [
        f"GEMINI_API_KEY={gemini_api_key.strip()}",
        f"OPENROUTER_API_KEY={openrouter_api_key.strip()}",
    ]
    if zernio_api_key.strip():
        lines.append(f"ZERNIO_API_KEY={zernio_api_key.strip()}")
    elif existing.get("ZERNIO_API_KEY"):
        lines.append(f"ZERNIO_API_KEY={existing['ZERNIO_API_KEY']}")

    for key in (
        "HOME_ASSISTANT_URL",
        "HOME_ASSISTANT_TOKEN",
        "ANGEL_API_KEY",
        "ANGEL_CLIENT_CODE",
        "ANGEL_CLIENT_PUBLIC_IP",
        "ANGEL_CLIENT_LOCAL_IP",
    ):
        if existing.get(key):
            lines.append(f"{key}={existing[key]}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def is_configured() -> bool:
    """Check whether both Gemini and OpenRouter credentials are present."""
    return bool(get_secret("GEMINI_API_KEY") and get_secret("OPENROUTER_API_KEY"))


PROMPT_PATH = BASE_DIR / "misa_ai_core" / "persona" / "system_prompt.txt"


def load_system_prompt() -> str:
    """Read the assistant persona, falling back to concise tool-use instructions."""
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except OSError:
        return "You are Misa, a personal Linux laptop assistant. Be concise and use tools for live data and actions."
