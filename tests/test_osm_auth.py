"""Tests for osm_auth — the one-time OSM OAuth 2.0 bootstrap.

Nothing here talks to openstreetmap.org: the PKCE maths, the authorize URL and
the token file are all local, and the code→token exchange is monkeypatched.
"""

import base64
import hashlib
import json
import shlex
from urllib.parse import parse_qs, urlparse

import pytest

from purchase_pipeline import osm_auth
from purchase_pipeline.osm_auth import (
    OOB_REDIRECT,
    authorize_url,
    load_token,
    main,
    pkce_pair,
    save_token,
)


@pytest.fixture(autouse=True)
def _no_osm_environment(monkeypatch):
    """A developer's exported $OSM_TOKEN or $OSM_CLIENT_ID must not leak in."""
    monkeypatch.delenv("OSM_TOKEN", raising=False)
    monkeypatch.delenv("OSM_CLIENT_ID", raising=False)


class TestPkce:
    def test_challenge_is_the_sha256_of_the_verifier(self):
        verifier, challenge = pkce_pair()
        want = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
        assert challenge == want

    def test_verifier_length_is_within_the_rfc_range(self):
        # RFC 7636 §4.1: 43..128 characters.
        verifier, _ = pkce_pair()
        assert 43 <= len(verifier) <= 128

    def test_no_padding_or_unsafe_characters(self):
        for value in pkce_pair():
            assert "=" not in value
            assert "+" not in value
            assert "/" not in value

    def test_each_call_is_fresh(self):
        assert pkce_pair()[0] != pkce_pair()[0]


class TestAuthorizeUrl:
    def _params(self, **kwargs):
        url = authorize_url("myclientid", challenge="thechallenge", **kwargs)
        return parse_qs(urlparse(url).query)

    def test_carries_the_pkce_challenge_with_s256(self):
        params = self._params()
        assert params["code_challenge"] == ["thechallenge"]
        assert params["code_challenge_method"] == ["S256"]

    def test_is_an_authorization_code_request(self):
        params = self._params()
        assert params["response_type"] == ["code"]
        assert params["client_id"] == ["myclientid"]

    def test_defaults_to_the_out_of_band_redirect(self):
        """A CLI has no callback server, so OSM shows the code for copy-paste."""
        assert self._params()["redirect_uri"] == [OOB_REDIRECT]

    def test_asks_only_for_write_api(self):
        """Least privilege: this token creates nodes and nothing else."""
        assert self._params()["scope"] == ["write_api"]

    def test_points_at_openstreetmap(self):
        assert urlparse(authorize_url("x", challenge="y")).netloc == "www.openstreetmap.org"

    def test_scopes_are_overridable(self):
        assert self._params(scopes=("write_api", "read_prefs"))["scope"] == ["write_api read_prefs"]


class TestTokenFile:
    def test_round_trip(self, tmp_path):
        path = tmp_path / "osm-token"
        save_token("abc123", path=path)
        assert load_token(path=path) == "abc123"

    def test_saved_private(self, tmp_path):
        path = tmp_path / "osm-token"
        save_token("abc123", path=path)
        assert path.stat().st_mode & 0o777 == 0o600

    def test_never_readable_by_others_even_briefly(self, tmp_path, monkeypatch):
        """Created 0600, not written world-readable and chmodded afterwards."""
        import os
        from pathlib import Path

        monkeypatch.setattr(Path, "chmod", lambda *a, **k: None)
        old = os.umask(0)
        try:
            path = tmp_path / "osm-token"
            save_token("abc123", path=path)
        finally:
            os.umask(old)
        assert path.stat().st_mode & 0o777 == 0o600

    def test_whitespace_is_stripped(self, tmp_path):
        path = tmp_path / "osm-token"
        path.write_text("abc123\n", encoding="utf-8")
        assert load_token(path=path) == "abc123"

    def test_missing_is_none(self, tmp_path):
        assert load_token(path=tmp_path / "nope") is None

    def test_environment_wins(self, tmp_path, monkeypatch):
        path = tmp_path / "osm-token"
        save_token("from-file", path=path)
        monkeypatch.setenv("OSM_TOKEN", "from-env")
        assert load_token(path=path) == "from-env"

    def test_creates_parent_directories(self, tmp_path):
        path = tmp_path / "config" / "inventory-md" / "osm-token"
        save_token("abc123", path=path)
        assert load_token(path=path) == "abc123"


@pytest.fixture
def tty(monkeypatch):
    """Pretend stdin is a terminal, so ``main`` asks for the code itself."""
    monkeypatch.setattr(osm_auth, "_stdin_is_tty", lambda: True)


@pytest.fixture
def no_tty(monkeypatch):
    """Stdin is not a terminal, as under Claude Code's ``!`` prefix: no prompting."""
    monkeypatch.setattr(osm_auth, "_stdin_is_tty", lambda: False)

    def _no_input(*a):
        raise EOFError

    monkeypatch.setattr("builtins.input", _no_input)


@pytest.mark.usefixtures("tty")
class TestMain:
    def test_prints_the_url_then_saves_the_exchanged_token(self, tmp_path, monkeypatch, capsys):
        path = tmp_path / "osm-token"
        seen = {}

        def _exchange(code, *, client_id, verifier, **kwargs):
            seen.update(code=code, client_id=client_id, verifier=verifier)
            return "tok-xyz"

        monkeypatch.setattr(osm_auth, "exchange_code", _exchange)
        monkeypatch.setattr("builtins.input", lambda *a: "  the-code  ")
        rc = main(["--client-id", "cid", "--token-path", str(path)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "oauth2/authorize" in out
        # The pasted code is stripped before use — a copy-paste carries spaces.
        assert seen["code"] == "the-code"
        assert seen["client_id"] == "cid"
        assert load_token(path=path) == "tok-xyz"

    def test_verifier_sent_to_the_exchange_matches_the_url_challenge(self, tmp_path, monkeypatch, capsys):
        """PKCE is pointless if the two halves come from different pairs."""
        path = tmp_path / "osm-token"
        seen = {}
        monkeypatch.setattr(osm_auth, "exchange_code", lambda code, **kw: seen.update(kw) or "tok")
        monkeypatch.setattr("builtins.input", lambda *a: "code")
        main(["--client-id", "cid", "--token-path", str(path)])
        out = capsys.readouterr().out

        url = next(line.strip() for line in out.splitlines() if "oauth2/authorize" in line)
        challenge = parse_qs(urlparse(url).query)["code_challenge"][0]
        expected = base64.urlsafe_b64encode(hashlib.sha256(seen["verifier"].encode("ascii")).digest())
        assert challenge == expected.decode().rstrip("=")

    def test_empty_code_is_refused(self, tmp_path, monkeypatch):
        path = tmp_path / "osm-token"
        monkeypatch.setattr("builtins.input", lambda *a: "   ")
        with pytest.raises(SystemExit):
            main(["--client-id", "cid", "--token-path", str(path)])
        assert not path.exists()

    def test_client_id_is_required(self, tmp_path):
        with pytest.raises(SystemExit):
            main(["--token-path", str(tmp_path / "osm-token")])

    def test_client_id_may_come_from_the_environment(self, tmp_path, monkeypatch, capsys):
        path = tmp_path / "osm-token"
        monkeypatch.setenv("OSM_CLIENT_ID", "env-cid")
        monkeypatch.setattr(osm_auth, "exchange_code", lambda code, **kw: "tok")
        monkeypatch.setattr("builtins.input", lambda *a: "code")
        assert main(["--token-path", str(path)]) == 0
        assert "env-cid" in capsys.readouterr().out

    def test_a_completed_interactive_run_leaves_no_verifier_behind(self, tmp_path, monkeypatch, capsys):
        path = tmp_path / "osm-token"
        monkeypatch.setattr(osm_auth, "exchange_code", lambda code, **kw: "tok")
        monkeypatch.setattr("builtins.input", lambda *a: "code")
        assert main(["--client-id", "cid", "--token-path", str(path)]) == 0
        assert load_token(path=path) == "tok"
        assert list(tmp_path.iterdir()) == [path]


class _FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


@pytest.fixture
def token_endpoint(monkeypatch):
    """Stand in for OSM's token endpoint; records every POST, never touches the network."""
    niquests = pytest.importorskip("niquests")

    calls = []
    endpoint = {"response": _FakeResponse(200, {"access_token": "tok-from-osm"}), "calls": calls}

    def _post(url, *, data, **kwargs):
        calls.append({"url": url, "data": dict(data)})
        return endpoint["response"]

    monkeypatch.setattr(niquests, "post", _post)
    return endpoint


def _challenge_in(out: str) -> str:
    url = next(line.strip() for line in out.splitlines() if "oauth2/authorize" in line)
    return parse_qs(urlparse(url).query)["code_challenge"][0]


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


@pytest.mark.usefixtures("no_tty")
class TestResumable:
    """Without a tty the flow is two invocations: print the URL, then ``--code``."""

    def test_first_run_prints_the_url_and_exits_cleanly(self, tmp_path, capsys):
        path = tmp_path / "osm-token"
        assert main(["--client-id", "cid", "--token-path", str(path)]) == 0
        out = capsys.readouterr().out
        assert "oauth2/authorize" in out
        assert "--code" in out
        assert not path.exists()

    def test_first_run_persists_a_private_verifier_matching_the_url(self, tmp_path, capsys):
        path = tmp_path / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        challenge = _challenge_in(capsys.readouterr().out)
        pending = osm_auth.pending_path(path)
        assert pending.stat().st_mode & 0o777 == 0o600
        assert _s256(json.loads(pending.read_text())["verifier"]) == challenge

    def test_pending_file_sits_next_to_the_token(self, tmp_path):
        path = tmp_path / "inventory-md" / "osm-token"
        assert osm_auth.pending_path(path).parent == path.parent

    def test_second_run_exchanges_with_the_stored_verifier(self, tmp_path, capsys, token_endpoint):
        path = tmp_path / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        challenge = _challenge_in(capsys.readouterr().out)

        # No --client-id the second time: it was stored with the verifier.
        assert main(["--code", "  the-code  ", "--token-path", str(path)]) == 0
        (call,) = token_endpoint["calls"]
        assert call["url"] == osm_auth.TOKEN_URL
        assert call["data"]["code"] == "the-code"
        assert call["data"]["client_id"] == "cid"
        assert call["data"]["redirect_uri"] == OOB_REDIRECT
        assert _s256(call["data"]["code_verifier"]) == challenge
        assert load_token(path=path) == "tok-from-osm"

    def test_second_run_removes_the_stored_verifier(self, tmp_path, token_endpoint):
        path = tmp_path / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        main(["--code", "c", "--token-path", str(path)])
        assert not osm_auth.pending_path(path).exists()
        assert list(tmp_path.iterdir()) == [path]

    def test_code_without_a_first_run_is_refused(self, tmp_path, token_endpoint):
        path = tmp_path / "osm-token"
        with pytest.raises(SystemExit):
            main(["--code", "c", "--token-path", str(path)])
        assert token_endpoint["calls"] == []
        assert not path.exists()

    def test_a_failed_exchange_keeps_the_verifier_for_a_retry(self, tmp_path, token_endpoint):
        """A mistyped code must not force the whole browser round-trip again."""
        path = tmp_path / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        token_endpoint["response"] = _FakeResponse(400, {"error": "invalid_grant"})
        with pytest.raises(SystemExit):
            main(["--code", "typo", "--token-path", str(path)])
        assert osm_auth.pending_path(path).exists()
        assert not path.exists()

    def test_a_different_client_id_on_the_second_run_is_refused(self, tmp_path, token_endpoint):
        """The code was issued to the first client; sending another id cannot work."""
        path = tmp_path / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        with pytest.raises(SystemExit):
            main(["--code", "c", "--client-id", "other", "--token-path", str(path)])
        assert token_endpoint["calls"] == []

    def test_a_new_first_run_replaces_the_stored_verifier(self, tmp_path, capsys, token_endpoint):
        """Only the most recently printed URL's code is accepted."""
        path = tmp_path / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        capsys.readouterr()
        main(["--client-id", "cid", "--token-path", str(path)])
        latest = _challenge_in(capsys.readouterr().out)
        main(["--code", "c", "--token-path", str(path)])
        assert _s256(token_endpoint["calls"][0]["data"]["code_verifier"]) == latest

    def test_env_client_id_does_not_count_against_the_stored_one(self, tmp_path, monkeypatch, token_endpoint):
        """$OSM_CLIENT_ID is a default for the first run, not a claim on the second."""
        path = tmp_path / "osm-token"
        monkeypatch.setenv("OSM_CLIENT_ID", "env-cid")
        main(["--client-id", "explicit-cid", "--token-path", str(path)])
        assert main(["--code", "c", "--token-path", str(path)]) == 0
        assert token_endpoint["calls"][0]["data"]["client_id"] == "explicit-cid"

    @pytest.mark.parametrize(
        "content", ["[]", "{}", '{"verifier": "v"}', '{"client_id": "c"}', '{"verifier": 1, "client_id": "c"}']
    )
    def test_a_wrongly_shaped_pending_file_is_reported_as_corrupt(self, tmp_path, token_endpoint, content):
        path = tmp_path / "osm-token"
        osm_auth.pending_path(path).write_text(content, encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            main(["--code", "c", "--token-path", str(path)])
        assert "corrupt" in str(exc.value.code)
        assert token_endpoint["calls"] == []

    def test_resume_hint_quotes_the_token_path(self, tmp_path, capsys):
        path = tmp_path / "with space" / "osm-token"
        main(["--client-id", "cid", "--token-path", str(path)])
        out = capsys.readouterr().out
        assert f"--token-path {shlex.quote(str(path))}" in out
