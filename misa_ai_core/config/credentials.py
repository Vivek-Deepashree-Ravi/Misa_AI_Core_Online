"""Expose compatibility helpers for loading and saving provider credentials."""

from .settings import get_secret, is_configured, write_env

__all__ = ["save_api_keys", "load_api_keys", "get_gemini_key", "is_configured"]


def save_api_keys(
    gemini_api_key: str, openrouter_api_key: str = "", zernio_api_key: str = ""
) -> None:
    """Delegate provider credential persistence to the settings module."""
    write_env(gemini_api_key, openrouter_api_key, zernio_api_key)


def load_api_keys() -> dict:
    """Return provider keys using the legacy lowercase field names."""
    return {
        "gemini_api_key": get_secret("GEMINI_API_KEY"),
        "openrouter_api_key": get_secret("OPENROUTER_API_KEY"),
        "zernio_api_key": get_secret("ZERNIO_API_KEY"),
    }


def get_gemini_key() -> str | None:
    """Return the Gemini key, or None when it is not configured."""
    return get_secret("GEMINI_API_KEY") or None
