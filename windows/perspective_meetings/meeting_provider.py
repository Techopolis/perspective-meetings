"""Offline, conservative classification of meeting links."""

import re
from urllib.parse import urlsplit


_HOSTS = {
    "Zoom": ("zoom.us", "zoom.com"),
    "Microsoft Teams": ("teams.microsoft.com", "teams.live.com", "teams.microsoft.us",
                        "teams.cloud.microsoft"),
    "Google Meet": ("meet.google.com",),
    "Webex": ("webex.com",),
    "FaceTime": ("facetime.apple.com",),
    "GoTo Meeting": ("gotomeeting.com", "meet.goto.com"),
    "Jitsi Meet": ("meet.jit.si",),
    "BlueJeans": ("bluejeans.com",),
}
_HOST_SCHEMES = {"http", "https", "zoommtg", "zoomus", "msteams", "webex", "wbx"}
_PROVIDER_SCHEMES = {
    "zoommtg": "Zoom",
    "zoomus": "Zoom",
    "msteams": "Microsoft Teams",
    "webex": "Webex",
    "wbx": "Webex",
}
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def detect_meeting_provider(url):
    """Return a provider display name or ``Other`` without changing the link.

    HTTP(S) links match known hostnames and their subdomains. Provider-specific
    schemes also require a matching hostname, except FaceTime's destination
    schemes, which need a host or path as in the library's URL validation.
    Self-hosted services remain Other. BlueJeans identifies legacy links only;
    classification does not verify service availability or meeting validity.
    """
    if not isinstance(url, str):
        return "Other"
    text = url.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        return "Other"
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        host, _port = parts.hostname, parts.port
    except ValueError:
        return "Other"

    if host and any(char.isspace() for char in host):
        return "Other"
    if scheme in {"facetime", "facetime-audio"}:
        return "FaceTime" if host or parts.path else "Other"
    if scheme not in _HOST_SCHEMES or not host:
        return "Other"

    # A single final dot is a DNS root marker, not another hostname label.
    host = host.removesuffix(".")
    if len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
        return "Other"
    for provider, domains in _HOSTS.items():
        if scheme in _PROVIDER_SCHEMES and _PROVIDER_SCHEMES[scheme] != provider:
            continue
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return provider
    return "Other"
