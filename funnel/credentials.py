"""Where the Anthropic API key comes from, and what to say when it is missing.

The key is never hardcoded and never written anywhere: it is read from the
environment, optionally seeded from a git-ignored ``.env`` file next to the
project. A real environment variable always wins over the file, so a shell
export can override ``.env`` without editing it.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, MutableMapping

#: The variable the Anthropic SDK reads.
ENV_VAR = "ANTHROPIC_API_KEY"

#: Accepted as an alternative by the SDK (gateways, OAuth-style deployments).
ALT_ENV_VAR = "ANTHROPIC_AUTH_TOKEN"

ENV_FILE_NAME = ".env"

#: The value shipped in .env.example — present means "not filled in yet".
PLACEHOLDERS = {"sk-ant-...", "sk-ant-", "", "changeme", "your-key-here"}


class MissingKeyError(RuntimeError):
    """No usable API key was configured."""


def parse_env_file(text: str) -> dict[str, str]:
    """Parse ``KEY=value`` lines. Blank lines, comments and junk are skipped.

    Deliberately minimal — enough for a key file, not a shell interpreter. No
    variable expansion, no multi-line values, no dependency on python-dotenv.
    """
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        name, sep, value = line.partition("=")
        if not sep:
            continue
        name = name.strip()
        if not name:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


def find_env_file(start: Path | None = None) -> Path | None:
    """Look for a ``.env`` in the working directory, then the project root."""
    candidates = [
        (start or Path.cwd()) / ENV_FILE_NAME,
        Path(__file__).resolve().parent.parent / ENV_FILE_NAME,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_env_file(
    path: Path | None = None,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> tuple[Path | None, list[str]]:
    """Seed the environment from ``.env``. Existing variables are left alone.

    Returns the file that was read (or ``None``) and the names it set.
    """
    env = os.environ if environ is None else environ
    path = path or find_env_file()
    if path is None or not path.is_file():
        return None, []
    loaded: list[str] = []
    for name, value in parse_env_file(path.read_text(encoding="utf-8")).items():
        if name in env and env[name] != "":
            continue  # a real environment variable always wins
        env[name] = value
        loaded.append(name)
    return path, loaded


def mask(key: str) -> str:
    """A key fragment safe to print in a log or a terminal."""
    if len(key) <= 12:
        return "…" * bool(key)
    return f"{key[:11]}…{key[-4:]}"


def find_api_key(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Return ``(variable_name, key)`` for the first usable key, or ``("", "")``."""
    env = os.environ if environ is None else environ
    for name in (ENV_VAR, ALT_ENV_VAR):
        value = env.get(name, "").strip()
        if value and value not in PLACEHOLDERS:
            return name, value
    return "", ""


def missing_message(environ: Mapping[str, str] | None = None) -> str:
    """The actionable 'no key' message, shared by every command that needs one."""
    environ = os.environ if environ is None else environ
    placeholder = environ.get(ENV_VAR, "").strip() in PLACEHOLDERS and bool(
        environ.get(ENV_VAR, "").strip()
    )
    lead = (
        f"{ENV_VAR} is still set to the placeholder from .env.example"
        if placeholder
        else f"no Anthropic API key found in the environment ({ENV_VAR} is unset)"
    )
    return (
        f"{lead}. Classification needs one. Either:\n"
        f"  1. export it for this shell:   export {ENV_VAR}=sk-ant-...\n"
        f"  2. put it in a .env file next to the project (git-ignored):\n"
        f"       cp .env.example .env   # then edit the placeholder\n"
        f"  3. set it as an environment variable wherever this runs\n"
        f"     (a cron host, a CI secret, a Claude Code environment).\n"
        f"Then check it with:   python -m funnel check-key --probe\n"
        f"To crawl and write the review CSV with no API call at all, "
        f"re-run with --no-classify."
    )


def require_api_key(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Return ``(variable_name, key)`` or raise :class:`MissingKeyError`."""
    env = os.environ if environ is None else environ
    name, key = find_api_key(env)
    if not key:
        raise MissingKeyError(missing_message(env))
    return name, key
