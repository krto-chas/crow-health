import hashlib
import json
from datetime import date

import httpx
import pytest

from crow_health.garmin.personal import ENDPOINTS, HOST, TOKEN, GarminClient, GarminError, collect
from crow_health.secrets import secret

DAY = date(2026, 12, 30)


def test_probe_and_archive(tmp_path):
    raw = b' { "sleep": [17, 9876543] }\n'
    requests = []

    def handler(req):
        requests.append(req)
        assert req.url.host == "personal.connectapi.garmin.com"
        if req.url.path == TOKEN:
            assert req.method == "POST" and req.headers["authorization"] == "ApiKey fake"
            return httpx.Response(200, text="test-token")
        assert req.headers["authorization"] == "Bearer test-token"
        assert str(DAY) in str(req.url)
        return httpx.Response(200, content=raw)

    root = tmp_path / "raw"
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = GarminClient(http, "fake")
        for metric in ENDPOINTS:
            result = collect(client, metric, DAY)
            assert "9876543" not in json.dumps(result)
        assert not root.exists()
        for _ in range(2):
            collect(client, "sleep", DAY, root)
        digest = hashlib.sha256(raw).hexdigest()
        path = root / (digest + ".json")
        assert path.read_bytes() == raw
        manifest = json.loads(next(root.glob("*.manifest.json")).read_text())
        assert manifest["sha256"] == digest
        assert "test-token" not in str(manifest)
        assert len(requests) == 8
        path.write_bytes(b"corrupt")
        with pytest.raises(GarminError, match="integrity"):
            collect(client, "sleep", DAY, root)
        assert path.read_bytes() == b"corrupt"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 302])
def test_errors_no_leak_or_redirect(status, tmp_path):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        if req.url.path == TOKEN:
            return httpx.Response(200, json={"access_token": "fake-token"})
        return httpx.Response(
            status, text="private response", headers={"Location": "https://example.org/"}
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as http,
        pytest.raises(GarminError) as error,
    ):
        collect(GarminClient(http, "fake"), "hrv", DAY, tmp_path / "raw")
    assert len(calls) == (4 if status == 401 else 2)
    assert all(url.startswith(HOST + "/") for url in calls)
    assert not list(tmp_path.iterdir())
    assert "private" not in str(error.value)


def test_renew_after_401():
    replies = iter(
        [
            httpx.Response(200, text="old"),
            httpx.Response(401),
            httpx.Response(200, text="new"),
            httpx.Response(204),
        ]
    )
    with httpx.Client(transport=httpx.MockTransport(lambda req: next(replies))) as http:
        assert collect(GarminClient(http, "fake"), "stress", DAY)["status"] == "no_content"


def test_secret_file(tmp_path, monkeypatch):
    path = tmp_path / "token"
    path.write_text("test\n")
    path.chmod(0o600)
    monkeypatch.setenv("CROW_TEST_KEY_FILE", str(path))
    assert secret("CROW_TEST_KEY") == "test"
    monkeypatch.setenv("CROW_TEST_KEY", "other")
    with pytest.raises(ValueError):
        secret("CROW_TEST_KEY")
