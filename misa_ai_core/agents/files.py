"""Safe file operations restricted to configured project and workspace roots."""

from __future__ import annotations

import difflib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from ..config.settings import BASE_DIR, get_secret

BACKUP_DIR = BASE_DIR / "runtime" / "file_backups"
AUDIT_PATH = BASE_DIR / "runtime" / "file_agent_audit.jsonl"
BLOCKED_NAMES = {
    ".env", ".git", ".aws", ".codex", "credentials.json", "token.json",
    "api_keys.json", "angel_session.json", "whatsapp_contacts.json", "home_assistant.json",
}
MAX_TEXT_BYTES = 2_000_000


def _blocked_name(part: str) -> bool:
    value = part.casefold()
    return value in BLOCKED_NAMES or any(
        marker in value for marker in ("token", "secret", "credential", "api_key")
    )


def roots() -> tuple[Path, ...]:
    """Return configured canonical roots; default to the workspace and checkout."""
    configured = get_secret("MISA_FILE_ROOTS")
    values = configured.split(os.pathsep) if configured else [
        str(BASE_DIR / "workspace"), str(BASE_DIR / "checkout")
    ]
    result = []
    for item in values:
        try:
            path = Path(item).expanduser().resolve(strict=True)
        except OSError:
            continue
        if path.is_dir() and path not in result:
            result.append(path)
    return tuple(result)


def _resolve(value: str) -> Path:
    if not value or "\x00" in value:
        raise ValueError("A file path is required.")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        available = roots()
        if not available:
            raise ValueError("No approved file directory is available.")
        candidate = available[0] / candidate
    path = candidate.resolve(strict=False)
    if not any(path == root or root in path.parents for root in roots()):
        raise ValueError("That path is outside Misa's approved file directories.")
    relative = next(path.relative_to(root) for root in roots() if path == root or root in path.parents)
    if any(_blocked_name(part) for part in relative.parts):
        raise ValueError("Credential and private configuration paths are not available to the File Agent.")
    return path


def _audit(action: str, path: Path, status: str) -> None:
    AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {"time": time.time(), "action": action, "path": str(path), "status": status}
    with AUDIT_PATH.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    try:
        os.chmod(AUDIT_PATH, 0o600)
    except OSError:
        pass


def _backup(path: Path) -> str:
    if not path.exists() or not path.is_file():
        return ""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{path.name}"
    destination = BACKUP_DIR / name
    suffix = 1
    while destination.exists():
        destination = BACKUP_DIR / f"{stamp}-{suffix}-{path.name}"
        suffix += 1
    shutil.copy2(path, destination)
    return str(destination)


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".misa-file-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _text(path: Path) -> str:
    if not path.is_file():
        raise ValueError("That file does not exist.")
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise ValueError("That file is too large to read in one request.")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("That file is not UTF-8 text. Use the matching document action.") from exc


def file_agent(parameters: dict | None = None, **_) -> dict:
    """Execute one audited file operation without leaving approved directories."""
    p = parameters or {}
    action = str(p.get("action", "")).strip().lower()
    path = _resolve(str(p.get("path", ""))) if action not in {"list_roots"} else None
    try:
        if action == "list_roots":
            return {"ok": True, "roots": [str(item) for item in roots()]}
        assert path is not None
        if action == "list":
            if not path.is_dir():
                raise ValueError("That path is not a directory.")
            entries = [{"name": item.name, "path": str(item), "directory": item.is_dir()}
                       for item in sorted(path.iterdir(), key=lambda item: item.name.casefold())
                       if not _blocked_name(item.name)]
            result = {"ok": True, "path": str(path), "entries": entries[:200]}
        elif action in {"read", "read_pdf", "read_excel", "read_docx"}:
            if action == "read_pdf" or path.suffix.lower() == ".pdf":
                import fitz

                with fitz.open(path) as document:
                    content = "\n".join(page.get_text() for page in document[:80])
                result = {"ok": True, "path": str(path), "content": content[:MAX_TEXT_BYTES]}
            elif action == "read_excel" or path.suffix.lower() in {".xlsx", ".xlsm"}:
                from openpyxl import load_workbook

                book = load_workbook(path, read_only=True, data_only=True)
                sheets = {}
                for sheet in book.worksheets:
                    sheets[sheet.title] = [list(row) for row in sheet.iter_rows(max_row=200, values_only=True)]
                book.close()
                result = {"ok": True, "path": str(path), "sheets": sheets}
            elif action == "read_docx" or path.suffix.lower() == ".docx":
                from docx import Document

                document = Document(path)
                result = {"ok": True, "path": str(path), "content": "\n".join(p.text for p in document.paragraphs)}
            else:
                result = {"ok": True, "path": str(path), "content": _text(path)}
        elif action in {"create", "write", "edit", "create_excel", "create_docx"}:
            if path.exists() and not p.get("confirmed"):
                return {"ok": False, "status": "waiting_approval",
                        "error": "That file already exists. Ask before replacing it; a backup will be made."}
            backup = _backup(path)
            if action == "create_excel":
                from openpyxl import Workbook

                workbook = Workbook()
                sheet = workbook.active
                sheet.title = str(p.get("sheet", "Sheet1"))[:31]
                for row in p.get("rows", [])[:5000]:
                    sheet.append([str(cell)[:32767] if cell is not None else None for cell in row[:100]])
                path.parent.mkdir(parents=True, exist_ok=True)
                workbook.save(path)
            elif action == "create_docx":
                from docx import Document

                document = Document()
                if p.get("title"):
                    document.add_heading(str(p["title"]), 0)
                for paragraph in str(p.get("content", "")).splitlines():
                    document.add_paragraph(paragraph)
                path.parent.mkdir(parents=True, exist_ok=True)
                document.save(path)
            else:
                content = str(p.get("content", ""))
                if len(content.encode("utf-8")) > MAX_TEXT_BYTES:
                    raise ValueError("Text content exceeds the 2 MB limit.")
                if action == "edit":
                    original = _text(path)
                    old = str(p.get("find", ""))
                    if not old or old not in original:
                        raise ValueError("The requested text to replace was not found; no file was changed.")
                    content = original.replace(old, content, 1)
                _atomic_write(path, content)
            _audit(action, path, "completed")
            result = {"ok": True, "action": action, "path": str(path), "backup": backup or None}
        elif action == "restore":
            backup_name = Path(str(p.get("backup_name", ""))).name
            source = (BACKUP_DIR / backup_name).resolve(strict=True)
            if BACKUP_DIR.resolve() not in source.parents or not source.is_file():
                raise ValueError("That recovery copy is unavailable.")
            if path.exists() and not p.get("confirmed"):
                return {"ok": False, "status": "waiting_approval",
                        "error": "Ask before replacing the current file with a recovery copy."}
            _backup(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)
            _audit("restore", path, f"restored from {backup_name}")
            result = {"ok": True, "action": action, "path": str(path)}
        elif action in {"rename", "move"}:
            destination = _resolve(str(p.get("destination", "")))
            if not path.exists():
                raise ValueError("The source path does not exist.")
            if destination.exists():
                return {"ok": False, "status": "waiting_approval",
                        "error": "The destination already exists. Choose another destination or explicitly approve replacement."}
            destination.parent.mkdir(parents=True, exist_ok=True)
            path.rename(destination)
            _audit(action, path, f"moved to {destination}")
            result = {"ok": True, "action": action, "path": str(path), "destination": str(destination)}
        elif action == "delete":
            if not p.get("confirmed"):
                return {"ok": False, "status": "waiting_approval",
                        "error": "Ask for explicit confirmation before moving this file to recovery storage."}
            if not path.is_file():
                raise ValueError("Only individual files can be moved to recovery storage.")
            backup = _backup(path)
            path.unlink()
            _audit(action, path, "moved to recovery storage")
            result = {"ok": True, "action": action, "path": str(path), "recovery_copy": backup}
        elif action == "search":
            query = str(p.get("query", "")).casefold().strip()
            if not query:
                raise ValueError("A search query is required.")
            limit = max(1, min(int(p.get("limit", 20)), 100))
            matches = []
            items = path.rglob("*") if path.is_dir() else [path]
            for item in items:
                try:
                    item = _resolve(str(item))
                except ValueError:
                    continue
                if not item.is_file() or any(part.casefold() in BLOCKED_NAMES for part in item.relative_to(path if path.is_dir() else path.parent).parts):
                    continue
                if query in item.name.casefold():
                    matches.append({"path": str(item), "kind": "filename"})
                elif item.stat().st_size <= MAX_TEXT_BYTES and item.suffix.lower() in {".py", ".md", ".txt", ".json", ".html", ".css", ".js", ".toml", ".yaml", ".yml", ".csv"}:
                    try:
                        for number, line in enumerate(item.read_text(encoding="utf-8").splitlines(), 1):
                            if query in line.casefold():
                                matches.append({"path": str(item), "line": number, "text": line[:300]})
                                if len(matches) >= limit:
                                    break
                    except (OSError, UnicodeDecodeError):
                        continue
                if len(matches) >= limit:
                    break
            result = {"ok": True, "matches": matches[:limit]}
        elif action == "compare":
            original = _text(_resolve(str(p.get("other_path", "")))).splitlines()
            current = _text(path).splitlines()
            diff = list(difflib.unified_diff(original, current, fromfile="other", tofile="current", lineterm=""))
            result = {"ok": True, "path": str(path), "diff": "\n".join(diff)[:20000]}
        else:
            raise ValueError("Unsupported file operation.")
        if action not in {"create", "write", "edit", "rename", "move", "delete"}:
            _audit(action, path, "completed")
        return result
    except Exception as exc:
        if path is not None:
            _audit(action, path, "failed")
        return {"ok": False, "error": str(exc)}
