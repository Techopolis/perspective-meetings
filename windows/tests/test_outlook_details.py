import base64
import copy
import json
import logging

import pytest

from perspective_meetings.outlook import MAX_PAGE_BYTES, OutlookClient, OutlookError
from perspective_meetings.outlook_details import OutlookDetailsReader
from perspective_meetings.outlook_sync import RemoteDetails

ACCOUNT = ("account-id", "client-id")
EVENT_ID = "event/id"


def graph_event():
    return {
        "id": EVENT_ID, "@odata.etag": 'W/"v1"', "@odata.context": "private context",
        "subject": "private subject",
        "start": {"dateTime": "2026-03-09T09:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-03-09T10:00:00", "timeZone": "UTC"},
        "type": "singleInstance", "recurrence": None, "isOrganizer": True,
        "isCancelled": False, "isAllDay": False, "attendees": [], "isOnlineMeeting": False,
        "originalStartTimeZone": "UTC", "originalEndTimeZone": "UTC",
        "body": {"contentType": "html", "content": "private body"},
        "bodyPreview": "private body", "location": {}, "locations": [], "categories": [],
        "sensitivity": "private", "showAs": "busy", "isReminderOn": True,
        "reminderMinutesBeforeStart": 15, "responseRequested": True,
        "allowNewTimeProposals": True, "hideAttendees": False, "onlineMeeting": None,
        "onlineMeetingProvider": "unknown", "organizer": {"emailAddress": {"address": "private"}},
        "attachments": [], "extensions": [], "singleValueExtendedProperties": [],
        "multiValueExtendedProperties": [], "hasAttachments": False, "changeKey": "version",
        "createdDateTime": "2026-01-01T00:00:00Z",
        "lastModifiedDateTime": "2026-02-01T00:00:00Z", "iCalUId": "private-uid",
        "importance": "normal", "isDraft": False, "responseStatus": {},
        "seriesMasterId": None, "webLink": "https://private.invalid/",
    }


class Response:
    def __init__(self, value, status=200):
        self.value, self.status_code, self.closed = value, status, False

    def iter_content(self, chunk_size):
        yield self.value if isinstance(self.value, bytes) else json.dumps(self.value).encode()

    def close(self):
        self.closed = True


class Http:
    def __init__(self, body):
        self.event = body
        self.calls, self.responses = [], []
        self.hook = None

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        value = copy.deepcopy(self.event)
        if self.hook:
            result = self.hook(self, value, kwargs)
            if result is not None:
                value = result
        if isinstance(value, Exception):
            raise value
        response = value if isinstance(value, Response) else Response(value)
        self.responses.append(response)
        return response


@pytest.fixture
def ready():
    http = Http(graph_event())
    client = OutlookClient(".", http=http)
    client.app, client.client_id = object(), ACCOUNT[1]
    client.account, client.write_authorized = {"home_account_id": ACCOUNT[0]}, True
    client._write_token = lambda: "private-token"
    return OutlookDetailsReader(client), client, http


def test_reader_checks_complete_graph_event_and_version_without_side_effects(ready):
    reader, _, http = ready
    result = reader.read(ACCOUNT, EVENT_ID)
    assert isinstance(result, RemoteDetails)
    assert result.account_id == ACCOUNT and result.event_id == EVENT_ID and result.etag == 'W/"v1"'
    assert result.fields["body"]["content"] == "private body"
    assert all(key not in result.fields for key in ("subject", "start", "end", "@odata.etag"))
    assert len(http.calls) == 4
    assert all(url.endswith("event%2Fid") for url, _ in http.calls)
    assert all(options["allow_redirects"] is False and options["timeout"] == 15
               for _, options in http.calls)
    expanded = [options for _, options in http.calls if "$expand" in options["params"]]
    assert len(expanded) == 2
    assert expanded[0]["params"]["$expand"] == (
        "attachments,extensions,singleValueExtendedProperties,multiValueExtendedProperties")
    assert all(response.closed for response in http.responses)
    assert "private" not in repr(result)


@pytest.mark.parametrize("kind", [
    "missing_attachment_list", "missing_extension_list", "missing_legacy",
    "missing_body", "nested_nextlink", "attachment_nextlink", "count_mismatch",
    "oversize", "redirect", "bad_json", "duplicate_json", "incomplete_attachment",
    "nested_attachment", "unknown_extension", "nonempty_unreported_attachment",
    "missing_required_scalar", "nonempty_attendees", "wrong_id", "wrong_etag",
])
def test_reader_rejects_incomplete_unsafe_or_mismatched_response(ready, kind):
    reader, _, http = ready

    def fault(_http, value, kwargs):
        if "$expand" not in kwargs["params"]:
            return None
        if kind == "missing_attachment_list":
            del value["attachments"]
        elif kind == "missing_extension_list":
            del value["extensions"]
        elif kind == "missing_legacy":
            del value["singleValueExtendedProperties"]
        elif kind == "missing_body":
            value["body"] = None
        elif kind == "nested_nextlink":
            value["extensions"] = [{"id": "x", "@odata.type": "#microsoft.graph.openTypeExtension",
                                    "nested": {"@odata.nextLink": "private"}}]
        elif kind == "attachment_nextlink":
            value["attachments@odata.nextLink"] = "https://private.invalid"
        elif kind == "count_mismatch":
            value["attachments@odata.count"] = 1
        elif kind == "oversize":
            return b"x" * (MAX_PAGE_BYTES + 1)
        elif kind == "redirect":
            return Response({}, status=302)
        elif kind == "bad_json":
            return b"{private"
        elif kind == "duplicate_json":
            return b'{"id":"first","id":"second"}'
        elif kind == "incomplete_attachment":
            value["hasAttachments"] = True
            value["attachments"] = [{"id": "x", "@odata.type": "#microsoft.graph.fileAttachment"}]
        elif kind == "nested_attachment":
            value["hasAttachments"] = True
            value["attachments"] = [{"id": "x", "@odata.type": "#microsoft.graph.itemAttachment",
                                     "item": {"attachments": []}}]
        elif kind == "unknown_extension":
            value["extensions"] = [{"id": "x"}]
        elif kind == "nonempty_unreported_attachment":
            value["attachments"] = [file_attachment()]
        elif kind == "missing_required_scalar":
            del value["importance"]
        elif kind == "nonempty_attendees":
            value["attendees"] = [{"private": "attendee"}]
        elif kind == "wrong_id":
            value["id"] = "another"
        else:
            value["@odata.etag"] = '"v2"'
        return value

    http.hook = fault
    with pytest.raises(OutlookError) as exc:
        reader.read(ACCOUNT, EVENT_ID)
    assert "private" not in str(exc.value)
    assert all(response.closed for response in http.responses)


def file_attachment():
    return {
        "id": "file", "@odata.type": "#microsoft.graph.fileAttachment",
        "name": "private.txt", "contentType": "text/plain", "lastModifiedDateTime": "2026-01-01T00:00:00Z",
        "size": 6, "isInline": False, "contentBytes": base64.b64encode(b"secret").decode(),
    }


def test_complete_file_and_extensions_are_read_and_stably_ordered(ready):
    reader, _, http = ready
    http.event["hasAttachments"] = True
    http.event["attachments"] = [file_attachment()]
    http.event["extensions"] = [
        {"id": "z", "@odata.type": "#microsoft.graph.openTypeExtension", "value": "private"},
        {"id": "a", "@odata.type": "#microsoft.graph.openTypeExtension", "value": "private"},
    ]
    http.event["singleValueExtendedProperties"] = [{"id": "single", "value": "secret"}]
    result = reader.read(ACCOUNT, EVENT_ID)
    assert [item["id"] for item in result.fields["extensions"]] == ["a", "z"]
    assert result.fields["attachments"][0]["contentBytes"] == base64.b64encode(b"secret").decode()
    assert result.fields["singleValueExtendedProperties"][0]["value"] == "secret"


@pytest.mark.parametrize("change", ["account", "client_id", "app", "version", "child"])
def test_reader_rejects_account_version_and_child_races(ready, change):
    reader, client, http = ready
    expanded_count = 0

    def race(_http, value, kwargs):
        nonlocal expanded_count
        if "$expand" not in kwargs["params"]:
            return None
        expanded_count += 1
        if expanded_count == 1:
            if change == "account":
                client.account = {"home_account_id": "other"}
            elif change == "client_id":
                client.client_id = "other"
            elif change == "app":
                client.app = object()
            elif change == "version":
                http.event["@odata.etag"] = '"v2"'
            else:
                http.event["body"]["content"] = "changed"
        return value

    http.hook = race
    with pytest.raises(OutlookError):
        reader.read(ACCOUNT, EVENT_ID)
    assert all(response.closed for response in http.responses)


def test_reader_never_logs_private_network_errors(ready, caplog):
    reader, _, http = ready

    def fail(_http, _value, kwargs):
        if "$expand" in kwargs["params"]:
            logging.getLogger("urllib3.connectionpool").warning("private network URL")
            return TimeoutError("private token body and URL")
        return None

    http.hook = fail
    with caplog.at_level(logging.WARNING), pytest.raises(OutlookError) as exc:
        reader.read(ACCOUNT, EVENT_ID)
    assert "private" not in str(exc.value)
    assert "private" not in caplog.text
