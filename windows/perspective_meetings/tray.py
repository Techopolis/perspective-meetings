"""Optional native notification-area menu."""

import wx
import wx.adv

from .icons import icon_bundle


class AppTray(wx.adv.TaskBarIcon):
    def __init__(self, frame):
        icon = icon_bundle().GetIcon(wx.Size(16, 16))
        super().__init__()
        self.frame = frame
        if not icon.IsOk() or not self.SetIcon(icon, "Perspective Meetings"):
            self.Destroy()
            raise OSError("The Windows notification-area icon could not be created.")
        self.Bind(wx.adv.EVT_TASKBAR_LEFT_DCLICK, self.on_open)

    def on_open(self, _event):
        self.frame.restore_from_tray()

    def CreatePopupMenu(self):
        menu = wx.Menu()
        for label, action in (
            ("&Open Perspective Meetings", self.frame.restore_from_tray),
            ("Upcoming &Reminders", self.frame.reminders_from_tray),
            ("Open Local &Calendar", self.frame.open_calendar_from_tray),
            ("&Preferences", self.frame.preferences_from_tray),
            ("E&xit", self.frame.exit_app),
        ):
            item = menu.Append(wx.ID_ANY, label)
            menu.Bind(wx.EVT_MENU, lambda _event, callback=action: callback(), item)
        return menu
