"""Optional Windows-protected iCloud account information."""

from pathlib import Path

from .google_auth import GoogleAuthError, WindowsTokenCache


class ICloudAccountError(ValueError):
    """A safe account-storage error for display."""


class ICloudAccountStore:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "icloud-account.dpapi"
        self.cache = WindowsTokenCache(self.path)

    def load(self):
        try:
            data = self.cache.load()
        except (GoogleAuthError, OSError):
            raise ICloudAccountError(
                "Could not open the saved iCloud account. Windows-protected credentials "
                "are available only to the Windows user and PC that saved them. "
                "Remove the saved account in Preferences and enter it again."
            ) from None
        if data is None:
            return None
        if (set(data) != {"email", "password"}
                or not isinstance(data["email"], str) or not data["email"].strip()
                or not isinstance(data["password"], str)):
            raise ICloudAccountError("The saved iCloud account is invalid. It was not changed.")
        return data

    def save(self, email, password=""):
        if not isinstance(email, str) or not email.strip() or not isinstance(password, str):
            raise ICloudAccountError("Enter an Apple Account email address.")
        try:
            self.cache.save({"email": email.strip(), "password": password})
        except (GoogleAuthError, OSError):
            raise ICloudAccountError("Could not save the iCloud account securely.") from None

    def clear(self):
        try:
            self.cache.clear()
        except OSError:
            raise ICloudAccountError("Could not remove the saved iCloud account.") from None


def account_for_window(parent):
    database_path = getattr(parent, "database_path", None)
    if database_path is None:
        return None
    return ICloudAccountStore(Path(database_path).parent).load()
