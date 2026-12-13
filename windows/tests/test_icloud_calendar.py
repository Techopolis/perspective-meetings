import pytest

icalendar = pytest.importorskip("icalendar")
caldav = pytest.importorskip("caldav")

from perspective_meetings import icloud_calendar as cloud


def _event(title="Weekly", repeat="Weekly", count="3"):
    return cloud.create_ical(title, "2027-01-04 09:00", "2027-01-04 10:00",
                             "America/Denver", repeat, "1", count)


def test_recurring_ical_has_wall_time_zone_and_finite_rule():
    event = icalendar.Calendar.from_ical(_event()).walk("VEVENT")[0]
    assert str(event["summary"]) == "Weekly"
    assert event["dtstart"].params["TZID"] == "America/Denver"
    assert event["rrule"]["FREQ"] == ["WEEKLY"]
    assert event["rrule"]["COUNT"] == [3]
    daily = icalendar.Calendar.from_ical(_event(repeat="Daily")).walk("VEVENT")[0]
    assert daily["rrule"]["FREQ"] == ["DAILY"]


def test_participants_are_not_scheduling_attendees_without_opt_in():
    event = icalendar.Calendar.from_ical(cloud.create_ical(
        "Meeting", "2027-01-04 09:00", "2027-01-04 10:00", "UTC", "None", "1", "1",
        participants=[("Alex", "alex@example.test")], meeting_url="https://example.test/room",
    )).walk("VEVENT")[0]
    assert "attendee" not in event
    assert "organizer" not in event
    assert "Alex <alex@example.test>" in str(event["description"])
    assert str(event["url"]) == "https://example.test/room"


def test_invitation_requires_confirmation_and_advertised_auto_scheduling(monkeypatch):
    from types import SimpleNamespace
    from perspective_meetings import icloud_contacts

    calls = []
    client = SimpleNamespace(request=lambda *_: SimpleNamespace(
        status=200, headers={"DAV": "1, calendar-access, calendar-auto-schedule"}))
    calendar = SimpleNamespace(client=client, url="https://caldav.icloud.com/book/",
                               add_event=lambda data, **kw: calls.append((data, kw)))
    def put(_client, url, method, data, headers):
        calls.append((data, headers))
        assert method == "PUT"
        assert url.startswith("https://caldav.icloud.com/book/")
        return 201, {}, b"", url
    monkeypatch.setattr(icloud_contacts, "_request", put)
    principal = SimpleNamespace(calendar_user_address_set=lambda: ["mailto:owner@example.test"])
    values = ("Meeting", "2027-01-04 09:00", "2027-01-04 10:00", "UTC", "None", "1", "1")
    people = [("Alex", "alex@example.test")]
    with pytest.raises(cloud.ICloudError, match="Confirm sending"):
        cloud.create_meeting_event(calendar, principal, values, people, "", send_invitations=True)
    assert not calls
    cloud.create_meeting_event(calendar, principal, values, people, "https://example.test/room",
                               send_invitations=True, confirmed_invitations=True)
    event = icalendar.Calendar.from_ical(calls[0][0]).walk("VEVENT")[0]
    assert str(event["organizer"]) == "mailto:owner@example.test"
    assert str(event["attendee"]) == "mailto:alex@example.test"
    assert calls[0][1]["If-None-Match"] == "*"
    client.request = lambda *_: SimpleNamespace(status=200, headers={"DAV": "calendar-access"})
    with pytest.raises(cloud.ICloudError, match="did not confirm"):
        cloud.create_meeting_event(calendar, principal, values, people, "",
                                   send_invitations=True, confirmed_invitations=True)
    assert len(calls) == 1


def test_recurrence_rejects_nonexistent_local_time():
    with pytest.raises(cloud.ICloudError, match="ambiguous or does not exist"):
        cloud.create_ical("Meeting", "2027-03-07 02:30", "2027-03-07 03:30",
                          "America/Denver", "Weekly", "1", "2")


def test_only_icloud_https_urls_are_accepted():
    cloud._apple_url("https://p12-caldav.icloud.com/123/calendar/")
    for url in ("http://caldav.icloud.com/", "https://icloud.com.example.net/",
                "https://user@icloud.com/", "https://icloud.com:8443/"):
        with pytest.raises(cloud.ICloudError):
            cloud._apple_url(url)


def test_connection_rejects_redirects_outside_icloud(monkeypatch):
    from types import SimpleNamespace

    from caldav.lib.url import URL

    principal = SimpleNamespace(calendars=lambda: [])
    monkeypatch.setattr(caldav.DAVClient, "principal", lambda _self: principal)
    client, _, _ = cloud.connect("user@example.test", "app-password")
    try:
        source = URL.objectify("https://caldav.icloud.com/")
        assert not client._follows_redirects("GET")
        target = client._redirect_target("GET", source, 302, {"Location": "https://p12-caldav.icloud.com/"})
        assert str(target) == "https://p12-caldav.icloud.com/"
        with pytest.raises(cloud.ICloudError):
            client._redirect_target("GET", source, 302, {"Location": "https://example.test/"})
    finally:
        client.close()


def test_connection_does_not_require_preloaded_caldav_lib_attribute(monkeypatch):
    from types import SimpleNamespace

    principal = SimpleNamespace(calendars=lambda: [])
    monkeypatch.setattr(caldav.DAVClient, "principal", lambda _self: principal)
    monkeypatch.delattr(caldav, "lib", raising=False)
    client, _, _ = cloud.connect("user@example.test", "app-password")
    client.close()


class Event:
    def __init__(self, data, etag='"v1"'):
        self.data = data
        self.etag = etag
        self.saved = None
        self.deleted = None

    def load(self, **kwargs):
        assert kwargs["multiget_fallback"] is False

    def save(self, **kwargs):
        self.saved = kwargs

    def delete(self, **kwargs):
        self.deleted = kwargs


def test_event_changes_preserve_unknown_properties_and_require_etag():
    original = icalendar.Calendar.from_ical(_event())
    item = original.walk("VEVENT")[0]
    item.add("description", "Keep this private description")
    event = Event(original.to_ical().decode())
    details = cloud.load_event(event)
    cloud.update_event(event, details["version"], _event(title="Updated"))
    changed = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    assert changed["summary"] == "Updated"
    assert changed["description"] == "Keep this private description"
    assert str(changed["uid"]) == str(item["uid"])
    assert event.saved == {"no_create": True, "precondition": "etag"}
    cloud.delete_event(event, '"v1"')
    assert event.deleted == {"if_match": '"v1"'}
    with pytest.raises(cloud.ICloudConflict):
        cloud.delete_event(event, '"old"')
    event.etag = 'W/"weak"'
    with pytest.raises(cloud.ICloudError, match="strong event version"):
        cloud.update_event(event, event.etag, _event())


def test_event_with_exceptions_is_not_editable():
    original = icalendar.Calendar.from_ical(_event())
    original.walk("VEVENT")[0].add("exdate", original.walk("VEVENT")[0].decoded("dtstart"))
    with pytest.raises(cloud.ICloudError, match="unsupported recurrence"):
        cloud.load_event(Event(original.to_ical().decode()))


def test_invalid_etags_cannot_authorize_changes():
    for etag in ('*', 'unquoted', 'W/"weak"', '"one", "two"'):
        with pytest.raises(cloud.ICloudError, match="strong event version"):
            cloud._strong_etag(Event(_event(), etag))


def test_failed_update_restores_the_original_event_data():
    event = Event(_event())
    original = event.data

    def fail(**_kwargs):
        raise OSError("connection lost")

    event.save = fail
    with pytest.raises(OSError):
        cloud.update_event(event, '"v1"', _event(title="Updated"))
    assert event.data == original


def test_server_conflict_loads_current_version_for_review():
    from caldav.lib.error import ETagMismatchError

    event = Event(_event(title="Original"))
    current = _event(title="Changed elsewhere")

    def conflict(**_kwargs):
        raise ETagMismatchError("changed")

    def reload(**_kwargs):
        event.data = current
        event.etag = '"v2"'

    event.save = conflict
    event.load = reload
    with pytest.raises(cloud.ICloudConflict) as error:
        cloud.update_event(event, '"v1"', _event(title="My draft"))
    assert error.value.current["title"] == "Changed elsewhere"
    assert error.value.current["version"] == '"v2"'


def test_real_caldav_event_sends_version_on_update_and_delete(monkeypatch):
    from types import SimpleNamespace

    from caldav.elements import dav
    from caldav.lib.url import URL

    client = caldav.DAVClient(url=cloud.ENDPOINT)
    event = caldav.Event(client=client, url="https://caldav.icloud.com/test/event.ics",
                         data=_event(), props={dav.GetEtag.tag: '"v1"'})
    event.parent = SimpleNamespace(get_event_by_uid=lambda _uid: event,
                                   url=URL.objectify("https://caldav.icloud.com/test/"))
    requests = []

    def put(url, data, headers):
        requests.append(("PUT", url, headers))
        return SimpleNamespace(status=204, headers={}, redirected_to=None)

    def delete(url, headers):
        requests.append(("DELETE", url, headers))
        return SimpleNamespace(status=204, headers={})

    monkeypatch.setattr(client, "put", put)
    monkeypatch.setattr(client, "delete", delete)
    cloud.update_event(event, '"v1"', _event(title="Updated"))
    assert requests[0][0] == "PUT"
    assert requests[0][2]["if-match"] == '"v1"'
    event.props[dav.GetEtag.tag] = '"v2"'
    cloud.delete_event(event, '"v2"')
    assert requests[1][0] == "DELETE"
    assert requests[1][2]["if-match"] == '"v2"'
    client.close()
