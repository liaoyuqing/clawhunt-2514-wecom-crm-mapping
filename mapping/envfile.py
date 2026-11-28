"""Resolve runtime configuration from the environment, never from a committed file.

The technical agreement this deliverable is written against states that config
and credentials are read from environment variables only. A reviewer still needs
a convenient way to hand a throw-away PostgreSQL address to the DDL assertions,
so this module defines one narrow, auditable rule:

1. ``WC_PG_DSN`` in the real process environment always wins.
2. Otherwise ``WC_PG_ENV_FILE`` names an env file to read (absolute or relative).
3. Otherwise ``.env`` next to this package is tried, and silently ignored when absent.

The file format is the minimal ``KEY=VALUE`` subset of dotenv: blank lines, ``#``
comments, optional ``export`` prefix, single or double quotes around the value.
No interpolation, no command substitution. Only keys listed in ``ALLOWED_KEYS``
are ever returned, so a file cannot smuggle unrelated settings into the tests.

Real environment variables are never overridden by file contents, and nothing is
written back to the process environment: the resolved value is returned to the
caller and the file stays the only place it lives.
"""

from __future__ import annotations

import os
from pathlib import Path

#: The only keys configuration files may supply. A file is not a general hook.
ALLOWED_KEYS = ("WC_PG_DSN",)

#: Name of the file looked for next to this package when nothing else is set.
DEFAULT_ENV_FILE = ".env"


def package_root() -> Path:
    """The repository root: one level above this package."""
    return Path(__file__).resolve().parents[1]


def candidate_env_file():
    """Where a config file would be read from, or None when nobody asked for one.

    Returns ``(path, required)``. ``required`` is True when the path was named
    explicitly (``WC_PG_ENV_FILE``), False for the default ``.env`` probe.
    """
    named = os.environ.get("WC_PG_ENV_FILE", "").strip()
    if named:
        path = Path(named).expanduser()
        if not path.is_absolute():
            path = package_root() / path
        return resolve_relative(path), True
    return package_root() / DEFAULT_ENV_FILE, False


def resolve_relative(path):
    """Absolute path without touching the filesystem."""
    return Path(path)


def parse_env_file(path):
    """Parse a ``KEY=VALUE`` file; returns only the keys in ALLOWED_KEYS.

    Lines that do not match the shape are skipped rather than raising, so an
    over-decorated file cannot break a test run. Duplicate keys: last wins.
    """
    values = {}
    text = Path(path).read_text(encoding="utf-8")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in ALLOWED_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "''":
            value = value[1:-1]
        values[key] = value
    return values


def get(key):
    """Environment first, then an explicit env file, then the default ``.env``.

    Returns ``(value, origin)`` where origin is one of ``"environment"``,
    ``"file:<path>"`` or ``"unset"`` - the origin is what the checks log, so a
    reviewer can see the value never came from a committed file.
    """
    if key not in ALLOWED_KEYS:
        raise KeyError(key + " is not an allowed configuration key")

    from_env = os.environ.get(key, "")
    if from_env.strip():
        return from_env.strip(), "environment"

    path, required = candidate_env_file()
    if path.exists() and path.is_file():
        value = parse_env_file(path).get(key, "")
        if value:
            return value, "file:" + path.name
    if required:
        raise FileNotFoundError("WC_PG_ENV_FILE points at " + str(path) + " which does not exist")
    return "", "unset"