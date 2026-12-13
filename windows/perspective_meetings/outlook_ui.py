"""Native, explicitly invoked Outlook calendar dialog.

Integration: from perspective_meetings.outlook_ui import open_outlook;
open_outlook(parent, data_dir, meetings_provider=library.list_meetings).
The optional provider is called on the UI thread and returns saved meeting
dictionaries with id, name and url. Without it creation is unavailable.
No network operation occurs until a button is pressed.
"""

import calendar
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from time import monotonic

import wx

from .context_help import bind_context_help
from .date_format import for_window
from .diagnostics import log_event
from .outlook import OutlookClient, OutlookError, make_event_draft, meeting_join_url


def _open_meeting(event):
    url = meeting_join_url(event)
    if not url:
        log_event("outlook_join", status="unavailable")
        raise OutlookError("This event has no supported online meeting link or is canceled.")
    started = monotonic()
    log_event("outlook_join", status="started")
    try:
        os.startfile(url)
    except (OSError, ValueError, TypeError):
        log_event("outlook_join", status="failed",
                  reason="unexpected",
                  duration_ms=int((monotonic() - started) * 1000))
        raise OutlookError("Could not open the meeting link in its registered application.") from None
    log_event("outlook_join", status="success",
              duration_ms=int((monotonic() - started) * 1000))


def _event_text(event, date_format=None):
    def text(value):
        return " ".join(str(value or "").split())

    def moment(value):
        if not isinstance(value, dict):
            return "unknown time"
        instant = text(value.get("dateTime")) or "unknown time"
        if date_format:
            try:
                instant = date_format.display_iso(instant)
            except ValueError:
                pass
        return f"{instant} {text(value.get('timeZone'))}"

    location = event.get("location")
    if not isinstance(location, dict):
        location = {}
    flags = []
    if event.get("isAllDay"):
        flags.append("all-day")
    if event.get("isCancelled"):
        flags.append("canceled")
    flag_text = f" ({', '.join(flags)})" if flags else ""
    return (
        f"{moment(event.get('start'))} to {moment(event.get('end'))}{flag_text} — "
        f"{text(event.get('subject')) or '(no subject)'}; "
        f"location: {text(location.get('displayName')) or 'none'}; "
        f"availability: {text(event.get('showAs')) or 'unknown'}"
    )


def _calendar_range(anchor, view):
    if view == "Day":
        return anchor, anchor + timedelta(days=1)
    if view == "Week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=7)
    if view == "Month":
        start = anchor.replace(day=1)
        if start.month == 12:
            return start, start.replace(year=start.year + 1, month=1)
        return start, start.replace(month=start.month + 1)
    raise ValueError("Choose a day, week or month view.")


class EventDraftDialog(wx.Dialog):
    """Collect event fields without connecting to Microsoft."""

    def __init__(self, parent, meetings, account):
        super().__init__(parent, title="Event from saved meeting",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.meetings = meetings
        self.date_format = for_window(parent)
        self.draft = None
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label=f"Account: {account}\nCalendar: Primary calendar only.\n"
            "The meeting link will be included in the event. Enter a fixed UTC offset; "
            "choose the offset in effect on the event date (daylight saving is not inferred).",
        )
        notice.Wrap(self.FromDIP(620))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)

        def field(label, value="", style=0):
            root.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            control = wx.TextCtrl(self, value=value, style=style)
            root.Add(control, 0, wx.ALL | wx.EXPAND, 10)
            return control

        root.Add(wx.StaticText(self, label="Saved &meeting:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.meeting = wx.Choice(self, choices=[
            f"{item['name']} ({item['id'][:8]})" for item in meetings
        ])
        root.Add(self.meeting, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="&Calendar:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar = wx.Choice(self, choices=["Primary calendar"])
        self.calendar.SetSelection(0)
        root.Add(self.calendar, 0, wx.ALL | wx.EXPAND, 10)
        self.title = field("&Title:")
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=30)
        self.start = field(f"&Start ({self.date_format.label} HH:MM):",
                           self.date_format.format_datetime(now.replace(tzinfo=None), "minutes"))
        self.end = field(f"&End ({self.date_format.label} HH:MM):",
                         self.date_format.format_datetime((now + timedelta(hours=1)).replace(tzinfo=None), "minutes"))
        self.zone = field("Time &zone (UTC or offset +HH:MM / -HH:MM):", "UTC")
        self.attendees = field("&Attendee email addresses (optional; separate with commas):")
        self.reminder = field("&Reminder before start in minutes (optional, 0–20160):")
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        self.preview_button = self.FindWindow(wx.ID_OK)
        self.cancel_button = self.FindWindow(wx.ID_CANCEL)
        self.preview_button.SetLabel("&Preview event")
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((650, 700)))
        self.Bind(wx.EVT_CHOICE, self.on_meeting, self.meeting)
        self.Bind(wx.EVT_BUTTON, self.on_preview, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                self.meeting: (
                    "Choose a saved meeting. Its link will be included in the event; "
                    "choosing a meeting fills the title."
                ),
                self.calendar: (
                    "The event will be created in the connected account's primary calendar. "
                    "Other calendars are not available here."
                ),
                self.title: "Enter the event title, up to 255 characters.",
                self.start: (
                    f"Enter the start date and time as {self.date_format.label} HH:MM in the chosen UTC offset."
                ),
                self.end: (
                    f"Enter the end date and time as {self.date_format.label} HH:MM in the chosen UTC offset. "
                    "It must be after the start."
                ),
                self.zone: (
                    "Enter UTC or a fixed offset such as -07:00 or +05:30. Choose the offset "
                    "in effect on the event date; daylight saving is not inferred."
                ),
                self.attendees: (
                    "Optionally enter email addresses separated by commas. Microsoft sends "
                    "invitations on creation only after a separate confirmation."
                ),
                self.reminder: (
                    "Optionally enter a whole number from 0 to 20160 minutes before start. "
                    "Leave blank for no Outlook reminder."
                ),
                self.preview_button: (
                    "Validate the fields and review the event. Preview does not create an "
                    "event or send invitations."
                ),
                self.cancel_button: "Close this form without creating an event.",
            },
            "Enter details for an event in the connected primary calendar. Preview, "
            "invitation confirmation when applicable, and write consent are separate steps. "
            "F1 does not change fields, connect, create an event or send invitations.",
            title="Create Outlook Event Help",
        )
        self.meeting.SetFocus()

    def on_meeting(self, event):
        index = self.meeting.GetSelection()
        if 0 <= index < len(self.meetings):
            self.title.SetValue(self.meetings[index]["name"])

    def on_preview(self, event):
        index = self.meeting.GetSelection()
        if not 0 <= index < len(self.meetings):
            wx.MessageBox("Choose a saved meeting.", "Cannot preview", wx.OK | wx.ICON_WARNING, self)
            return
        try:
            self.draft = make_event_draft(
                self.meetings[index], self.title.GetValue(),
                self.date_format.parse_datetime(self.start.GetValue()).isoformat(" ", timespec="minutes"),
                self.date_format.parse_datetime(self.end.GetValue()).isoformat(" ", timespec="minutes"),
                self.zone.GetValue().strip(), self.attendees.GetValue(),
                self.reminder.GetValue().strip(),
            )
        except (ValueError, OutlookError) as exc:
            wx.MessageBox(str(exc), "Cannot preview", wx.OK | wx.ICON_WARNING, self)
            return
        self.EndModal(wx.ID_OK)


def _draft_preview(draft, account, date_format=None):
    reminder = ("none" if draft.reminder_minutes is None
                else f"{draft.reminder_minutes} minutes before start")
    attendees = ", ".join(draft.attendees) if draft.attendees else "none"
    action = "Send invitations" if draft.attendees else "Add to my calendar"
    return (
        f"Account: {account}\nCalendar: Primary calendar\nTitle: {draft.title}\n"
        f"Start: {date_format.format_datetime(draft.start, 'minutes') if date_format else draft.start.isoformat(' ', timespec='minutes')}\n"
        f"End: {date_format.format_datetime(draft.end, 'minutes') if date_format else draft.end.isoformat(' ', timespec='minutes')}\n"
        f"Reminder: {reminder}\nAttendees: {attendees}\n\n"
        f"Event body (the link may contain a password):\nJoin meeting: {draft.url}\n\n"
        f"Requested action: {action}. Continue? Nothing has been sent yet."
    )


class OutlookDialog(wx.Dialog):
    def __init__(self, parent, data_dir, client=None, meetings_provider=None):
        super().__init__(parent, title="Microsoft Outlook calendar",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        self.client = client or OutlookClient(data_dir)
        self.meetings_provider = meetings_provider
        self.busy = False
        self.account = None
        self.events = []
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self,
            label=(
                "Optional Microsoft Graph connection. Nothing is sent until you "
                "choose Connect or Show events. Sign-in uses your system browser and requests "
                "Calendars.ReadBasic plus identity and offline access for sign-in and token "
                "renewal. Local events are never uploaded. Join opens an identified link only "
                "when you choose it. Creating an event requests separate write consent; "
                "attendees receive invitations only after separate confirmation.\n\n"
                "Use your own Entra app registration: enable public client flows, add the "
                "mobile/desktop redirect URI http://localhost, allow delegated Calendars.ReadBasic "
                "and, for creation, Calendars.ReadWrite, "
                "and select the account types you need. Work/school consent policies may apply."
            ),
        )
        notice.Wrap(self.FromDIP(720))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Application (client) &ID:"), 0,
                 wx.LEFT | wx.RIGHT, 10)
        self.client_id = wx.TextCtrl(self)
        root.Add(self.client_id, 0, wx.ALL | wx.EXPAND, 10)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.connect_button = wx.Button(self, label="&Connect")
        self.disconnect_button = wx.Button(self, label="&Disconnect and remove local tokens")
        buttons.Add(self.connect_button, 0, wx.RIGHT, 8)
        buttons.Add(self.disconnect_button)
        root.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.connection = wx.StaticText(self, label="Not connected.")
        root.Add(self.connection, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        disclosure = wx.StaticText(
            self, label=(
                "The protected token cache is bound to this Windows user and may not work "
                "on another machine. Disconnect removes local tokens and displayed events, "
                "not Microsoft's server-side consent. No events are saved for offline use."
            ),
        )
        disclosure.Wrap(self.FromDIP(720))
        root.Add(disclosure, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        today = datetime.now(timezone.utc).date()
        navigation = wx.BoxSizer(wx.HORIZONTAL)
        navigation.Add(wx.StaticText(self, label="Calendar &view:"), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.view_choice = wx.Choice(self, choices=["Custom range", "Day", "Week", "Month"])
        self.view_choice.SetSelection(0)
        navigation.Add(self.view_choice, 0, wx.RIGHT, 8)
        self.previous_button = wx.Button(self, label="&Previous")
        self.next_button = wx.Button(self, label="&Next")
        self.today_button = wx.Button(self, label="T&oday")
        navigation.Add(self.previous_button, 0, wx.RIGHT, 8)
        navigation.Add(self.next_button, 0, wx.RIGHT, 8)
        navigation.Add(self.today_button)
        root.Add(navigation, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label=f"&Start date in UTC ({self.date_format.label}, inclusive):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.start = wx.TextCtrl(self, value=self.date_format.format(today))
        root.Add(self.start, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label=f"&End date in UTC ({self.date_format.label}, exclusive):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.end = wx.TextCtrl(self, value=self.date_format.format(today + timedelta(days=7)))
        root.Add(self.end, 0, wx.ALL | wx.EXPAND, 10)
        self.load_button = wx.Button(self, label="&Show events")
        root.Add(self.load_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.create_button = wx.Button(self, label="Create event from saved &meeting")
        root.Add(self.create_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="Primary calendar &events (times shown in UTC):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.agenda = wx.ListBox(self)
        root.Add(self.agenda, 1, wx.ALL | wx.EXPAND, 10)
        event_buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.details_button = wx.Button(self, label="Event &details")
        self.join_button = wx.Button(self, label="&Join selected online meeting")
        event_buttons.Add(self.details_button, 0, wx.RIGHT, 8)
        event_buttons.Add(self.join_button)
        root.Add(event_buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.join_info = wx.StaticText(self, label="Select an event to check whether Join is available.")
        root.Add(self.join_info, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.status = wx.StaticText(self, label="No events loaded.")
        root.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.close_button = wx.Button(self, wx.ID_CANCEL, label="&Close")
        root.Add(self.close_button, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((700, 700)))
        self.Bind(wx.EVT_BUTTON, self.on_connect, self.connect_button)
        self.Bind(wx.EVT_BUTTON, self.on_disconnect, self.disconnect_button)
        self.Bind(wx.EVT_BUTTON, self.on_load, self.load_button)
        self.Bind(wx.EVT_CHOICE, self.on_view, self.view_choice)
        self.Bind(wx.EVT_BUTTON, self.on_previous, self.previous_button)
        self.Bind(wx.EVT_BUTTON, self.on_next, self.next_button)
        self.Bind(wx.EVT_BUTTON, self.on_today, self.today_button)
        self.Bind(wx.EVT_TEXT, self.on_range_changed, self.start)
        self.Bind(wx.EVT_TEXT, self.on_range_changed, self.end)
        self.Bind(wx.EVT_BUTTON, self.on_create, self.create_button)
        self.Bind(wx.EVT_LISTBOX, self.on_select, self.agenda)
        self.Bind(wx.EVT_BUTTON, self.on_details, self.details_button)
        self.Bind(wx.EVT_BUTTON, self.on_join, self.join_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.client_id.SetFocus()
        self._enable()
        bind_context_help(
            self,
            {
                self.client_id: (
                    "Enter the application (client) ID from your Microsoft Entra public-client "
                    "registration. Register http://localhost as a mobile/desktop redirect URI "
                    "and allow delegated Calendars.ReadBasic. No client secret is needed."
                ),
                self.connect_button: (
                    "Choose Connect and confirm to sign in through your system browser and "
                    "request read-only calendar access. Local events are not uploaded."
                ),
                self.disconnect_button: (
                    "Choose Disconnect and confirm to remove local Outlook tokens and clear "
                    "displayed events. This does not revoke Microsoft consent or change the "
                    "local calendar."
                ),
                self.start: (
                    f"Enter the inclusive start date in {self.date_format.label} format. The range starts at "
                    "midnight UTC; choose Show events to retrieve it."
                ),
                self.end: (
                    f"Enter the exclusive end date in {self.date_format.label} format. The range ends at "
                    "midnight UTC and must be greater than zero and at most 93 days."
                ),
                self.view_choice: (
                    "Choose a UTC day, Monday-to-Sunday week, month or custom date range. "
                    "Changing the range does not contact Microsoft; choose Show events."
                ),
                self.previous_button: "Choose the previous day, week or month without loading it.",
                self.next_button: "Choose the next day, week or month without loading it.",
                self.today_button: (
                    "Set the selected view to today's UTC date without loading it. "
                    "For a custom range, use the next seven days."
                ),
                self.load_button: (
                    "Choose Show events to retrieve the connected account's primary calendar "
                    "for the specified UTC range. This uses the network and replaces old results."
                ),
                self.create_button: (
                    "Create an event in the connected primary calendar from a saved meeting. "
                    "Review the preview, confirm any invitations separately and consent to "
                    "calendar write access before anything is created."
                ),
                self.agenda: (
                    "Use the arrow keys to browse the primary calendar events. Times are shown "
                    "in UTC; all-day and canceled events are identified. Events are not saved "
                    "for offline use."
                ),
                self.details_button: (
                    "Show details for the selected event without opening a meeting link."
                ),
                self.join_button: (
                    "After confirmation, open the selected online meeting in its registered "
                    "application. Links may contain passwords. Canceled events and events "
                    "without a supported structured link cannot be joined."
                ),
                self.close_button: (
                    "Choose Close to return without disconnecting. Stored tokens remain until "
                    "you choose Disconnect; displayed events are not saved."
                ),
            },
            "Connect, Show events, Join and event creation require explicit action. "
            "F1 does not connect, retrieve events, disconnect or change values.",
            title="Outlook Calendar Help",
        )

    def _enable(self):
        self.connect_button.Enable(not self.busy and self.account is None)
        self.disconnect_button.Enable(not self.busy)
        self.load_button.Enable(not self.busy and self.account is not None)
        self.create_button.Enable(not self.busy and self.account is not None
                                  and self.meetings_provider is not None)
        self.client_id.Enable(not self.busy and self.account is None)
        self.start.Enable(not self.busy)
        self.end.Enable(not self.busy)
        self.view_choice.Enable(not self.busy)
        preset = self.view_choice.GetStringSelection() != "Custom range"
        self.previous_button.Enable(not self.busy and preset)
        self.next_button.Enable(not self.busy and preset)
        self.today_button.Enable(not self.busy)
        self.close_button.Enable(not self.busy)
        selected = self._selected_event()
        self.agenda.Enable(not self.busy)
        self.details_button.Enable(not self.busy and selected is not None)
        self.join_button.Enable(not self.busy and meeting_join_url(selected) is not None)

    def on_range_changed(self, _event):
        self.events = []
        self.agenda.Clear()
        self.status.SetLabel("Date range changed. Choose Show events to load it.")
        self.on_select(None)

    def _set_view_range(self, anchor):
        view = self.view_choice.GetStringSelection()
        try:
            start, end = ((anchor, anchor + timedelta(days=7)) if view == "Custom range"
                          else _calendar_range(anchor, view))
        except (OverflowError, ValueError):
            self.status.SetLabel("The selected date range is outside the supported calendar.")
            return
        self.start.ChangeValue(self.date_format.format(start))
        self.end.ChangeValue(self.date_format.format(end))
        self.on_range_changed(None)

    def on_view(self, _event):
        view = self.view_choice.GetStringSelection()
        self._enable()
        if view == "Custom range":
            return
        try:
            anchor = self.date_format.parse(self.start.GetValue())
        except ValueError:
            self.status.SetLabel(f"Enter a valid start date in {self.date_format.label} format.")
            return
        self._set_view_range(anchor)

    def _navigate(self, direction):
        try:
            current = self.date_format.parse(self.start.GetValue())
            view = self.view_choice.GetStringSelection()
            if view == "Month":
                index = current.year * 12 + current.month - 1 + direction
                year, month = divmod(index, 12)
                month += 1
                anchor = date(year, month, min(current.day, calendar.monthrange(year, month)[1]))
            elif view in ("Day", "Week"):
                anchor = current + timedelta(days=direction * (7 if view == "Week" else 1))
            else:
                raise ValueError
        except (ValueError, OverflowError):
            self.status.SetLabel("Enter a valid date and choose a supported calendar view.")
            return
        self._set_view_range(anchor)

    def on_previous(self, _event):
        self._navigate(-1)

    def on_next(self, _event):
        self._navigate(1)

    def on_today(self, _event):
        self._set_view_range(datetime.now(timezone.utc).date())

    def _selected_event(self):
        index = self.agenda.GetSelection()
        if 0 <= index < len(self.events):
            return self.events[index]
        return None

    def on_select(self, event):
        selected = self._selected_event()
        if selected is None:
            message = "Select an event to check whether Join is available."
        elif meeting_join_url(selected):
            message = "Join is available for this online meeting."
        else:
            message = ("Join is unavailable: the event is canceled or has no supported "
                       "structured online meeting link.")
        self.join_info.SetLabel(message)
        self._enable()

    def on_details(self, event):
        selected = self._selected_event()
        if selected is not None:
            wx.MessageBox(_event_text(selected, self.date_format), "Event details",
                          wx.OK | wx.ICON_INFORMATION, self)

    def on_join(self, event):
        selected = self._selected_event()
        if not meeting_join_url(selected):
            log_event("outlook_join", status="unavailable")
            self.on_select(event)
            return
        if wx.MessageBox(
            "Open the selected online meeting in its registered application? "
            "The meeting link may contain a password.",
            "Join online meeting", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            log_event("outlook_join", status="cancelled")
            return
        try:
            _open_meeting(selected)
        except OutlookError as exc:
            self.status.SetLabel(str(exc))

    def _run(self, action, done, *, unexpected_error="The operation failed unexpectedly."):
        self.busy = True
        self._enable()
        self.status.SetLabel("Working. Please wait.")

        def finish(result, error):
            self.busy = False
            if error:
                self.status.SetLabel(error)
            else:
                done(result)
            self._enable()

        def completed(future):
            failure = future.exception()
            error = (str(failure) if isinstance(failure, OutlookError)
                     else unexpected_error if failure else None)
            wx.CallAfter(finish, None if failure else future.result(), error)

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="outlook")
        executor.submit(action).add_done_callback(completed)
        executor.shutdown(wait=False)

    def on_connect(self, event):
        answer = wx.MessageBox(
            "Open your browser to sign in and request read access to your primary calendar? "
            "No local events will be uploaded.", "Connect Microsoft account",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        )
        if answer != wx.YES:
            log_event("outlook_connect", status="cancelled")
            return
        client_id = self.client_id.GetValue()

        def done(account):
            self.account = account
            self.connection.SetLabel(f"Connected: {account} — primary calendar; Calendars.ReadBasic.")
            self.status.SetLabel("Connected. Choose Show events to load a date range.")

        self._run(lambda: self.client.connect(client_id), done)

    def on_disconnect(self, event):
        if wx.MessageBox(
            "Remove locally stored Outlook tokens and clear displayed events? "
            "This does not revoke Microsoft consent or change the local calendar.",
            "Disconnect", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            log_event("outlook_disconnect", status="cancelled")
            return
        self.account = None
        self.events = []
        self.agenda.Clear()
        self.on_select(event)
        self.connection.SetLabel("Not connected.")
        try:
            self.client.disconnect()
            self.status.SetLabel("Local Outlook tokens removed.")
        except OutlookError as exc:
            self.status.SetLabel(str(exc))
        self._enable()

    def on_load(self, event):
        try:
            start = self.date_format.parse(self.start.GetValue())
            end = self.date_format.parse(self.end.GetValue())
        except ValueError:
            self.status.SetLabel(f"Enter start and end dates in {self.date_format.label} format.")
            return
        start = datetime.combine(start, time.min, timezone.utc)
        end = datetime.combine(end, time.min, timezone.utc)

        def done(events):
            self.events = events
            self.agenda.Set([_event_text(item, self.date_format) for item in events])
            now = self.date_format.format_datetime(datetime.now(timezone.utc), "minutes")
            self.status.SetLabel(f"Loaded {len(events)} events at {now}. No offline cache.")

        # Clear old results so a failed refresh cannot be mistaken for current data.
        self.events = []
        self.agenda.Clear()
        self.on_select(event)
        self._run(lambda: self.client.list_events(start, end), done)

    def on_create(self, event):
        if self.account is None or self.meetings_provider is None:
            return
        try:
            meetings = self.meetings_provider()
            if not isinstance(meetings, list):
                raise TypeError
            meetings = [item for item in meetings
                        if isinstance(item, dict) and isinstance(item.get("id"), str)
                        and isinstance(item.get("name"), str)
                        and isinstance(item.get("url"), str)]
        except (ValueError, OSError, TypeError):
            self.status.SetLabel("Could not load saved meetings.")
            log_event("outlook_create", status="failed", reason="storage")
            return
        if not meetings:
            self.status.SetLabel("No saved meetings are available.")
            log_event("outlook_create", status="unavailable")
            return
        with EventDraftDialog(self, meetings, self.account) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                log_event("outlook_create", status="cancelled")
                return
            draft = dialog.draft
        preview_title = ("Preview event — Send invitations" if draft.attendees
                         else "Preview event — Add to my calendar")
        if wx.MessageBox(_draft_preview(draft, self.account, self.date_format), preview_title,
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            log_event("outlook_create", status="cancelled")
            return
        if draft.attendees and wx.MessageBox(
            "Send invitations to every attendee shown in the preview? Microsoft Graph sends "
            "invitations when the event is created. The event body includes the meeting link, "
            "which may contain a password.", "Confirm sending invitations",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            log_event("outlook_create", status="cancelled", reason="consent_denied")
            return
        action_name = "send invitations" if draft.attendees else "add the event to your calendar"
        if wx.MessageBox(
            "Open the browser to request delegated Calendars.ReadWrite permission for the "
            "connected account? This permission allows reading, creating, changing and deleting "
            f"events in the account's calendars. After authorization the app will {action_name}. "
            "Microsoft receives the previewed event and meeting link.",
            "Consent to calendar write access",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            log_event("outlook_create", status="cancelled", reason="consent_denied")
            return

        def authorized(_result):
            self.connection.SetLabel(
                f"Connected: {self.account} — primary calendar; Calendars.ReadBasic and "
                "Calendars.ReadWrite."
            )
            self._run(
                lambda: self.client.create_event(
                    draft, confirmed_preview=True, confirmed_invitations=bool(draft.attendees)),
                lambda _result: self.status.SetLabel(
                    "Event created; Microsoft manages invitation delivery." if draft.attendees
                    else "Event added to your primary calendar."),
                unexpected_error=("The event may have been created or invitations sent. "
                                  "Check the primary calendar and sent invitations before trying "
                                  "again; no retry was made."),
            )

        self._run(self.client.authorize_write, authorized)

    def on_close(self, event):
        if self.busy:
            if hasattr(event, "Veto"):
                event.Veto()
            return
        self.EndModal(wx.ID_CANCEL)


def open_outlook(parent, data_dir, *, meetings_provider=None):
    """Open the opt-in dialog modally; no connection occurs automatically."""
    with OutlookDialog(parent, data_dir, meetings_provider=meetings_provider) as dialog:
        dialog.ShowModal()
