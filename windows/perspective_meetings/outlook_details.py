"""Bounded, opt-in Graph event details for the Outlook synchronization backend.

The client must be exclusively owned by the caller while reading. No network
access occurs on import or construction. Expanded relationships are required
in full; unsupported or incomplete responses never become an empty baseline.
"""

import base64
import binascii
import json

from .outlook import (
    MAX_PAGE_BYTES,
    EventSnapshot,
    OutlookClient,
    OutlookError,
    _private_network,
)
from .outlook_sync import OutlookSync, RemoteDetails

_RELATIONSHIPS = (
    "attachments", "extensions", "singleValueExtendedProperties", "multiValueExtendedProperties",
)
_REQUIRED = OutlookSync._DETAIL_FIELDS | {
    "id", "@odata.etag", "subject", "start", "end", "hasAttachments",
    "changeKey", "createdDateTime", "lastModifiedDateTime", "iCalUId", "importance",
    "isDraft", "responseStatus", "seriesMasterId", "webLink",
    "singleValueExtendedProperties", "multiValueExtendedProperties",
}
_VOLATILE = frozenset({
    "id", "@odata.etag", "@odata.context", "subject", "start", "end",
    "changeKey", "lastModifiedDateTime",
})
_MAX_ITEMS = 1000


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ValueError


def _reject_pagination(value):
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, item in current.items():
                if key.lower().endswith(("@odata.nextlink", "@odata.deltalink")):
                    raise ValueError
                stack.append(item)
        elif isinstance(current, list):
            stack.extend(current)


def _collection(event, name):
    items = event[name]
    if not isinstance(items, list) or len(items) > _MAX_ITEMS:
        raise ValueError
    count = event.get(name + "@odata.count")
    if count is not None and (type(count) is not int or count != len(items)):
        raise ValueError
    ids = set()
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or not item["id"] or item["id"] in ids):
            raise ValueError
        ids.add(item["id"])
    return sorted(items, key=lambda item: item["id"])


def _validate_attachment(item):
    # Item and reference attachments cannot be completely expanded/versioned
    # here, including nested items or externally hosted references.
    if item.get("@odata.type") != "#microsoft.graph.fileAttachment":
        raise ValueError
    if (not isinstance(item.get("name"), str)
            or not isinstance(item.get("contentType"), str)
            or not isinstance(item.get("lastModifiedDateTime"), str)
            or type(item.get("size")) is not int or item["size"] < 0
            or type(item.get("isInline")) is not bool
            or not isinstance(item.get("contentBytes"), str)):
        raise ValueError
    try:
        data = base64.b64decode(item["contentBytes"], validate=True)
    except (ValueError, binascii.Error):
        raise ValueError from None
    if len(data) != item["size"]:
        raise ValueError


class OutlookDetailsReader:
    """Read complete details using an already authorized OutlookClient.

    ``read((home_account_id, client_id), event_id)`` returns RemoteDetails.
    All Graph reads are bounded, non-redirecting and version-checked. Explicit
    pull setup, preview and confirmation remain the caller's responsibility.
    """

    def __init__(self, client):
        self.client = client

    def _account(self, expected, app):
        account = getattr(self.client, "account", None)
        actual = (
            account.get("home_account_id") if isinstance(account, dict) else None,
            getattr(self.client, "client_id", None),
        )
        if (not isinstance(expected, tuple) or len(expected) != 2
                or any(not isinstance(item, str) or not item for item in expected)
                or actual != expected or app is None or self.client.app is not app
                or self.client.write_authorized is not True):
            raise ValueError

    def _fetch(self, url, token):
        response = self.client.http.get(
            url, headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                          "Prefer": 'outlook.timezone="UTC"'},
            params={"$expand": ",".join(_RELATIONSHIPS)},
            timeout=15, allow_redirects=False, stream=True,
        )
        try:
            if response.status_code != 200:
                raise ValueError
            chunks, size = [], 0
            for chunk in response.iter_content(chunk_size=65536):
                size += len(chunk)
                if size > MAX_PAGE_BYTES:
                    raise ValueError
                chunks.append(chunk)
            return json.loads(b"".join(chunks), object_pairs_hook=_unique_pairs,
                              parse_constant=_invalid_constant)
        finally:
            response.close()

    @staticmethod
    def _normalize(event, event_id, before):
        if (not isinstance(event, dict) or not _REQUIRED <= event.keys()
                or event["id"] != event_id or event["@odata.etag"] != before.etag
                or event["subject"] != before.subject
                or event["start"] != {"dateTime": before.start, "timeZone": "UTC"}
                or event["end"] != {"dateTime": before.end, "timeZone": "UTC"}
                or not isinstance(event["changeKey"], str) or not event["changeKey"]
                or type(event["hasAttachments"]) is not bool
                or event["type"] != "singleInstance" or event["recurrence"] is not None
                or event["isOrganizer"] is not True or event["isCancelled"] is not False
                or event["isAllDay"] is not False or event["isOnlineMeeting"] is not False
                or before.is_online_meeting is not False or before.attendee_count != 0
                or event["attendees"] != []
                or event["originalStartTimeZone"] != "UTC" or event["originalEndTimeZone"] != "UTC"
                or before.original_start_timezone != "UTC" or before.original_end_timezone != "UTC"
                or not isinstance(event["body"], dict)
                or event["body"].get("contentType") not in ("text", "html")
                or not isinstance(event["body"].get("content"), str)
                or not isinstance(event["bodyPreview"], str)
                or not isinstance(event["location"], dict)
                or not isinstance(event["locations"], list)
                or not all(isinstance(item, dict) for item in event["locations"])
                or not isinstance(event["categories"], list)
                or not all(isinstance(item, str) for item in event["categories"])
                or event["sensitivity"] not in ("normal", "personal", "private", "confidential")
                or event["showAs"] not in
                ("free", "tentative", "busy", "oof", "workingElsewhere", "unknown")
                or type(event["isReminderOn"]) is not bool
                or type(event["reminderMinutesBeforeStart"]) is not int
                or event["reminderMinutesBeforeStart"] < 0
                or type(event["responseRequested"]) is not bool
                or type(event["allowNewTimeProposals"]) is not bool
                or type(event["hideAttendees"]) is not bool
                or not isinstance(event["onlineMeetingProvider"], str)
                or not isinstance(event["organizer"], dict)
                or not isinstance(event["createdDateTime"], str)
                or not isinstance(event["lastModifiedDateTime"], str)
                or not isinstance(event["iCalUId"], str)
                or event["importance"] not in ("low", "normal", "high")
                or type(event["isDraft"]) is not bool
                or not isinstance(event["responseStatus"], dict)
                or event["seriesMasterId"] is not None
                or not isinstance(event["webLink"], str)):
            raise ValueError
        _reject_pagination(event)
        for name in _RELATIONSHIPS:
            event[name] = _collection(event, name)
        for attachment in event["attachments"]:
            _validate_attachment(attachment)
        if (event["hasAttachments"] and not event["attachments"]
                or not event["hasAttachments"]
                and any(item["isInline"] is False for item in event["attachments"])):
            raise ValueError
        for extension in event["extensions"]:
            if extension.get("@odata.type") != "#microsoft.graph.openTypeExtension":
                raise ValueError
        for prop in event["singleValueExtendedProperties"]:
            if not isinstance(prop.get("value"), str):
                raise ValueError
        for prop in event["multiValueExtendedProperties"]:
            if (not isinstance(prop.get("value"), list)
                    or not all(isinstance(item, str) for item in prop["value"])):
                raise ValueError
        return event

    @_private_network
    def read(self, account_id, event_id):
        """Return one account- and ETag-verified event, or a sanitized error."""
        try:
            app = self.client.app
            self._account(account_id, app)
            url = OutlookClient._event_url(event_id)
            token = self.client._write_token()
            self._account(account_id, app)
            before = self.client._read_event_snapshot(event_id, token)
            self._account(account_id, app)
            if (not isinstance(before, EventSnapshot) or before.event_id != event_id
                    or before.account_id != account_id[0]):
                raise ValueError
            event = self._normalize(self._fetch(url, token), event_id, before)
            self._account(account_id, app)
            second = self._normalize(self._fetch(url, token), event_id, before)
            self._account(account_id, app)
            if second != event:
                raise ValueError
            after = self.client._read_event_snapshot(event_id, token)
            self._account(account_id, app)
            if after != before:
                raise ValueError
            fields = {key: value for key, value in event.items() if key not in _VOLATILE}
            return RemoteDetails(account_id, event_id, before.etag, fields)
        except Exception:  # noqa: BLE001 - token, response and provider details are private
            raise OutlookError("Outlook event details could not be safely read.",
                               reason="response_invalid") from None
