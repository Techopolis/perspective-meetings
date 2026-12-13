"""Accessible native combined agenda with local calendar management."""

import calendar
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import wx

from . import features
from .calendar_sources import (
    adjacent_item,
    filter_items,
    google_item,
    local_item,
    outlook_item,
)
from .calendar_store import CalendarStore, validate_meeting_link
from .calendar_view import (
    COLUMNS,
    read_preferences,
    recurrence_text,
    sort_agenda,
    write_preferences,
)
from .context_help import bind_context_help
from .date_format import for_window
from .diagnostics import log_event
from .library import validate_url


def _google_time_changes(snapshot, start_text, end_text):
    """Validate both boundaries without changing an event's all-day or zone semantics."""
    original = (snapshot["start"], snapshot["end"])
    if not all(isinstance(item, dict) and set(item) <= {"date", "dateTime", "timeZone"}
               for item in original):
        raise ValueError("This event's time metadata cannot be safely edited here.")
    if all("date" in item and "dateTime" not in item for item in original):
        key = "date"
    elif all("dateTime" in item and "date" not in item for item in original):
        key = "dateTime"
    else:
        raise ValueError("This event's start and end have incompatible time formats.")
    changes, moments = {}, []
    for name, old, text in zip(("start", "end"), original, (start_text, end_text)):
        text = text.strip()
        try:
            if key == "date":
                moment = date.fromisoformat(text)
                if moment.isoformat() != text:
                    raise ValueError
            else:
                if not re.fullmatch(
                    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", text
                ):
                    raise ValueError
                moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if moment.utcoffset() is None:
                    raise ValueError
                zone_name = old.get("timeZone")
                if zone_name:
                    zoned = moment.astimezone(ZoneInfo(zone_name))
                    if (zoned.replace(tzinfo=None) != moment.replace(tzinfo=None)
                            or zoned.utcoffset() != moment.utcoffset()):
                        raise ValueError
            moments.append(moment)
        except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError):
            raise ValueError(
                "Enter valid dates or date-times with explicit offsets matching the original time zones."
            ) from None
        changes[name] = dict(old, **{key: text})
    if moments[1] <= moments[0]:
        raise ValueError("End must be after start. All-day end dates are exclusive.")
    return changes


class RemoteEditDialog(wx.Dialog):
    """Edit a title and, when supported, explicit remote event boundaries."""

    def __init__(self, parent, source, title, snapshot):
        super().__init__(parent, title=f"Edit {source} event",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.source = source
        self.date_format = for_window(parent)
        self.snapshot = snapshot
        self.original_title = title
        self.changes = None
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Event &title:"), 0, wx.ALL, 8)
        self.title_input = wx.TextCtrl(self, value=title)
        self.title_input.SetMaxLength(255 if source == "Outlook" else 1000)
        root.Add(self.title_input, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.change_time = wx.CheckBox(self, label="Change start and end")
        root.Add(self.change_time, 0, wx.ALL, 8)
        if source == "Google":
            begin, finish = snapshot["start"], snapshot["end"]
            start = begin.get("date", begin.get("dateTime", ""))
            end = finish.get("date", finish.get("dateTime", ""))
            def zone_label(value):
                return " ".join(value.split())[:128] if isinstance(value, str) and value else "fixed offset"

            start_zone = zone_label(begin.get("timeZone"))
            end_zone = zone_label(finish.get("timeZone"))
            notice = (f"For timed events use {self.date_format.label}THH:MM:SS with an explicit UTC offset. "
                      "Offsets must match the event's "
                      f"original time zone. Start zone: {start_zone}; end zone: {end_zone}. "
                      f"All-day dates use {self.date_format.label}; the end date is exclusive.")
            can_change_time = True
        else:
            original_times = (snapshot.start, snapshot.end)
            precise = all(len(value.partition(".")[2].rstrip("0")) <= 6
                          for value in original_times)
            start, end = (datetime.fromisoformat(value).isoformat() + "Z"
                          for value in original_times)
            can_change_time = (snapshot.original_start_timezone == "UTC"
                               and snapshot.original_end_timezone == "UTC" and precise)
            notice = (f"Enter UTC times as {self.date_format.label}THH:MM:SSZ. "
                      "Only events originally scheduled in UTC can be rescheduled here."
                      if can_change_time else
                      "This event's original time zone or precision cannot be preserved here. "
                      "Its title can be edited, but reschedule it in Outlook.")
        note = wx.StaticText(self, label=notice)
        note.Wrap(self.FromDIP(600))
        root.Add(note, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        root.Add(wx.StaticText(self, label="&Start:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.start_input = wx.TextCtrl(self, value=self.date_format.display_iso(start))
        self.start_input.SetMaxLength(64)
        root.Add(self.start_input, 0, wx.EXPAND | wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&End:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.end_input = wx.TextCtrl(self, value=self.date_format.display_iso(end))
        self.end_input.SetMaxLength(64)
        root.Add(self.end_input, 0, wx.EXPAND | wx.ALL, 8)
        self.change_time.Enable(can_change_time)
        self.start_input.Enable(False)
        self.end_input.Enable(False)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        self.preview_button = self.FindWindow(wx.ID_OK)
        self.cancel_button = self.FindWindow(wx.ID_CANCEL)
        self.preview_button.SetLabel("&Preview")
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((650, 400)))
        self.Bind(wx.EVT_CHECKBOX, self.on_change_time, self.change_time)
        self.Bind(wx.EVT_BUTTON, self.on_preview, id=wx.ID_OK)
        bind_context_help(self, {
            self.title_input: "Edit the event title. No changes are sent until preview and confirmation.",
            self.change_time: "Select to change both event boundaries; leave clear to preserve them.",
            self.start_input: notice,
            self.end_input: notice,
            self.preview_button: "Validate the changes and show a separate confirmation.",
            self.cancel_button: "Cancel without changing the remote event.",
        }, "Edit the event and preview before any remote change.", title="Remote event help")
        self.title_input.SetFocus()

    def on_change_time(self, _event):
        enabled = self.change_time.GetValue()
        self.start_input.Enable(enabled)
        self.end_input.Enable(enabled)

    def on_preview(self, _event):
        title = self.title_input.GetValue().strip()
        if not title:
            wx.MessageBox("Enter an event title.", "Cannot preview",
                          wx.OK | wx.ICON_WARNING, self)
            return
        changes = {}
        if title != self.original_title:
            changes["title"] = title
        if self.change_time.GetValue():
            try:
                if self.source == "Google":
                    changes.update(_google_time_changes(
                        self.snapshot, self.date_format.input_iso(self.start_input.GetValue()),
                        self.date_format.input_iso(self.end_input.GetValue())
                    ))
                else:
                    values = tuple(self.date_format.input_iso(control.GetValue())
                                   for control in (self.start_input, self.end_input))
                    if any(not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value)
                           for value in values):
                        raise ValueError(f"Use UTC times in {self.date_format.label}THH:MM:SSZ format.")
                    start, end = (datetime.fromisoformat(value.replace("Z", "+00:00"))
                                  for value in values)
                    if end <= start:
                        raise ValueError("End must be after start.")
                    changes.update(start=start, end=end)
            except (ValueError, KeyError, TypeError) as exc:
                wx.MessageBox(str(exc), "Cannot preview", wx.OK | wx.ICON_WARNING, self)
                return
        if not changes:
            wx.MessageBox("Make a change before previewing.", "Cannot preview",
                          wx.OK | wx.ICON_INFORMATION, self)
            return
        self.changes = changes
        self.EndModal(wx.ID_OK)


class EventDetailsDialog(wx.Dialog):
    def __init__(self, parent, text):
        super().__init__(parent, title="Event details", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Event &details (read only):"), 0, wx.ALL, 10)
        self.details = wx.TextCtrl(self, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((600, 400)))
        bind_context_help(self, {
            self.details: "Read and copy the selected event details. Meeting links may contain "
                          "private passcodes; viewing details does not open a link.",
        }, "Read-only details of the selected event. Close to return to the calendar.",
            title="Event details help")
        self.details.SetFocus()


class AccessibleStatus(wx.TextCtrl):
    """Keyboard-readable status with the label API used by calendar handlers."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.TE_READONLY | wx.TE_MULTILINE,
                         size=parent.FromDIP((-1, 50)))

    def SetLabel(self, label):
        if self.GetValue() != label:
            self.ChangeValue(label)
            wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, self,
                                      wx.OBJID_CLIENT, wx.ACC_SELF)

    def GetLabel(self):
        return self.GetValue()


class AgendaList(wx.ListCtrl):
    """Native report view with a single selected event."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN)

    def GetSelection(self):
        return self.GetFirstSelected()

    def SetSelection(self, index):
        selected = self.GetFirstSelected()
        if selected != wx.NOT_FOUND:
            self.Select(selected, False)
        if 0 <= index < self.GetItemCount():
            self.Select(index)
            self.Focus(index)

    def GetCount(self):
        return self.GetItemCount()

    def GetString(self, index):
        """Return the visible row as text for existing calendar callers."""
        values = [self.GetItemText(index, column) for column in range(self.GetColumnCount())]
        return values[0] + ": " + "  ".join(values[1:]) if values else ""


class CalendarColumnsDialog(wx.Dialog):
    """Configure visible columns and ordering using native keyboard controls."""

    def __init__(self, parent, preferences):
        super().__init__(parent, title="Calendar columns",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.keys = preferences["order"].copy()
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Columns (Space checks or unchecks):"),
                 0, wx.ALL, 10)
        self.columns = wx.CheckListBox(self, choices=[COLUMNS[key] for key in self.keys])
        for index, key in enumerate(self.keys):
            self.columns.Check(index, key in preferences["visible"])
        root.Add(self.columns, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.up = wx.Button(self, label="Move &up")
        self.down = wx.Button(self, label="Move &down")
        row.Add(self.up, 0, wx.RIGHT, 8)
        row.Add(self.down)
        root.Add(row, 0, wx.ALL, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((400, 300)))
        self.up.Bind(wx.EVT_BUTTON, lambda _event: self._move(-1))
        self.down.Bind(wx.EVT_BUTTON, lambda _event: self._move(1))
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        bind_context_help(self, {
            self.columns: "Use arrows to select a column and Space to show or hide it.",
            self.up: "Move the selected column earlier in the table.",
            self.down: "Move the selected column later in the table.",
        }, "Choose at least one visible column and its order.", title="Calendar columns help")
        self.columns.SetSelection(0)
        self.columns.SetFocus()

    def _move(self, direction):
        index = self.columns.GetSelection()
        other = index + direction
        if index == wx.NOT_FOUND or not 0 <= other < len(self.keys):
            return
        checks = [self.columns.IsChecked(i) for i in range(len(self.keys))]
        self.keys[index], self.keys[other] = self.keys[other], self.keys[index]
        checks[index], checks[other] = checks[other], checks[index]
        self.columns.Set([COLUMNS[key] for key in self.keys])
        for i, checked in enumerate(checks):
            self.columns.Check(i, checked)
        self.columns.SetSelection(other)
        self.columns.SetFocus()

    def selected_columns(self):
        return [key for index, key in enumerate(self.keys) if self.columns.IsChecked(index)]

    def on_ok(self, _event):
        if not self.selected_columns():
            wx.MessageBox("Show at least one calendar column.", "Calendar columns",
                          wx.OK | wx.ICON_WARNING, self)
            self.columns.SetFocus()
            return
        self.EndModal(wx.ID_OK)


class CalendarDialog(wx.Dialog):
    def __init__(self, parent, store, meeting=None, data_dir=None, meeting_database=None,
                 initial_source="Local"):
        if initial_source not in ("Local", "iCloud", "Combined"):
            raise ValueError("Choose Local, iCloud, or Combined.")
        super().__init__(
            parent,
            title="Calendar",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.store = store
        self.date_format = for_window(parent)
        self.view_date = date.today()
        self.events = []
        self.editing_id = None
        self.editing_series = False
        self.view_mode = "Day"
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.view_preferences, self.preferences_message = read_preferences(self.data_dir)
        self.meeting_database = Path(meeting_database) if meeting_database is not None else None
        self._closed = False
        self._generation = 0
        self._remote_busy = False
        self._icloud_session = None
        self._remote_items = {"Google": [], "Outlook": [], "iCloud": []}
        self._source_states = {"Google": "not connected", "Outlook": "not connected",
                               "iCloud": "not loaded"}
        self._pending_selection = None
        self._executors = {name: ThreadPoolExecutor(max_workers=1, thread_name_prefix=name.lower())
                           for name in self._remote_items}
        self._futures = {}

        root = wx.BoxSizer(wx.VERTICAL)
        disclosure = wx.StaticText(
            self,
            label="Dates and times use this computer's current local time zone. "
                  + ("Google and Outlook refresh automatically. Their Agenda loads events for "
                     "90 days from the selected date. "
                     if features.SHOW_REMOTE_CALENDARS else "")
                  +
                  "In-app reminders require the app to be running and the device awake; "
                  "delivery is not guaranteed. New events are saved to the local calendar. "
                  "Calendar backups include complete private "
                  "meeting links and passcodes and are not encrypted.",
        )
        disclosure.Wrap(self.FromDIP(600))
        root.Add(disclosure, 0, wx.ALL, 10)

        date_row = wx.BoxSizer(wx.HORIZONTAL)
        date_row.Add(wx.StaticText(self, label=f"&Agenda date ({self.date_format.label}):"), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.agenda_date = wx.TextCtrl(self, value=self.date_format.format(self.view_date),
                                       style=wx.TE_PROCESS_ENTER)
        date_row.Add(self.agenda_date, 1, wx.RIGHT, 8)
        self.go_to_date_button = wx.Button(self, label="&Show date")
        date_row.Add(self.go_to_date_button, 0, wx.RIGHT, 6)
        self.previous_button = wx.Button(self, label="&Previous")
        date_row.Add(self.previous_button, 0, wx.RIGHT, 6)
        self.next_button = wx.Button(self, label="&Next")
        date_row.Add(self.next_button, 0, wx.RIGHT, 6)
        self.today_button = wx.Button(self, label="&Today")
        date_row.Add(self.today_button)
        root.Add(date_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        mode_row = wx.BoxSizer(wx.HORIZONTAL)
        mode_row.Add(wx.StaticText(self, label="Calendar &view:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.view_choice = wx.Choice(self, choices=["Day", "Week", "Month", "Agenda"])
        self.view_choice.SetSelection(0)
        mode_row.Add(self.view_choice, 0, wx.RIGHT, 12)
        mode_row.Add(wx.StaticText(self, label="Jump &by:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.jump_choice = wx.Choice(self, choices=["Current view", "Day", "Week", "Month", "Year", "Event"])
        self.jump_choice.SetSelection(0)
        mode_row.Add(self.jump_choice, 0, wx.RIGHT, 12)
        self.recurring_button = wx.Button(self, label="Recurring &events...")
        mode_row.Add(self.recurring_button, 0, wx.RIGHT, 8)
        self.search_button = wx.Button(self, label="&Find events...")
        mode_row.Add(self.search_button)
        root.Add(mode_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        source_row = wx.BoxSizer(wx.HORIZONTAL)
        source_row.Add(wx.StaticText(self, label="Calendar &source:"), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        sources = ["Local", "iCloud", "Combined"]
        if features.SHOW_REMOTE_CALENDARS:
            sources += ["All", "Google", "Outlook"]
        self.source_choice = wx.Choice(self, choices=sources)
        self.source_choice.SetStringSelection(initial_source)
        source_row.Add(self.source_choice, 0, wx.RIGHT, 8)
        self.refresh_button = wx.Button(self, label="&Refresh calendars")
        source_row.Add(self.refresh_button, 0, wx.RIGHT, 8)
        self.google_settings_button = wx.Button(self, label="Google &connection...")
        source_row.Add(self.google_settings_button, 0, wx.RIGHT, 8)
        self.google_review_button = wx.Button(self, label="Review Google &write...")
        source_row.Add(self.google_review_button)
        self.google_settings_button.Enable(self.data_dir is not None)
        self.google_review_button.Enable(self.data_dir is not None)
        root.Add(source_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        sync_row = wx.BoxSizer(wx.HORIZONTAL)
        self.google_sync_button = wx.Button(self, label="Google &sync and copy...")
        self.google_sync_button.Enable(self.data_dir is not None and self.meeting_database is not None)
        sync_row.Add(self.google_sync_button, 0, wx.RIGHT, 8)
        self.outlook_sync_button = wx.Button(self, label="Outlook event s&ync...")
        self.outlook_sync_button.Enable(self.data_dir is not None and self.meeting_database is not None)
        sync_row.Add(self.outlook_sync_button)
        root.Add(sync_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="Calendar source status (read only):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.source_status = AccessibleStatus(self)
        root.Add(self.source_status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        column_row = wx.BoxSizer(wx.HORIZONTAL)
        self.columns_button = wx.Button(self, label="Choose &columns...")
        column_row.Add(self.columns_button, 0, wx.RIGHT, 8)
        column_row.Add(wx.StaticText(self, label="Sort &by:"), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.sort_choice = wx.Choice(self)
        column_row.Add(self.sort_choice, 0, wx.RIGHT, 8)
        column_row.Add(wx.StaticText(self, label="Sort &order:"), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.sort_direction = wx.Choice(self, choices=["Ascending", "Descending"])
        column_row.Add(self.sort_direction)
        root.Add(column_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.preferences_notice = wx.StaticText(self, label=self.preferences_message)
        root.Add(self.preferences_notice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.sort_notice = wx.StaticText(self, label="")
        root.Add(self.sort_notice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="&Events:"), 0,
                 wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.agenda = AgendaList(self)
        root.Add(self.agenda, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        agenda_actions = wx.BoxSizer(wx.HORIZONTAL)
        self.new_button = wx.Button(self, label="&New event")
        self.details_button = wx.Button(self, label="Event &details...")
        self.edit_button = wx.Button(self, label="&Edit selected")
        self.delete_button = wx.Button(self, label="&Delete selected")
        self.join_button = wx.Button(self, label="&Join selected event")
        agenda_actions.Add(self.new_button, 0, wx.RIGHT, 6)
        agenda_actions.Add(self.details_button, 0, wx.RIGHT, 6)
        agenda_actions.Add(self.edit_button, 0, wx.RIGHT, 6)
        agenda_actions.Add(self.delete_button, 0, wx.RIGHT, 6)
        agenda_actions.Add(self.join_button)
        root.Add(agenda_actions, 0, wx.ALL, 10)

        backup_actions = wx.BoxSizer(wx.HORIZONTAL)
        self.backup_button = wx.Button(self, label="&Back up local calendar")
        self.restore_button = wx.Button(self, label="&Restore local calendar")
        backup_actions.Add(self.backup_button, 0, wx.RIGHT, 8)
        backup_actions.Add(self.restore_button)
        root.Add(backup_actions, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        root.Add(wx.StaticLine(self), 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        form = wx.FlexGridSizer(rows=5, cols=2, vgap=8, hgap=10)
        form.AddGrowableCol(1, 1)
        form.Add(wx.StaticText(self, label="Event &title:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.title_input = wx.TextCtrl(self)
        form.Add(self.title_input, 1, wx.EXPAND)
        form.Add(wx.StaticText(self, label="Meeting &link (optional):"), 0,
                 wx.ALIGN_CENTER_VERTICAL)
        self.link_input = wx.TextCtrl(self)
        form.Add(self.link_input, 1, wx.EXPAND)
        form.Add(wx.StaticText(self, label=f"Event &date ({self.date_format.label}):"), 0,
                 wx.ALIGN_CENTER_VERTICAL)
        self.date_input = wx.TextCtrl(self, value=self.date_format.format(self.view_date))
        form.Add(self.date_input, 1, wx.EXPAND)
        form.Add(wx.StaticText(self, label="&Start time (HH:MM):"), 0,
                 wx.ALIGN_CENTER_VERTICAL)
        self.start_input = wx.TextCtrl(self)
        form.Add(self.start_input, 1, wx.EXPAND)
        form.Add(wx.StaticText(self, label="&End time (HH:MM):"), 0,
                 wx.ALIGN_CENTER_VERTICAL)
        self.end_input = wx.TextCtrl(self)
        form.Add(self.end_input, 1, wx.EXPAND)
        root.Add(form, 0, wx.EXPAND | wx.ALL, 10)

        self.overnight_input = wx.CheckBox(self, label="Ends the next day")
        root.Add(self.overnight_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        recurrence_row = wx.BoxSizer(wx.HORIZONTAL)
        recurrence_row.Add(wx.StaticText(self, label="&Repeat:"), 0,
                           wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.recurrence_choice = wx.Choice(
            self, choices=["Does not repeat", "Daily", "Weekly"]
        )
        self.recurrence_choice.SetSelection(0)
        recurrence_row.Add(self.recurrence_choice, 0, wx.RIGHT, 10)
        recurrence_row.Add(wx.StaticText(self, label="Interval (days or weeks):"), 0,
                           wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.recurrence_interval = wx.TextCtrl(self, value="1", size=self.FromDIP((45, -1)))
        recurrence_row.Add(self.recurrence_interval, 0, wx.RIGHT, 5)
        recurrence_row.Add(wx.StaticText(self, label="Total occurrences:"), 0,
                           wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.recurrence_count = wx.TextCtrl(self, value="5", size=self.FromDIP((55, -1)))
        recurrence_row.Add(self.recurrence_count, 0, wx.RIGHT, 5)
        root.Add(recurrence_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        self.reminder_enabled = wx.CheckBox(self, label="Enable the first reminder for this event")
        root.Add(self.reminder_enabled, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        reminder_row = wx.BoxSizer(wx.HORIZONTAL)
        reminder_row.Add(wx.StaticText(self, label="Reminder lead time in &minutes:"), 0,
                         wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.reminder_minutes = wx.TextCtrl(self, value="15")
        reminder_row.Add(self.reminder_minutes)
        root.Add(reminder_row, 0, wx.ALL, 10)
        self.reminder_minutes.Enable(False)

        root.Add(wx.StaticText(self, label="Calendar status (read only):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.status = AccessibleStatus(self)
        root.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.save_button = wx.Button(self, wx.ID_SAVE, label="&Save event")
        self.cancel_button = wx.Button(self, wx.ID_CANCEL, label="&Close")
        actions.AddStretchSpacer()
        actions.Add(self.save_button, 0, wx.RIGHT, 8)
        actions.Add(self.cancel_button)
        root.Add(actions, 0, wx.EXPAND | wx.ALL, 10)

        if not features.SHOW_REMOTE_CALENDARS:
            self.google_settings_button.Hide()
            self.google_review_button.Hide()
            root.Show(sync_row, False, recursive=True)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((640, 570)))
        self.Bind(wx.EVT_BUTTON, self.on_previous, self.previous_button)
        self.Bind(wx.EVT_BUTTON, self.on_next, self.next_button)
        self.Bind(wx.EVT_BUTTON, self.on_today, self.today_button)
        self.Bind(wx.EVT_BUTTON, self.on_go_to_date, self.go_to_date_button)
        self.Bind(wx.EVT_CHOICE, self.on_view_choice, self.view_choice)
        self.Bind(wx.EVT_BUTTON, self.on_recurring_events, self.recurring_button)
        self.Bind(wx.EVT_BUTTON, self.on_search_events, self.search_button)
        self.Bind(wx.EVT_CHOICE, self.on_source_choice, self.source_choice)
        self.Bind(wx.EVT_BUTTON, self.on_refresh, self.refresh_button)
        self.Bind(wx.EVT_BUTTON, self.on_google_settings, self.google_settings_button)
        self.Bind(wx.EVT_BUTTON, self.on_google_review, self.google_review_button)
        self.Bind(wx.EVT_BUTTON, self.on_google_title_sync, self.google_sync_button)
        self.Bind(wx.EVT_BUTTON, self.on_outlook_sync, self.outlook_sync_button)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        self.Bind(wx.EVT_CHECKBOX, self.on_reminder_toggle, self.reminder_enabled)
        self.Bind(wx.EVT_CHOICE, self.on_recurrence_choice, self.recurrence_choice)
        self.on_recurrence_choice(None)
        self.agenda_date.Bind(wx.EVT_TEXT_ENTER, self.on_go_to_date)
        self.Bind(wx.EVT_BUTTON, self.on_new, self.new_button)
        self.Bind(wx.EVT_BUTTON, self.on_details, self.details_button)
        self.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_agenda_selection, self.agenda)
        self.Bind(wx.EVT_LIST_ITEM_DESELECTED, self.on_agenda_selection, self.agenda)
        self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_details, self.agenda)
        self.Bind(wx.EVT_LIST_COL_CLICK, self.on_column_click, self.agenda)
        self.agenda.Bind(wx.EVT_CONTEXT_MENU, self.on_agenda_context)
        self.Bind(wx.EVT_BUTTON, self.on_columns, self.columns_button)
        self.Bind(wx.EVT_CHOICE, self.on_sort_choice, self.sort_choice)
        self.Bind(wx.EVT_CHOICE, self.on_sort_choice, self.sort_direction)
        self.Bind(wx.EVT_BUTTON, self.on_edit, self.edit_button)
        self.Bind(wx.EVT_BUTTON, self.on_delete, self.delete_button)
        self.Bind(wx.EVT_BUTTON, self.on_join, self.join_button)
        self.Bind(wx.EVT_BUTTON, self.on_backup, self.backup_button)
        self.Bind(wx.EVT_BUTTON, self.on_restore, self.restore_button)
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save_button)
        self.Bind(wx.EVT_BUTTON, self.on_close_button, self.cancel_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.agenda_date.SetFocus()
        go_id = wx.NewIdRef()
        previous_id = wx.NewIdRef()
        next_id = wx.NewIdRef()
        previous_event_id = wx.NewIdRef()
        next_event_id = wx.NewIdRef()
        search_id = wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self.on_focus_date, id=go_id)
        self.Bind(wx.EVT_MENU, self.on_previous, id=previous_id)
        self.Bind(wx.EVT_MENU, self.on_next, id=next_id)
        self.Bind(wx.EVT_MENU, self.on_previous_event, id=previous_event_id)
        self.Bind(wx.EVT_MENU, self.on_next_event, id=next_event_id)
        self.Bind(wx.EVT_MENU, self.on_search_events, id=search_id)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, ord("G"), go_id),
            (wx.ACCEL_ALT, wx.WXK_LEFT, previous_id),
            (wx.ACCEL_ALT, wx.WXK_RIGHT, next_id),
            (wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_LEFT, previous_event_id),
            (wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_RIGHT, next_event_id),
            (wx.ACCEL_CTRL, ord("F"), search_id),
        ]))
        self.form_baseline = self._form_values()
        self._sync_sort_controls()
        self.refresh_agenda()
        bind_context_help(
            self,
            {
                self.agenda_date: "Press Ctrl+G to focus this field. Enter the date to show in "
                                  f"{self.date_format.label} format, then choose "
                                  "Show date or press Enter. Unsaved event edits are preserved "
                                  "unless you explicitly confirm discarding them.",
                self.go_to_date_button: "Show the agenda for the date in the agenda date field.",
                self.jump_choice: "Choose whether Previous and Next jump by the current view, "
                                  "day, week, month, year or event. Alt+Left and Alt+Right also jump. "
                                  "Alt+Shift+Left or Right moves to the previous or next event.",
                self.previous_button: "Show the previous agenda date. If an event form has "
                                      "unsaved changes, you will be asked before discarding them.",
                self.next_button: "Show the next agenda date. If an event form has unsaved "
                                  "changes, you will be asked before discarding them.",
                self.today_button: "Show today's agenda. Unsaved event edits are not discarded "
                                   "without confirmation.",
                self.agenda: "Browse the event table. Column headers identify each field. "
                             "Press Enter to view details or Shift+F10 for event actions.",
                self.columns_button: "Choose which calendar columns are shown and their order.",
                self.sort_choice: "Choose a visible column to sort the events.",
                self.sort_direction: "Choose ascending or descending order.",
                self.details_button: "Show the selected event's available details without editing "
                                     "it or opening its meeting link.",
                self.new_button: "Start a new event using the title, date, start, and end fields. "
                                 "An existing unsaved form is preserved unless you confirm "
                                 "discarding it.",
                self.edit_button: "Edit a local event in the form, or edit the title and supported "
                                  "times of a remote event after authorization and confirmation.",
                self.delete_button: "Delete the selected event only after confirmation. Remote "
                                    "deletions can send cancellation messages to guests.",
                self.join_button: "Explicitly open the selected saved event's current meeting link "
                                  "in its registered application. Saving and reminders never join. "
                                  "Unsaved link edits must be saved before joining.",
                self.title_input: "Enter a short event title.",
                self.link_input: "Optionally paste a complete meeting link using Ctrl+V or the "
                                 "standard edit menu. Query strings and passcodes are preserved. "
                                 "Leave empty for an event without a link. Links stay local "
                                 "and are included unencrypted in calendar backups.",
                self.date_input: f"Enter the event date in {self.date_format.label} format.",
                self.start_input: "Enter the event start time in 24-hour HH:MM format.",
                self.end_input: "Enter the event end time in 24-hour HH:MM format, later than "
                                "the start time. For an overnight event, select Ends the next day "
                                "and enter an earlier end time.",
                self.overnight_input: "Opt in when the event ends on the following local date. "
                                      "Event dates and times use the computer's current local time zone.",
                self.recurrence_choice: "Create a finite daily or weekly series. A series contains "
                                        "2 to 366 occurrences; monthly and indefinite repeats are not supported.",
                self.recurrence_interval: "Repeat every 1 to 30 days or weeks.",
                self.recurrence_count: "Enter 2 to 366 total occurrences, including the first event.",
                self.reminder_enabled: "Opt in to one local reminder for this event.",
                self.reminder_minutes: "Enter the number of minutes before the event to alert.",
                self.view_choice: "Choose a chronological day, week, month, or future agenda list.",
                self.recurring_button: "Open the read-only recurring series and occurrences view.",
                self.search_button: "Search events by title, description, or participant. "
                                    "Press Ctrl+F to open search.",
                self.source_choice: "Choose Local, iCloud, or Combined. "
                                    "Changing the filter does not change or delete events.",
                self.refresh_button: "Refresh connected calendars without opening a sign-in window.",
                self.source_status: "Read calendar connection and loading status.",
                self.status: "Read calendar actions, errors and navigation status.",
                self.google_settings_button: "Connect, inspect, or disconnect the Google account "
                                             "used by this calendar.",
                self.google_review_button: "Review and clear an uncertain Google write only "
                                           "after checking the event in Google Calendar.",
                self.google_sync_button: "Explicitly copy a local event to Google, or pair existing "
                                         "events and review title and supported time changes.",
                self.outlook_sync_button: "Explicitly pair matching local and Outlook events "
                                          "and review supported changes in either direction.",
                self.backup_button: "Save a separate calendar and reminder backup. "
                                    "Complete private links and passcodes are included unencrypted. "
                                    "This does not back up your meeting library.",
                self.restore_button: "Validate and restore a calendar backup after confirmation. "
                                     "This does not restore your meeting library.",
                self.save_button: "Validate and save the event in the local calendar database.",
            },
            "The calendar can show local and configured iCloud events. "
            + "Choose Close or "
            "press Escape to return. F1 does not save, discard, navigate, or reveal event "
            "contents.",
            title="Calendar Help",
        )
        if meeting is not None:
            self.prefill_meeting(meeting)

    def prefill_meeting(self, meeting):
        """Start an unsaved local draft from a saved meeting's name/title and url/link."""
        title = meeting.get("name", meeting.get("title", ""))
        link = validate_meeting_link(meeting.get("url", meeting.get("meeting_link", "")))
        if not isinstance(title, str):
            raise ValueError("The selected meeting needs a text title.")  # noqa: TRY004
        if not self._confirm_discard():
            return False
        self._clear_form()
        self.title_input.SetValue(title)
        self.link_input.SetValue(link)
        self.status.SetLabel(
            "Unsaved local event. Set date and times, optionally enable a reminder, then Save event. "
            "Nothing is uploaded or opened."
        )
        self.date_input.SetFocus()
        return True

    def _read_agenda_date(self):
        text = self.agenda_date.GetValue()
        try:
            return self.date_format.parse(text)
        except ValueError as exc:
            self.status.SetLabel(str(exc))
            return None

    def refresh_agenda(self, local_events=None, *, allow_prompt=False):
        self._local_events = (self._events_for_view(self.view_date)
                              if local_events is None else local_events)
        self._remote_items = {"Google": [], "Outlook": [], "iCloud": []}
        self._generation += 1
        generation = self._generation
        self._render_agenda()
        self.agenda_date.SetValue(self.date_format.format(self.view_date))
        chosen = self.source_choice.GetStringSelection()
        sources = []
        if chosen in ("iCloud", "Combined", "All"):
            sources.append("iCloud")
        if features.SHOW_REMOTE_CALENDARS and chosen in ("Google", "Outlook", "All"):
            sources.extend(name for name in ("Google", "Outlook") if chosen in (name, "All"))
        for source in self._source_states:
            if source not in sources:
                self._source_states[source] = "not loaded"
        for source in sources:
            if self.data_dir is None:
                self._source_states[source] = "configure and save an account first"
            else:
                previous = self._futures.get(source)
                if previous is not None:
                    previous.cancel()
                self._source_states[source] = "loading"
                try:
                    start, end = self._remote_range()
                except (ValueError, OverflowError):
                    self._source_states[source] = "date range unsupported"
                    continue
                args = (source, self.data_dir, start, end)
                if source == "iCloud" and self._icloud_session:
                    args += (self._icloud_session,)
                future = self._executors[source].submit(self._load_remote, *args)
                self._futures[source] = future
                future.add_done_callback(
                    lambda result, source=source, generation=generation, allow_prompt=allow_prompt:
                    wx.CallAfter(self._remote_loaded, source, generation, result, allow_prompt)
                )
        self._show_source_status()

    def _remote_range(self):
        current = self.view_date
        if self.view_mode == "Day":
            start, end = current, current + timedelta(days=1)
        elif self.view_mode == "Week":
            start = current - timedelta(days=current.weekday())
            end = start + timedelta(days=7)
        elif self.view_mode == "Month":
            start = current.replace(day=1)
            end = start + timedelta(days=calendar.monthrange(start.year, start.month)[1])
        else:
            start, end = current, current + timedelta(days=90)
        return (datetime.combine(start, time.min).astimezone(),
                datetime.combine(end, time.min).astimezone())

    @staticmethod
    def _load_remote(source, data_dir, start, end, session=None):
        if source == "iCloud":
            from .icloud_agenda import browse

            return browse(data_dir, session)
        if source == "Google":
            from .google_agenda import GoogleAgenda

            path = data_dir / "google-agenda-account.dat"
            if not path.exists():
                return [], "not connected"
            client = GoogleAgenda.restore(path)
            events = client.list_events(start.isoformat(), end.isoformat())
            return [google_item(event) for event in events], "connected"
        from .outlook import OutlookClient

        client = OutlookClient(data_dir)
        if client.restore() is None:
            return [], "not connected"
        return [outlook_item(event) for event in client.list_events(start, end)], "connected"

    def _remote_loaded(self, source, generation, future, allow_prompt=False):
        if self._closed or generation != self._generation or future.cancelled():
            return
        try:
            self._remote_items[source], self._source_states[source] = future.result()
        except Exception as exc:
            # Provider failures may contain private event data; never show or log them.
            self._remote_items[source] = []
            if source == "iCloud":
                from .icloud_calendar import ICloudError
                from .icloud_agenda import ICloudPasswordRequired

                if isinstance(exc, ICloudPasswordRequired):
                    self._source_states[source] = "sign-in required; choose Refresh calendars to sign in"
                    self._show_source_status()
                    if not allow_prompt:
                        self._render_agenda()
                        return
                    if self._prompt_icloud_password(exc.email):
                        self.refresh_agenda(allow_prompt=True)
                    else:
                        self._source_states[source] = "sign-in cancelled; refresh to try again"
                        self._show_source_status()
                        self._focus_refresh_status()
                    return
                self._icloud_session = None
                self._source_states[source] = (str(exc) if isinstance(exc, ICloudError)
                                               else "unavailable; check account and connection")
            else:
                log_event("google_list" if source == "Google" else "outlook_list",
                          status="failed", reason="unexpected")
                self._source_states[source] = "unavailable; check connection or event time zones"
        self._render_agenda()
        self._show_source_status()
        if allow_prompt:
            self._focus_refresh_status()

    def _focus_refresh_status(self):
        if wx.Window.FindFocus() is self.refresh_button:
            self.source_status.SetFocus()
            self.source_status.SetInsertionPoint(0)

    def _prompt_icloud_password(self, email, owner=None):
        account_label = " ".join(email.split())[:254]
        message = (f"Enter the app-specific password for {account_label}.\n\n"
                   "Use an Apple app-specific password, not your main Apple Account password. "
                   "It is kept only in memory until this calendar closes and is not saved. "
                   "Cancel to leave iCloud disconnected.")
        with wx.PasswordEntryDialog(owner or self, message, "iCloud session sign-in") as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return False
            password = dialog.GetValue()
            dialog.SetValue("")
        if not password:
            self.status.SetLabel("No password entered. Refresh calendars to sign in.")
            return False
        self._icloud_session = (email, password)
        return True

    def _render_agenda(self):
        old_index = self.agenda.GetSelection()
        old_key = None
        if 0 <= old_index < len(self.events):
            previous = self.events[old_index]
            old_item = previous.get("_agenda_item")
            old_key = (old_item.source if old_item else "Local", previous["id"])
        items = [local_item(event) for event in self._local_events]
        for source, values in self._remote_items.items():
            if source == "iCloud":
                values = [item for item in values if self._in_view(item)]
            items.extend(values)
        selected = sort_agenda(
            filter_items(items, self.source_choice.GetStringSelection()),
            self.view_preferences["sort"], self.view_preferences["descending"],
        )
        self.events = [
            item.raw if item.source == "Local" else {"id": item.event_id, "_agenda_item": item}
            for item in selected
        ]
        self.agenda.Freeze()
        try:
            self.agenda.ClearAll()
            direction = "descending" if self.view_preferences["descending"] else "ascending"
            for index, column in enumerate(self.view_preferences["visible"]):
                title = COLUMNS[column]
                if column == self.view_preferences["sort"]:
                    title += f" ({direction})"
                widths = {"source": 110, "start": 200, "end": 200, "title": 240, "recurrence": 180}
                self.agenda.InsertColumn(index, title, width=self.FromDIP(widths[column]))
            self.sort_notice.SetLabel(
                f"Sorted by {COLUMNS[self.view_preferences['sort']]}, {direction}.")
            for row, item in enumerate(selected):
                for column, key in enumerate(self.view_preferences["visible"]):
                    text = self._column_text(item, key)
                    if column == 0:
                        self.agenda.InsertItem(row, text)
                    else:
                        self.agenda.SetItem(row, column, text)
            target_key = self._pending_selection or old_key
            for index, item in enumerate(selected):
                if (item.source, item.event_id) == target_key:
                    self.agenda.SetSelection(index)
                    self._pending_selection = None
                    break
        finally:
            self.agenda.Thaw()
        self.on_agenda_selection(None)

    def _column_text(self, item, column):
        if column == "source":
            return item.source
        if column == "title":
            return item.title
        if column == "recurrence":
            return recurrence_text(item)
        value = getattr(item, column)
        text = self._moment(value)
        if not isinstance(value, datetime):
            text += " (all day" + (", exclusive end)" if column == "end" else ")")
        return text

    def _sync_sort_controls(self):
        visible = self.view_preferences["visible"]
        self.sort_choice.Set([COLUMNS[key] for key in visible])
        self.sort_choice.SetSelection(visible.index(self.view_preferences["sort"]))
        self.sort_direction.SetSelection(1 if self.view_preferences["descending"] else 0)

    def _save_view_preferences(self):
        saved = write_preferences(self.data_dir, self.view_preferences)
        self.preferences_message = ("Calendar view settings saved in app data." if saved else
                                    "Could not save calendar view settings; changes are session-only.")
        self.preferences_notice.SetLabel(self.preferences_message)
        self.Layout()

    def _sort_by(self, column, descending):
        if column not in self.view_preferences["visible"]:
            return
        self.view_preferences["sort"] = column
        self.view_preferences["descending"] = descending
        self._sync_sort_controls()
        self._render_agenda()
        self._save_view_preferences()
        self.status.SetLabel(f"Sorted by {COLUMNS[column]}, "
                             f"{'descending' if descending else 'ascending'}.")

    def on_sort_choice(self, _event):
        index = self.sort_choice.GetSelection()
        if 0 <= index < len(self.view_preferences["visible"]):
            self._sort_by(self.view_preferences["visible"][index],
                          self.sort_direction.GetSelection() == 1)

    def on_column_click(self, event):
        index = event.GetColumn()
        if 0 <= index < len(self.view_preferences["visible"]):
            column = self.view_preferences["visible"][index]
            descending = (not self.view_preferences["descending"]
                          if column == self.view_preferences["sort"] else False)
            self._sort_by(column, descending)

    def on_columns(self, _event):
        with CalendarColumnsDialog(self, self.view_preferences) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            order, visible = dialog.keys.copy(), dialog.selected_columns()
        if not visible:
            return
        self.view_preferences["order"] = order
        self.view_preferences["visible"] = visible
        if self.view_preferences["sort"] not in visible:
            self.view_preferences["sort"] = visible[0]
            self.view_preferences["descending"] = False
        self._sync_sort_controls()
        self._render_agenda()
        self._save_view_preferences()
        self.status.SetLabel("Calendar columns updated.")

    def on_agenda_selection(self, _event):
        index = self.agenda.GetSelection()
        selected = 0 <= index < len(self.events)
        self.details_button.Enable(selected)
        self.join_button.Enable(selected)

    def _show_source_status(self):
        names = ("Google", "Outlook", "iCloud") if features.SHOW_REMOTE_CALENDARS else ("iCloud",)
        self.source_status.SetLabel(
            "Local: available; " + "; ".join(
                f"{source}: {self._source_states[source]}" for source in names
            )
        )
        self.Layout()

    def on_source_choice(self, _event):
        self._pending_selection = None
        self.refresh_agenda()

    def on_refresh(self, _event):
        try:
            self.refresh_agenda(allow_prompt=True)
            if self.source_choice.GetStringSelection() == "Local":
                self._focus_refresh_status()
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not load calendar", exc)

    def on_recurring_events(self, _event):
        from .calendar_recurrence_ui import RecurringEventsDialog

        with RecurringEventsDialog(self, self.store, self.data_dir) as dialog:
            dialog.ShowModal()
        self.recurring_button.SetFocus()

    def on_search_events(self, _event):
        from .calendar_search_ui import open_search

        hit = open_search(
            self, self.store, self.data_dir, self.source_choice.GetStringSelection(),
            self.view_date, self.date_format, self._icloud_session,
        )
        if hit is None:
            self.search_button.SetFocus()
            return
        item = hit.item
        if item.raw.get("read_only"):
            text = (f"Source: {item.source}\nTitle: {item.title}\n"
                    f"Start: {self._moment(item.start)}\nEnd: {self._moment(item.end)}\n"
                    f"Matched: {', '.join(sorted(hit.matched_fields))}\n\n"
                    "This recurring occurrence is read-only. Use Recurring events to browse "
                    "the series, or its original calendar to make changes.")
            with EventDetailsDialog(self, text) as dialog:
                dialog.ShowModal()
            self.search_button.SetFocus()
            return
        if not self._confirm_discard():
            self.search_button.SetFocus()
            return
        old_source = self.source_choice.GetStringSelection()
        if old_source not in (item.source, "Combined", "All"):
            self.source_choice.SetStringSelection("Combined")
        self._pending_selection = (item.source, item.event_id)
        day = item.start.date() if isinstance(item.start, datetime) else item.start
        if self._navigate(day):
            self._clear_form()
            self.agenda.SetFocus()
        else:
            self._pending_selection = None
            self.source_choice.SetStringSelection(old_source)
            self.search_button.SetFocus()

    def on_google_settings(self, _event):
        if self._remote_busy or self.data_dir is None:
            return
        from .google_agenda_ui import open_google_agenda_settings

        open_google_agenda_settings(self, self.data_dir)
        self.refresh_agenda()

    def on_google_review(self, _event):
        if self._remote_busy or self.data_dir is None:
            return

        def pending():
            from .google_agenda import GoogleAgenda

            client = GoogleAgenda.restore(self.data_dir / "google-agenda-account.dat")
            return client, client.pending_write()

        self._submit_remote("Google", pending, self._review_google_pending)

    def on_google_title_sync(self, _event):
        if self._remote_busy or self.data_dir is None or self.meeting_database is None:
            return
        from .google_title_sync_ui import open_google_title_sync

        open_google_title_sync(self, self.data_dir, self.meeting_database,
                               self._local_events, self._remote_items["Google"])
        self.refresh_agenda()

    def on_outlook_sync(self, _event):
        if self._remote_busy or self.data_dir is None or self.meeting_database is None:
            return
        from .outlook_sync_ui import open_outlook_sync

        open_outlook_sync(self, self.data_dir, self.meeting_database,
                          self._local_events, self._remote_items["Outlook"])
        self.refresh_agenda()

    def _review_google_pending(self, result):
        client, pending = result
        if pending is None:
            self.status.SetLabel("There is no pending Google write to review.")
            return
        answer = wx.MessageBox(
            "First inspect this event in Google Calendar and check any guest messages. "
            "The previous change was not automatically retried.\n\n"
            f"Operation: {pending['operation']}\nEvent ID: {pending['event_id']}\n\n"
            "Did the change take effect? Choose Yes for applied, No for not applied, "
            "or Cancel if you have not checked.",
            "Review uncertain Google write", wx.YES_NO | wx.CANCEL | wx.ICON_WARNING, self,
        )
        if answer == wx.CANCEL:
            return
        outcome = "applied" if answer == wx.YES else "not_applied"
        self._submit_remote(
            "Google", lambda: client.review_pending_write(
                pending["event_id"], reviewed=True, outcome=outcome
            ),
            lambda _: self._google_reviewed(),
        )

    def _google_reviewed(self):
        self.status.SetLabel("Google write reviewed. No change was retried.")

    def _close_session(self):
        if not self._closed:
            self._closed = True
            self._icloud_session = None
            self._generation += 1
            for executor in self._executors.values():
                executor.shutdown(wait=False, cancel_futures=True)

    def on_destroy(self, event):
        if event.GetEventObject() is self:
            self._close_session()
        event.Skip()

    def Destroy(self):
        self._close_session()
        return super().Destroy()

    def _moment(self, value):
        if isinstance(value, datetime):
            return self.date_format.format_datetime(value)
        return self.date_format.format(value)

    def _format_event(self, event):
        next_day = " (ends next day)" if event.get("overnight") else ""
        repeat = ""
        if event.get("series_id"):
            repeat = (
                f" — occurrence {event['occurrence_index']} of {event['occurrence_count']} "
                f"({event['recurrence_frequency']})"
            )
        day = self.date_format.format(date.fromisoformat(event["date"]))
        return f"{day}  {event['start']}–{event['end']}{next_day}  {event['title']}{repeat}"

    def _events_for_view(self, current):
        if self.view_mode == "Day":
            return self.store.list_events(current.isoformat())
        if self.view_mode == "Agenda":
            return self.store.list_events_range(current.isoformat())
        if self.view_mode == "Week":
            start = current - timedelta(days=min(current.weekday(), current.toordinal() - 1))
            end = min(date.max.toordinal(), start.toordinal() + 6)
            return self.store.list_events_range(start.isoformat(), date.fromordinal(end).isoformat())
        start = current.replace(day=1)
        end = current.replace(day=calendar.monthrange(current.year, current.month)[1])
        return self.store.list_events_range(start.isoformat(), end.isoformat())

    def _in_view(self, item):
        start = item.start.date() if isinstance(item.start, datetime) else item.start
        if isinstance(item.end, datetime):
            end = item.end.date()
            if item.end.time() == time.min:
                end = date.fromordinal(end.toordinal() - 1)
        else:
            end = date.fromordinal(item.end.toordinal() - 1)
        if self.view_mode == "Agenda":
            return end >= self.view_date
        if self.view_mode == "Day":
            return start <= self.view_date <= end
        if self.view_mode == "Week":
            first = self.view_date.toordinal() - self.view_date.weekday()
            return start.toordinal() <= first + 6 and end.toordinal() >= first
        first = self.view_date.replace(day=1).toordinal()
        last = first + calendar.monthrange(self.view_date.year, self.view_date.month)[1] - 1
        return start.toordinal() <= last and end.toordinal() >= first

    def on_view_choice(self, _event):
        old = self.view_mode
        self._pending_selection = None
        self.view_mode = self.view_choice.GetStringSelection()
        try:
            self.refresh_agenda()
            self.status.SetLabel("")
        except (ValueError, sqlite3.Error, OSError) as exc:
            self.view_mode = old
            self.view_choice.SetStringSelection(old)
            self._show_error("Could not load calendar", exc)

    def on_reminder_toggle(self, _event):
        self.reminder_minutes.Enable(self.reminder_enabled.GetValue())

    def on_recurrence_choice(self, _event):
        enabled = self.recurrence_choice.GetSelection() != 0 and not self.editing_id
        self.recurrence_interval.Enable(enabled)
        self.recurrence_count.Enable(enabled)

    def _navigate(self, new_date):
        try:
            events = self._events_for_view(new_date)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not load calendar", exc)
            return False
        self.view_date = new_date
        self.agenda_date.SetValue(self.date_format.format(new_date))
        self.refresh_agenda(events)
        self.status.SetLabel("")
        return True

    def _form_values(self):
        return (self.title_input.GetValue(), self.date_input.GetValue(),
                self.start_input.GetValue(), self.end_input.GetValue(),
                self.overnight_input.GetValue(),
                self.reminder_enabled.GetValue(), self.reminder_minutes.GetValue(),
                self.recurrence_choice.GetSelection(), self.recurrence_interval.GetValue(),
                self.recurrence_count.GetValue(), self.link_input.GetValue())

    def _confirm_discard(self):
        if self._form_values() == self.form_baseline:
            return True
        return wx.MessageBox(
            "Discard the unsaved event changes?", "Unsaved event",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) == wx.YES

    def _clear_form(self):
        self.editing_id = None
        self.title_input.SetValue("")
        self.link_input.SetValue("")
        self.date_input.SetValue(self.date_format.format(self.view_date))
        self.start_input.SetValue("")
        self.end_input.SetValue("")
        self.overnight_input.SetValue(False)
        self.recurrence_choice.SetSelection(0)
        self.recurrence_interval.SetValue("1")
        self.recurrence_count.SetValue("5")
        self.editing_series = False
        self.recurrence_choice.Enable(True)
        self.recurrence_interval.Enable(False)
        self.recurrence_count.Enable(False)
        self.reminder_enabled.SetValue(False)
        self.reminder_minutes.SetValue("15")
        self.reminder_minutes.Enable(False)
        self.form_baseline = self._form_values()

    def _navigate_from_form(self, new_date):
        self._pending_selection = None
        if self._confirm_discard() and self._navigate(new_date):
            self._clear_form()

    def _show_error(self, title, error):
        self.status.SetLabel(str(error))
        wx.MessageBox(str(error), title, wx.OK | wx.ICON_ERROR, self)

    def on_previous(self, _event):
        current = self._read_agenda_date()
        if current:
            self._step(current, -1)

    def on_next(self, _event):
        current = self._read_agenda_date()
        if current:
            self._step(current, 1)

    def _step(self, current, direction):
        try:
            unit = self.jump_choice.GetStringSelection()
            if unit == "Current view":
                unit = self.view_mode
            if unit == "Event":
                self._navigate_event(current, direction)
                return
            if unit in ("Month", "Year"):
                index = current.year * 12 + current.month - 1 + direction * (12 if unit == "Year" else 1)
                year, month = divmod(index, 12)
                month += 1
                target = date(year, month, min(current.day, calendar.monthrange(year, month)[1]))
            else:
                days = {"Day": 1, "Week": 7, "Agenda": 30}[unit]
                target = current + timedelta(days=direction * days)
        except (OverflowError, ValueError):
            self._show_error("Could not change date", ValueError("Date is outside the supported range."))
            return
        self._navigate_from_form(target)

    def on_previous_event(self, _event):
        current = self._read_agenda_date()
        if current:
            self._navigate_event(current, -1)

    def on_next_event(self, _event):
        current = self._read_agenda_date()
        if current:
            self._navigate_event(current, 1)

    def _navigate_event(self, current, direction):
        source = self.source_choice.GetStringSelection()
        if source in ("Google", "Outlook", "All"):
            self.status.SetLabel("Event navigation is available for Local, iCloud, and Combined.")
            return
        if source in ("iCloud", "Combined") and self._source_states["iCloud"] == "loading":
            self.status.SetLabel("Wait for iCloud calendars to finish loading.")
            return
        if source in ("iCloud", "Combined") and not self._source_states["iCloud"].startswith("connected"):
            self.status.SetLabel("iCloud is unavailable; check the calendar source status.")
            return
        try:
            items = []
            if source in ("Local", "Combined"):
                items.extend(local_item(event) for event in
                             self.store.list_events_range(date.min.isoformat()))
            if source in ("iCloud", "Combined"):
                items.extend(self._remote_items["iCloud"])
            index = self.agenda.GetSelection()
            selected = None
            if 0 <= index < len(self.events):
                event = self.events[index]
                selected = event.get("_agenda_item") or local_item(event)
            target = adjacent_item(items, selected, current, direction)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not navigate events", exc)
            return
        if target is None:
            self.status.SetLabel("No previous event found." if direction < 0 else "No next event found.")
            return
        if not self._confirm_discard():
            return
        day = target.start.date() if isinstance(target.start, datetime) else target.start
        self._pending_selection = (target.source, target.event_id)
        if self._navigate(day):
            self._clear_form()
            self.agenda.SetFocus()
        else:
            self._pending_selection = None

    def on_today(self, _event):
        self._navigate_from_form(date.today())

    def on_go_to_date(self, _event):
        selected = self._read_agenda_date()
        if selected:
            self._navigate_from_form(selected)

    def on_focus_date(self, _event):
        self.agenda_date.SetFocus()
        self.agenda_date.SelectAll()
        self.status.SetLabel(f"Enter a date in {self.date_format.label} format and press Enter.")

    def on_details(self, _event):
        index = self.agenda.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.events):
            self.status.SetLabel("Select an event to view its details.")
            return
        selected = self.events[index]
        item = selected.get("_agenda_item") or local_item(selected)
        lines = [f"Source: {item.source}", f"Title: {item.title}",
                 f"Start: {self._moment(item.start)}", f"End: {self._moment(item.end)}",
                 f"Event ID: {item.event_id}"]
        if not isinstance(item.start, datetime):
            lines.append("All-day event; the end date is exclusive.")
        if item.source == "Local":
            lines.append(f"Meeting link: {selected.get('meeting_link') or '(None)'}")
        elif item.source == "iCloud":
            lines.append(f"iCloud calendar: {item.raw['calendar_name']}")
        else:
            lines.append("Additional remote details may be available in the provider's calendar.")
        with EventDetailsDialog(self, "\n".join(lines)) as dialog:
            dialog.ShowModal()

    def on_agenda_context(self, event):
        if event is not None:
            position = event.GetPosition()
            if position != wx.DefaultPosition:
                index, _flags = self.agenda.HitTest(self.agenda.ScreenToClient(position))
                self.agenda.SetSelection(index)
        menu = wx.Menu()
        try:
            for label, handler in (("Event details", self.on_details),
                                   ("Edit selected", self.on_edit),
                                   ("Delete selected", self.on_delete),
                                   ("Previous event", self.on_previous_event),
                                   ("Next event", self.on_next_event),
                                   ("Choose columns...", self.on_columns)):
                item = menu.Append(wx.ID_ANY, label)
                menu.Bind(wx.EVT_MENU, handler, item)
            self.PopupMenu(menu)
        finally:
            menu.Destroy()

    def on_edit(self, _event):
        index = self.agenda.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.events):
            self.status.SetLabel("Select an event to edit.")
            return
        if not self._confirm_discard():
            return
        selected = self.events[index]
        if "_agenda_item" in selected:
            self._prepare_remote(selected["_agenda_item"], delete=False)
            return
        self.editing_id = selected["id"]
        self.title_input.SetValue(selected["title"])
        self.link_input.SetValue(selected["meeting_link"])
        self.date_input.SetValue(self.date_format.format(date.fromisoformat(selected["date"])))
        self.start_input.SetValue(selected["start"])
        self.end_input.SetValue(selected["end"])
        self.overnight_input.SetValue(selected.get("overnight", False))
        self.editing_series = bool(selected.get("series_id"))
        self.recurrence_choice.SetSelection(0)
        self.recurrence_choice.Enable(False)
        self.recurrence_interval.Enable(False)
        self.recurrence_count.Enable(False)
        try:
            reminders = self.store.list_reminders(selected["id"])
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not load reminders", exc)
            return
        reminder = reminders[0] if reminders else None
        self.reminder_enabled.SetValue(reminder is not None)
        self.reminder_minutes.SetValue(str(reminder["lead_minutes"]) if reminder else "15")
        self.reminder_minutes.Enable(reminder is not None)
        self.form_baseline = self._form_values()
        if len(reminders) > 1:
            self.status.SetLabel(
                "Edit the event and its first reminder here. Additional reminders are in the reminders list."
            )
        else:
            if self.editing_series:
                self.status.SetLabel(
                    "Repeat settings stay fixed. Saving asks whether to update this occurrence "
                    "or the whole series' title, link, dates, times, and first reminder."
                )
            else:
                self.status.SetLabel("Edit the selected event, then choose Save event.")
        self.title_input.SetFocus()

    def on_new(self, _event):
        if not self._confirm_discard():
            return
        self._clear_form()
        self.status.SetLabel("Enter event details and choose Save event.")
        self.title_input.SetFocus()

    def on_join(self, _event):
        index = self.agenda.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.events):
            self.status.SetLabel("Select a saved event to join.")
            return
        selected = self.events[index]
        if "_agenda_item" in selected:
            item = selected["_agenda_item"]
            if item.source == "Outlook":
                from .outlook import meeting_join_url

                link = meeting_join_url(item.raw)
            else:
                link = item.raw.get("hangoutLink")
            if not isinstance(link, str) or not validate_url(link):
                self.status.SetLabel("This event has no supported direct meeting link.")
                return
            try:
                os.startfile(link)
            except (OSError, RuntimeError, ValueError):
                self._show_error("Cannot join event", ValueError(
                    "The meeting could not be opened. Check the registered application."
                ))
                return
            self.status.SetLabel("Requested opening the selected event's meeting.")
            return
        event_id = selected["id"]
        if self.editing_id == event_id and self._form_values() != self.form_baseline:
            self.status.SetLabel("Save your event changes before joining its saved meeting link.")
            return
        try:
            current = self.store.get_event(event_id)
            link = current["meeting_link"]
            if not link:
                raise ValueError("This event has no meeting link. Edit it to add one.")
            if not validate_url(link):
                raise ValueError("This event's meeting link is unsupported or invalid. Edit it first.")
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Cannot join event", exc)
            return
        try:
            os.startfile(link)
        except (OSError, RuntimeError):
            self._show_error(
                "Cannot join event",
                ValueError("The meeting could not be opened. Check the registered application."),
            )
            return
        self.status.SetLabel("Requested opening the selected event's meeting.")

    def on_delete(self, _event):
        index = self.agenda.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.events):
            self.status.SetLabel("Select an event to delete.")
            return
        if not self._confirm_discard():
            return
        selected = self.events[index]
        if "_agenda_item" in selected:
            self._prepare_remote(selected["_agenda_item"], delete=True)
            return
        if selected.get("series_id"):
            answer = wx.MessageBox(
                f"Delete all remaining occurrences in the recurring series for "
                f"“{selected['title']}” and their reminders?\n\n"
                "Choose Yes for the entire series, No for this occurrence only, "
                "or Cancel to keep it.",
                "Delete recurring event",
                wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            if answer == wx.CANCEL:
                return
            delete_series = answer == wx.YES
        else:
            answer = wx.MessageBox(
                f"Delete “{selected['title']}” and its local reminders?",
                "Delete calendar event",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            if answer != wx.YES:
                return
            delete_series = False
        try:
            if delete_series:
                self.store.delete_series(selected["id"])
            else:
                self.store.delete_event(selected["id"])
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not delete event", exc)
            return
        if self._navigate(self.view_date):
            self._clear_form()
            self.status.SetLabel("Event deleted.")

    def on_save(self, _event):
        values = self._form_values()
        try:
            event_date = self.date_format.parse(values[1])
            stored_values = (values[0], event_date.isoformat(), *values[2:])
            reminder_minutes = None
            if values[5]:
                if not values[6].isdigit():
                    raise ValueError("Enter a reminder lead time in whole minutes.")
                reminder_minutes = int(values[6])
            if self.editing_id:
                if self.editing_series:
                    scope = wx.MessageBox(
                        "Update every remaining occurrence in this recurring series?\n\n"
                        "Choose Yes for the whole series, No for this occurrence only, "
                        "or Cancel to keep editing.",
                        "Edit recurring event",
                        wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
                    )
                    if scope == wx.CANCEL:
                        return
                    if scope == wx.YES:
                        self.store.edit_series(
                            self.editing_id, *stored_values[:4], reminder_minutes,
                            overnight=values[4],
                            meeting_link=values[10],
                        )
                    else:
                        self.store.edit_event(
                            self.editing_id, *stored_values[:4], reminder_minutes,
                            overnight=values[4],
                            meeting_link=values[10],
                        )
                else:
                    self.store.edit_event(
                        self.editing_id, *stored_values[:4], reminder_minutes,
                        overnight=values[4],
                        meeting_link=values[10],
                    )
            else:
                recurrence = self.recurrence_choice.GetStringSelection()
                frequency = {"Daily": "daily", "Weekly": "weekly"}.get(recurrence)
                interval_text = self.recurrence_interval.GetValue()
                count_text = self.recurrence_count.GetValue()
                if frequency and (not interval_text.isdigit() or not count_text.isdigit()):
                    raise ValueError("Enter whole-number recurrence interval and occurrence count.")
                self.editing_id = self.store.add_event(
                    *stored_values[:4], reminder_minutes,
                    overnight=values[4],
                    meeting_link=values[10],
                    recurrence_frequency=frequency,
                    recurrence_interval=int(interval_text) if frequency else 1,
                    occurrence_count=int(count_text) if frequency else 1,
                )
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not save event", exc)
            return
        self.form_baseline = values
        if self._navigate(event_date):
            self._clear_form()
            self.status.SetLabel("Event saved.")

    def on_backup(self, _event):
        if wx.MessageBox(
            "This calendar backup includes complete private meeting links and passcodes "
            "and is not encrypted. Keep it private. Continue?",
            "Back up local calendar", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        with wx.FileDialog(
            self, "Back up local calendar (separate from meeting library)",
            wildcard="SQLite database (*.sqlite3)|*.sqlite3|All files (*.*)|*.*",
            style=wx.FD_SAVE,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            try:
                self.store.backup_to(dialog.GetPath())
                self.status.SetLabel(
                    "Calendar, reminders, and private links backed up unencrypted; "
                    "meeting library not included."
                )
            except (ValueError, sqlite3.Error, OSError) as exc:
                self._show_error("Could not back up calendar", exc)

    def on_restore(self, _event):
        if not self._confirm_discard():
            return
        with wx.FileDialog(
            self, "Select a local calendar backup",
            wildcard="SQLite database (*.sqlite3)|*.sqlite3|All files (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()
        try:
            self.store.validate_backup(path)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Invalid calendar backup", exc)
            return
        answer = wx.MessageBox(
            "Replace all local calendar events and reminders with this backup? "
            "The meeting library is not affected. This cannot be undone.",
            "Restore local calendar", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        )
        if answer != wx.YES:
            return
        try:
            self.store.restore_from(path)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not restore calendar", exc)
            return
        self._clear_form()
        if self._navigate(self.view_date):
            self.status.SetLabel("Calendar and reminders restored; meeting library unchanged.")

    def on_close_button(self, _event):
        if self._remote_busy:
            self.status.SetLabel("Wait for the remote calendar operation to finish before closing.")
            return
        if self._confirm_discard():
            self._close_session()
            self.EndModal(wx.ID_CANCEL)

    def on_close(self, event):
        if self._remote_busy:
            self.status.SetLabel("Wait for the remote calendar operation to finish before closing.")
            event.Veto()
            return
        if self._confirm_discard():
            self._close_session()
            event.Skip()
        else:
            event.Veto()

    def _submit_remote(self, source, operation, done):
        self._remote_busy = True
        self.edit_button.Enable(False)
        self.delete_button.Enable(False)
        self.status.SetLabel(f"Working with {source}; please wait.")
        future = self._executors[source].submit(operation)
        future.add_done_callback(lambda result: wx.CallAfter(self._remote_done, source, result, done))

    def _remote_done(self, source, future, done):
        if self._closed:
            return
        self._remote_busy = False
        self.edit_button.Enable(True)
        self.delete_button.Enable(True)
        try:
            result = future.result()
        except Exception as exc:
            if source == "iCloud":
                from .icloud_calendar import ICloudError
                from .icloud_agenda import ICloudPasswordRequired

                if isinstance(exc, ICloudPasswordRequired):
                    self._icloud_session = None
                    message = ("iCloud sign-in is required or the account changed. Refresh "
                               "calendars and sign in, then review the event again.")
                else:
                    message = (str(exc) if isinstance(exc, ICloudError) else
                           "The iCloud operation failed or its outcome is uncertain. Check Apple "
                           "Calendar before retrying; refresh and review the event.")
                self._show_error("iCloud calendar", ValueError(message))
                return
            from .google_calendar import (
                GoogleConflict,
                GoogleUnsupportedEvent,
                GoogleWriteUncertain,
            )
            from .outlook import OutlookError

            if isinstance(exc, GoogleConflict) or (
                isinstance(exc, OutlookError) and exc.reason == "conflict"
            ):
                message = "The event changed or was deleted. Refresh and review it again."
            elif isinstance(exc, GoogleWriteUncertain) or (
                isinstance(exc, OutlookError) and exc.reason == "uncertain"
            ):
                message = ("The change may have succeeded. Check the calendar and sent messages "
                           "before trying again. No automatic retry was made.")
            elif isinstance(exc, GoogleUnsupportedEvent):
                message = ("This recurring, cancelled, or special event cannot be changed here. "
                           "Use Google Calendar instead.")
            else:
                message = ("The remote calendar operation failed. Check connection, permissions, "
                           "event support, and any pending Google write before trying again.")
            log_event("google_update" if source == "Google" else "outlook_change",
                      status="failed", reason="unexpected")
            self._show_error("Remote calendar", ValueError(message))
            return
        done(result)

    def _prepare_remote(self, item, *, delete):
        if self._remote_busy:
            self.status.SetLabel("Wait for the current remote calendar operation.")
            return
        if item.source == "iCloud":
            from . import icloud_agenda

            session = self._icloud_session
            self._submit_remote(
                "iCloud", lambda: icloud_agenda.prepare(self.data_dir, item.raw, session),
                lambda snapshot: self._confirm_icloud(item, snapshot, delete=delete),
            )
            return
        if item.source == "Outlook" and wx.MessageBox(
            "Changing an Outlook event requires calendar write permission. "
            "A browser sign-in may open for the connected account. Continue?",
            "Outlook write access", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return

        def prepare():
            if item.source == "Google":
                from .google_agenda import GoogleAgenda

                client = GoogleAgenda.restore(self.data_dir / "google-agenda-account.dat")
                if not client.write_access:
                    raise ValueError("Google was connected read-only.")
                snapshot = client.get_event(item.event_id)
                return client, snapshot
            from .outlook import OutlookClient

            client = OutlookClient(self.data_dir)
            if client.restore() is None:
                raise ValueError("Outlook is not connected.")
            client.authorize_write()
            return client, client.get_event_for_edit(item.event_id)

        self._submit_remote(
            item.source, prepare,
            lambda result: self._confirm_remote(item.source, result, delete=delete),
        )

    def _confirm_icloud(self, item, snapshot, *, delete):
        from . import icloud_agenda

        title = snapshot["title"]
        details = (f"Calendar: {item.raw['calendar_name']}\n"
                   f"{snapshot['start']} to {snapshot['end']} ({snapshot['zone']})\n"
                   f"Repeat: {snapshot['repeat']}; {snapshot['count']} occurrence(s)")
        new_title = None
        if not delete:
            with wx.TextEntryDialog(self, "Enter a new title. Other event details are preserved.",
                                    "Edit iCloud event", value=title) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                new_title = dialog.GetValue().strip()
            if not new_title or new_title == title:
                self.status.SetLabel("Enter a changed, nonempty title.")
                return
        action = "Delete" if delete else "Update"
        preview = "" if delete else f"\nNew title: {new_title}"
        if wx.MessageBox(
            f"{action} this iCloud event in its original calendar?\n\n{title}\n{details}{preview}\n\n"
            "The change applies to the whole series and may affect other calendar clients.",
            f"Confirm iCloud {action.lower()}",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        session = self._icloud_session
        self._submit_remote(
            "iCloud",
            lambda: icloud_agenda.change(self.data_dir, item.raw, snapshot,
                                         title=new_title, delete=delete, session=session),
            lambda _: self._remote_changed(),
        )

    def _confirm_remote(self, source, result, *, delete):
        client, snapshot = result
        if source == "Google":
            try:
                item = google_item(snapshot)
                event_id, etag, title = item.event_id, snapshot["etag"], item.title
                calendar_name = " ".join(client.calendar_name.split()) or "(Unnamed calendar)"
                details = (f"Calendar: {calendar_name}\n"
                           "Google account: the account confirmed in your browser; "
                           "its name is not displayed here.\n"
                           f"{self._moment(item.start)} to {self._moment(item.end)}")
            except (KeyError, ValueError, TypeError):
                self._show_error("Remote calendar", ValueError("The event could not be safely previewed."))
                return
        else:
            title = snapshot.subject
            account = " ".join((client.account.get("username") or "Microsoft account").split())
            details = (f"Account: {account}\nPrimary calendar\n"
                       f"{self.date_format.display_iso(snapshot.start)} to "
                       f"{self.date_format.display_iso(snapshot.end)} UTC")

        if delete:
            if wx.MessageBox(
                f"Delete this {source} event?\n\n{title}\n{details}\n\n"
                "This removes the remote event and may affect guests.",
                "Confirm remote deletion", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) != wx.YES:
                return
        else:
            with RemoteEditDialog(self, source, title, snapshot) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                changes = dialog.changes
            preview = []
            if "title" in changes:
                preview.append(f"New title: {changes['title']}")
            if "start" in changes:
                start = changes["start"]
                end = changes["end"]
                if source == "Google":
                    start = start.get("date", start.get("dateTime"))
                    end = end.get("date", end.get("dateTime"))
                else:
                    start, end = start.isoformat(), end.isoformat()
                start, end = self.date_format.display_iso(start), self.date_format.display_iso(end)
                preview.append(f"New start: {start}\nNew end: {end}")
            if wx.MessageBox(
                f"Update this {source} event?\n\n{title}\n{details}\n" + "\n".join(preview),
                "Confirm remote edit", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
            ) != wx.YES:
                return

        if source == "Google":
            answer = wx.MessageBox(
                "Notify all guests about this change? Choose Yes to notify all, "
                "No to request no notifications, or Cancel to stop. Google may still send "
                "messages even when no notifications are requested.",
                "Google guest notifications",
                wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            )
            if answer == wx.CANCEL:
                return
            send_updates = "all" if answer == wx.YES else "none"

            def change():
                options = dict(calendar_confirmed=True, notifications_confirmed=True,
                               send_updates=send_updates)
                if delete:
                    return client.delete_event(event_id, etag, delete_confirmed=True, **options)
                google_changes = dict(changes)
                if "title" in google_changes:
                    google_changes["summary"] = google_changes.pop("title")
                return client.update_event(event_id, etag, google_changes, **options)
        else:
            if wx.MessageBox(
                "Outlook may send meeting updates or cancellation messages to attendees. "
                "Continue with this change?",
                "Outlook attendee notifications",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) != wx.YES:
                return

            def change():
                if delete:
                    return client.delete_event(snapshot, confirmed_preview=True,
                                               confirmed_cancellation=True)
                return client.update_event(snapshot, subject=changes.get("title"),
                                           start=changes.get("start"), end=changes.get("end"),
                                           confirmed_preview=True, confirmed_invitations=True)

        self._submit_remote(source, change, lambda _: self._remote_changed())

    def _remote_changed(self):
        self.refresh_agenda()
        self.status.SetLabel("Remote event changed. Calendars are refreshing.")


def open_calendar(parent, database_path, meeting=None, initial_source="Local"):
    """Open locally; meeting uses name/url (or title/meeting_link) for an unsaved draft."""
    try:
        if initial_source not in ("Local", "iCloud", "Combined"):
            raise ValueError("Choose Local, iCloud, or Combined.")
        if meeting is not None:
            validate_meeting_link(meeting.get("url", meeting.get("meeting_link", "")))
            if not isinstance(meeting.get("name", meeting.get("title", "")), str):
                raise ValueError("The selected meeting needs a text title.")
        store = CalendarStore(database_path)
    except (ValueError, sqlite3.Error, OSError) as exc:
        wx.MessageBox(str(exc), "Could not open calendar", wx.OK | wx.ICON_ERROR, parent)
        return wx.ID_CANCEL
    try:
        with CalendarDialog(parent, store, meeting=meeting, data_dir=Path(database_path).parent,
                            meeting_database=database_path, initial_source=initial_source) as dialog:
            return dialog.ShowModal()
    finally:
        store.close()
