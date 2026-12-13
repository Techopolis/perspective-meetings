"""Explicit Google desktop authorization and Windows-protected credential storage.

Nothing in this module contacts Google until a caller invokes an operation.
Desktop OAuth client registrations are supplied by the user, not embedded.
"""

import base64
import ctypes
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
)
READ_ONLY_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/calendar.events.readonly",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
)
SCOPE_NOTICE = (
    "Google will grant access to read and change events on all calendars you can edit, "
    "to list your calendars, and to verify your Google account identity. "
    "Perspective Meetings will use the calendar you select."
)
READ_ONLY_SCOPE_NOTICE = (
    "Google will grant read-only access to your events and calendar list, and verify "
    "your Google account identity. Google grants access across your calendars, not just "
    "the one you choose here."
)
_MAX_RESPONSE = 1024 * 1024
_CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"


class GoogleAuthError(Exception):
    """A safe-to-display authentication error, without server response data."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post(url, data, timeout=15):
    request = urllib.request.Request(
        url, urllib.parse.urlencode(data).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST",
    )
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            body = response.read(_MAX_RESPONSE + 1)
            if len(body) > _MAX_RESPONSE:
                raise GoogleAuthError("Google returned an oversized authentication response.")
            if not body:
                return {}
            result = json.loads(body)
            if not isinstance(result, dict):
                raise TypeError()
            return result
    except (OSError, ValueError, TypeError, UnicodeError, urllib.error.HTTPError):
        raise GoogleAuthError("Google authentication failed. Check your connection or sign in again.") from None


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data, protect):
    if os.name != "nt":
        raise GoogleAuthError("Windows user-bound credential protection is required.")
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = _Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if protect:
        fn = crypt.CryptProtectData
        fn.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
        args = (ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output))
    else:
        fn = crypt.CryptUnprotectData
        fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
        args = (ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output))
    fn.restype = wintypes.BOOL
    if not fn(*args):
        raise GoogleAuthError("Windows could not protect or open the Google credential cache.")
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel.LocalFree(output.pbData)


class WindowsTokenCache:
    """DPAPI current-user cache; the caller owns the chosen path and its removal."""

    def __init__(self, path):
        self.path = Path(path)

    def save(self, data):
        encoded = json.dumps(data, separators=(",", ":")).encode("utf-8")
        if len(encoded) > _MAX_RESPONSE:
            raise GoogleAuthError("The Google credential cache is too large.")
        encrypted = _dpapi(encoded, True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + "." + secrets.token_hex(12) + ".new")
        try:
            with temporary.open("xb") as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def load(self):
        try:
            with self.path.open("rb") as stream:
                encrypted = stream.read(_MAX_RESPONSE + 65537)
            if len(encrypted) > _MAX_RESPONSE + 65536:
                raise TypeError()
            value = json.loads(_dpapi(encrypted, False))
            if not isinstance(value, dict):
                raise TypeError()
            return value
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError, UnicodeError):
            raise GoogleAuthError("The Google credential cache could not be opened.") from None

    def clear(self):
        self.path.unlink(missing_ok=True)


def _pkce():
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _expiry(response):
    lifetime = response.get("expires_in")
    if isinstance(lifetime, bool) or not isinstance(lifetime, int) or not 1 <= lifetime <= 86400:
        raise GoogleAuthError("Google returned an invalid token lifetime.")
    return time.time() + max(0, lifetime - 60)


def _cert_request(url, method="GET", **kwargs):
    """Fetch only Google's fixed certificate endpoint, without redirect or token data."""
    if url != _CERTS_URL or method != "GET":
        raise GoogleAuthError("Google identity verification failed.")
    try:
        with urllib.request.build_opener(_NoRedirect()).open(url, timeout=15) as response:
            data = response.read(_MAX_RESPONSE + 1)
            if len(data) > _MAX_RESPONSE:
                raise GoogleAuthError("Google returned oversized identity verification data.")
            return SimpleNamespace(status=response.status, data=data)
    except OSError:
        raise GoogleAuthError("Google identity verification could not be completed.") from None


def _verify_identity(token, client_id, nonce, *, request=_cert_request):
    if not isinstance(token, str) or not token or len(token) > 32768:
        raise GoogleAuthError("Google did not provide a valid identity token.")
    try:
        from google.auth.exceptions import GoogleAuthError as GoogleLibraryError
        from google.oauth2 import id_token
    except ImportError:
        raise GoogleAuthError("Install the optional Google integration dependencies before signing in.") from None
    identity_errors = (GoogleAuthError, GoogleLibraryError, ValueError, TypeError, KeyError,
                       AttributeError, ImportError, OSError)
    try:
        from jwt.exceptions import PyJWTError
    except ImportError:
        pass
    else:
        identity_errors += (PyJWTError,)
    try:
        claims = id_token.verify_oauth2_token(token, request, audience=client_id)
        sub = claims.get("sub")
        token_nonce = claims.get("nonce")
        if (claims.get("aud") != client_id or claims.get("azp", client_id) != client_id
                or not isinstance(sub, str) or not sub.isascii() or not 1 <= len(sub) <= 255
                or any(not 33 <= ord(char) <= 126 for char in sub)
                or not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce, nonce)):
            raise ValueError()
        return sub
    except identity_errors:
        raise GoogleAuthError("Google account identity could not be verified. Sign in again.") from None


def _receive_authorization(client_id, scopes, timeout, browser_open, nonce, cancel_event=None):
    state = secrets.token_urlsafe(32)
    verifier, challenge = _pkce()
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *args):
            pass

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            valid_state = query.get("state", [])
            valid = (parsed.path == "/oauth2callback" and len(valid_state) == 1
                     and hmac.compare_digest(valid_state[0], state))
            if valid and not result:
                codes = query.get("code", [])
                errors = query.get("error", [])
                if len(codes) == 1 and codes[0] and not errors:
                    result["code"] = codes[0]
                elif len(errors) == 1 and not codes:
                    result["denied"] = True
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"You may return to Perspective Meetings." if valid else b"Invalid request.")

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.5
        redirect_uri = f"http://127.0.0.1:{server.server_port}/oauth2callback"
        params = {
            "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": " ".join(scopes), "state": state, "code_challenge": challenge,
            "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent",
            "nonce": nonce,
        }
        if not browser_open(AUTH_URL + "?" + urllib.parse.urlencode(params)):
            raise GoogleAuthError("The system browser could not be opened.")
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline and not (cancel_event and cancel_event.is_set()):
            server.handle_request()
    if "code" not in result:
        raise GoogleAuthError("Google sign-in was cancelled or timed out.")
    return result["code"], verifier, redirect_uri


class GoogleAuthorization:
    """Explicit, blocking sign-in, token refresh, and local disconnect operations."""

    def __init__(self, client_id, client_secret, cache, *, post=_post, verify_identity=_verify_identity,
                 read_only=False):
        if not isinstance(client_id, str) or not client_id.strip():
            raise ValueError("A Google desktop OAuth client ID is required.")
        if not isinstance(client_secret, str) or not client_secret.strip():
            raise ValueError("The desktop OAuth registration's client secret is required.")
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.cache = cache
        self._post = post
        self._verify_identity = verify_identity
        self.scopes = READ_ONLY_SCOPES if read_only else SCOPES
        self._lock = threading.Lock()

    def connect(self, *, consent, timeout=180, browser_open=webbrowser.open, expected_subject=None,
                cancel_event=None):
        if consent is not True:
            raise ValueError("Explicit permission for Google Calendar access is required.")
        if not 1 <= timeout <= 600:
            raise ValueError("Invalid sign-in timeout.")
        if cancel_event and cancel_event.is_set():
            raise GoogleAuthError("Google sign-in was cancelled.")
        nonce = secrets.token_urlsafe(32)
        code, verifier, redirect = _receive_authorization(
            self.client_id, self.scopes, timeout, browser_open, nonce, cancel_event)
        if cancel_event and cancel_event.is_set():
            raise GoogleAuthError("Google sign-in was cancelled.")
        response = self._post(TOKEN_URL, {
            "code": code, "client_id": self.client_id, "client_secret": self.client_secret,
            "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier,
        })
        if not all(isinstance(response.get(key), str) and response[key]
                   and len(response[key]) <= 16384 for key in ("refresh_token", "access_token")):
            raise GoogleAuthError("Google did not provide the required offline authorization.")
        granted = response.get("scope")
        if not isinstance(granted, str) or not set(self.scopes).issubset(granted.split()):
            raise GoogleAuthError("Google did not grant both required Calendar permissions.")
        subject = self._verify_identity(response.get("id_token"), self.client_id, nonce)
        if expected_subject is not None and (
            not isinstance(expected_subject, str) or not expected_subject.isascii()
            or not hmac.compare_digest(subject, expected_subject)
        ):
            raise GoogleAuthError("The signed-in Google account does not match the selected account.")
        if cancel_event and cancel_event.is_set():
            raise GoogleAuthError("Google sign-in was cancelled.")
        self.cache.save({
            "client_id": self.client_id, "refresh_token": response["refresh_token"],
            "access_token": response["access_token"],
            "expires_at": _expiry(response), "subject": subject, "scopes": list(self.scopes),
        })
        return subject

    def account_subject(self):
        """Return the verified stable Google subject from the user-bound cache."""
        data = self.cache.load()
        if (not data or data.get("client_id") != self.client_id
                or not isinstance(data.get("subject"), str) or not data["subject"]):
            raise GoogleAuthError("Sign in again to verify the Google account identity.")
        return data["subject"]

    def access_token(self, *, expected_subject=None):
        with self._lock:
            data = self.cache.load()
            if (not data or data.get("client_id") != self.client_id or not data.get("refresh_token")
                    or not isinstance(data.get("subject"), str) or not data["subject"]):
                raise GoogleAuthError("Connect this Google account before synchronizing.")
            cached_scopes = data.get("scopes")
            if cached_scopes is None and self.scopes == SCOPES:
                # Verified pre-scope-cache tokens were issued only for SCOPES.
                cached_scopes = SCOPES
            if (not isinstance(cached_scopes, (tuple, list))
                    or any(not isinstance(scope, str) for scope in cached_scopes)
                    or not set(self.scopes).issubset(cached_scopes)):
                raise GoogleAuthError("Sign in again to grant the required Google permissions.")
            if expected_subject is not None and (
                not isinstance(expected_subject, str) or not expected_subject.isascii()
                or not data["subject"].isascii()
                or not hmac.compare_digest(data["subject"], expected_subject)
            ):
                raise GoogleAuthError("The Google account changed. Select the intended account again.")
            if data.get("access_token") and data.get("expires_at", 0) > time.time():
                return data["access_token"]
            response = self._post(TOKEN_URL, {
                "client_id": self.client_id, "client_secret": self.client_secret,
                "refresh_token": data["refresh_token"], "grant_type": "refresh_token",
            })
            if (not isinstance(response.get("access_token"), str)
                    or not response["access_token"] or len(response["access_token"]) > 16384):
                raise GoogleAuthError("Google authorization expired. Sign in again.")
            data["access_token"] = response["access_token"]
            data["expires_at"] = _expiry(response)
            if response.get("refresh_token"):
                if not isinstance(response["refresh_token"], str) or len(response["refresh_token"]) > 16384:
                    raise GoogleAuthError("Google returned an invalid refresh token.")
                data["refresh_token"] = response["refresh_token"]
            self.cache.save(data)
            return data["access_token"]

    def disconnect(self, *, revoke=False):
        """Forget local tokens even if optional online revocation fails."""
        try:
            data = self.cache.load() if revoke else None
            if data and data.get("refresh_token"):
                self._post(REVOKE_URL, {"token": data["refresh_token"]})
        finally:
            self.cache.clear()
