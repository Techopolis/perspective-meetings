import base64
import hashlib
import io
import json
from dataclasses import replace
from urllib.error import HTTPError, URLError

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from perspective_meetings import updater

PRIVATE_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
PUBLIC_KEY = PRIVATE_KEY.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw
)
CONTENT = b"synthetic release artifact"
FEED = "https://updates.example.test/feed?token=private"


def checker(**kwargs):
    settings = {"feed_url": FEED, "pinned_key": PUBLIC_KEY, "edition": "portable", "channel": "stable"}
    settings.update(kwargs)
    return updater.UpdateChecker(**settings)


def metadata(**changes):
    data = {
        "schema": 1,
        "edition": "portable",
        "channel": "stable",
        "version": "2.0",
        "build": "42",
        "notes": "Synthetic release notes",
        "expires": "2099-01-01T00:00:00Z",
        "artifact": {
            "url": "https://updates.example.test/download?token=private",
            "size": len(CONTENT),
            "sha256": hashlib.sha256(CONTENT).hexdigest(),
        },
    }
    data.update(changes)
    return data


def envelope(data=None, *, key=PRIVATE_KEY, raw=None):
    if raw is None:
        raw = json.dumps(data if data is not None else metadata()).encode()
    return json.dumps({
        "signed": base64.b64encode(raw).decode(),
        "signature": base64.b64encode(key.sign(raw)).decode(),
    }).encode()


class Response(io.BytesIO):
    status = 200

    def __init__(self, content, headers=None):
        super().__init__(content)
        self.headers = headers or {}


def mock_response(monkeypatch, response):
    class Opener:
        def open(self, request, timeout):
            assert request.full_url == FEED
            assert timeout == updater.NETWORK_TIMEOUT_SECONDS
            return response

    monkeypatch.setattr(updater, "build_opener", lambda *handlers: Opener())


def test_manual_check_and_verify_local_artifact(monkeypatch, tmp_path):
    mock_response(monkeypatch, Response(envelope()))
    client = checker()
    release = client.check()
    assert (release.edition, release.channel, release.version, release.build) == (
        "portable", "stable", "2.0", "42"
    )
    assert release.notes == "Synthetic release notes"
    assert release.artifact_size == len(CONTENT)
    assert "private" not in repr(release)
    artifact = tmp_path / "artifact.zip"
    artifact.write_bytes(CONTENT)
    assert client.verify_artifact(release, artifact) is None


@pytest.mark.parametrize("change", [
    {"feed_url": None}, {"pinned_key": None}, {"pinned_key": b"short"},
    {"edition": "other"}, {"channel": "Stable"},
])
def test_unconfigured_never_contacts_network(monkeypatch, change):
    def unexpected(*args):
        pytest.fail("unconfigured checker contacted network")

    monkeypatch.setattr(updater, "build_opener", unexpected)
    with pytest.raises(updater.UpdateNotConfigured):
        checker(**change).check()


def test_signature_and_payload_tampering_rejected():
    client = checker()
    other_key = Ed25519PrivateKey.from_private_bytes(bytes(reversed(range(32))))
    with pytest.raises(updater.UpdateError, match="signature"):
        client._validate(envelope(key=other_key))
    data = json.loads(envelope())
    data["signed"] = base64.b64encode(b"tampered").decode()
    with pytest.raises(updater.UpdateError, match="signature"):
        client._validate(json.dumps(data).encode())
    data["signature"] = "!"
    with pytest.raises(updater.UpdateError):
        client._validate(json.dumps(data).encode())


@pytest.mark.parametrize("change", [
    {"edition": "installer"}, {"channel": "preview"}, {"schema": True},
    {"expires": "2000-01-01T00:00:00Z"}, {"expires": "2099-01-01"},
    {"artifact": {"url": "https://evil.example.test/a", "size": 1, "sha256": "a" * 64}},
    {"artifact": {"url": "http://updates.example.test/a", "size": 1, "sha256": "a" * 64}},
    {"artifact": {"url": "https://user@updates.example.test/a", "size": 1, "sha256": "a" * 64}},
    {"artifact": {"url": "https://updates.example.test:444/a", "size": 1, "sha256": "a" * 64}},
    {"artifact": {"url": "https://updates.example.test:0/a", "size": 1, "sha256": "a" * 64}},
    {"artifact": {"url": "https://updates.example.test/a", "size": True, "sha256": "a" * 64}},
    {"artifact": {"url": "https://updates.example.test/a", "size": updater.MAX_ARTIFACT_BYTES + 1, "sha256": "a" * 64}},
    {"artifact": {"url": "https://updates.example.test/a", "size": 1, "sha256": "A" * 64}},
])
def test_signed_invalid_metadata_rejected(change):
    with pytest.raises(updater.UpdateError):
        checker()._validate(envelope(metadata(**change)))


def test_duplicate_json_keys_and_oversized_metadata_rejected():
    with pytest.raises(updater.UpdateError):
        checker()._validate(envelope(raw=b'{"schema":1,"schema":1}'))
    with pytest.raises(updater.UpdateError):
        checker()._validate(b"x" * (updater.MAX_METADATA_BYTES + 1))


def test_artifact_changes_and_forged_release_rejected(tmp_path):
    client = checker()
    release = client._validate(envelope())
    path = tmp_path / "artifact"
    for data in (CONTENT[:-1], CONTENT + b"x", b"x" * len(CONTENT)):
        path.write_bytes(data)
        with pytest.raises(updater.UpdateError):
            client.verify_artifact(release, path)
    with pytest.raises(updater.UpdateError):
        client.verify_artifact(replace(release, artifact_size=1), path)
    with pytest.raises(updater.UpdateError):
        checker(pinned_key=bytes(reversed(PUBLIC_KEY))).verify_artifact(release, path)


@pytest.mark.parametrize("response", [
    Response(b"x" * (updater.MAX_METADATA_BYTES + 1)),
    Response(b"", {"Content-Length": str(updater.MAX_METADATA_BYTES + 1)}),
    Response(b"", {"Content-Encoding": "gzip"}),
])
def test_response_limits(monkeypatch, response):
    mock_response(monkeypatch, response)
    with pytest.raises(updater.UpdateError):
        checker().check()


def test_redirect_and_network_errors_are_safe(monkeypatch):
    assert updater._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.test") is None
    for error in (
        HTTPError(FEED, 302, "redirect secret", {}, None),
        URLError("secret transport detail"),
    ):
        class Opener:
            def __init__(self, failure):
                self.failure = failure

            def open(self, request, timeout):
                raise self.failure
        monkeypatch.setattr(updater, "build_opener", lambda *handlers, failure=error: Opener(failure))
        with pytest.raises(updater.UpdateError) as caught:
            checker().check()
        assert "secret" not in str(caught.value) and "private" not in str(caught.value)


def mock_artifact_response(monkeypatch, response):
    class Opener:
        def open(self, request, timeout):
            assert request.full_url == metadata()["artifact"]["url"]
            assert timeout == updater.NETWORK_TIMEOUT_SECONDS
            return response

    def build(*handlers):
        assert any(isinstance(handler, updater._NoRedirect) for handler in handlers)
        return Opener()

    monkeypatch.setattr(updater, "build_opener", build)


def test_stage_download_is_explicit_and_verified(monkeypatch, tmp_path):
    client = checker()
    release = client._validate(envelope())
    path = tmp_path / "new-staged-file"
    mock_artifact_response(monkeypatch, Response(CONTENT, {"Content-Length": str(len(CONTENT))}))
    assert not path.exists()
    assert client.stage_artifact(release, path) is None
    assert path.read_bytes() == CONTENT
    client.verify_artifact(release, path)


def test_stage_existing_destination_never_overwrites_or_contacts_network(monkeypatch, tmp_path):
    client = checker()
    release = client._validate(envelope())
    path = tmp_path / "existing"
    path.write_bytes(b"keep")
    monkeypatch.setattr(updater, "build_opener", lambda *args: pytest.fail("unexpected network"))
    with pytest.raises(updater.UpdateError):
        client.stage_artifact(release, path)
    assert path.read_bytes() == b"keep"


@pytest.mark.parametrize("release_kind", ["modified", "signature", "expired", "edition"])
def test_stage_revalidates_before_file_or_network(monkeypatch, tmp_path, release_kind):
    client = checker()
    release = client._validate(envelope())
    if release_kind == "modified":
        release = replace(release, artifact_size=1)
    elif release_kind == "signature":
        release = replace(release, _envelope=envelope(key=Ed25519PrivateKey.from_private_bytes(b"x" * 32)))
    elif release_kind == "expired":
        release = replace(release, _envelope=envelope(metadata(expires="2000-01-01T00:00:00Z")))
    else:
        release = replace(release, _envelope=envelope(metadata(edition="installer")))
    monkeypatch.setattr(updater, "build_opener", lambda *args: pytest.fail("unexpected network"))
    path = tmp_path / "staging"
    with pytest.raises(updater.UpdateError):
        client.stage_artifact(release, path)
    assert not path.exists()


@pytest.mark.parametrize(("data", "headers"), [
    (CONTENT[:-1], {}),
    (CONTENT + b"x", {}),
    (b"x" * len(CONTENT), {}),
    (CONTENT, {"Content-Length": str(len(CONTENT) + 1)}),
    (CONTENT, {"Content-Encoding": "gzip"}),
])
def test_stage_rejects_bad_response_and_cleans_file(monkeypatch, tmp_path, data, headers):
    client = checker()
    release = client._validate(envelope())
    mock_artifact_response(monkeypatch, Response(data, headers))
    path = tmp_path / "staging"
    with pytest.raises(updater.UpdateError):
        client.stage_artifact(release, path)
    assert not path.exists()


def test_stage_network_failure_and_interrupt_clean_file(monkeypatch, tmp_path):
    client = checker()
    release = client._validate(envelope())

    class Interrupted(Response):
        def read1(self, size):
            raise OSError("private network error")

    path = tmp_path / "staging"
    mock_artifact_response(monkeypatch, Interrupted(CONTENT))
    with pytest.raises(updater.UpdateError) as caught:
        client.stage_artifact(release, path)
    assert "private" not in str(caught.value)
    assert not path.exists()

    class Cancelled(Response):
        def read1(self, size):
            raise KeyboardInterrupt

    mock_artifact_response(monkeypatch, Cancelled(CONTENT))
    with pytest.raises(KeyboardInterrupt):
        client.stage_artifact(release, path)
    assert not path.exists()


def test_stage_redirect_is_rejected_without_leaking_url(monkeypatch, tmp_path):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, 302, "redirect secret", {}, None)

    def build(*handlers):
        assert any(isinstance(handler, updater._NoRedirect) for handler in handlers)
        return Opener()

    monkeypatch.setattr(updater, "build_opener", build)
    client = checker()
    path = tmp_path / "staging"
    with pytest.raises(updater.UpdateError) as caught:
        client.stage_artifact(client._validate(envelope()), path)
    assert "secret" not in str(caught.value) and "private" not in str(caught.value)
    assert not path.exists()


def test_stage_timeout_and_revalidation_clean_file(monkeypatch, tmp_path):
    client = checker()
    release = client._validate(envelope())
    path = tmp_path / "staging"
    mock_artifact_response(monkeypatch, Response(CONTENT))
    clock = iter((0, updater.DOWNLOAD_DEADLINE_SECONDS + 1))
    monkeypatch.setattr(updater.time, "monotonic", lambda: next(clock))
    with pytest.raises(updater.UpdateError, match="timed out"):
        client.stage_artifact(release, path)
    assert not path.exists()

    monkeypatch.setattr(updater.time, "monotonic", lambda: 0)
    mock_artifact_response(monkeypatch, Response(CONTENT))
    validate = client._validated_release
    calls = []

    def expire_after_download(candidate):
        calls.append(candidate)
        if len(calls) == 2:
            raise updater.UpdateError("Update metadata has expired.")
        return validate(candidate)

    monkeypatch.setattr(client, "_validated_release", expire_after_download)
    with pytest.raises(updater.UpdateError, match="expired"):
        client.stage_artifact(release, path)
    assert not path.exists()
