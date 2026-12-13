"""Preparation guidance for the experimental iCloud calendar connection."""

import wx

from .context_help import bind_context_help

APPLE_ACCOUNT_URL = "https://account.apple.com/"
SETUP_GUIDANCE = (
    "iCloud calendar integration is experimental and has not been verified with "
    "a live iCloud account. Back up important calendar data before trying it.\n\n"
    "Your Apple Account must have two-factor authentication enabled. Open Apple "
    "Account, sign in with Apple, then choose Sign-In and Security and "
    "App-Specific Passwords. Generate a password for Perspective Meetings.\n\n"
    "Use only the app-specific password with Perspective, not your main Apple "
    "Account password. Treat it as private. You can revoke it in Apple Account."
)


class ICloudSetupDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="Prepare iCloud Calendar",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        self.instructions = wx.TextCtrl(
            self, value=SETUP_GUIDANCE, name="iCloud setup instructions",
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
            size=self.FromDIP((600, 230)),
        )
        root.Add(self.instructions, 1, wx.EXPAND | wx.ALL, 10)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.apple_button = wx.Button(self, label="Open &Apple Account in Browser")
        self.close_button = wx.Button(self, wx.ID_CANCEL, label="&Close")
        actions.Add(self.apple_button, 0, wx.RIGHT, 8)
        actions.Add(self.close_button)
        root.Add(actions, 0, wx.ALIGN_RIGHT | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((450, 300)))
        self.Bind(wx.EVT_BUTTON, self.on_open_account, self.apple_button)
        bind_context_help(
            self,
            {
                self.instructions: "Read the iCloud setup instructions. They do not connect "
                                   "your account or create a password.",
                self.apple_button: "Open the official Apple Account website in your browser. "
                                   "Sign in and manage passwords on Apple's website.",
                self.close_button: "Close these instructions without connecting or changing anything.",
            },
            "iCloud calendar integration is experimental and requires live-account testing. "
            "No credentials are entered or saved in this window.",
            title="iCloud Setup Help",
        )
        self.instructions.SetFocus()

    def on_open_account(self, _event):
        if not wx.LaunchDefaultBrowser(APPLE_ACCOUNT_URL):
            wx.MessageBox(
                "Could not open your browser. Visit https://account.apple.com/ directly.",
                "Could not open Apple Account", wx.OK | wx.ICON_ERROR, self,
            )


def open_icloud_setup(parent):
    with ICloudSetupDialog(parent) as dialog:
        dialog.ShowModal()
