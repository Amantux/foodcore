"""The private export directory — mode 0700, files written mode 0600.

An export is a slice of a household's real food life: what was eaten, when, what
was refused. Even a plain-text diary export is personal data, and the safety of
that data is exactly the safety of the directory it lands in. This module owns the
three export-side facts that make an export private:

* the directory exports are written into — ``<data>/exports``, created with mode
  ``0700`` so that only the owner can list it;
* the file inside that directory — written ``0600`` so that only the owner can
  read it;
* the one-time token that authorizes exactly one such file — a cryptographically
  secure single-use value with a five-minute expiry, handed out once at export
  trigger and burned on first use.

These are plain standard-library filesystem calls, kept here so the export path
every host app shares has a single definition of "private" instead of each host
inventing its own and drifting. Standard library only, and deliberately no
dependencies: a security primitive that has to be installed is one that is already
compromised.

The token is the export's authorization: minted at export trigger, stored
server-side with a five-minute expiry, burned on first use, and refused — as the
same generic failure — when it is unknown, already used, or expired. A new export
mints a new token, so it is re-authorized; the token itself is never written to a
log and never handed out twice.

The directory is created on demand — an export that has never been written has no
directory to live in — and its mode is re-asserted on every call rather than only
at creation, so a directory that already existed with looser permissions gets
tightened instead of silently inherited.
"""
from __future__ import annotations

import os
import pathlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

#: The directory, inside the owner's data directory, that holds their exports.
EXPORT_DIR_NAME = "exports"

#: The mode an export directory must have: owner read/write/execute, no others.
DIRECTORY_MODE = 0o700

#: The mode an export file must have: owner read/write, no others.
FILE_MODE = 0o600

#: The neutral file name an export is written under inside the private export
#: directory: ``<data>/exports/diary-export.json``. It deliberately carries no token
#: value — the token is the bearer credential and the one-shot authorization, burned
#: on consume and expiring after ``TOKEN_TTL_SECONDS`` — so no secret ever lands in a
#: path that exceptions, error messages, directory listings, backups or syncs can echo.
EXPORT_FILENAME = "diary-export.json"

#: Where an export may live when the caller does not pass a data directory: the
#: owner's own configured exports root, mirroring how ``FOODCORE_DATASET`` carries
#: the reference dataset for a host that prefers an environment variable to a
#: threaded path.
EXPORT_DIR_ENV = "FOODCORE_EXPORT_DIR"

#: How long an issued export token stays valid: five minutes.
TOKEN_TTL_SECONDS = 300

#: Entropy behind one export token: 32 bytes of cryptographic randomness, as a
#: URL-safe string.
TOKEN_BYTES = 32


def _export_base(path: str | os.PathLike[str] | None = None) -> pathlib.Path:
    """The directory exports are rooted at: the caller's, or the configured root."""
    if path is not None:
        return pathlib.Path(path)
    configured = os.environ.get(EXPORT_DIR_ENV)
    return pathlib.Path(configured) if configured else pathlib.Path.cwd()


def export_directory(path: str | os.PathLike[str] | None = None) -> pathlib.Path:
    """Return the private export directory, creating it if it does not exist.

    ``path`` is the owner's data directory — the same directory the reference
    dataset is loaded from, so an owner's exports sit beside their dataset. ``None``
    falls back to ``$FOODCORE_EXPORT_DIR``.
    """
    directory = _export_base(path) / EXPORT_DIR_NAME
    directory.mkdir(mode=DIRECTORY_MODE, parents=True, exist_ok=True)
    os.chmod(directory, DIRECTORY_MODE)
    return directory


def write_private_file(path: pathlib.Path, content: str) -> pathlib.Path:
    """Write ``content`` to ``path`` with file mode ``0600`` — owner only.

    The export path composes this as::

        target = export_directory(data_dir) / EXPORT_FILENAME
        write_private_file(target, json.dumps(export))

    The mode is set explicitly rather than relied on from the creation flags, so
    a file that already existed with looser permissions is tightened too.
    """
    handle_fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, FILE_MODE)
    return path


# --- the one-time export token --------------------------------------------

class ExportTokenError(Exception):
    """The export token is unknown, already consumed, or expired.

    One generic failure covers all three states — a replayed, a lapsed, and a
    never-issued token all fail the same way — so the caller gets the same response
    either way and there is nothing to probe or echo.
    """


@dataclass(frozen=True)
class ExportToken:
    """One issued export token and the instant it lapses."""

    value: str
    expires_at: float


def generate_token() -> str:
    """A cryptographically secure, URL-safe export token: 32 bytes of entropy."""
    return secrets.token_urlsafe(TOKEN_BYTES)


class ExportTokenStore:
    """The server-side store of issued export tokens.

    One store owns one token's life: an export mints from it, an export attempt
    consumes from it. A token is single use — a successful consume burns it — and
    expires after ``ttl_seconds``; an expired token is as unusable as an
    already-consumed one, and both surface the same generic failure.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = TOKEN_TTL_SECONDS,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._now = now
        self._issued: dict[str, ExportToken] = {}
        self._lock = threading.Lock()

    def issue(self) -> ExportToken:
        token = ExportToken(value=generate_token(), expires_at=self._now() + self._ttl_seconds)
        with self._lock:
            self._issued[token.value] = token
        return token

    def consume(self, value: str) -> bool:
        """Burn one token: single use, and only while it has not lapsed.

        Returns a success outcome — :data:`True`, the token having been burned —
        and raises :class:`ExportTokenError` — the same generic failure — when the
        token is unknown, already consumed, or expired.

        The burned token is never handed back: only the one-time hand-out at export
        trigger (:meth:`issue`) carries a token value, and it carries it exactly once.
        """
        with self._lock:
            token = self._issued.get(value)
            if token is None or self._now() >= token.expires_at:
                raise ExportTokenError("the export token is no longer valid")
            del self._issued[value]
            return True


_default_store: ExportTokenStore | None = None
_default_store_lock = threading.Lock()


def token_store() -> ExportTokenStore:
    """The process-wide store every export token is minted and consumed from."""
    global _default_store
    if _default_store is None:
        with _default_store_lock:
            if _default_store is None:
                _default_store = ExportTokenStore()
    return _default_store


def issue_export_token(
    *,
    content: str = "",
    data_dir: str | os.PathLike[str] | None = None,
    store: ExportTokenStore | None = None,
) -> ExportToken:
    """The export trigger: mint a token, write the export file private, hand it out.

    Generates a cryptographically secure single-use token, stores it server-side
    with a five-minute expiry, writes the export file with mode ``0600`` into the
    private export directory, and returns the token — the initial, one-time
    hand-out. The token is never written to a log and never returned by any later
    call: only this response carries it.

    The export file is written under the neutral name ``diary-export.json`` — no token
    value in the path — so the bearer credential never appears in a filename.

    A new export mints a new token, so it is re-authorized; the previous token was
    burned by its own consumption, or simply expired.
    """
    token = (store if store is not None else token_store()).issue()
    target = export_directory(data_dir) / EXPORT_FILENAME
    write_private_file(target, content)
    return token


def consume_export_token(value: str, *, store: ExportTokenStore | None = None) -> bool:
    """The export attempt: consume the token, single use, expiry-checked.

    Returns a success outcome — :data:`True`, the token having been burned — and
    raises :class:`ExportTokenError` — the same generic failure — when the token is
    unknown, already consumed, or expired.

    The outcome carries no token: the burned token is never handed back out, and
    only the one-time hand-out at export trigger (:func:`issue_export_token`)
    ever returns a token value — and does so exactly once.
    """
    return (store if store is not None else token_store()).consume(value)


def export_token_path(
    token_value: str, data_dir: str | os.PathLike[str] | None = None
) -> pathlib.Path:
    """The private export file one token authorizes: ``<data>/exports/diary-export.json``.

    The file name is neutral — it carries no token value — so the bearer credential
    never lands in a path that exceptions, error messages, directory listings, backups
    or syncs can echo. The token authorizes the export file by being minted for it and
    burned on consume; the name itself holds no secret.
    """
    return _export_base(data_dir) / EXPORT_DIR_NAME / EXPORT_FILENAME
