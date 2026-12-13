from types import SimpleNamespace

import pytest

pytest.importorskip("vobject")
pytest.importorskip("caldav")

from perspective_meetings import icloud_contacts as contacts
from perspective_meetings import icloud_calendar


CARD = (
    b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\n"
    b"N:Example;Alex;;;\r\nORG:Example Co;Research\r\n"
    b"item1.EMAIL;TYPE=INTERNET;TYPE=HOME:alex@example.test\r\n"
    b"item1.X-ABLabel:_$!<Home>!$_\r\n"
    b"TEL;TYPE=CELL:+15555550100\r\n"
    b"NOTE:Original note\r\n"
    b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n"
    b"X-PRIVATE-CUSTOM:untouched\\,value\r\nEND:VCARD\r\n"
)


class Response:
    def __init__(self, status, data=b"", headers=None):
        self.status_code = status
        self.data = data
        self.headers = headers or {}

    def iter_content(self, chunk_size):
        yield self.data

    def close(self):
        pass


class Session:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return next(self.responses)


def client(*responses):
    return SimpleNamespace(session=Session(responses), proxy=None, auth=object(), timeout=20,
                           ssl_verify_cert=True, ssl_cert=None)


def multistatus(href, props):
    return (f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
            f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>").encode()


def test_discovery_uses_principal_and_carddav_home():
    c = client(
        Response(207, multistatus("/", "<d:current-user-principal><d:href>/principal/</d:href></d:current-user-principal>")),
        Response(207, multistatus("/principal/", "<c:addressbook-home-set><d:href>/books/</d:href></c:addressbook-home-set>")),
        Response(207, multistatus("/books/one/", "<d:displayname>Personal</d:displayname><d:resourcetype><d:collection/><c:addressbook/></d:resourcetype>")),
    )
    assert contacts.discover_books(c) == [
        contacts.AddressBook("Personal", "https://contacts.icloud.com/books/one/")
    ]
    assert [call[0] for call in c.session.calls] == ["PROPFIND"] * 3


def test_contact_listing_reads_vcards_without_writing_them():
    from xml.sax.saxutils import escape

    c = client(Response(207, multistatus(
        "/books/one/alex.vcf", f"<c:address-data>{escape(CARD.decode())}</c:address-data>")))
    result = contacts.list_contacts(c, contacts.AddressBook(
        "Personal", "https://contacts.icloud.com/books/one/"))
    assert result == [contacts.ContactSummary(
        "Alex Example", "https://contacts.icloud.com/books/one/alex.vcf",
        ("alex@example.test",))]
    assert c.session.calls[0][0] == "REPORT"


def test_missing_vcard_dependency_is_reported_before_listing(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "vobject":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    c = client()
    with pytest.raises(contacts.ContactsError, match="optional dependencies"):
        contacts.list_contacts(c, contacts.AddressBook("Personal", contacts.ENDPOINT))
    assert not c.session.calls


def test_redirect_outside_apple_never_receives_credentials():
    c = client(Response(302, headers={"Location": "https://example.test/contacts"}))
    with pytest.raises(icloud_calendar.ICloudError):
        contacts.discover_books(c)
    assert len(c.session.calls) == 1
    assert c.session.calls[0][2]["allow_redirects"] is False


def test_contact_write_redirect_is_not_replayed():
    c = client(Response(200, CARD, {"ETag": '"v1"'}),
               Response(307, headers={"Location": "https://contacts.icloud.com/elsewhere"}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    field = contact.fields[0]
    with pytest.raises(contacts.ContactsError, match="Check Apple Contacts"):
        contacts.save_contact(c, contact, {field.index: ("Updated", field.label)})
    assert len(c.session.calls) == 2


def test_load_edit_preserves_photo_unknown_fields_and_conditionally_saves():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    email = next(item for item in contact.fields if item.kind == "Email")
    given = next(item for item in contact.fields if item.kind == "Given name")
    assert email.label == "Home"
    contacts.save_contact(c, contact, {
        email.index: ("new@example.test", "Personal"),
        given.index: ("Alicia", ""),
    })
    method, _, request = c.session.calls[-1]
    assert method == "PUT"
    assert request["headers"]["If-Match"] == '"v1"'
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in request["data"]
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in request["data"]
    updated = contacts._parse_card(request["data"])
    assert updated.email.value == "new@example.test"
    assert updated.n.value.given == "Alicia"
    assert updated.contents["x-ablabel"][0].value == "Personal"


def test_label_added_without_changing_other_properties():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    phone = next(item for item in contact.fields if item.kind == "Phone")
    contacts.save_contact(c, contact, {phone.index: (phone.value, "Emergency, office")})
    card = contacts._parse_card(c.session.calls[-1][2]["data"])
    labels = [line.value for line in card.contents["x-ablabel"]]
    assert "Emergency, office" in labels
    assert card.tel.value == phone.value


def test_conflict_prevents_overwrite_and_weak_version_cannot_be_loaded():
    url = "https://contacts.icloud.com/book/one.vcf"
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(412))
    contact = contacts.load_contact(c, url)
    field = contact.fields[0]
    with pytest.raises(contacts.ContactsConflict):
        contacts.save_contact(c, contact, {field.index: ("Updated", field.label)})
    assert len(c.session.calls) == 2
    c = client(Response(200, CARD, {"ETag": 'W/"v1"'}))
    with pytest.raises(contacts.ContactsError, match="strong contact version"):
        contacts.load_contact(c, url)


def test_unsupported_vcard_version_is_not_editable():
    c = client(Response(200, CARD.replace(b"VERSION:3.0", b"VERSION:4.0"), {"ETag": '"v1"'}))
    with pytest.raises(contacts.ContactsError, match="unsupported vCard version"):
        contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    assert len(c.session.calls) == 1


def test_shared_label_cannot_modify_an_unsupported_grouped_field():
    shared = CARD.replace(b"item1.X-ABLabel:", b"item1.X-OTHER:private\r\nitem1.X-ABLabel:")
    c = client(Response(200, shared, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    email = next(item for item in contact.fields if item.kind == "Email")
    with pytest.raises(contacts.ContactsError, match="shared"):
        contacts.save_contact(c, contact, {email.index: (email.value, "Work")})
    assert len(c.session.calls) == 1


def test_multiple_structured_name_components_are_saved_together():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    given = next(item for item in contact.fields if item.kind == "Given name")
    family = next(item for item in contact.fields if item.kind == "Family name")
    contacts.save_contact(c, contact, {given.index: ("New", ""), family.index: ("Name", "")})
    card = contacts._parse_card(c.session.calls[-1][2]["data"])
    assert card.n.value.given == "New"
    assert card.n.value.family == "Name"
