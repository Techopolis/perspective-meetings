"""User-confirmed iCalendar export for a saved meeting."""

from datetime import timezone

import wx

from .context_help import bind_context_help
from .date_format import for_window
from .diagnostics import log_event
from .ics import calendar_event, write_new_event


class EventExportDialog(wx.Dialog):
    def __init__(self, parent, meeting):
        super().__init__(parent, title="Export Calendar Event",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.meeting = meeting
        self.date_format = for_window(parent)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Enter event times in UTC. The file contains the complete meeting "
                        "link and may contain a passcode. Exporting does not send invitations."
        )
        notice.Wrap(self.FromDIP(550))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        self.inputs = {}
        for key, label, value in (
            ("title", "Event &title:", meeting["name"]),
            ("start", f"&Start in UTC ({self.date_format.label} HH:MM):", ""),
            ("end", f"&End in UTC ({self.date_format.label} HH:MM):", ""),
        ):
            root.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            control = wx.TextCtrl(self, value=value)
            self.inputs[key] = control
            root.Add(control, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((510, 300)))
        self.Bind(wx.EVT_BUTTON, self.on_export, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                self.inputs["title"]: "Enter the event title. This does not rename the saved meeting.",
                self.inputs["start"]: f"Enter the UTC start as {self.date_format.label} HH:MM.",
                self.inputs["end"]: f"Enter the UTC end as {self.date_format.label} HH:MM. "
                                    "The end must be later than the start.",
            },
            "Create an iCalendar event containing the saved meeting link. Choose OK to "
            "preview and confirm before selecting a new file, or Cancel to leave without saving.",
            title="Calendar Export Help",
        )
        self.inputs["title"].SetFocus()

    def on_export(self, _event):
        log_event("ics_export", status="started")
        title = self.inputs["title"].GetValue().strip()
        try:
            start_text, end_text = self.inputs["start"].GetValue(), self.inputs["end"].GetValue()
            start = self.date_format.parse_datetime(start_text).replace(tzinfo=timezone.utc)
            end = self.date_format.parse_datetime(end_text).replace(tzinfo=timezone.utc)
            content = calendar_event(title, self.meeting["url"], start, end)
        except ValueError as exc:
            log_event("ics_export", status="failed", reason="invalid_input")
            wx.MessageBox(str(exc), "Could not export event", wx.OK | wx.ICON_ERROR, self)
            return
        preview = (
            f"Export this event?\n\nTitle: {title}\nStart (UTC): {start_text}\n"
            f"End (UTC): {end_text}\n\nThe file contains the full meeting link, which "
            "may include a passcode. It is not encrypted. No invitations will be sent."
        )
        if wx.MessageBox(preview, "Confirm Calendar Export",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) != wx.YES:
            log_event("ics_export", status="cancelled")
            return
        with wx.FileDialog(
            self, "Save calendar event", wildcard="iCalendar files (*.ics)|*.ics",
            style=wx.FD_SAVE,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                log_event("ics_export", status="cancelled")
                return
            try:
                write_new_event(dialog.GetPath(), content)
            except OSError:
                log_event("ics_export", status="failed", reason="storage")
                wx.MessageBox("Could not create the file. Choose a new, writable filename.",
                              "Could not export event", wx.OK | wx.ICON_ERROR, self)
                return
        log_event("ics_export", status="success")
        wx.MessageBox(
            "Calendar event exported. Importing it in another application is not guaranteed.",
            "Calendar Export", wx.OK | wx.ICON_INFORMATION, self,
        )
        self.EndModal(wx.ID_OK)


def export_meeting_event(parent, meeting):
    with EventExportDialog(parent, meeting) as dialog:
        dialog.ShowModal()
