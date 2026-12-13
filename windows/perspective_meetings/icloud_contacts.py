"""Session-only CardDAV access. Never log credentials, cards or responses."""

from dataclasses import dataclass, field
import re
from urllib.parse import urljoin
from xml.etree import ElementTree

from .icloud_calendar import _apple_url

ENDPOINT = "https://contacts.icloud.com/"
DAV = "{DAV:}"
CARD = "{urn:ietf:params:xml:ns:carddav}"
MAX_RESPONSE = 20 * 1024 * 1024
_ETAG = re.compile(r'"[\x21\x23-\x7e\x80-\xff]*"')
_EMAIL_LABEL_TYPES = {"HOME", "WORK", "CELL", "MOBILE", "OTHER", "IPHONE", "MAIN"}


class ContactsError(Exception):
    """A message safe to display without provider response contents."""


class ContactsConflict(ContactsError):
    """A contact changed or disappeared after it was loaded."""


@dataclass(frozen=True)
class AddressBook:
    name: str
    url: str


@dataclass(frozen=True)
class ContactSummary:
    name: str
    url: str
    emails: tuple[str, ...]


@dataclass(frozen=True)
class ContactField:
    index: int
    kind: str
    label: str
    value: str


@dataclass(frozen=True)
class Contact:
    name: str
    url: str
    etag: str
    fields: tuple[ContactField, ...]
    _raw: bytes = field(repr=False, compare=False)


def _request(client, url, method, body=None, headers=None):
    """Send only to validated Apple hosts, without DAV library response logging."""
    for _ in range(6):
        _apple_url(url)
        proxies = {url.split(":", 1)[0]: client.proxy} if client.proxy else None
        response = client.session.request(
            method, url, data=body, headers=headers, auth=client.auth,
            timeout=client.timeout, verify=client.ssl_verify_cert, cert=client.ssl_cert,
            proxies=proxies, allow_redirects=False, stream=True,
        )
        try:
            if response.status_code in (301, 302, 307, 308) and method in ("GET", "PROPFIND", "REPORT"):
                location = response.headers.get("Location")
                if not location:
                    raise ContactsError("iCloud returned an invalid redirect.")
                url = urljoin(url, location)
                continue
            data = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                data.extend(chunk)
                if len(data) > MAX_RESPONSE:
                    raise ContactsError("The iCloud contacts response is too large.")
            return response.status_code, response.headers, bytes(data), url
        finally:
            response.close()
    raise ContactsError("iCloud redirected too many times.")


def _multistatus(client, url, method, body, depth):
    status, _, data, final_url = _request(
        client, url, method, body.encode("utf-8"),
        {"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"},
    )
    if status != 207:
        raise ContactsError(f"iCloud contacts request failed (HTTP {status}).")
    try:
        xml = data.decode("utf-8-sig")
    except UnicodeError:
        raise ContactsError("iCloud returned contacts data with unsupported encoding.") from None
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise ContactsError("iCloud returned unsupported contacts data.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise ContactsError("iCloud returned invalid contacts data.") from None
    if root.tag != DAV + "multistatus":
        raise ContactsError("iCloud returned invalid contacts data.")
    result = []
    for response in root.findall(DAV + "response"):
        href = response.findtext(DAV + "href")
        if not href:
            raise ContactsError("iCloud returned a contact without an address.")
        address = urljoin(final_url, href)
        _apple_url(address)
        properties = {}
        for propstat in response.findall(DAV + "propstat"):
            status_text = propstat.findtext(DAV + "status", "")
            if not re.match(r"^HTTP/\S+\s+2\d\d(?:\s|$)", status_text):
                continue
            prop = propstat.find(DAV + "prop")
            if prop is not None:
                properties.update((item.tag, item) for item in prop)
        result.append((address, properties))
    return result


def _propfind(client, url, properties, depth=0):
    return _multistatus(
        client, url, "PROPFIND",
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        f"<d:prop>{properties}</d:prop></d:propfind>", depth,
    )


def _property_href(rows, name):
    for base, properties in rows:
        prop = properties.get(name)
        href = prop.findtext(DAV + "href") if prop is not None else None
        if href:
            url = urljoin(base, href)
            _apple_url(url)
            return url
    raise ContactsError("iCloud did not provide the contacts address book location.")


def discover_books(client):
    principal = _property_href(
        _propfind(client, ENDPOINT, "<d:current-user-principal/>"),
        DAV + "current-user-principal",
    )
    home = _property_href(
        _propfind(client, principal, "<c:addressbook-home-set/>"),
        CARD + "addressbook-home-set",
    )
    rows = _propfind(client, home, "<d:displayname/><d:resourcetype/>", depth=1)
    books = []
    for url, properties in rows:
        resource_type = properties.get(DAV + "resourcetype")
        if resource_type is not None and resource_type.find(CARD + "addressbook") is not None:
            name = properties.get(DAV + "displayname")
            books.append(AddressBook(name.text if name is not None and name.text else
                                     "(Unnamed address book)", url))
    return books


def _require_vobject():
    try:
        import vobject
    except ImportError:
        raise ContactsError("iCloud contacts support is missing. Install the iCloud optional dependencies.") from None
    return vobject


def _parse_card(data):
    vobject = _require_vobject()
    try:
        text = data.decode("utf-8")
        card = vobject.readOne(text, validate=False, ignoreUnreadable=False)
        if card.name != "VCARD":
            raise ValueError
        return card
    except (UnicodeError, ValueError, TypeError, AttributeError, IndexError,
            StopIteration, vobject.base.VObjectError):
        raise ContactsError("This contact could not be read safely; use Apple Contacts.") from None


def _summary(card):
    name = str(card.fn.value).strip() if hasattr(card, "fn") else "(Unnamed contact)"
    emails = tuple(str(item.value).strip() for item in card.contents.get("email", [])
                   if isinstance(item.value, str) and str(item.value).strip())
    return name or "(Unnamed contact)", emails


def list_contacts(client, book):
    _require_vobject()
    rows = _multistatus(
        client, book.url, "REPORT",
        '<c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        "<d:prop><c:address-data/></d:prop></c:addressbook-query>", 1,
    )
    result = []
    for url, props in rows:
        data = props.get(CARD + "address-data")
        if data is None or data.text is None:
            raise ContactsError("iCloud returned an incomplete contact list.")
        try:
            name, emails = _summary(_parse_card(data.text.encode("utf-8")))
        except ContactsError:
            name, emails = "(Unsupported contact; open in Apple Contacts)", ()
        result.append(ContactSummary(name, url, emails))
    return result


def _blocks(raw):
    text = raw.decode("utf-8")
    lines = text.splitlines(keepends=True)
    if not lines or any(not line.endswith(("\n", "\r")) for line in lines):
        raise ContactsError("This contact uses unsupported line endings.")
    blocks = []
    for line in lines:
        if line.startswith((" ", "\t")):
            if not blocks:
                raise ContactsError("This contact contains an invalid folded line.")
            blocks[-1] += line
        else:
            blocks.append(line)
    return blocks


def _logical(block):
    lines = block.splitlines()
    return lines[0] + "".join(line[1:] for line in lines[1:])


def _editable(raw):
    vobject = _require_vobject()
    card = _parse_card(raw)
    versions = card.contents.get("version", [])
    if len(versions) != 1 or str(versions[0].value) != "3.0":
        raise ContactsError("This contact uses an unsupported vCard version; use Apple Contacts.")
    blocks = _blocks(raw)
    queues = {key: list(value) for key, value in card.contents.items()}
    parsed = {}
    for block_index, block in enumerate(blocks):
        try:
            line = vobject.base.textLineToContentLine(_logical(block))
        except (ValueError, vobject.base.ParseError):
            raise ContactsError("This contact contains unsupported fields; use Apple Contacts.") from None
        key = line.name.lower()
        if key in ("begin", "end"):
            continue
        queue = queues.get(key, [])
        if not queue:
            raise ContactsError("This contact contains unsupported fields; use Apple Contacts.")
        item = queue.pop(0)
        if (item.group or "").lower() != (line.group or "").lower():
            raise ContactsError("This contact contains ambiguous grouped fields.")
        parsed[block_index] = item
    if any(queues.values()):
        raise ContactsError("This contact contains unsupported fields; use Apple Contacts.")
    labels = {}
    for index, item in parsed.items():
        if item.name.upper() == "X-ABLABEL" and item.group:
            labels.setdefault(item.group.lower(), []).append((index, item))
    fields = []
    for index, item in parsed.items():
        name = item.name.upper()
        if any(key in item.params for key in ("ENCODING", "CHARSET", "VALUE")):
            continue
        if name in ("FN", "NOTE", "EMAIL", "TEL") and isinstance(item.value, str):
            label = ""
            if name in ("EMAIL", "TEL"):
                group_labels = labels.get((item.group or "").lower(), [])
                if len(group_labels) > 1:
                    continue
                if group_labels:
                    label = str(group_labels[0][1].value)
                    if label.startswith("_$!<") and label.endswith(">!$_"):
                        label = label[4:-4]
                else:
                    types = [x for x in item.params.get("TYPE", [])
                             if x.upper() not in ("INTERNET", "VOICE", "PREF")]
                    label = ", ".join(types)
            fields.append(ContactField(index * 10, {
                "FN": "Display name", "NOTE": "Note", "EMAIL": "Email", "TEL": "Phone",
            }[name], label, item.value))
        elif name == "N" and hasattr(item.value, "family"):
            for sub, (kind, attribute) in enumerate((
                ("Family name", "family"), ("Given name", "given"),
                ("Additional names", "additional"), ("Name prefix", "prefix"),
                ("Name suffix", "suffix"),
            )):
                value = getattr(item.value, attribute)
                if isinstance(value, str):
                    fields.append(ContactField(index * 10 + sub, kind, "", value))
        elif name == "ORG" and isinstance(item.value, list):
            for sub, value in enumerate(item.value[:10]):
                if isinstance(value, str):
                    fields.append(ContactField(index * 10 + sub,
                                               "Organization" if sub == 0 else "Organization unit",
                                               "", value))
    return card, blocks, parsed, labels, tuple(fields)


def load_contact(client, url):
    status, headers, raw, final_url = _request(client, url, "GET")
    if status != 200:
        raise ContactsError(f"Could not load the contact (HTTP {status}).")
    etag = headers.get("ETag", "")
    if not _ETAG.fullmatch(etag):
        raise ContactsError("iCloud did not provide a strong contact version; editing is blocked.")
    card, _, _, _, fields = _editable(raw)
    name, _ = _summary(card)
    return Contact(name, final_url, etag, fields, raw)


def save_contact(client, contact, changes):
    vobject = _require_vobject()
    if not _ETAG.fullmatch(contact.etag):
        raise ContactsError("The contact version is invalid; reload it first.")
    _, blocks, parsed, labels, fields = _editable(contact._raw)
    by_id = {item.index: item for item in fields}
    if not changes or any(index not in by_id for index in changes):
        raise ContactsError("Select an editable contact field to change.")
    changed_blocks = set()
    label_changes = {}
    used_groups = {(item.group or "").lower() for item in parsed.values()}
    for index, pair in changes.items():
        if not isinstance(pair, tuple) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            raise ContactsError("Enter a valid contact field and label.")
        value, label = pair
        if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value + label):
            raise ContactsError("The contact field contains unsupported control characters.")
        original = by_id[index]
        if not value.strip() and original.kind in ("Display name", "Email", "Phone"):
            raise ContactsError("Display names, email addresses and phone numbers cannot be empty.")
        block_index, sub = divmod(index, 10)
        item = parsed[block_index]
        if original.kind not in ("Email", "Phone") and label != original.label:
            raise ContactsError("Labels can only be changed on email addresses and phone numbers.")
        if item.name.upper() == "N":
            setattr(item.value, ("family", "given", "additional", "prefix", "suffix")[sub], value)
        elif item.name.upper() == "ORG":
            item.value[sub] = value
        else:
            item.value = value
        changed_blocks.add(block_index)
        if label != original.label:
            if "\n" in label or "\t" in label or not label.strip():
                raise ContactsError("Enter a single-line label for the email or phone number.")
            group = (item.group or "").lower()
            if group:
                members = [x for x in parsed.values() if (x.group or "").lower() == group
                           and x.name.upper() != "X-ABLABEL"]
                if len(members) != 1 or len(labels.get(group, [])) > 1:
                    raise ContactsError("This label is shared by multiple fields; use Apple Contacts.")
            else:
                n = 1
                while f"item{n}" in used_groups:
                    n += 1
                item.group = f"item{n}"
                group = item.group.lower()
                used_groups.add(group)
            types = [x for x in item.params.get("TYPE", []) if x.upper() not in _EMAIL_LABEL_TYPES]
            if types:
                item.params["TYPE"] = types
            else:
                item.params.pop("TYPE", None)
            existing = labels.get(group, [])
            if existing:
                label_index, label_item = existing[0]
                label_item.value = label
                changed_blocks.add(label_index)
            else:
                label_item = vobject.base.ContentLine("X-ABLABEL", {}, "", group=item.group)
                # Use vCard's text behavior to escape label values.
                template = vobject.readOne("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n"
                                           "X-ABLABEL:x\r\nEND:VCARD\r\n")
                label_item.behavior = template.contents["x-ablabel"][0].behavior
                label_item.value = label
                label_changes[block_index] = label_item
    for index in sorted(changed_blocks):
        newline = "\r\n" if blocks[index].endswith("\r\n") else "\n"
        blocks[index] = parsed[index].serialize().replace("\r\n", newline)
        if index in label_changes:
            blocks[index] += label_changes[index].serialize().replace("\r\n", newline)
    updated = "".join(blocks).encode("utf-8")
    _editable(updated)
    status, _, _, _ = _request(
        client, contact.url, "PUT", updated,
        {"Content-Type": "text/vcard; charset=utf-8", "If-Match": contact.etag},
    )
    if status in (404, 412):
        raise ContactsConflict("This contact changed or was removed on iCloud. Reload it before saving.")
    if status not in (200, 201, 204):
        raise ContactsError(f"Could not save the contact (HTTP {status}). Check Apple Contacts before retrying.")
