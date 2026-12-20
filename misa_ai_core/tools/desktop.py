"""Bounded keyboard and pointer control for Misa's shared Linux X11 desktop."""

import base64
import subprocess
import time
from io import BytesIO
from urllib.parse import quote_plus, urlparse

from PIL import ImageGrab


_KEYS = {
    "enter", "tab", "escape", "backspace", "delete", "space", "up", "down",
    "left", "right", "home", "end", "pageup", "pagedown", "ctrl+a", "ctrl+c",
    "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+shift+z", "ctrl+f", "ctrl+l", "ctrl+t",
    "ctrl+w", "ctrl+tab", "alt+tab", "alt+left", "alt+right", "super",
} | {f"f{number}" for number in range(1, 13)} | {
    "alt+f4", "alt+f5", "ctrl+shift+c", "ctrl+shift+v", "ctrl+shift+w", "super+e"
}
_KEYSYMS = {
    "enter": "Return", "return": "Return", "tab": "Tab", "escape": "Escape",
    "backspace": "BackSpace", "delete": "Delete", "space": "space",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "home": "Home", "end": "End", "pageup": "Page_Up", "pagedown": "Page_Down",
}
_KEYSYMS.update({f"f{number}": f"F{number}" for number in range(1, 13)})


def _run(*args: str, timeout: float = 5) -> str:
    try:
        result = subprocess.run(
            ["xdotool", *args], capture_output=True, text=True, timeout=timeout, check=True
        )
        return result.stdout.strip()
    except FileNotFoundError:
        raise RuntimeError("Desktop control needs xdotool in the Misa container.") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"xdotool {args[0]} timed out.") from None
    except subprocess.CalledProcessError:
        raise RuntimeError(
            f"xdotool {args[0]} failed. Check the X11 display connection and active window."
        ) from None


def _screen_text() -> tuple[tuple[int, int], list[dict]]:
    """Read visible screen text locally and return text with clickable bounds."""
    try:
        import pytesseract
        from pytesseract import Output

        image = ImageGrab.grab()
        raw = pytesseract.image_to_data(image, output_type=Output.DICT, config="--psm 6")
    except Exception as exc:
        raise RuntimeError(
            "Could not inspect desktop text. Check the X11 display and local Tesseract OCR installation."
        ) from exc

    lines: dict[tuple[int, int, int], list[tuple[str, int, int, int, int]]] = {}
    for index, text in enumerate(raw["text"]):
        word = str(text).strip()
        if not word:
            continue
        try:
            confidence = float(raw["conf"][index])
        except (TypeError, ValueError):
            continue
        if confidence < 20:
            continue
        key = (raw["block_num"][index], raw["par_num"][index], raw["line_num"][index])
        lines.setdefault(key, []).append((
            word, raw["left"][index], raw["top"][index],
            raw["width"][index], raw["height"][index],
        ))

    found = []
    for words in lines.values():
        text = " ".join(word[0] for word in words)
        left = min(word[1] for word in words)
        top = min(word[2] for word in words)
        right = max(word[1] + word[3] for word in words)
        bottom = max(word[2] + word[4] for word in words)
        found.append({
            "text": text[:300], "x": left + (right - left) // 2,
            "y": top + (bottom - top) // 2, "box": [left, top, right - left, bottom - top],
        })
    geometry = _run("getdisplaygeometry").split()
    if len(geometry) != 2:
        raise RuntimeError("Could not read the X11 display dimensions.")
    display_width, display_height = map(int, geometry)
    scale_x = display_width / image.width
    scale_y = display_height / image.height
    for line in found:
        left, top, width, height = line["box"]
        x = min(display_width - 1, max(0, round((left + width / 2) * scale_x)))
        y = min(display_height - 1, max(0, round((top + height / 2) * scale_y)))
        line["x"], line["y"] = x, y
        line["box"] = [round(left * scale_x), round(top * scale_y),
                       round(width * scale_x), round(height * scale_y)]
    return (display_width, display_height), found[:80]


def _active_window() -> tuple[str, str]:
    """Read the active/focused X11 window, tolerating desktops without a WM."""
    try:
        window_id = _run("getactivewindow")
    except RuntimeError:
        # Some compositor/XWayland configurations don't publish _NET_ACTIVE_WINDOW.
        # xdotool can still query X input focus, which is enough for Misa's window.
        window_id = _run("getwindowfocus")
    if not window_id or window_id == "0":
        return "", ""
    try:
        title = _run("getwindowname", window_id)
    except RuntimeError:
        title = ""
    return window_id, title


def screen_preview() -> dict:
    """Return a reduced local desktop preview for the Qt agent workspace only."""
    try:
        image = ImageGrab.grab()
        image.thumbnail((1280, 720))
        buffer = BytesIO()
        image.convert("RGB").save(buffer, format="JPEG", quality=62, optimize=True)
        active_id, title = _active_window()
        dimensions = _run("getdisplaygeometry").split()
        return {"ok": True, "active_window": title[:300], "display": dimensions,
                "jpeg_base64": base64.b64encode(buffer.getvalue()).decode("ascii")}
    except Exception as exc:
        raise RuntimeError("Could not capture the local desktop preview. Check the X11 display.") from exc


def _ensure_chrome() -> str:
    """Focus Chrome or open it through the desktop launcher."""
    _, title = _active_window()
    if "chrome" in title.casefold() or "chromium" in title.casefold():
        return title
    for app in ("Google Chrome", "Chrome"):
        result = desktop_control({"action": "open_app", "app": app})
        title = str(result.get("window", result.get("last_active_window", "")))
        if result.get("ok") and ("chrome" in title.casefold() or "chromium" in title.casefold()):
            return title
    raise RuntimeError("Could not open Chrome from the desktop launcher.")


def _chrome_navigate(url: str, action: str) -> dict:
    """Navigate Chrome and confirm the visible address bar matches the target host."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or len(url) > 2000:
        raise ValueError("Give a complete HTTP or HTTPS URL up to 2000 characters.")
    _ensure_chrome()
    _run("key", "ctrl+l")
    _run("type", "--clearmodifiers", "--delay", "1", "--", url, timeout=15)
    _run("key", "Return")
    time.sleep(2)
    _, title = _active_window()
    _run("key", "ctrl+l")
    _, address_lines = _screen_text()
    address_text = " ".join(line["text"] for line in address_lines).casefold()
    _run("key", "Escape")
    expected_host = parsed.hostname.casefold().removeprefix("www.")
    matched = expected_host in address_text
    if not matched:
        return {"ok": False, "action": action, "expected_host": expected_host,
                "window": title, "error": "Chrome address bar did not confirm the requested destination; no success reported."}
    _, screen_lines = _screen_text()
    return {"ok": True, "action": action, "verified_host": expected_host,
            "window": title, "screen_text": [line["text"] for line in screen_lines]}


def desktop_control(parameters: dict | None = None, **_) -> dict:
    """Inspect active windows and perform bounded X11 actions without a shell."""
    p = parameters or {}
    action = str(p.get("action", "")).strip().lower()
    if action == "inspect":
        active_id, active = _active_window()
        active = active or "(none)"
        size, screen_lines = _screen_text()
        return {"active_window": active[:300], "display": list(size),
                "screen_text": screen_lines}
    if action == "open_url":
        return _chrome_navigate(str(p.get("url", "")).strip(), action)
    if action == "open_youtube":
        return _chrome_navigate("https://www.youtube.com/", action)
    if action == "open_gmail":
        return _chrome_navigate("https://mail.google.com/", action)
    if action == "open_whatsapp":
        return _chrome_navigate("https://web.whatsapp.com/", action)
    if action == "youtube_search":
        query = str(p.get("query", "")).strip()
        if not query or len(query) > 1000:
            raise ValueError("Give a YouTube search query between 1 and 1000 characters.")
        return _chrome_navigate(
            "https://www.youtube.com/results?search_query=" + quote_plus(query), action
        )
    if action == "browser_search":
        query = str(p.get("query", "")).strip()
        if not query or len(query) > 1000:
            raise ValueError("Give a search query between 1 and 1000 characters.")
        return _chrome_navigate(
            "https://www.google.com/search?q=" + quote_plus(query), action
        )
    if action == "open_app":
        app = str(p.get("app", "")).strip()
        if (
            not app or len(app) > 100 or not app[0].isalnum()
            or any(not char.isalnum() and char not in " ._+-()" for char in app)
        ):
            raise ValueError("Give the app's display name (up to 100 characters).")

        def active_window() -> tuple[str, str]:
            return _active_window()

        def launch(shortcut: str) -> tuple[str, str]:
            _run("key", shortcut)
            time.sleep(0.9)
            _run("type", "--clearmodifiers", "--delay", "20", "--", app, timeout=8)
            time.sleep(0.3)
            _run("key", "Return")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                time.sleep(0.25)
                window_id, title = active_window()
                if app.casefold() in title.casefold():
                    return window_id, title
            return active_window()

        # Common Linux desktop launchers use Super search or Alt+F2.
        starting_id, starting_title = active_window()
        window_id, title = launch("super")
        if (
            app.casefold() not in title.casefold()
            and window_id == starting_id
            and title == starting_title
        ):
            _, title = launch("alt+F2")
            window_id, title = active_window()
        if app.casefold() in title.casefold():
            return {"ok": True, "action": action, "app": app, "window": title}
        return {
            "ok": False,
            "error": (
                f"Requested '{app}', but the active window is '{title or '(unknown)'}'. "
                "The requested app was not confirmed, so it is not reported as opened."
            ),
            "last_active_window": title,
        }
    if action == "click":
        x, y = int(p.get("x", -1)), int(p.get("y", -1))
        dimensions = _run("getdisplaygeometry").split()
        if len(dimensions) != 2 or not (0 <= x < int(dimensions[0]) and 0 <= y < int(dimensions[1])):
            raise ValueError("Click coordinates must be inside the current display.")
        _run("mousemove", str(x), str(y))
        _run("click", str(int(p.get("button", 1))))
        return {"ok": True, "action": "click", "x": x, "y": y}
    if action == "click_text":
        target = " ".join(str(p.get("target", "")).split()).casefold()
        if not target or len(target) > 160:
            raise ValueError("Give the visible text to click (up to 160 characters).")
        _, screen_lines = _screen_text()
        matches = [line for line in screen_lines if target in line["text"].casefold()]
        exact = [line for line in matches if target == line["text"].casefold()]
        if len(exact) == 1:
            matches = exact
        if len(matches) != 1:
            return {
                "ok": False,
                "error": "OCR did not find one unique matching text target; no click was made.",
                "matches": matches[:8],
            }
        match = matches[0]
        _run("mousemove", str(match["x"]), str(match["y"]))
        _run("click", "1")
        return {"ok": True, "action": action, "clicked_text": match["text"],
                "x": match["x"], "y": match["y"]}
    if action == "type_text":
        value = str(p.get("text", ""))
        if not value or len(value) > 2000 or "\x00" in value:
            raise ValueError("Text must contain 1–2000 characters.")
        _run("type", "--clearmodifiers", "--delay", "1", "--", value, timeout=15)
        return {"ok": True, "action": action, "characters": len(value)}
    if action == "enter":
        _run("key", "Return")
        return {"ok": True, "action": action}
    if action == "go_back":
        _run("key", "alt+Left")
        return {"ok": True, "action": action}
    if action == "press_key":
        key = str(p.get("key", "")).lower().replace(" ", "")
        if key not in _KEYS:
            raise ValueError("That key or key combination is not allowed.")
        parts = key.split("+")
        keysym = "+".join(_KEYSYMS.get(part, part) for part in parts)
        _run("key", keysym)
        return {"ok": True, "action": action, "key": key}
    if action == "scroll":
        direction = str(p.get("direction", "down")).lower()
        if direction not in {"up", "down"}:
            raise ValueError("Scroll direction must be up or down.")
        amount = max(1, min(10, int(p.get("amount", 3))))
        _run("click", "--repeat", str(amount), "--delay", "80", "4" if direction == "up" else "5")
        return {"ok": True, "action": action, "direction": direction, "amount": amount}
    if action == "wait":
        seconds = max(1, min(8, int(p.get("seconds", 2))))
        time.sleep(seconds)
        return {"ok": True, "action": action, "seconds": seconds}
    raise ValueError("Use inspect, open_app, open_url, browser_search, click, click_text, type_text, enter, go_back, press_key, scroll, or wait.")
