"""Optional, explicitly connected iCloud calendar session."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import wx
import wx.lib.scrolledpanel

from . import icloud_calendar as cloud
from .context_help import bind_context_help
from .date_format import for_window
from .icloud_setup import APPLE_ACCOUNT_URL


class ICloudDialog(wx.Dialog):
    def __init__(self, parent, meeting=None, account=None):
        super().__init__(parent, title="iCloud Calendar",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="icloud")
        self.future = self.callback = None
        self._previous_focus = self._focus_after = None
        self.client = self.principal = self.calendar = None
        self.calendars = []
        self.events = []
        self.loaded_event = None
        self.loaded_version = None
        self.loaded_details = None
        self.participants = []
        self.timer = wx.Timer(self)
        self.panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        description = wx.StaticText(
            self.panel, label="Experimental: live iCloud calendar operations are not yet fully verified. "
                        "Back up important calendar data before trying this. Changes are made directly on iCloud, not "
                        "in your local calendar. Account storage is configured in Preferences. "
                        "Use an app-specific password, never your main Apple Account password."
        )
        description.Wrap(self.FromDIP(700))
        root.Add(description, 0, wx.ALL | wx.EXPAND, 10)
        self.account_button = wx.Button(self.panel, label="Open &Apple Account in Browser")
        root.Add(self.account_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.inputs = {}
        self._text(root, "email", "Apple Account &email:", account["email"] if account else "")
        self._text(root, "password", "App-specific &password:",
                   account["password"] if account else "", style=wx.TE_PASSWORD)
        self.connect_button = wx.Button(self.panel, label="&Connect")
        root.Add(self.connect_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self._text(root, "calendar_name", "New calendar &name:", "Perspective Meetings")
        self.create_calendar_button = wx.Button(self.panel, label="Create iCloud calendar...")
        root.Add(self.create_calendar_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self.panel, label="&iCloud calendar:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar_choice = wx.Choice(self.panel)
        root.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 8)
        self.refresh_button = wx.Button(self.panel, label="&Refresh events")
        root.Add(self.refresh_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self.panel, label="&Events and series:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.event_list = wx.ListBox(self.panel, size=self.FromDIP((650, 120)))
        root.Add(self.event_list, 1, wx.ALL | wx.EXPAND, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.load_button = wx.Button(self.panel, label="Load selected for editing")
        self.delete_button = wx.Button(self.panel, label="Delete loaded event...")
        row.Add(self.load_button, 0, wx.RIGHT, 8)
        row.Add(self.delete_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self._text(root, "title", "Event &title:")
        self._text(root, "start", f"&Start ({self.date_format.label} HH:MM):")
        self._text(root, "end", f"&End ({self.date_format.label} HH:MM):")
        self._text(root, "zone", "IANA time &zone (for example America/Denver):", "UTC")
        root.Add(wx.StaticText(self.panel, label="&Repeat:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.repeat = wx.Choice(self.panel, choices=["None", "Daily", "Weekly"])
        self.repeat.SetSelection(0)
        root.Add(self.repeat, 0, wx.ALL, 8)
        self._text(root, "interval", "Repeat every (days or weeks):", "1")
        self._text(root, "count", "Number of occurrences:", "1")
        self._text(root, "meeting_url", "Meeting link for a new event (optional):",
                   meeting.get("url", "") if meeting else "")
        if meeting:
            self.inputs["title"].SetValue(meeting.get("name", ""))
        self.select_contacts_button = wx.Button(self.panel, label="Select contacts for a new event...")
        self.clear_contacts_button = wx.Button(self.panel, label="Clear selected contacts")
        for button in (self.select_contacts_button, self.clear_contacts_button):
            root.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self.panel, label="Selected contacts for a new event:"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.participants_list = wx.ListBox(self.panel, size=self.FromDIP((650, 90)))
        root.Add(self.participants_list, 0, wx.ALL | wx.EXPAND, 8)
        self.invite_check = wx.CheckBox(
            self.panel, label="Send invitations when creating a new event "
                              "(separate confirmation required)"
        )
        root.Add(self.invite_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.add_button = wx.Button(self.panel, label="Create event...")
        self.save_button = wx.Button(self.panel, label="Save loaded event...")
        row.Add(self.add_button, 0, wx.RIGHT, 8)
        row.Add(self.save_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self.panel, label="Status:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.status = wx.TextCtrl(self.panel, value="Not connected.",
                                  style=wx.TE_READONLY | wx.TE_MULTILINE,
                                  size=self.FromDIP((-1, 60)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)
        self.close_button = wx.Button(self.panel, wx.ID_CANCEL, label="Close")
        root.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 10)
        self.panel.SetSizer(root)
        self.panel.SetupScrolling()
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(self.panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetSize(self.FromDIP((760, 850)))
        self.SetMinSize(self.FromDIP((650, 650)))
        self.Bind(wx.EVT_TIMER, self._finish, self.timer)
        for control, handler in (
            (self.account_button, self.on_account), (self.connect_button, self.on_connect),
            (self.create_calendar_button, self.on_create_calendar),
            (self.refresh_button, self.on_refresh), (self.load_button, self.on_load),
            (self.add_button, self.on_add), (self.save_button, self.on_save),
            (self.delete_button, self.on_delete), (self.close_button, self.on_close),
            (self.select_contacts_button, self.on_select_contacts),
            (self.clear_contacts_button, self.on_clear_contacts),
        ):
            self.Bind(wx.EVT_BUTTON, handler, control)
        self.Bind(wx.EVT_CHOICE, self.on_calendar, self.calendar_choice)
        self.Bind(wx.EVT_LISTBOX, self.on_event_selection, self.event_list)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        topics = {
            self.account_button: "Open Apple Account to generate an app-specific password.",
            self.connect_button: "Connect explicitly using the email and app-specific password. "
                                 "Account storage is configured in Preferences.",
            self.create_calendar_button: "Create a new named calendar on iCloud after confirmation.",
            self.calendar_choice: "Select the iCloud calendar to use. It is separate from local events.",
            self.refresh_button: "Read events and series from the selected iCloud calendar.",
            self.event_list: "Select an event or series, then load it to review or edit.",
            self.load_button: "Load the selected event and its server version for review.",
            self.delete_button: "Confirm deletion of the loaded event or entire series. "
                                "A newer server version is not overwritten.",
            self.repeat: "Choose no recurrence, daily or weekly. The occurrence count includes the first.",
            self.add_button: "Preview and confirm a new event before sending it to iCloud.",
            self.save_button: "Preview and confirm changes to the loaded event or series. "
                              "Conflicting server changes prevent the update.",
            self.close_button: "Close this session. Saved account settings are unchanged.",
            self.status: "Read the current iCloud operation status or error.",
            self.select_contacts_button: "Choose iCloud contact email addresses for a new event. "
                                         "Selection does not send invitations.",
            self.clear_contacts_button: "Remove selected contacts from the new event draft.",
            self.participants_list: "Contact names and email addresses selected for a new event.",
            self.invite_check: "Optional. Ask iCloud to send invitations only after a separate "
                               "confirmation. Otherwise selected contacts are saved as plain "
                               "text in the event description without invitations.",
        }
        for name, control in self.inputs.items():
            topics[control] = {
                "email": "Enter your Apple Account email address.",
                "password": "Enter your app-specific password, not your main Apple Account password.",
                "calendar_name": "Name a new dedicated iCloud calendar before creating it.",
                "title": "Enter an event title.",
                "start": f"Enter the starting local date and time as {self.date_format.label} HH:MM.",
                "end": f"Enter the ending local date and time as {self.date_format.label} HH:MM.",
                "zone": "Enter the event's IANA time zone, such as America/Denver or UTC.",
                "interval": "Enter a repeat interval from 1 to 30 days or weeks.",
                "count": "Enter the total number of occurrences, from 2 to 366 for a recurring event.",
                "meeting_url": "Optional meeting link for a new event. It may contain a password "
                               "and will be shared with invitees. Existing event links are not changed.",
            }[name]
        bind_context_help(self, topics, "Manage an optional iCloud calendar directly. "
                          "The local calendar is not uploaded or synchronized.",
                          title="iCloud Calendar Help")
        self._enable()

    def _text(self, root, key, label, value="", style=0):
        root.Add(wx.StaticText(self.panel, label=label), 0, wx.LEFT | wx.RIGHT, 10)
        control = wx.TextCtrl(self.panel, value=value, style=style)
        self.inputs[key] = control
        root.Add(control, 0, wx.ALL | wx.EXPAND, 6)

    def _enable(self):
        idle = self.future is None
        for control in (self.account_button, self.connect_button, self.calendar_choice,
                        self.refresh_button, self.create_calendar_button, self.event_list,
                        self.load_button, self.delete_button, self.add_button, self.save_button,
                        self.repeat,
                        self.select_contacts_button, self.clear_contacts_button,
                        self.participants_list, self.invite_check, *self.inputs.values()):
            control.Enable(idle)
        self.connect_button.Enable(idle and self.client is None)
        self.calendar_choice.Enable(idle and bool(self.calendars))
        self.create_calendar_button.Enable(idle and self.principal is not None)
        for control in (self.refresh_button, self.event_list, self.add_button):
            control.Enable(idle and self.calendar is not None)
        self.load_button.Enable(idle and self.calendar is not None
                                and self.event_list.GetSelection() != wx.NOT_FOUND)
        for control in (self.save_button, self.delete_button):
            control.Enable(idle and self.loaded_event is not None)
        self.select_contacts_button.Enable(idle and self.client is not None)
        self.clear_contacts_button.Enable(idle and bool(self.participants))
        self.invite_check.Enable(idle and bool(self.participants))

    def _start(self, function, callback):
        self._previous_focus = wx.Window.FindFocus()
        self._focus_after = None
        self.future = self.executor.submit(function)
        self.callback = callback
        self.status.SetValue("Working with iCloud. Please wait.")
        if self._previous_focus is not None and self.IsDescendant(self._previous_focus):
            self.status.SetFocus()
        self._enable()
        self.timer.Start(100)

    def _finish(self, _event):
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, callback = self.future, self.callback
        self.future = self.callback = None
        failed = True
        try:
            result = future.result()
        except cloud.ICloudConflict as exc:
            self._show_conflict(exc)
        except cloud.ICloudError as exc:
            self.loaded_event = self.loaded_version = self.loaded_details = None
            self.status.SetValue(str(exc))
        except Exception:
            self.loaded_event = self.loaded_version = self.loaded_details = None
            self.status.SetValue(
                "iCloud operation failed or its outcome is uncertain. Check Apple Calendar "
                "before retrying a change, then refresh and reload the event."
            )
        else:
            callback(result)
            failed = False
        self._enable()
        self.Layout()
        if not failed and wx.Window.FindFocus() == self.status:
            target = self._focus_after or self._previous_focus
            if target is not None and target.IsEnabled():
                target.SetFocus()
        self._previous_focus = self._focus_after = None

    def _show_conflict(self, error):
        if error.current is None:
            self.loaded_event = self.loaded_version = self.loaded_details = None
            self.status.SetValue(str(error) + " Refresh the calendar.")
            return
        current = error.current
        draft = {key: self.inputs[key].GetValue()
                 for key in ("title", "start", "end", "zone", "interval", "count")}
        draft["repeat"] = self.repeat.GetStringSelection()
        def describe(values):
            return (f"{values['title']}\n{values['start']} to {values['end']} "
                    f"({values['zone']})\n{values['repeat']}; every {values['interval']}, "
                    f"{values['count']} occurrences")
        choice = wx.MessageBox(
            "The iCloud event changed. Nothing was saved or deleted.\n\n"
            f"Current iCloud version:\n{describe(self._display_details(current))}\n\n"
            f"Your draft:\n{describe(draft)}\n\n"
            "Choose Yes to keep your draft, or No to load the iCloud version. "
            "Saving or deleting still requires a separate confirmation.",
            "Review iCloud Conflict", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        )
        self.loaded_version = current["version"]
        self.loaded_details = current
        if choice == wx.NO:
            self._fill(current)
        self.status.SetValue("Conflict reviewed. No change was sent.")

    def on_account(self, _event):
        if not wx.LaunchDefaultBrowser(APPLE_ACCOUNT_URL):
            self.status.SetValue("Could not open a browser. Visit https://account.apple.com/ directly.")

    def on_connect(self, _event):
        email = self.inputs["email"].GetValue()
        password = self.inputs["password"].GetValue()
        self.inputs["password"].Clear()
        self._start(lambda: cloud.connect(email, password), self._connected)

    def _connected(self, result):
        self.client, self.principal, self.calendars = result
        self._calendars_changed()
        self.status.SetValue("Connected. Choose an iCloud calendar or create a new one.")
        self._focus_after = self.calendar_choice if self.calendars else self.create_calendar_button

    def _calendars_changed(self):
        self.calendar_choice.Set([str(cal.name or "(Unnamed calendar)") for cal in self.calendars])
        self.calendar = None
        self.event_list.Clear()
        self.events = []
        self.loaded_event = self.loaded_version = self.loaded_details = None

    def on_create_calendar(self, _event):
        name = self.inputs["calendar_name"].GetValue().strip()
        if not name:
            self.status.SetValue("Enter a calendar name.")
            self.inputs["calendar_name"].SetFocus()
            return
        if wx.MessageBox(f"Create the iCloud calendar “{name}”?", "Create Calendar",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        def create():
            cloud.create_calendar(self.principal, name)
            return self.principal.calendars()
        self._start(create, self._created_calendar)

    def _created_calendar(self, calendars):
        self.calendars = calendars
        self._calendars_changed()
        self.status.SetValue("Calendar created. Choose it from the calendar list.")
        self._focus_after = self.calendar_choice

    def on_calendar(self, _event):
        selected = self.calendar_choice.GetSelection()
        self.calendar = self.calendars[selected] if selected != wx.NOT_FOUND else None
        self.event_list.Clear()
        self.events = []
        self.loaded_event = self.loaded_version = self.loaded_details = None
        if self.calendar is not None:
            self.status.SetValue("Calendar selected. Choose Refresh events to browse its events.")
        else:
            self.status.SetValue("Choose an iCloud calendar.")
        self._enable()

    def on_refresh(self, _event):
        self.loaded_event = self.loaded_version = self.loaded_details = None
        def fetch():
            events = cloud.list_events(self.calendar)
            labels = []
            for event in events:
                try:
                    component = event.component
                    start, end = component.decoded("dtstart"), component.decoded("dtend")
                    def display(value):
                        if isinstance(value, datetime):
                            return self.date_format.format_datetime(value)
                        return self.date_format.format(value)
                    labels.append(f"{display(start)} to {display(end)} — "
                                  f"{component.get('summary', '(Untitled)')}")
                except (ValueError, KeyError, TypeError, AttributeError):
                    labels.append("Unsupported event; open in Apple Calendar")
            return events, labels
        self._start(fetch, self._refreshed)

    def _refreshed(self, result):
        self.events, labels = result
        self.event_list.Set(labels)
        self.loaded_event = self.loaded_version = self.loaded_details = None
        self.status.SetValue(f"Loaded {len(labels)} events and series.")
        self._focus_after = self.event_list if labels else self.status

    def on_event_selection(self, _event):
        self.loaded_event = self.loaded_version = self.loaded_details = None
        self._enable()

    def on_load(self, _event):
        index = self.event_list.GetSelection()
        if index == wx.NOT_FOUND:
            self.status.SetValue("Select an event first.")
            return
        event = self.events[index]
        self._start(lambda: cloud.load_event(event),
                    lambda details: self._loaded(event, details))

    def _loaded(self, event, details):
        self.loaded_event, self.loaded_version = event, details["version"]
        self.loaded_details = details
        self._fill(details)
        self.status.SetValue("Event loaded. Changes apply to the entire series.")
        self._focus_after = self.inputs["title"]

    def _fill(self, details):
        details = self._display_details(details)
        for key in ("title", "start", "end", "zone", "interval", "count"):
            self.inputs[key].SetValue(details[key])
        self.repeat.SetStringSelection(details["repeat"])

    def _display_details(self, details):
        result = dict(details)
        for key in ("start", "end"):
            result[key] = self.date_format.format_datetime(
                datetime.strptime(details[key], "%Y-%m-%d %H:%M"), timespec="minutes"
            )
        return result

    def _input_time(self, key):
        return self.date_format.parse_datetime(self.inputs[key].GetValue()).isoformat(" ", timespec="minutes")

    def _ical(self):
        values = {key: control.GetValue() for key, control in self.inputs.items()}
        values["start"], values["end"] = self._input_time("start"), self._input_time("end")
        return cloud.create_ical(values["title"], values["start"], values["end"], values["zone"],
                                 self.repeat.GetStringSelection(), values["interval"], values["count"])

    def _confirm(self, action, *, new_event=False):
        title = self.inputs["title"].GetValue()
        details = (f"{action} this entire event or series on iCloud?\n\nTitle: {title}\n"
                   f"Start: {self.inputs['start'].GetValue()}\nEnd: {self.inputs['end'].GetValue()}\n"
                   f"Time zone: {self.inputs['zone'].GetValue()}\n"
                   f"Repeat: {self.repeat.GetStringSelection()}, every "
                   f"{self.inputs['interval'].GetValue()}, for {self.inputs['count'].GetValue()} occurrences")
        if new_event:
            people = "\n".join(f"{name} <{email}>" for name, email in self.participants) or "None"
            disposition = ("iCloud may send invitations" if self.invite_check.GetValue()
                           else "No invitations; selected contacts are stored as event description text")
            details += (f"\nMeeting link: {self.inputs['meeting_url'].GetValue() or 'None'}"
                        f"\nContacts:\n{people}\n{disposition}.")
        return wx.MessageBox(details, "Confirm iCloud Change",
                             wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES

    def on_add(self, _event):
        participants = tuple(self.participants)
        meeting_url = self.inputs["meeting_url"].GetValue().strip()
        send = self.invite_check.GetValue()
        try:
            values = (self.inputs["title"].GetValue(), self._input_time("start"),
                      self._input_time("end"), self.inputs["zone"].GetValue(),
                      self.repeat.GetStringSelection(), self.inputs["interval"].GetValue(),
                      self.inputs["count"].GetValue())
            cloud.create_ical(*values, participants=participants, meeting_url=meeting_url)
        except (ValueError, cloud.ICloudError) as exc:
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            return
        if not self._confirm("Create", new_event=True):
            return
        if send and wx.MessageBox(
            "Ask iCloud to send invitations to the selected contacts? The event details and "
            "meeting link, which may contain a password, will be shared. iCloud controls "
            "delivery. This cannot be undone by closing this window.",
            "Confirm Sending Invitations", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        self._start(lambda: cloud.create_meeting_event(
            self.calendar, self.principal, values, participants, meeting_url,
            send_invitations=send, confirmed_invitations=send,
        ), lambda result: self._added(result, send))

    def on_select_contacts(self, _event):
        from .icloud_contacts_ui import open_contacts

        selected = open_contacts(self, self.client, picker=True)
        if selected:
            self.participants = list(selected)
            self.participants_list.Set([f"{name} <{email}>" for name, email in selected])
        self._enable()

    def on_clear_contacts(self, _event):
        self.participants = []
        self.participants_list.Clear()
        self.invite_check.SetValue(False)
        self._enable()

    def on_save(self, _event):
        try:
            ical = self._ical()
        except (ValueError, cloud.ICloudError) as exc:
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            return
        if self._confirm("Save changes to"):
            self._start(lambda: cloud.update_event(self.loaded_event, self.loaded_version, ical),
                        self._changed)

    def on_delete(self, _event):
        detail = self._display_details(self.loaded_details)
        notice = (f"Delete this entire event or series from iCloud?\n\n"
                  f"Title: {detail['title']}\nStart: {detail['start']}\nEnd: {detail['end']}\n"
                  f"Time zone: {detail['zone']}\nRepeat: {detail['repeat']}")
        if wx.MessageBox(notice, "Confirm iCloud Deletion",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            self._start(lambda: cloud.delete_event(self.loaded_event, self.loaded_version),
                        self._changed)

    def _changed(self, _result):
        self.loaded_event = self.loaded_version = self.loaded_details = None
        self.status.SetValue("Change completed. Refresh events to view the current calendar.")

    def _added(self, result, sent):
        self._changed(result)
        self.on_clear_contacts(None)
        if sent:
            self.status.SetValue("Event created. iCloud controls invitation delivery; "
                                 "check Apple Calendar.")

    def on_close(self, event):
        if self.future is not None:
            self.status.SetValue("Wait for the current iCloud operation to finish.")
            self.status.SetFocus()
            if isinstance(event, wx.CloseEvent):
                event.Veto()
            return
        self.timer.Stop()
        if self.client is not None:
            self.client.close()
        self.executor.shutdown(wait=False)
        self.EndModal(wx.ID_CANCEL)


def open_icloud(parent, meeting=None):
    from .icloud_account import account_for_window

    account = account_for_window(parent)
    with ICloudDialog(parent, meeting=meeting, account=account) as dialog:
        dialog.ShowModal()
