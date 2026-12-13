"""Manual update checking and artifact integrity verification, not installation.

Feed v1 is a UTF-8 JSON object with exactly two base64 strings: ``signed`` and
``signature``. The signature is Ed25519 over the decoded ``signed`` bytes,
which are themselves UTF-8 JSON. No JSON reserialization is involved.
The signed object has exactly: schema (1), edition (installer or portable),
channel, version, build, notes, expires (UTC RFC 3339), and artifact. Artifact
has exactly: url, size (bytes), sha256 (lowercase hex). URLs must use HTTPS and
the artifact must have the same origin as the configured feed. Redirects are
never followed. This provisional format needs release-owner agreement.

Constructing a checker never contacts the network. Call ``check`` only after
the user requests a check; display the returned fields before any separate
download. ``verify_artifact`` reads an already obtained local file, revalidates
its signed metadata, and does not extract, execute, or install it. A matching
hash alone does not establish Authenticode validity or installation safety.
``stage_artifact`` is a separate, explicitly invoked download. Its destination
must be in a caller-controlled private staging directory, inaccessible to other
users/processes: the destination is visible while incomplete, and must not be
used before the method succeeds. Callers must protect it from replacement after
verification. This module does not implement rollback protection.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import http.client
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_METADATA_BYTES = 64 * 1024
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024 * 1024
NETWORK_TIMEOUT_SECONDS = 10
NETWORK_DEADLINE_SECONDS = 30
DOWNLOAD_DEADLINE_SECONDS = 15 * 60


class UpdateError(Exception):
    """A safe, non-sensitive message suitable for an update error dialog."""


class UpdateNotConfigured(UpdateError):
    """The build does not provide both an update feed and its pinned key."""


@dataclass(frozen=True)
class Release:
    edition: str
    channel: str
    version: str
    build: str
    notes: str
    expires: str
    artifact_url: str = field(repr=False)
    artifact_size: int = 0
    artifact_sha256: str = ""
    _envelope: bytes = field(default=b"", repr=False, compare=False)


def _origin(url: str) -> tuple[str, int]:
    try:
        if not isinstance(url, str) or len(url) > 2048 or any(
            ord(c) <= 32 or ord(c) >= 127 or c == "\\" for c in url
        ):
            raise ValueError
        parsed = urlsplit(url)
        host = parsed.hostname
        if (
            parsed.scheme != "https"
            or not host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", host)
            or host.startswith(".")
            or host.endswith(".")
            or ".." in host
        ):
            raise ValueError
        port = parsed.port if parsed.port is not None else 443
        if not 1 <= port <= 65535:
            raise ValueError
        return host.lower(), port
    except (ValueError, TypeError):
        raise UpdateError("Invalid update URL.") from None


def _json_object(data: bytes) -> dict:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=unique_pairs,
                            parse_constant=lambda value: (_ for _ in ()).throw(ValueError()))
        if not isinstance(result, dict):
            raise TypeError
        return result
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise UpdateError("Invalid update metadata.") from None


def _decode_base64(value: object, max_bytes: int) -> bytes:
    try:
        if not isinstance(value, str) or len(value) > ((max_bytes + 2) // 3) * 4:
            raise ValueError
        decoded = base64.b64decode(value, validate=True)
        if len(decoded) > max_bytes:
            raise ValueError
        return decoded
    except (ValueError, binascii.Error):
        raise UpdateError("Invalid update metadata.") from None


def _text(value: object, limit: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise UpdateError("Invalid update metadata.")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise UpdateError("Invalid update metadata.")
    return value


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UpdateChecker:
    """A checker configured with a build-supplied feed URL and raw Ed25519 key."""

    def __init__(self, *, feed_url: str | None, pinned_key: bytes | None,
                 edition: str, channel: str):
        self._feed_url = feed_url
        self._pinned_key = pinned_key
        self._edition = edition
        self._channel = channel

    def _configuration(self) -> tuple[str, int]:
        if not self._feed_url or not self._pinned_key:
            raise UpdateNotConfigured("Updates are not configured for this build.")
        if not isinstance(self._pinned_key, bytes) or len(self._pinned_key) != 32:
            raise UpdateNotConfigured("Update trust is not configured correctly for this build.")
        if self._edition not in ("installer", "portable") or not isinstance(self._channel, str) \
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", self._channel):
            raise UpdateNotConfigured("Update edition or channel is not configured correctly.")
        return _origin(self._feed_url)

    def check(self) -> Release:
        """Perform one explicit HTTPS metadata request; never follows redirects."""
        self.check_configuration()
        request = Request(self._feed_url, headers={"Accept": "application/json",
                                                   "Accept-Encoding": "identity"})
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        deadline = time.monotonic() + NETWORK_DEADLINE_SECONDS
        try:
            with opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
                if response.status != 200:
                    raise UpdateError("Update check failed.")
                length = response.headers.get("Content-Length")
                if length is not None and (not length.isascii() or not length.isdecimal()
                                           or int(length) > MAX_METADATA_BYTES):
                    raise UpdateError("Update metadata is too large or invalid.")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise UpdateError("Unsupported update response encoding.")
                chunks = []
                total = 0
                while True:
                    if time.monotonic() > deadline:
                        raise UpdateError("Update check timed out.")
                    chunk = response.read1(min(8192, MAX_METADATA_BYTES + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_METADATA_BYTES:
                        raise UpdateError("Update metadata is too large or invalid.")
                    chunks.append(chunk)
        except UpdateError:
            raise
        except (HTTPError, URLError, OSError, ValueError, http.client.HTTPException):
            raise UpdateError("Update check failed; try again later.") from None
        return self._validate(b"".join(chunks))

    def check_configuration(self) -> None:
        """Check build-supplied update configuration without network access."""
        self._configuration()
        self._public_key()

    def _public_key(self):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import (
                Ed25519PublicKey,
            )
        except ImportError:
            raise UpdateNotConfigured("Update verification support is not installed.") from None
        try:
            return Ed25519PublicKey.from_public_bytes(self._pinned_key)
        except (ValueError, TypeError):
            raise UpdateNotConfigured("Update trust is not configured correctly for this build.") from None

    def _validate(self, envelope_bytes: bytes) -> Release:
        origin = self._configuration()
        if not isinstance(envelope_bytes, bytes) or len(envelope_bytes) > MAX_METADATA_BYTES:
            raise UpdateError("Invalid update metadata.")
        envelope = _json_object(envelope_bytes)
        if set(envelope) != {"signed", "signature"}:
            raise UpdateError("Invalid update metadata.")
        signed = _decode_base64(envelope["signed"], MAX_METADATA_BYTES)
        signature = _decode_base64(envelope["signature"], 64)
        key = self._public_key()
        try:
            from cryptography.exceptions import InvalidSignature
            key.verify(signature, signed)
        except InvalidSignature:
            raise UpdateError("Update metadata signature verification failed.") from None
        data = _json_object(signed)
        if set(data) != {"schema", "edition", "channel", "version", "build", "notes",
                         "expires", "artifact"} or type(data["schema"]) is not int \
                or data["schema"] != 1:
            raise UpdateError("Unsupported or invalid update metadata.")
        if data["edition"] != self._edition or data["channel"] != self._channel:
            raise UpdateError("Update edition or channel does not match this build.")
        version = _text(data["version"], 128)
        build = _text(data["build"], 128)
        notes = _text(data["notes"], 16384, empty=True)
        expires = _text(data["expires"], 20)
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", expires):
                raise ValueError
            expiry = datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            raise UpdateError("Invalid update metadata expiration.") from None
        if expiry <= datetime.now(timezone.utc):
            raise UpdateError("Update metadata has expired.")
        artifact = data["artifact"]
        if not isinstance(artifact, dict) or set(artifact) != {"url", "size", "sha256"}:
            raise UpdateError("Invalid update artifact metadata.")
        if _origin(artifact["url"]) != origin:
            raise UpdateError("Update artifact origin is not trusted.")
        size = artifact["size"]
        digest = artifact["sha256"]
        if type(size) is not int or not 0 < size <= MAX_ARTIFACT_BYTES \
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise UpdateError("Invalid update artifact metadata.")
        return Release(data["edition"], data["channel"], version, build, notes, expires,
                       artifact["url"], size, digest, envelope_bytes)

    def _validated_release(self, release: Release) -> Release:
        if not isinstance(release, Release):
            raise UpdateError("Invalid update metadata.")
        verified = self._validate(release._envelope)
        if release != verified:
            raise UpdateError("Update metadata has changed.")
        return verified

    def stage_artifact(self, release: Release, destination) -> None:
        """Explicitly download to a new file in a private staging directory.

        This must be called only after the user has reviewed and approved the
        release. Success means size and hash match signed metadata, not that the
        file is safe to execute or has a valid Authenticode signature.
        """
        verified = self._validated_release(release)
        try:
            stream = open(destination, "xb")  # noqa: SIM115
        except (OSError, ValueError, TypeError):
            raise UpdateError("Could not create a new update staging file.") from None

        complete = False
        try:
            with stream:
                request = Request(verified.artifact_url, headers={
                    "Accept": "application/octet-stream", "Accept-Encoding": "identity",
                })
                opener = build_opener(ProxyHandler({}), _NoRedirect())
                deadline = time.monotonic() + DOWNLOAD_DEADLINE_SECONDS
                digest = hashlib.sha256()
                size = 0
                with opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
                    if response.status != 200:
                        raise UpdateError("Update download failed.")
                    length = response.headers.get("Content-Length")
                    if length is not None and (
                        not length.isascii() or not length.isdecimal()
                        or int(length) != verified.artifact_size
                    ):
                        raise UpdateError("Update artifact size verification failed.")
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise UpdateError("Unsupported update response encoding.")
                    while True:
                        if time.monotonic() > deadline:
                            raise UpdateError("Update download timed out.")
                        chunk = response.read1(min(1024 * 1024, verified.artifact_size + 1 - size))
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > verified.artifact_size:
                            raise UpdateError("Update artifact size verification failed.")
                        digest.update(chunk)
                        stream.write(chunk)
                if size != verified.artifact_size or digest.hexdigest() != verified.artifact_sha256:
                    raise UpdateError("Update artifact integrity verification failed.")
                self._validated_release(release)
            complete = True
        except UpdateError:
            raise
        except (HTTPError, URLError, OSError, ValueError, http.client.HTTPException):
            raise UpdateError("Update download failed; try again later.") from None
        finally:
            if not complete:
                try:
                    os.unlink(destination)
                except FileNotFoundError:
                    pass
                except OSError:
                    raise UpdateError("Could not remove the incomplete update staging file.") from None

    def verify_artifact(self, release: Release, path) -> None:
        """Verify a local file against fresh signature, expiry, size and digest."""
        verified = self._validated_release(release)
        digest = hashlib.sha256()
        size = 0
        try:
            with open(path, "rb") as stream:
                while True:
                    chunk = stream.read(min(1024 * 1024, verified.artifact_size + 1 - size))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > verified.artifact_size:
                        raise UpdateError("Update artifact size verification failed.")
                    digest.update(chunk)
        except (OSError, ValueError, TypeError):
            raise UpdateError("Could not read the update artifact.") from None
        if size != verified.artifact_size or digest.hexdigest() != verified.artifact_sha256:
            raise UpdateError("Update artifact integrity verification failed.")
