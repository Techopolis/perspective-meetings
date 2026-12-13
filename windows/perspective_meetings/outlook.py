"""Opt-in Outlook access. This module never starts network work on import.

Requires msal, requests and pywin32 on Windows. The caller must register a
Microsoft Entra public client with http://localhost as a mobile/desktop
redirect URI, enable public-client flows, and permit delegated Calendars.ReadBasic
and, only after separate write consent, Calendars.ReadWrite.
Choose account types appropriate to the intended personal and/or work accounts.
Organization consent policies may prevent access.
"""

import json
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from urllib.parse import quote, urlsplit

from .diagnostics import log_event
from .library import validate_url

SCOPES = ["Calendars.ReadBasic"]
WRITE_SCOPES = ["Calendars.ReadWrite"]
GRAPH_URL = "https://graph.microsoft.com/v1.0/me/calendar/calendarView"
EVENTS_URL = "https://graph.microsoft.com/v1.0/me/calendar/events"
MAX_RANGE = timedelta(days=93)
MAX_PAGES = 100
MAX_PAGE_BYTES = 2 * 1024 * 1024


_log_lock = threading.Lock()
_private_operations = 0


class _PrivateLogFilter(logging.Filter):
    def filter(self, record):
        return _private_operations == 0


_private_log_filter = _PrivateLogFilter()


def _install_log_filters():
    # MSAL's browser callback runs on another thread and may log an auth code.
    # Temporarily suppress library logs for all threads during Outlook operations.
    names = list(logging.root.manager.loggerDict)
    names.extend(("msal", "msal.oauth2cli.authcode", "urllib3.connectionpool"))
    for name in names:
        if name == "msal" or name.startswith(("msal.", "urllib3.")):
            logger = logging.getLogger(name)
            if _private_log_filter not in logger.filters:
                logger.addFilter(_private_log_filter)


def _private_network(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        global _private_operations
        with _log_lock:
            _private_operations += 1
            _install_log_filters()
        try:
            return function(*args, **kwargs)
        finally:
            with _log_lock:
                _private_operations -= 1
    return wrapped


def _diagnosed(event_name, *, count_result=False):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            started = time.monotonic()
            log_event(event_name, status="started")
            completed = False
            reason = "unexpected"
            try:
                result = function(*args, **kwargs)
                completed = True
            except OutlookError as exc:
                reason = exc.reason
                raise
            finally:
                if not completed:
                    log_event(event_name, status="failed", reason=reason,
                              duration_ms=int((time.monotonic() - started) * 1000))
            fields = {"duration_ms": int((time.monotonic() - started) * 1000)}
            if count_result:
                fields["count"] = len(result)
            log_event(event_name, status="success", **fields)
            return result
        return wrapped
    return decorate


class OutlookError(Exception):
    """A safe, user-facing error without server responses or URLs."""

    def __init__(self, message, *, reason="unexpected"):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, repr=False)
class EventDraft:
    meeting_id: str
    title: str
    url: str
    start: datetime
    end: datetime
    attendees: tuple
    reminder_minutes: int | None


@dataclass(frozen=True, repr=False)
class EventSnapshot:
    """Versioned preview; start and end are Graph date-time strings in UTC."""

    event_id: str
    etag: str
    account_id: str
    subject: str
    start: str
    end: str
    original_start_timezone: str
    original_end_timezone: str
    attendee_count: int
    is_online_meeting: bool


def make_event_draft(meeting, title, start, end, zone, attendees="", reminder=""):
    """Validate form data and freeze a primary-calendar event for preview."""
    try:
        if (not isinstance(meeting, dict) or not isinstance(meeting.get("id"), str)
                or not meeting["id"] or not validate_url(meeting.get("url"))):
            raise ValueError
        if (not isinstance(title, str) or not title.strip() or len(title.strip()) > 255
                or any(ord(char) < 32 or ord(char) == 127 for char in title)):
            raise ValueError
        match = re.fullmatch(r"([+-])(\d{2}):(\d{2})", zone)
        if zone == "UTC":
            offset = timedelta()
        elif match and int(match[2]) <= 14 and int(match[3]) < 60 and (
                int(match[2]) < 14 or int(match[3]) == 0):
            offset = timedelta(hours=int(match[2]), minutes=int(match[3]))
            if match[1] == "-":
                offset = -offset
        else:
            raise ValueError
        tz = timezone(offset)
        begin = datetime.strptime(start, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        finish = datetime.strptime(end, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        if finish <= begin:
            raise ValueError
        begin.astimezone(timezone.utc)
        finish.astimezone(timezone.utc)
        addresses = tuple(item.strip() for item in re.split(r"[,;\n]", attendees) if item.strip())
        email_pattern = r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}"
        if (len(addresses) > 100 or len({a.casefold() for a in addresses}) != len(addresses)
                or any(len(a) > 254 or not re.fullmatch(email_pattern, a)
                       or ".." in a or a.startswith(".") or a.split("@")[0].endswith(".")
                       or any(not part or part.startswith("-") or part.endswith("-")
                              for part in a.split("@")[1].split("."))
                       for a in addresses)):
            raise ValueError
        minutes = None if reminder == "" else int(reminder)
        if minutes is not None and (not reminder.isascii() or not reminder.isdecimal()
                                    or minutes > 20160):
            raise ValueError
        return EventDraft(meeting["id"], title.strip(), meeting["url"].strip(),
                          begin, finish, addresses, minutes)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise OutlookError(
            "Check the saved meeting link, title, dates, UTC offset, attendee addresses "
            "and reminder (0–20160 whole minutes).",
            reason="invalid_input",
        ) from None


def _validate_draft(draft):
    try:
        if not isinstance(draft, EventDraft):
            raise TypeError
        offset = draft.start.strftime("%z")
        if (len(offset) != 5 or draft.end.strftime("%z") != offset
                or draft.start.second or draft.start.microsecond
                or draft.end.second or draft.end.microsecond):
            raise ValueError
        zone = offset[:3] + ":" + offset[3:]
        checked = make_event_draft(
            {"id": draft.meeting_id, "url": draft.url}, draft.title,
            draft.start.strftime("%Y-%m-%d %H:%M"),
            draft.end.strftime("%Y-%m-%d %H:%M"), zone,
            ",".join(draft.attendees),
            "" if draft.reminder_minutes is None else str(draft.reminder_minutes),
        )
        if checked != draft:
            raise ValueError
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise OutlookError("Event details are invalid; preview them again.",
                           reason="invalid_input") from None


def meeting_join_url(event):
    """Return a supported structured online-meeting link, without opening it."""
    if (not isinstance(event, dict) or event.get("isOnlineMeeting") is not True
            or event.get("isCancelled") is not False):
        return None
    online_meeting = event.get("onlineMeeting")
    if not isinstance(online_meeting, dict):
        return None
    url = online_meeting.get("joinUrl")
    return url.strip() if validate_url(url) else None


class _DPAPIError(Exception):
    pass


def _transport_errors():
    try:
        from requests.exceptions import RequestException
    except ImportError:
        return (OSError,)
    return (OSError, RequestException)


def _auth_errors(msal_module):
    errors = _transport_errors() + (ValueError, TypeError, KeyError, RecursionError)
    for name in ("BrowserInteractionTimeoutError", "IdTokenError"):
        error = getattr(msal_module, name, None)
        if isinstance(error, type) and issubclass(error, Exception):
            errors += (error,)
    return errors


def _failure_reason(exc, default, msal_module=None):
    timeouts = (TimeoutError,)
    try:
        from requests.exceptions import Timeout
        timeouts += (Timeout,)
    except ImportError:
        pass
    browser_timeout = getattr(msal_module, "BrowserInteractionTimeoutError", None)
    if isinstance(browser_timeout, type) and issubclass(browser_timeout, Exception):
        timeouts += (browser_timeout,)
    return "timeout" if isinstance(exc, timeouts) else default


class ProtectedCache:
    """Single-account MSAL cache, encrypted for the current Windows user."""

    def __init__(self, data_dir, protect=None, unprotect=None):
        self.path = Path(data_dir) / "outlook-token-cache.dpapi"
        self._protect = protect
        self._unprotect = unprotect

    def _crypto(self):
        if self._protect is None or self._unprotect is None:
            try:
                import pywintypes
                import win32crypt
            except ImportError:
                raise OutlookError("Windows DPAPI requires the pywin32 package.",
                                   reason="missing_dependency") from None

            def protect(data):
                try:
                    return win32crypt.CryptProtectData(data, None, None, None, None, 1)
                except pywintypes.error:
                    raise _DPAPIError from None

            def unprotect(data):
                try:
                    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]
                except pywintypes.error:
                    raise _DPAPIError from None

            self._protect, self._unprotect = protect, unprotect

    def load(self):
        if not self.path.exists():
            return None
        try:
            self._crypto()
            value = json.loads(self._unprotect(self.path.read_bytes()).decode("utf-8"))
            if (not isinstance(value, dict) or not isinstance(value.get("client_id"), str)
                    or not isinstance(value.get("cache"), str)):
                raise ValueError
            return value
        except OutlookError:
            raise
        except (OSError, ValueError, TypeError, RecursionError, _DPAPIError):
            raise OutlookError(
                "The Outlook token cache cannot be opened for this Windows user. "
                "Disconnect to remove it, then sign in again.", reason="cache_unavailable"
            ) from None

    def save(self, client_id, serialized):
        temp = None
        try:
            self._crypto()
            encrypted = self._protect(json.dumps(
                {"client_id": client_id, "cache": serialized}
            ).encode("utf-8"))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + "." + uuid.uuid4().hex)
            with temp.open("xb") as stream:
                stream.write(encrypted)
            os.replace(temp, self.path)
        except OutlookError:
            raise
        except (OSError, ValueError, TypeError, RecursionError, _DPAPIError):
            raise OutlookError("Could not securely save the Outlook token cache.",
                               reason="storage") from None
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    raise OutlookError("Could not remove a temporary Outlook cache file.",
                                       reason="storage") from None

    def clear(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise OutlookError("Could not remove the Outlook token cache. Try again.",
                               reason="storage") from None


class _TimeoutHTTP:
    def __init__(self, session):
        self.session = session

    def get(self, url, **kwargs):
        kwargs.setdefault("timeout", 15)
        return self.session.get(url, **kwargs)

    def post(self, url, **kwargs):
        kwargs.setdefault("timeout", 15)
        return self.session.post(url, **kwargs)


def _validate_next_url(url):
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname == "graph.microsoft.com"
            and parts.port in (None, 443)
            and parts.username is None
            and parts.password is None
            and parts.path == "/v1.0/me/calendar/calendarView"
            and not parts.fragment
        )
    except ValueError:
        return False


class OutlookClient:
    """One explicitly connected account; all network operations are caller initiated."""

    def __init__(self, data_dir, cache=None, http=None, msal_module=None):
        self.cache_file = cache or ProtectedCache(data_dir)
        self.http = http
        self.msal = msal_module
        self.app = None
        self.token_cache = None
        self.client_id = None
        self.account = None
        self.write_authorized = False

    @_diagnosed("outlook_connect")
    @_private_network
    def connect(self, client_id):
        try:
            client_id = str(uuid.UUID(client_id.strip()))
        except (ValueError, AttributeError):
            raise OutlookError("Enter the application (client) ID as a GUID.",
                               reason="invalid_input") from None
        if self.app is not None:
            raise OutlookError("Disconnect the current account before connecting another.",
                               reason="invalid_input")
        stored = self.cache_file.load()
        if stored and stored.get("client_id") != client_id:
            raise OutlookError("Disconnect the saved account before using another client ID.",
                               reason="invalid_input")
        try:
            if self.msal is None:
                import msal
                import msal.oauth2cli.authcode
                self.msal = msal
            if self.http is None:
                import requests
                self.http = requests.Session()
            with _log_lock:
                _install_log_filters()
            cache = self.msal.SerializableTokenCache()
            if stored:
                cache.deserialize(stored["cache"])
            app = self.msal.PublicClientApplication(
                client_id, authority="https://login.microsoftonline.com/common",
                token_cache=cache, http_client=_TimeoutHTTP(self.http),
                enable_broker_on_windows=False, enable_pii_log=False,
            )
            result = app.acquire_token_interactive(scopes=SCOPES, timeout=180)
            if not result or not result.get("access_token"):
                raise OutlookError(
                    "Sign-in or calendar consent was not completed. Check account and "
                    "organization policies, then try again.", reason="consent_denied"
                )
            accounts = app.get_accounts()
            if len(accounts) != 1:
                raise OutlookError(
                    "Could not identify one account. Disconnect the saved account and retry.",
                    reason="authentication_failed",
                )
            self.cache_file.save(client_id, cache.serialize())
        except OutlookError:
            raise
        except ImportError:
            raise OutlookError("Install the msal, requests and pywin32 packages.",
                               reason="missing_dependency") from None
        except _auth_errors(self.msal) as exc:
            raise OutlookError(
                "Sign-in failed or timed out. Check connectivity, app registration, "
                "and your organization's consent policy.",
                reason=_failure_reason(exc, "authentication_failed", self.msal),
            ) from None
        self.app, self.token_cache, self.client_id, self.account = (
            app, cache, client_id, accounts[0]
        )
        return self.account.get("username") or "Microsoft account"

    @_diagnosed("outlook_connect")
    @_private_network
    def restore(self):
        """Restore the saved single account silently, with read scopes only.

        Return None when no account was saved. Never invoke interactive sign-in;
        authorization failures leave the client disconnected.
        """
        if self.app is not None:
            raise OutlookError("Disconnect the current account first.", reason="invalid_input")
        stored = self.cache_file.load()
        if not stored:
            return None
        try:
            client_id = str(uuid.UUID(stored["client_id"]))
            if self.msal is None:
                import msal
                import msal.oauth2cli.authcode
                self.msal = msal
            if self.http is None:
                import requests
                self.http = requests.Session()
            with _log_lock:
                _install_log_filters()
            cache = self.msal.SerializableTokenCache()
            cache.deserialize(stored["cache"])
            app = self.msal.PublicClientApplication(
                client_id, authority="https://login.microsoftonline.com/common",
                token_cache=cache, http_client=_TimeoutHTTP(self.http),
                enable_broker_on_windows=False, enable_pii_log=False,
            )
            accounts = app.get_accounts()
            if (len(accounts) != 1 or not isinstance(accounts[0].get("home_account_id"), str)
                    or not accounts[0]["home_account_id"]):
                raise OutlookError("Cannot identify the saved account. Reconnect.",
                                   reason="authentication_failed")
            result = app.acquire_token_silent(SCOPES, account=accounts[0])
            if not result or not result.get("access_token"):
                raise OutlookError("Saved sign-in expired or needs consent. Reconnect.",
                                   reason="unauthorized")
            if cache.has_state_changed:
                self.cache_file.save(client_id, cache.serialize())
        except OutlookError:
            raise
        except ImportError:
            raise OutlookError("Install the msal, requests and pywin32 packages.",
                               reason="missing_dependency") from None
        except _auth_errors(self.msal) as exc:
            raise OutlookError("Could not restore the saved Outlook sign-in.",
                               reason=_failure_reason(exc, "authentication_failed",
                                                      self.msal)) from None
        self.app, self.token_cache, self.client_id, self.account = (
            app, cache, client_id, accounts[0]
        )
        self.write_authorized = False
        return self.account.get("username") or "Microsoft account"

    @_diagnosed("outlook_disconnect")
    def disconnect(self):
        # Clear in-memory credentials even if the on-disk removal fails.
        self.app = self.token_cache = self.client_id = self.account = None
        self.write_authorized = False
        self.cache_file.clear()

    @_diagnosed("outlook_create")
    @_private_network
    def authorize_write(self):
        """Interactively request write permission for the already connected account."""
        if self.app is None:
            raise OutlookError("Connect an account first.", reason="unauthorized")
        account_id = self.account.get("home_account_id")
        if not isinstance(account_id, str) or not account_id:
            raise OutlookError("Cannot verify the connected account. Disconnect and reconnect.",
                               reason="authentication_failed")
        self.write_authorized = False
        snapshot = self.token_cache.serialize()
        committed = False
        try:
            try:
                result = self.app.acquire_token_interactive(
                    scopes=WRITE_SCOPES, timeout=180, login_hint=self.account.get("username"),
                )
                if not result or not result.get("access_token"):
                    raise OutlookError("Calendar write consent was not completed.",
                                       reason="consent_denied")
                accounts = self.app.get_accounts()
                if len(accounts) != 1 or accounts[0].get("home_account_id") != account_id:
                    raise OutlookError("Sign in with the connected account; no event was created.",
                                       reason="authentication_failed")
                token = self.app.acquire_token_silent(WRITE_SCOPES, account=self.account)
                if not token or not token.get("access_token"):
                    raise OutlookError("Write consent is unavailable for the connected account.",
                                       reason="consent_denied")
                self.cache_file.save(self.client_id, self.token_cache.serialize())
            except _auth_errors(self.msal) as exc:
                raise OutlookError("Write authorization failed or timed out; no event was created.",
                                   reason=_failure_reason(exc, "authentication_failed",
                                                          self.msal)) from None
            self.write_authorized = True
            committed = True
        finally:
            if not committed:
                self.token_cache.deserialize(snapshot)

    @_diagnosed("outlook_create")
    @_private_network
    def create_event(self, draft, *, confirmed_preview=False, confirmed_invitations=False):
        """Create once after preview; attendee invitations require separate confirmation."""
        if self.app is None or not self.write_authorized:
            raise OutlookError("Request calendar write consent first.", reason="unauthorized")
        if not isinstance(draft, EventDraft) or confirmed_preview is not True:
            raise OutlookError("Preview and confirm the event first.", reason="invalid_input")
        _validate_draft(draft)
        if draft.attendees and confirmed_invitations is not True:
            raise OutlookError("Confirm sending invitations separately.", reason="consent_denied")
        try:
            token = self.app.acquire_token_silent(WRITE_SCOPES, account=self.account)
            if self.token_cache.has_state_changed:
                self.cache_file.save(self.client_id, self.token_cache.serialize())
        except OutlookError:
            raise
        except _auth_errors(self.msal) as exc:
            raise OutlookError("Write authorization expired; no event was created.",
                               reason=_failure_reason(exc, "authentication_failed",
                                                      self.msal)) from None
        if not token or not token.get("access_token"):
            raise OutlookError("Write authorization expired; request consent again.",
                               reason="unauthorized")
        def utc(value):
            return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

        payload = {
            "subject": draft.title,
            "body": {"contentType": "text", "content": "Join meeting: " + draft.url},
            "start": {"dateTime": utc(draft.start), "timeZone": "UTC"},
            "end": {"dateTime": utc(draft.end), "timeZone": "UTC"},
            "isReminderOn": draft.reminder_minutes is not None,
        }
        if draft.reminder_minutes is not None:
            payload["reminderMinutesBeforeStart"] = draft.reminder_minutes
        if draft.attendees:
            payload["attendees"] = [
                {"emailAddress": {"address": address}, "type": "required"}
                for address in draft.attendees
            ]
        ambiguous = ("The event may have been created or invitations sent. Check the primary "
                     "calendar and sent invitations before trying again; no retry was made.")
        try:
            response = self.http.post(
                EVENTS_URL, headers={"Authorization": "Bearer " + token["access_token"],
                                     "Accept": "application/json"},
                json=payload, timeout=15, allow_redirects=False, stream=True,
            )
        except _transport_errors() + (RuntimeError, ValueError, TypeError) as exc:
            raise OutlookError(ambiguous, reason=_failure_reason(exc, "network")) from None
        try:
            status = response.status_code
            if type(status) is int and 100 <= status <= 599:
                log_event("outlook_create", status="started", http_status=status)
            if status != 201:
                reason = {401: "unauthorized", 403: "permission_denied",
                          429: "throttled"}.get(status, "unexpected")
                raise OutlookError(ambiguous, reason=reason)
        finally:
            response.close()

    def _write_token(self):
        if self.app is None or not self.write_authorized:
            raise OutlookError("Request calendar write consent first.", reason="unauthorized")
        try:
            result = self.app.acquire_token_silent(WRITE_SCOPES, account=self.account)
            if self.token_cache.has_state_changed:
                self.cache_file.save(self.client_id, self.token_cache.serialize())
        except OutlookError:
            raise
        except _auth_errors(self.msal) as exc:
            raise OutlookError("Write authorization could not be refreshed.",
                               reason=_failure_reason(exc, "authentication_failed",
                                                      self.msal)) from None
        if not result or not result.get("access_token"):
            raise OutlookError("Write authorization expired; request consent again.",
                               reason="unauthorized")
        return result["access_token"]

    @staticmethod
    def _event_url(event_id):
        if (not isinstance(event_id, str) or not event_id or len(event_id) > 2048
                or event_id in (".", "..")
                or any(ord(char) < 33 or ord(char) > 126 for char in event_id)):
            raise OutlookError("Invalid event identifier.", reason="invalid_input")
        return EVENTS_URL + "/" + quote(event_id, safe="")

    def _read_event_snapshot(self, event_id, token):
        url = self._event_url(event_id)
        try:
            response = self.http.get(
                url, headers={"Authorization": "Bearer " + token,
                              "Accept": "application/json",
                              "Prefer": 'outlook.timezone="UTC"'},
                params={"$select": "id,subject,start,end,type,recurrence,isOrganizer,"
                                   "isCancelled,isAllDay,attendees,isOnlineMeeting,"
                                   "originalStartTimeZone,originalEndTimeZone"},
                timeout=15, allow_redirects=False, stream=True,
            )
        except _transport_errors() as exc:
            raise OutlookError("Could not read the event. Try again.",
                               reason=_failure_reason(exc, "network")) from None
        try:
            if response.status_code == 404:
                raise OutlookError("The event was deleted or is unavailable.", reason="conflict")
            if response.status_code != 200:
                reason = {401: "unauthorized", 403: "permission_denied",
                          429: "throttled"}.get(response.status_code, "network")
                raise OutlookError("Could not read the event.", reason=reason)
            try:
                chunks, size = [], 0
                for chunk in response.iter_content(chunk_size=65536):
                    size += len(chunk)
                    if size > MAX_PAGE_BYTES:
                        raise ValueError
                    chunks.append(chunk)
                event = json.loads(b"".join(chunks))
                etag = event["@odata.etag"]
                if (event["id"] != event_id or not isinstance(etag, str)
                        or len(etag) > 1024
                        or not re.fullmatch(r'(?:W/)?"[\x21\x23-\x7e]*"', etag)
                        or not isinstance(event["subject"], str)
                        or len(event["subject"]) > 255
                        or not isinstance(event["attendees"], list)
                        or len(event["attendees"]) > 1000
                        or not all(isinstance(item, dict) for item in event["attendees"])
                        or not isinstance(event["originalStartTimeZone"], str)
                        or not event["originalStartTimeZone"]
                        or not isinstance(event["originalEndTimeZone"], str)
                        or not event["originalEndTimeZone"]
                        or type(event["isOnlineMeeting"]) is not bool):
                    raise ValueError
                if (event["type"] != "singleInstance" or event["recurrence"] is not None
                        or event["isOrganizer"] is not True or event["isCancelled"] is not False
                        or event["isAllDay"] is not False):
                    raise OutlookError(
                        "Only non-recurring, timed events you organize can be changed here.",
                        reason="invalid_input",
                    )
                start, end = event["start"], event["end"]
                if (not isinstance(start, dict) or not isinstance(end, dict)
                        or start.get("timeZone") != "UTC" or end.get("timeZone") != "UTC"
                        or not isinstance(start.get("dateTime"), str)
                        or not isinstance(end.get("dateTime"), str)):
                    raise ValueError
                begin, finish = (datetime.fromisoformat(item["dateTime"])
                                 for item in (start, end))
                if begin.tzinfo is not None or finish.tzinfo is not None or finish <= begin:
                    raise ValueError
                return EventSnapshot(
                    event_id, etag, self.account["home_account_id"], event["subject"],
                    start["dateTime"], end["dateTime"], event["originalStartTimeZone"],
                    event["originalEndTimeZone"], len(event["attendees"]),
                    event["isOnlineMeeting"],
                )
            except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
                raise OutlookError("The event cannot be safely read or preserved.",
                                   reason="response_invalid") from None
            except _transport_errors() as exc:
                raise OutlookError("Could not read the event. Try again.",
                                   reason=_failure_reason(exc, "network")) from None
        finally:
            response.close()

    @_private_network
    def get_event_for_edit(self, event_id):
        """Read an organizer's single timed event after write consent; change nothing."""
        return self._read_event_snapshot(event_id, self._write_token())

    def _change_event(self, snapshot, payload, *, confirmed_preview, confirmed_consequences):
        token = self._write_token()
        if not isinstance(snapshot, EventSnapshot) or confirmed_preview is not True:
            raise OutlookError("Preview and confirm the event change first.",
                               reason="invalid_input")
        if confirmed_consequences is not True:
            raise OutlookError("Confirm invitation or cancellation consequences separately.",
                               reason="consent_denied")
        if snapshot.account_id != self.account.get("home_account_id"):
            raise OutlookError("The preview belongs to another account.", reason="conflict")
        current = self._read_event_snapshot(snapshot.event_id, token)
        if current != snapshot:
            raise OutlookError("The event changed; refresh and review it again.",
                               reason="conflict")
        headers = {"Authorization": "Bearer " + token, "If-Match": snapshot.etag,
                   "Accept": "application/json"}
        ambiguous = ("The event change may have succeeded and messages may have been sent. "
                     "Check the calendar and sent messages before trying again; no retry was made.")
        try:
            if payload is None:
                response = self.http.delete(self._event_url(snapshot.event_id), headers=headers,
                                            timeout=15, allow_redirects=False, stream=True)
            else:
                response = self.http.patch(self._event_url(snapshot.event_id), headers=headers,
                                           json=payload, timeout=15, allow_redirects=False,
                                           stream=True)
        except _transport_errors() + (RuntimeError, ValueError, TypeError):
            raise OutlookError(ambiguous, reason="uncertain") from None
        try:
            status = response.status_code
            if status in (404, 409, 412):
                raise OutlookError("The event changed or was deleted; refresh and review it.",
                                   reason="conflict")
            if status != (204 if payload is None else 200):
                raise OutlookError(ambiguous, reason="uncertain")
        finally:
            response.close()

    @_private_network
    def update_event(self, snapshot, *, subject=None, start=None, end=None,
                     confirmed_preview=False, confirmed_invitations=False):
        """Patch subject and/or both UTC-original boundaries after two confirmations.

        Updating can send meeting updates to attendees. Other fields are not sent.
        """
        payload = {}
        if subject is not None:
            if (not isinstance(subject, str) or not subject.strip() or len(subject) > 255
                    or any(ord(char) < 32 or ord(char) == 127 for char in subject)):
                raise OutlookError("Invalid event subject.", reason="invalid_input")
            payload["subject"] = subject
        if start is not None or end is not None:
            try:
                if (not isinstance(snapshot, EventSnapshot)
                        or snapshot.original_start_timezone != "UTC"
                        or snapshot.original_end_timezone != "UTC"):
                    raise ValueError
                if (not isinstance(start, datetime) or not isinstance(end, datetime)
                        or start.utcoffset() is None or end.utcoffset() is None):
                    raise ValueError
                begin, finish = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
                if finish <= begin:
                    raise ValueError
                payload["start"] = {"dateTime": begin.replace(tzinfo=None).isoformat(),
                                    "timeZone": "UTC"}
                payload["end"] = {"dateTime": finish.replace(tzinfo=None).isoformat(),
                                  "timeZone": "UTC"}
            except (ValueError, TypeError, OverflowError):
                raise OutlookError("Invalid event start or end.", reason="invalid_input") from None
        if not payload:
            raise OutlookError("Choose an event change first.", reason="invalid_input")
        self._change_event(snapshot, payload, confirmed_preview=confirmed_preview,
                           confirmed_consequences=confirmed_invitations)

    @_private_network
    def delete_event(self, snapshot, *, confirmed_preview=False, confirmed_cancellation=False):
        """Delete once; confirmation must acknowledge possible attendee cancellations."""
        self._change_event(snapshot, None, confirmed_preview=confirmed_preview,
                           confirmed_consequences=confirmed_cancellation)

    @_diagnosed("outlook_list", count_result=True)
    @_private_network
    def list_events(self, start, end):
        if self.app is None:
            raise OutlookError("Connect an account first.", reason="unauthorized")
        if (not isinstance(start, datetime) or not isinstance(end, datetime)
                or start.utcoffset() is None or end.utcoffset() is None):
            raise OutlookError("Start and end must include time zones.", reason="invalid_input")
        start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        if end <= start or end - start > MAX_RANGE:
            raise OutlookError("Choose a date range greater than zero and at most 93 days.",
                               reason="invalid_input")
        try:
            result = self.app.acquire_token_silent(SCOPES, account=self.account)
            if self.token_cache.has_state_changed:
                self.cache_file.save(self.client_id, self.token_cache.serialize())
        except OutlookError:
            raise
        except _auth_errors(self.msal) as exc:
            raise OutlookError("Token refresh failed or timed out. Reconnect and try again.",
                               reason=_failure_reason(exc, "authentication_failed",
                                                      self.msal)) from None
        if not result or not result.get("access_token"):
            raise OutlookError("Sign-in expired or additional consent is required. Reconnect.",
                               reason="unauthorized")
        headers = {
            "Authorization": "Bearer " + result["access_token"],
            "Prefer": 'outlook.timezone="UTC"',
            "Accept": "application/json",
        }
        params = {
            "startDateTime": start.isoformat(), "endDateTime": end.isoformat(),
            "$select": ("id,subject,start,end,isAllDay,isCancelled,location,showAs,"
                        "isOnlineMeeting,onlineMeeting"),
            "$top": "100",
        }
        events, seen, pages = [], set(), set()
        url = GRAPH_URL
        for _ in range(MAX_PAGES):
            if not _validate_next_url(url) or url in pages:
                raise OutlookError("Calendar pagination returned an invalid or repeated link.",
                                   reason="response_invalid")
            pages.add(url)
            try:
                response = self.http.get(
                    url, headers=headers, params=params, timeout=15, allow_redirects=False,
                    stream=True,
                )
            except _transport_errors() as exc:
                raise OutlookError("Calendar request failed or timed out. Check connectivity.",
                                   reason=_failure_reason(exc, "network")) from None
            if type(response.status_code) is int and 100 <= response.status_code <= 599:
                log_event("outlook_list", status="started", http_status=response.status_code)
            if response.status_code == 401:
                response.close()
                raise OutlookError("Calendar authorization expired. Disconnect and reconnect.",
                                   reason="unauthorized")
            if response.status_code == 403:
                response.close()
                raise OutlookError("Calendar permission was denied or restricted by your organization.",
                                   reason="permission_denied")
            if response.status_code == 429:
                response.close()
                raise OutlookError("Microsoft Graph is throttling requests. Wait and retry manually.",
                                   reason="throttled")
            if response.status_code != 200:
                response.close()
                raise OutlookError("Calendar request failed. Check connectivity and try again.",
                                   reason="network")
            try:
                chunks, size = [], 0
                for chunk in response.iter_content(chunk_size=65536):
                    size += len(chunk)
                    if size > MAX_PAGE_BYTES:
                        raise ValueError
                    chunks.append(chunk)
                body = json.loads(b"".join(chunks))
                page = body["value"]
                if not isinstance(page, list) or len(page) > 1000:
                    raise ValueError
                for event in page:
                    if not isinstance(event, dict) or not isinstance(event.get("id"), str):
                        raise ValueError
                    if not isinstance(event.get("start"), dict):
                        raise ValueError
                    if event["id"] not in seen:
                        seen.add(event["id"])
                        events.append(event)
                next_url = body.get("@odata.nextLink")
                if next_url is not None and not isinstance(next_url, str):
                    raise ValueError
            except (ValueError, KeyError, TypeError, RecursionError):
                raise OutlookError("Microsoft Graph returned an invalid calendar response.",
                                   reason="response_invalid") from None
            except _transport_errors() as exc:
                raise OutlookError("Calendar request failed or timed out. Check connectivity.",
                                   reason=_failure_reason(exc, "network")) from None
            finally:
                response.close()
            if not next_url:
                return sorted(events, key=lambda event: str((event.get("start") or {}).get("dateTime", "")))
            url, params = next_url, None
        raise OutlookError("Calendar results exceeded the page limit. Select a shorter range.",
                           reason="response_invalid")
