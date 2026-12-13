"""Explicit Google combined-agenda connection management.

Call open_google_agenda_settings(parent, data_dir). No sign-in or network
access occurs until Connect is confirmed. Credentials are only needed when
connecting; viewing or disconnecting an existing connection needs none.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import wx

from .context_help import bind_context_help
from .google_agenda import (
    GoogleAgenda,
    GoogleAgendaError,
    READ_CONSENT_NOTICE,
    WRITE_SCOPE_NOTICE,
    authorize_google,
)

_WRITABLE = frozenset({"owner", "writer", "writerWithoutPrivateAccess"})
_NOTICE = (
    "Manage the Google account used by the combined agenda. Connecting requires "
    "your own Google Cloud Desktop OAuth client ID and secret, with the Calendar "
    "API enabled. Sign-in opens your browser; check the Google account there. "
    "The account identity is not displayed here. Nothing is saved until you select "
    "and confirm a calendar. Saved credentials, including the client secret, are "
    "protected by Windows for the current user. F1 provides help."
)
_PENDING_ERRORS = frozenset({
    "Review the pending Google write before replacing this connection.",
    "Review the pending Google write before disconnecting.",
    "This connection already exists. Confirm replacing it.",
    "Choose a writable calendar or connect with read-only access.",
})


def _calendar_text(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())[:200]


class GoogleAgendaDialog(wx.Dialog):
    """Manage a single saved account without running blocking work on the UI thread."""

    def __init__(self, parent, data_dir):
        super().__init__(parent, title="Google combined agenda",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.path = Path(data_dir) / "google-agenda-account.dat"
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-agenda")
        self._cancel = Event()
        self._timer = wx.Timer(self)
        self._future = self._action = None
        self._closed = False
        self._enrollment = None
        self._calendars = ()
        self._write_access = False

        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(self, label=_NOTICE)
        notice.Wrap(self.FromDIP(680))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Desktop OAuth client &ID (for connecting):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.client_id = wx.TextCtrl(self)
        root.Add(self.client_id, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Desktop OAuth client &secret (for connecting):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.client_secret = wx.TextCtrl(self, style=wx.TE_PASSWORD)
        root.Add(self.client_secret, 0, wx.ALL | wx.EXPAND, 8)
        self.mode = wx.RadioBox(self, label="Google access", choices=[
            "Read-only", "Read and change events"], majorDimension=1, style=wx.RA_SPECIFY_COLS)
        root.Add(self.mode, 0, wx.ALL | wx.EXPAND, 8)
        self.connect_button = wx.Button(self, label="&Connect...")
        root.Add(self.connect_button, 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&Calendar (access level shown):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar_choice = wx.Choice(self)
        root.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 8)
        self.save_button = wx.Button(self, label="&Save selected calendar...")
        root.Add(self.save_button, 0, wx.ALL, 8)
        self.view_button = wx.Button(self, label="&View saved connection")
        root.Add(self.view_button, 0, wx.ALL, 8)
        self.disconnect_button = wx.Button(self, label="&Disconnect...")
        root.Add(self.disconnect_button, 0, wx.ALL, 8)
        self.status = wx.StaticText(self, label="No operation started.")
        self.status.SetMinSize(self.FromDIP((600, 48)))
        self.status.Wrap(self.FromDIP(680))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.cancel_button = wx.Button(self, label="Cancel sign-in")
        self.close_button = wx.Button(self, wx.ID_CANCEL, label="&Close")
        buttons.Add(self.cancel_button, 0, wx.RIGHT, 8)
        buttons.Add(self.close_button)
        root.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((650, 650)))
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.Bind(wx.EVT_BUTTON, self.on_connect, self.connect_button)
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save_button)
        self.Bind(wx.EVT_BUTTON, self.on_view, self.view_button)
        self.Bind(wx.EVT_BUTTON, self.on_disconnect, self.disconnect_button)
        self.Bind(wx.EVT_BUTTON, self.on_cancel, self.cancel_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CHOICE, self.on_choice, self.calendar_choice)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        bind_context_help(self, {
            self.client_id: "Enter the ID of your Google Desktop OAuth client when connecting.",
            self.client_secret: "Enter its secret when connecting. It is masked and saved only in Windows-protected storage after confirmation.",
            self.mode: "Choose read-only or event write access. Google grants access across calendars, not just the selection.",
            self.connect_button: "Review the chosen access and explicitly confirm before opening Google sign-in.",
            self.calendar_choice: "Choose a calendar after sign-in. Write access requires a writable calendar.",
            self.save_button: "Confirm the Google account chosen in the browser and the selected calendar before saving.",
            self.view_button: "View the saved calendar and access mode without signing in or contacting Google.",
            self.disconnect_button: "Remove the saved local connection after confirmation. This does not revoke Google's permission.",
            self.cancel_button: "Request cancellation of sign-in. An in-flight network request may take time to finish.",
            self.close_button: "Close and cancel sign-in. Saving and disconnecting must finish before closing.",
        }, "Manage the Google combined-agenda connection. F1 does not connect or change data.",
            title="Google combined agenda help")
        self._enable()

    def _enable(self):
        idle = self._future is None
        for control in (self.client_id, self.client_secret, self.mode, self.connect_button,
                        self.view_button, self.disconnect_button):
            control.Enable(idle)
        self.calendar_choice.Enable(idle and bool(self._calendars))
        self.save_button.Enable(idle and self._enrollment is not None
                                and self.calendar_choice.GetSelection() != wx.NOT_FOUND)
        self.cancel_button.Enable(not idle and self._action == "connect" and not self._cancel.is_set())
        self.close_button.Enable(idle or self._action == "connect")

    def _start(self, action, function, *args):
        if self._closed or self._future is not None:
            return
        self._cancel.clear()
        try:
            self._future = self._executor.submit(function, *args)
        except RuntimeError:
            self.status.SetLabel("Could not start the operation.")
            return
        self._action = action
        self.status.SetLabel("Working in the background. " + (
            "Cancel sign-in to request cancellation." if action == "connect"
            else "Please wait; this operation cannot be cancelled."))
        self._enable()
        self._timer.Start(100)

    def _clear_enrollment(self):
        self._enrollment = None
        self._calendars = ()
        self.calendar_choice.Clear()

    def on_connect(self, _event):
        client_id = self.client_id.GetValue().strip()
        secret = self.client_secret.GetValue().strip()
        if not client_id or not secret:
            self.status.SetLabel("Enter the desktop OAuth client ID and secret to connect.")
            return
        write_access = self.mode.GetSelection() == 1
        notice = WRITE_SCOPE_NOTICE if write_access else READ_CONSENT_NOTICE
        if wx.MessageBox(notice + "\n\nContinue to Google sign-in?",
                         "Confirm Google access", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                         self) != wx.YES:
            return
        self._clear_enrollment()
        self._write_access = write_access
        self.client_secret.ChangeValue("")
        self._start("connect", lambda: authorize_google(
            self.path, client_id, secret, consent=True, write_access=write_access,
            write_consent=write_access, cancel_event=self._cancel))

    def on_choice(self, _event):
        self._enable()

    def on_save(self, _event):
        index = self.calendar_choice.GetSelection()
        if self._enrollment is None or not 0 <= index < len(self._calendars):
            return
        item = self._calendars[index]
        if self._write_access and item.get("accessRole") not in _WRITABLE:
            self.status.SetLabel("Choose a writable calendar or reconnect read-only.")
            return
        name = _calendar_text(item.get("summary")) or "(Unnamed calendar)"
        calendar_id = _calendar_text(item["id"]) or "(Unprintable ID)"
        mode = "read and change events" if self._write_access else "read-only"
        if wx.MessageBox(
            f"Save calendar {index + 1}: {name} (ID: {calendar_id}) with {mode} access "
            "for the Google account chosen in the browser? "
            "The account identity is not displayed here. Verify it in the browser.",
            "Confirm calendar", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return
        # Always ask before allowing replacement, even if a record appears concurrently.
        replace = wx.MessageBox(
            "If a Google combined-agenda connection already exists, replace it? "
            "Its local credentials will be overwritten, but Google permission is not revoked. "
            "Choose No to save only if no connection exists.",
            "Replace existing connection?", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            self) == wx.YES
        enrollment = self._enrollment
        calendar_id = item["id"]
        self._start("save", lambda: enrollment.select(
            calendar_id, confirmed=True, replace_existing=replace))

    def on_view(self, _event):
        self._start("view", GoogleAgenda.restore, self.path)

    def on_disconnect(self, _event):
        if wx.MessageBox(
            "Remove the saved Google combined-agenda connection and its local credentials? "
            "This does not revoke Google permission or delete Google events. "
            "Review any pending Google write before disconnecting.",
            "Disconnect Google", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return

        def disconnect():
            GoogleAgenda.restore(self.path).disconnect()

        self._start("disconnect", disconnect)

    def on_cancel(self, _event):
        if self._action == "connect":
            self._cancel.set()
            self.status.SetLabel("Cancellation requested. Waiting for sign-in to finish.")
            self._enable()

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        self._timer.Stop()
        future, action = self._future, self._action
        self._future = self._action = None
        if action == "connect" and self._cancel.is_set():
            self._clear_enrollment()
            self.status.SetLabel("Sign-in cancelled. Nothing was saved.")
        else:
            try:
                result = future.result()
            except Exception as error:
                if type(error) is GoogleAgendaError and str(error) in _PENDING_ERRORS:
                    message = str(error)
                else:
                    message = ("The Google operation failed. Check your connection, permissions "
                               "and saved account, then try again.")
                self.status.SetLabel(message)
            else:
                if action == "connect":
                    self._enrollment = result
                    self._calendars = tuple(item for item in result.calendars
                                            if isinstance(item.get("id"), str) and item["id"])
                    for index, item in enumerate(self._calendars):
                        name = _calendar_text(item.get("summary")) or "(Unnamed calendar)"
                        role = _calendar_text(item.get("accessRole")) or "unknown access"
                        calendar_id = _calendar_text(item["id"]) or "(Unprintable ID)"
                        self.calendar_choice.Append(f"{index + 1}. {name} — {role} — ID: {calendar_id}")
                    self.status.SetLabel("Choose a calendar and save it." if self._calendars else
                                         "No accessible calendars found. Nothing was saved.")
                elif action == "view":
                    name = _calendar_text(result.calendar_name) or "(Unnamed calendar)"
                    mode = "read and change events" if result.write_access else "read-only"
                    self.status.SetLabel(f"Saved calendar: {name}. Access: {mode}.")
                elif action == "save":
                    self._clear_enrollment()
                    self.status.SetLabel("Google connection saved with Windows user protection.")
                else:
                    self._clear_enrollment()
                    self.status.SetLabel("Local Google connection removed. Google permission remains.")
        self._enable()

    def on_close(self, event):
        if self._closed:
            return
        if self._future is not None and self._action != "connect":
            if event is not None and hasattr(event, "Veto") and event.CanVeto():
                event.Veto()
            return
        self._closed = True
        self._cancel.set()
        self._timer.Stop()
        self._future = self._action = None
        self._clear_enrollment()
        self.client_secret.ChangeValue("")
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google_agenda_settings(parent, data_dir):
    """Open the connection dialog; this function does not itself contact Google."""
    with GoogleAgendaDialog(parent, data_dir) as dialog:
        dialog.ShowModal()
