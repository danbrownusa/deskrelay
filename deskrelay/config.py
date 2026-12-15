"""DeskRelay runtime configuration.

``.env`` at the repo root is the source of truth. It is loaded into the process
environment with override, so a value in the file wins over the same variable
already set in the shell. Cognee applies the same precedence when it loads the file
at import, so the app and Cognee always agree. Every provider setting comes from
that file: nothing in this module names a provider or a model, and switching
provider is an ``.env`` edit (``.env.example`` lists the variables).

This module also points Cognee's storage at ``DESKRELAY_DATA_DIR`` so memory
persists on disk between processes. It never imports cognee (only
``deskrelay.memory`` does) and never prints or logs key values.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = REPO_ROOT / ".env"
DEFAULT_DATA_DIR = "./data_store"

# Each of these must have a value: in .env, or in the environment when there is no .env.
REQUIRED_VARIABLES = (
    "LLM_PROVIDER",
    "LLM_MODEL",
    "LLM_API_KEY",
    "EMBEDDING_PROVIDER",
    "EMBEDDING_MODEL",
    "EMBEDDING_DIMENSIONS",
    "EMBEDDING_API_KEY",
)

# Settings whose values are names, sizes or paths, not credentials. The value of every
# other variable in .env is treated as a secret (see ``secret_values``).
NON_SECRET_VARIABLES = frozenset(
    {
        "LLM_PROVIDER",
        "LLM_MODEL",
        "EMBEDDING_PROVIDER",
        "EMBEDDING_MODEL",
        "EMBEDDING_DIMENSIONS",
        "CHAT_MODELS",
        "DESKRELAY_DATA_DIR",
    }
)
MIN_SECRET_LENGTH = 12

REDACTED = "[redacted]"
_TRUTHY = {"1", "true", "yes", "on"}
_SECRET_NAME_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
# Provider errors can echo a key in masked form ("sk-...abcd"), which no exact-value
# match would catch. Anything shaped like such a key is masked as well.
_KEY_SHAPED = re.compile(r"\bsk-[A-Za-z0-9_\-*.]{7,}[A-Za-z0-9_\-*]")


class ConfigError(RuntimeError):
    """Configuration is missing or invalid. Messages never contain key values."""


@dataclass(frozen=True)
class Settings:
    """Resolved configuration. Key fields are excluded from ``repr``."""

    llm_provider: str
    llm_model: str
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int
    data_dir: Path
    llm_api_key: str = field(repr=False)
    embedding_api_key: str = field(repr=False)
    chat_models: tuple[str, ...] = ()
    env_file: Path | None = None

    @property
    def system_root(self) -> Path:
        """Cognee's databases (relational, graph, vector) live here."""
        return self.data_dir / "system"

    @property
    def data_root(self) -> Path:
        """Cognee's copies of ingested documents live here."""
        return self.data_dir / "data"

    @property
    def cache_root(self) -> Path:
        return self.data_dir / "cache"

    @property
    def chat_model(self) -> str:
        """The model that writes answers: the first entry of ``CHAT_MODELS``."""
        if not self.chat_models:
            raise ConfigError("CHAT_MODELS is not set: list at least one LiteLLM model id in .env.")
        return self.chat_models[0]

    def cognee_env(self) -> dict[str, str]:
        """The environment variables Cognee reads, with DeskRelay's resolved values."""
        return {
            "LLM_PROVIDER": self.llm_provider,
            "LLM_MODEL": self.llm_model,
            "LLM_API_KEY": self.llm_api_key,
            "EMBEDDING_PROVIDER": self.embedding_provider,
            "EMBEDDING_MODEL": self.embedding_model,
            "EMBEDDING_DIMENSIONS": str(self.embedding_dimensions),
            "EMBEDDING_API_KEY": self.embedding_api_key,
            "SYSTEM_ROOT_DIRECTORY": str(self.system_root),
            "DATA_ROOT_DIRECTORY": str(self.data_root),
            "CACHE_ROOT_DIRECTORY": str(self.cache_root),
        }

    def apply_to_environ(self) -> None:
        """Write the resolved values into ``os.environ`` and create the storage dirs.

        Called before ``import cognee`` and again right after it. Cognee loads ``.env``
        itself at import, with override; the second call keeps the storage paths and
        the switches below in force whatever that file says about them.
        """
        os.environ.update(self.cognee_env())
        # Each dataset gets its own graph and vector store (tenant isolation).
        if not _env("ENABLE_BACKEND_ACCESS_CONTROL"):
            os.environ["ENABLE_BACKEND_ACCESS_CONTROL"] = "true"
        # Cognee's per-turn feedback analysis adds an LLM call to every answered turn.
        # DeskRelay recalls context only, so it is off until a feature needs it.
        if not _env("AUTO_FEEDBACK"):
            os.environ["AUTO_FEEDBACK"] = "false"
        # Cognee's anonymous usage telemetry is off unless explicitly opted in.
        if _env("DESKRELAY_COGNEE_TELEMETRY").lower() not in _TRUTHY:
            os.environ.setdefault("TELEMETRY_DISABLED", "1")
        for directory in (self.system_root, self.data_root, self.cache_root):
            directory.mkdir(parents=True, exist_ok=True)

    def secrets(self) -> tuple[str, ...]:
        """Every key value this process knows, longest first."""
        return _usable_secrets(
            self.llm_api_key,
            self.embedding_api_key,
            *(secret_values(self.env_file) if self.env_file else ()),
            *(value for name, value in os.environ.items() if name.endswith(_SECRET_NAME_SUFFIXES)),
        )

    def redact(self, text: str) -> str:
        """``text`` with every configured key value masked."""
        return _redact(str(text), self.secrets())

    def describe(self) -> dict[str, object]:
        """A printable summary: where things are and whether keys are set, never the keys."""
        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "embedding_provider": self.embedding_provider,
            "embedding_model": self.embedding_model,
            "embedding_dimensions": self.embedding_dimensions,
            "chat_models": list(self.chat_models),
            "data_dir": str(self.data_dir),
            "env_file": str(self.env_file) if self.env_file else None,
            "llm_api_key_set": bool(self.llm_api_key),
            "embedding_api_key_set": bool(self.embedding_api_key),
        }


def _env(name: str) -> str:
    """The variable's stripped value; unset and blank both read as ``""``."""
    return (os.environ.get(name) or "").strip()


def _parse_env_text(text: str) -> dict[str, str]:
    """Fallback ``.env`` parser for when python-dotenv is not installed.

    Handles ``KEY=VALUE`` lines, ``#`` comments, an optional ``export`` prefix,
    matching outer quotes and trailing `` # comments`` on unquoted values.
    """
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].rstrip()
        if key:
            values[key] = value
    return values


def read_env_file(path: Path) -> dict[str, str]:
    """Parse ``path`` into a dict without touching ``os.environ``."""
    if not path.is_file():
        return {}
    try:
        from dotenv import dotenv_values
    except ImportError:
        return _parse_env_text(path.read_text(encoding="utf-8"))
    return {key: value for key, value in dotenv_values(path).items() if value is not None}


def secret_values(path: Path | None = None) -> tuple[str, ...]:
    """The values in the env file that must never reach output, logs or git.

    Every value of ``MIN_SECRET_LENGTH`` characters or more counts, except those of
    the ``NON_SECRET_VARIABLES``. A variable this module has never heard of is
    therefore treated as a secret. Both the dotenv reading of the file and the plain
    ``KEY=VALUE`` reading are included, in case quoting makes them differ.
    """
    env_path = Path(path) if path is not None else ENV_FILE
    if not env_path.is_file():
        return ()
    readings = (read_env_file(env_path), _parse_env_text(env_path.read_text(encoding="utf-8")))
    return _usable_secrets(
        *(
            value.strip()
            for reading in readings
            for name, value in reading.items()
            if name not in NON_SECRET_VARIABLES
        )
    )


def _load_env_file(path: Path) -> bool:
    """Copy every value in the file into ``os.environ``; True when the file exists.

    The file wins over variables already set in the shell, blank values included:
    ``LLM_API_KEY=`` in the file means there is no key, whatever the shell exported.
    """
    if not path.is_file():
        return False
    os.environ.update(read_env_file(path))
    return True


def _resolve_data_dir(raw: str) -> Path:
    """Relative paths resolve against the repo root, not the working directory,
    so the load and ask processes always open the same store."""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path.resolve()


def _usable_secrets(*values: str) -> tuple[str, ...]:
    return tuple(sorted({v for v in values if v and len(v) >= MIN_SECRET_LENGTH}, key=len))[::-1]


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)
    return _KEY_SHAPED.sub(REDACTED, text)


class _RedactingStream:
    """A text stream proxy that masks key values in everything written through it."""

    def __init__(self, stream, secrets: tuple[str, ...]):
        self._stream = stream
        self.secrets = secrets

    def write(self, text):
        if isinstance(text, str):
            text = _redact(text, self.secrets)
        return self._stream.write(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install_secret_redaction(secrets: tuple[str, ...]) -> None:
    """Mask ``secrets`` in anything this process writes to stdout or stderr.

    Defence in depth for "never print keys": provider SDKs sometimes echo a
    request URL or header in an error. Idempotent; later calls add secrets.
    """
    if not secrets:
        return
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if isinstance(stream, _RedactingStream):
            stream.secrets = _usable_secrets(*stream.secrets, *secrets)
        elif stream is not None:
            setattr(sys, name, _RedactingStream(stream, secrets))


def load_settings(env_file: Path | None = None) -> Settings:
    """Load ``.env`` with override, resolve DeskRelay's settings and apply them.

    Raises ``ConfigError`` when a required variable has no value or one is malformed.
    """
    env_path = Path(env_file) if env_file is not None else ENV_FILE
    loaded = _load_env_file(env_path)
    if loaded:
        # Cognee loads a .env itself at import; make sure it is this one.
        os.environ["COGNEE_ENV_FILE"] = str(env_path)

    missing = [name for name in REQUIRED_VARIABLES if not _env(name)]
    if missing:
        where = str(env_path) if loaded else f"the environment (there is no {env_path})"
        raise ConfigError(
            f"No value for {', '.join(missing)} in {where}. "
            "Copy .env.example to .env and fill it in."
        )

    raw_dimensions = _env("EMBEDDING_DIMENSIONS")
    try:
        embedding_dimensions = int(raw_dimensions)
    except ValueError:
        raise ConfigError(
            f"EMBEDDING_DIMENSIONS must be an integer, got {raw_dimensions!r}."
        ) from None
    if embedding_dimensions <= 0:
        raise ConfigError(f"EMBEDDING_DIMENSIONS must be positive, got {embedding_dimensions}.")

    settings = Settings(
        llm_provider=_env("LLM_PROVIDER"),
        llm_model=_env("LLM_MODEL"),
        embedding_provider=_env("EMBEDDING_PROVIDER"),
        embedding_model=_env("EMBEDDING_MODEL"),
        embedding_dimensions=embedding_dimensions,
        data_dir=_resolve_data_dir(_env("DESKRELAY_DATA_DIR") or DEFAULT_DATA_DIR),
        llm_api_key=_env("LLM_API_KEY"),
        embedding_api_key=_env("EMBEDDING_API_KEY"),
        chat_models=tuple(
            model.strip() for model in _env("CHAT_MODELS").split(",") if model.strip()
        ),
        env_file=env_path if loaded else None,
    )
    settings.apply_to_environ()
    install_secret_redaction(settings.secrets())
    return settings
