"""Opt-in, read-only Google Calendar browser; no local calendar integration."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Event

import wx

from .context_help import bind_context_help
from .date_format import for_window
from .diagnostics import log_event
from .google_auth import (
    READ_ONLY_SCOPE_NOTICE,
    GoogleAuthError,
    GoogleAuthorization,
    WindowsTokenCache,
)
from .google_calendar import GoogleCalendar, GoogleCalendarError
from .google_sync_store import GoogleSyncStateError, GoogleSyncStore

_NOTICE = (
    "Read-only Google event browser. Local calendar synchronization, two-way sync, "
    "event editing, deletion and uploading are NOT available here. "
    + READ_ONLY_SCOPE_NOTICE
    + "\n\nUse your own Google Cloud Desktop app registration with the Calendar API enabled. "
    "Sign-in opens your system browser; check the selected Google account there. "
    "Tokens are protected for this Windows user. Events are not saved for offline use. "
    "Free/busy-only calendars are not shown. "
    "No meeting links are opened automatically."
)


def _text(value, limit=10000):
    if not isinstance(value, str):
        return ""
    cleaned = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else " " for ch in value)
    return cleaned[:limit] + ("…" if len(cleaned) > limit else "")


def _time_label(value, date_format=None):
    if not isinstance(value, dict):
        return "Unavailable"
    if isinstance(value.get("date"), str):
        try:
            rendered = date_format.format(date.fromisoformat(value["date"])) if date_format else value["date"]
        except ValueError:
            rendered = value["date"]
        return _text(rendered, 64) + " (all day)"
    instant = _text(value.get("dateTime"), 64) or "Unavailable"
    if date_format:
        try:
            instant = date_format.display_iso(instant)
        except ValueError:
            pass
    zone = _text(value.get("timeZone"), 128)
    return instant + (f" [{zone}]" if zone else "")


def _event_details(event, date_format=None):
    return (
        f"Title: {_text(event.get('summary'), 500) or '(No title)'}\n"
        f"Start: {_time_label(event.get('start'), date_format)}\n"
        f"End: {_time_label(event.get('end'), date_format)}\n"
        f"Location: {_text(event.get('location'), 1000)}\n\n"
        f"Description:\n{_text(event.get('description'))}"
    )


def _range(start, end):
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first.isoformat() != start or last.isoformat() != end or not 1 <= (last - first).days <= 93:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError("Enter a valid UTC date range of 1 to 93 days.") from None
    return first.isoformat() + "T00:00:00Z", last.isoformat() + "T00:00:00Z"


class GoogleBrowserService:
    """Blocking operations; create and use only on a worker thread."""

    def __init__(self, data_dir):
        directory = Path(data_dir)
        self.cache = WindowsTokenCache(directory / "google-browser-tokens.dat")
        self.database = directory / "google-browser.sqlite3"

    def connect(self, client_id, client_secret, cancel):
        auth = GoogleAuthorization(client_id, client_secret, self.cache, read_only=True)
        auth.connect(consent=True, cancel_event=cancel)
        if cancel.is_set():
            return None
        calendars = GoogleCalendar(auth, "primary", read_only=True, cancel_event=cancel).list_calendars()
        return auth, calendars

    def events(self, auth, calendar_id, start, end, cancel):
        client = GoogleCalendar(auth, calendar_id, read_only=True, cancel_event=cancel)
        return client.occurrences(start, end)

    def disconnect(self, cancel):
        if cancel.is_set():
            return
        data = self.cache.load()
        if not data and self.database.exists():
            raise ValueError("Account identity is unavailable.")
        if data and self.database.exists():
            subject = data.get("subject")
            if not isinstance(subject, str) or not subject:
                raise ValueError("Account identity is unavailable.")
            store = GoogleSyncStore(self.database)
            try:
                store.remove_account(subject)
            finally:
                store.close()
        self.cache.clear()


class GoogleDialog(wx.Dialog):
    """Explicit network access, with all blocking work on one background worker."""

    def __init__(self, parent, data_dir, *, service=None):
        super().__init__(parent, title="Google Calendar — read-only browser",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        self.service = service or GoogleBrowserService(data_dir)
        self.auth = None
        self.calendars = ()
        self.events = ()
        self._closed = False
        self._future = None
        self._action = None
        self._cancel = Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-browser")
        self._timer = wx.Timer(self)

        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(self, label=_NOTICE)
        notice.Wrap(self.FromDIP(700))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Desktop OAuth client &ID:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.client_id = wx.TextCtrl(self)
        root.Add(self.client_id, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Desktop OAuth client &secret:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.client_secret = wx.TextCtrl(self, style=wx.TE_PASSWORD)
        root.Add(self.client_secret, 0, wx.ALL | wx.EXPAND, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.connect_button = wx.Button(self, label="&Connect")
        self.disconnect_button = wx.Button(self, label="&Disconnect and remove local browser data")
        buttons.Add(self.connect_button, 0, wx.RIGHT, 8)
        buttons.Add(self.disconnect_button)
        root.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        root.Add(wx.StaticText(self, label="&Calendar (access level shown):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar_choice = wx.Choice(self)
        root.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 8)
        today = datetime.now(timezone.utc).date()
        root.Add(wx.StaticText(self, label=f"&Start date, UTC, inclusive ({self.date_format.label}):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.start = wx.TextCtrl(self, value=self.date_format.format(today))
        root.Add(self.start, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label=f"&End date, UTC, exclusive ({self.date_format.label}):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.end = wx.TextCtrl(self, value=self.date_format.format(today + timedelta(days=7)))
        root.Add(self.end, 0, wx.ALL | wx.EXPAND, 8)
        self.load_button = wx.Button(self, label="&Show events")
        root.Add(self.load_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        root.Add(wx.StaticText(self, label="Google &events:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.agenda = wx.ListBox(self)
        root.Add(self.agenda, 1, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Event de&tails (links are not opened):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.details = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 8)
        self.status = wx.StaticText(self, label="Not connected.")
        root.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.close_button = wx.Button(self, wx.ID_CANCEL, label="&Close")
        root.Add(self.close_button, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((650, 650)))
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.Bind(wx.EVT_BUTTON, self.on_connect, self.connect_button)
        self.Bind(wx.EVT_BUTTON, self.on_disconnect, self.disconnect_button)
        self.Bind(wx.EVT_BUTTON, self.on_load, self.load_button)
        self.Bind(wx.EVT_CHOICE, self.on_calendar, self.calendar_choice)
        self.Bind(wx.EVT_LISTBOX, self.on_select, self.agenda)
        self.Bind(wx.EVT_TEXT, self.on_dates_changed, self.start)
        self.Bind(wx.EVT_TEXT, self.on_dates_changed, self.end)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        bind_context_help(self, {
            self.client_id: "Enter the client ID for your Google Desktop OAuth registration.",
            self.client_secret: "Enter its client secret. It stays in memory and is not included in logs.",
            self.connect_button: "Confirm read-only access, then sign in through the system browser.",
            self.disconnect_button: "After confirmation remove this account's browser cache and local tokens; Google consent remains.",
            self.calendar_choice: "Choose an accessible calendar. The access level does not enable edits in this browser.",
            self.start: f"Enter the inclusive UTC start date in {self.date_format.label} format.",
            self.end: "Enter the exclusive UTC end date; the range may cover at most 93 days.",
            self.load_button: "Load the selected Google calendar and date range. No local events are uploaded.",
            self.agenda: "Use arrow keys to select an event. Recurring occurrences are expanded for display.",
            self.details: "Read the selected event details. Links are text only and are never opened automatically.",
            self.close_button: "Close the browser. Closing requests cancellation and does not revoke Google consent.",
        }, "Google browsing is read-only. F1 never connects or changes data.", title="Google Calendar Help")
        self._enable()
        self.client_id.SetFocus()

    def _enable(self):
        idle = self._future is None
        connected = self.auth is not None
        self.client_id.Enable(idle and not connected)
        self.client_secret.Enable(idle and not connected)
        self.connect_button.Enable(idle and not connected)
        self.disconnect_button.Enable(idle)
        self.calendar_choice.Enable(idle and connected and bool(self.calendars))
        self.start.Enable(idle)
        self.end.Enable(idle)
        self.load_button.Enable(idle and connected and self.calendar_choice.GetSelection() != wx.NOT_FOUND)
        self.agenda.Enable(idle)
        self.details.Enable(idle)

    def _start(self, action, function, *args):
        if self._closed or self._future is not None:
            return
        self._cancel.clear()
        try:
            self._future = self._executor.submit(function, *args, self._cancel)
        except RuntimeError:
            self.status.SetLabel("Could not start the Google operation.")
            self._enable()
            return
        self._action = action
        log_event(action, status="started")
        self.status.SetLabel("Working in the background. Close to request cancellation.")
        self._enable()
        if not self._timer.Start(100):
            self._cancel.set()
            self.status.SetLabel("Could not monitor the operation. Close to cancel it.")

    def on_connect(self, _event):
        client_id, secret = self.client_id.GetValue().strip(), self.client_secret.GetValue().strip()
        if not client_id or not secret:
            self.status.SetLabel("Enter your desktop OAuth client ID and secret.")
            return
        if wx.MessageBox(
            READ_ONLY_SCOPE_NOTICE + "\n\nContinue to Google sign-in? No local events will be uploaded.",
            "Confirm Google access", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            log_event("google_connect", status="cancelled")
            return
        self._start("google_connect", self.service.connect, client_id, secret)

    def on_disconnect(self, _event):
        if wx.MessageBox(
            "Remove this Google account's saved browser tokens and cached browser events? "
            "Previously used accounts' caches remain. This does not revoke Google consent "
            "or change the local calendar.",
            "Disconnect Google", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            log_event("google_disconnect", status="cancelled")
            return
        self._start("google_disconnect", self.service.disconnect)

    def on_load(self, _event):
        index = self.calendar_choice.GetSelection()
        if self.auth is None or index == wx.NOT_FOUND:
            return
        try:
            start, end = _range(self.date_format.parse(self.start.GetValue()).isoformat(),
                                self.date_format.parse(self.end.GetValue()).isoformat())
        except ValueError:
            self.status.SetLabel("Enter valid UTC dates spanning 1 to 93 days.")
            return
        self._start("google_sync", self.service.events, self.auth, self.calendars[index]["id"], start, end)

    def _clear_events(self):
        self.events = ()
        self.agenda.Clear()
        self.details.Clear()

    def on_calendar(self, _event):
        self._clear_events()
        self.status.SetLabel("Calendar changed. Choose Show events.")
        self._enable()

    def on_dates_changed(self, _event):
        self._clear_events()
        self.status.SetLabel("Date range changed. Choose Show events.")

    def on_select(self, _event):
        index = self.agenda.GetSelection()
        self.details.SetValue(_event_details(self.events[index], self.date_format)
                              if 0 <= index < len(self.events) else "")

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        self._timer.Stop()
        future, action = self._future, self._action
        self._future = self._action = None
        error = future.exception()
        if error is not None:
            reason = "authentication_failed" if isinstance(error, GoogleAuthError) else (
                "network" if isinstance(error, GoogleCalendarError) else "unexpected")
            log_event(action, status="failed", reason=reason)
            if isinstance(error, GoogleAuthError):
                message = ("Google sign-in failed. Check your registration, permissions, connection "
                           "and optional Google dependency.")
            elif isinstance(error, (GoogleCalendarError, GoogleSyncStateError)):
                message = "Google Calendar failed. Check calendar access and connectivity, then try again."
            else:
                message = "The Google operation failed. Check sign-in, permissions and connectivity."
            self.status.SetLabel(message)
        else:
            result = future.result()
            log_event(action, status="success")
            if action == "google_connect":
                self.auth, self.calendars = result
                self.calendar_choice.Clear()
                for calendar in self.calendars:
                    name = _text(calendar.get("summary"), 200) or "(Unnamed calendar)"
                    role = "read only" if calendar.get("accessRole") == "reader" else "writable"
                    self.calendar_choice.Append(f"{name} — {role}")
                if self.calendars:
                    self.calendar_choice.SetSelection(0)
                self.client_secret.ChangeValue("")
                self.status.SetLabel("Connected. Choose a calendar and Show events.")
            elif action == "google_sync":
                self._clear_events()
                self.events = tuple(result)
                for event in self.events:
                    self.agenda.Append(f"{_time_label(event.get('start'), self.date_format)} — "
                                       f"{_text(event.get('summary'), 300) or '(No title)'}")
                self.status.SetLabel(f"Loaded {len(self.events)} events. No local events were changed.")
            else:
                self.auth, self.calendars = None, ()
                self.calendar_choice.Clear()
                self._clear_events()
                self.client_secret.ChangeValue("")
                self.status.SetLabel("Disconnected; local browser tokens and cached events removed.")
        self._enable()

    def on_close(self, _event):
        if self._closed:
            return
        self._closed = True
        self._cancel.set()
        self._timer.Stop()
        self._future = self._action = None
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google(parent, data_dir):
    """Open the opt-in read-only browser; no network access occurs until Connect."""
    with GoogleDialog(parent, data_dir) as dialog:
        dialog.ShowModal()
