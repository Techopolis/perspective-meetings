import base64
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

import pytest

from perspective_meetings import google_auth as auth


class Cache:
    def __init__(self, value=None):
        self.value = value

    def load(self):
        return self.value

    def save(self, value):
        self.value = value.copy()

    def clear(self):
        self.value = None


def test_pkce_uses_s256():
    verifier, challenge = auth._pkce()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
    assert challenge == expected.rstrip(b"=").decode()
    assert verifier != auth._pkce()[0]


def test_loopback_validates_state_and_sends_pkce():
    requests = []

    def browser(url):
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        requests.append(params)

        def callback():
            redirect = params["redirect_uri"][0]
            try:
                urllib.request.urlopen(redirect + "?state=incorrect&code=bad", timeout=5)
            except urllib.error.HTTPError as error:
                assert error.code == 400
            query = urllib.parse.urlencode({"state": params["state"][0], "code": "synthetic-code"})
            with urllib.request.urlopen(redirect + "?" + query, timeout=5) as response:
                assert response.status == 200

        thread = threading.Thread(target=callback)
        thread.start()
        requests.append(thread)
        return True

    code, verifier, redirect = auth._receive_authorization("client", auth.SCOPES, 5, browser, "nonce")
    requests[1].join(timeout=5)
    assert not requests[1].is_alive()
    assert code == "synthetic-code"
    assert redirect.startswith("http://127.0.0.1:")
    params = requests[0]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"] == [
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    ]
    assert set(params["scope"][0].split()) == set(auth.SCOPES)
    assert params["nonce"] == ["nonce"]


def test_connect_needs_consent_and_checks_granted_scopes(monkeypatch):
    monkeypatch.setattr(auth, "_receive_authorization", lambda *args: ("code", "verifier", "redirect"))
    cache = Cache()
    calls = []

    def post(url, data):
        calls.append((url, data))
        return {"access_token": "access", "refresh_token": "refresh",
                "scope": " ".join(auth.SCOPES), "expires_in": 3600}

    authorization = auth.GoogleAuthorization(
        "client", "secret", cache, post=post, verify_identity=lambda *args: "verified-subject")
    with pytest.raises(ValueError):
        authorization.connect(consent=False)
    assert calls == []
    authorization.connect(consent=True)
    assert calls[0][1]["code_verifier"] == "verifier"
    assert cache.value["refresh_token"] == "refresh"
    assert authorization.access_token() == "access"
    assert authorization.account_subject() == "verified-subject"
    denied = auth.GoogleAuthorization("client", "secret", Cache(), post=lambda *args: {
        "access_token": "access", "refresh_token": "refresh", "scope": auth.SCOPES[0]})
    with pytest.raises(auth.GoogleAuthError, match="permissions"):
        denied.connect(consent=True)
    assert denied.cache.value is None


def test_refresh_persists_rotated_credentials_and_disconnect_clears_on_failure():
    cache = Cache({"client_id": "client", "subject": "verified-subject", "access_token": "expired",
                   "expires_at": time.time() - 10, "refresh_token": "old"})
    calls = []

    def post(url, data):
        calls.append((url, data))
        if url == auth.REVOKE_URL:
            raise auth.GoogleAuthError("Offline")
        return {"access_token": "new", "refresh_token": "rotated", "expires_in": 3600}

    authorization = auth.GoogleAuthorization("client", "secret", cache, post=post)
    assert authorization.access_token() == "new"
    assert cache.value["refresh_token"] == "rotated"
    with pytest.raises(auth.GoogleAuthError):
        authorization.disconnect(revoke=True)
    assert cache.value is None
    assert calls[-1][1]["token"] == "rotated"


def test_cache_refuses_other_client():
    cache = Cache({"client_id": "other", "refresh_token": "secret"})
    authorization = auth.GoogleAuthorization("client", "secret", cache, post=lambda *args: None)
    with pytest.raises(auth.GoogleAuthError, match="Connect"):
        authorization.access_token()


def test_unbound_legacy_cache_requires_new_sign_in():
    cache = Cache({"client_id": "client", "refresh_token": "old", "access_token": "old",
                   "expires_at": time.time() + 3600})
    authorization = auth.GoogleAuthorization("client", "secret", cache)
    with pytest.raises(auth.GoogleAuthError):
        authorization.access_token()
    with pytest.raises(auth.GoogleAuthError):
        authorization.account_subject()


def test_legacy_scope_cache_is_accepted_only_for_original_write_mode():
    cache = Cache({"client_id": "client", "subject": "verified", "refresh_token": "old",
                   "access_token": "old", "expires_at": time.time() + 3600})
    assert auth.GoogleAuthorization("client", "secret", cache).access_token() == "old"
    with pytest.raises(auth.GoogleAuthError, match="permissions"):
        auth.GoogleAuthorization("client", "secret", cache, read_only=True).access_token()


def test_connect_rejects_account_switch_before_replacing_cache(monkeypatch):
    monkeypatch.setattr(auth, "_receive_authorization", lambda *args: ("code", "verifier", "redirect"))
    cache = Cache({"client_id": "client", "subject": "previous", "refresh_token": "old"})
    authorization = auth.GoogleAuthorization(
        "client", "secret", cache,
        post=lambda *args: {"access_token": "new", "refresh_token": "new",
                            "scope": " ".join(auth.SCOPES), "expires_in": 3600},
        verify_identity=lambda *args: "different",
    )
    with pytest.raises(auth.GoogleAuthError, match="does not match"):
        authorization.connect(consent=True, expected_subject="previous")
    assert cache.value["refresh_token"] == "old"
    assert authorization.account_subject() == "previous"


def test_signed_google_identity_verification_is_offline_and_checks_claims():
    pytest.importorskip("google.oauth2.id_token")
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from google.auth import crypt, jwt

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
    signer = crypt.RSASigner.from_string(private, key_id="test-key")
    claims = {"iss": "https://accounts.google.com", "aud": "client",
              "sub": "verified-subject", "nonce": "nonce", "iat": int(time.time()),
              "exp": int(time.time()) + 300}
    calls = []

    def request(url, method="GET"):
        calls.append((url, method))
        return SimpleNamespace(status=200, data=json.dumps({"test-key": public.decode()}).encode())

    def token(**updates):
        return jwt.encode(signer, dict(claims, **updates)).decode()

    assert auth._verify_identity(token(), "client", "nonce", request=request) == "verified-subject"
    assert calls == [(auth._CERTS_URL, "GET")]
    for bad in (
        token(aud="other"), token(iss="https://attacker.invalid"),
        token(nonce="other"), token(exp=int(time.time()) - 60), token(sub=""),
        token(azp="other"),
    ):
        with pytest.raises(auth.GoogleAuthError):
            auth._verify_identity(bad, "client", "nonce", request=request)
    parts = token().split(".")
    parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
    tampered = ".".join(parts)
    with pytest.raises(auth.GoogleAuthError):
        auth._verify_identity(tampered, "client", "nonce", request=request)


def test_identity_library_errors_do_not_expose_private_details(monkeypatch):
    id_token = pytest.importorskip("google.oauth2.id_token")
    from google.auth.exceptions import TransportError

    def fail(*args, **kwargs):
        raise TransportError("private token or account")

    monkeypatch.setattr(id_token, "verify_oauth2_token", fail)
    with pytest.raises(auth.GoogleAuthError, match="identity could not be verified") as error:
        auth._verify_identity("token", "client", "nonce")
    assert "private" not in str(error.value)


@pytest.mark.skipif(os.name != "nt", reason="DPAPI is available only on Windows")
def test_windows_dpapi_cache_encrypts_and_removes(tmp_path):
    cache = auth.WindowsTokenCache(tmp_path / "google.tokens")
    cache.save({"refresh_token": "synthetic-sensitive-token"})
    assert b"synthetic-sensitive-token" not in cache.path.read_bytes()
    assert cache.load() == {"refresh_token": "synthetic-sensitive-token"}
    cache.clear()
    assert cache.load() is None
