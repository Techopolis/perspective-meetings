"""Settings for the optional iCloud account."""

import wx

from .context_help import bind_context_help
from .icloud_account import ICloudAccountError, ICloudAccountStore
from .icloud_setup import open_icloud_setup


class ICloudAccountDialog(wx.Dialog):
    def __init__(self, parent, data_dir):
        super().__init__(parent, title="iCloud Account",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = ICloudAccountStore(data_dir)
        try:
            self.saved = self.store.load()
            self.storage_error = ""
        except ICloudAccountError as exc:
            self.saved = None
            self.storage_error = str(exc)
        root = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(
            self, label="Save your Apple Account email and optionally your app-specific password. "
                        "A saved password is protected for this Windows user on this PC. "
                        "Portable copies store it in their data folder."
        )
        note.Wrap(self.FromDIP(480))
        root.Add(note, 0, wx.ALL | wx.EXPAND, 10)
        self.error = None
        if self.storage_error:
            self.error = wx.TextCtrl(self, value=self.storage_error,
                                     style=wx.TE_READONLY | wx.TE_MULTILINE,
                                     size=self.FromDIP((480, 70)))
            root.Add(self.error, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Apple Account &email:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.email = wx.TextCtrl(self, value=self.saved["email"] if self.saved else "")
        root.Add(self.email, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="App-specific &password (optional):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.password = wx.TextCtrl(self, style=wx.TE_PASSWORD)
        root.Add(self.password, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Leave the password blank to keep an existing saved "
                                           "password for the same account."),
                 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.remember = wx.CheckBox(self, label="&Remember the app-specific password")
        self.remember.SetValue(bool(self.saved and self.saved["password"]))
        root.Add(self.remember, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        setup = wx.Button(self, label="How to get an app-specific password...")
        forget = wx.Button(self, label="Remove saved account...")
        row.Add(setup, 0, wx.RIGHT, 8)
        row.Add(forget)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        buttons = wx.StdDialogButtonSizer()
        self.save = wx.Button(self, wx.ID_OK, "Save")
        self.save.SetDefault()
        buttons.AddButton(self.save)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save)
        self.Bind(wx.EVT_BUTTON, self.on_forget, forget)
        self.Bind(wx.EVT_BUTTON, lambda _event: open_icloud_setup(self), setup)
        bind_context_help(self, {
            self.email: "The Apple Account email used to connect to iCloud.",
            self.password: "An app-specific password, not your main Apple Account password.",
            self.remember: "Save the app-specific password using Windows user-bound protection. "
                           "Clear this option to remove a previously saved password.",
        }, "Configure the optional iCloud account. Saving a password is optional.",
            title="iCloud Account Help")
        self._set_storage_enabled(not self.storage_error)
        (forget if self.storage_error else self.email).SetFocus()

    def _set_storage_enabled(self, enabled):
        for control in (self.email, self.password, self.remember, self.save):
            control.Enable(enabled)

    def on_save(self, _event):
        email = self.email.GetValue().strip()
        password = self.password.GetValue()
        if self.remember.GetValue():
            if not password and self.saved and email == self.saved["email"]:
                password = self.saved["password"]
            if not password:
                wx.MessageBox("Enter an app-specific password to remember it.",
                              "iCloud Account", wx.OK | wx.ICON_ERROR, self)
                self.password.SetFocus()
                return
        else:
            password = ""
        try:
            self.store.save(email, password)
        except ICloudAccountError as exc:
            wx.MessageBox(str(exc), "iCloud Account", wx.OK | wx.ICON_ERROR, self)
            return
        finally:
            self.password.Clear()
            password = ""
        self.EndModal(wx.ID_OK)

    def on_forget(self, _event):
        if wx.MessageBox("Remove the saved iCloud account from this computer?",
                         "Remove iCloud Account",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        try:
            self.store.clear()
        except ICloudAccountError as exc:
            wx.MessageBox(str(exc), "iCloud Account", wx.OK | wx.ICON_ERROR, self)
            return
        self.saved = None
        self.storage_error = ""
        self._set_storage_enabled(True)
        if self.error is not None:
            self.error.SetValue("Saved account removed. Enter account details.")
        self.email.Clear()
        self.password.Clear()
        self.remember.SetValue(False)
        self.email.SetFocus()


def open_icloud_account_settings(parent, data_dir):
    with ICloudAccountDialog(parent, data_dir) as dialog:
        dialog.ShowModal()
