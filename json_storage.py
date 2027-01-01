"""Private, crash-resistant JSON persistence for the bot's local state."""
import json
import logging
import os
import stat
import tempfile
from pathlib import Path


class JsonStorageError(RuntimeError):
    """Existing state could not be read safely; do not reset it."""


def load_object(filename, default):
    """Return a fresh default only if the file is absent, never if invalid."""
    path = Path(filename)
    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        # Do not log the JSON contents or its decoding exception.
        raise JsonStorageError(f"Cannot read {path.name}; state was not reset.") from None
    if not isinstance(data, dict):
        raise JsonStorageError(f"Invalid object in {path.name}; state was not reset.")
    return data


def load_team_roster(filename, teams):
    data = load_object(filename, {team: [] for team in teams})
    # Keep supported legacy optional fields, but never silently discard a
    # malformed entry or reset a missing team in an existing document.
    for team in teams:
        entries = data.get(team)
        if not isinstance(entries, list):
            raise JsonStorageError(f"Invalid team in {Path(filename).name}; state was not reset.")
        for entry in entries:
            if not isinstance(entry, dict) or "username" not in entry or "discord_id" not in entry:
                raise JsonStorageError(f"Invalid roster entry in {Path(filename).name}; state was not reset.")
            entry.setdefault("team", team)
            entry.setdefault("discord_name", "Unknown#0000")
    return data


def write_object(filename, data):
    """Write a complete JSON document before atomically replacing the target.

    The temporary file is on the same filesystem and initially private.
    Existing file permissions are preserved; new files default to mode 0600.
    """
    if not isinstance(data, dict):
        raise TypeError("JSON state must be an object")

    path = Path(filename)
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = 0o600

    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as file:
            temp_path = Path(file.name)
            json.dump(data, file, indent=2, allow_nan=False)
            file.flush()
            if os.name == "posix":
                os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())

        os.replace(temp_path, path)
        temp_path = None

        # On Linux, also make the directory entry durable. A failure at this
        # point is not a failed replacement: the new file is already visible.
        if os.name == "posix":
            try:
                fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                logging.warning(
                    "State %s replaced, but directory sync failed; crash durability uncertain.",
                    path.name,
                )
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logging.warning("Could not remove temporary state file for %s.", path.name)
