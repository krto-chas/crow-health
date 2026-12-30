"""Bounded manual collection for a single personal Garmin account."""

import argparse
import hashlib
import json
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from time import monotonic
from typing import Any

import httpx

from crow_health.garmin.schema import profile_json_payload
from crow_health.secrets import secret

HOST = "https://personal.connectapi.garmin.com"
TOKEN = "/personalapitoken-service/personal-api/personal-api-key/token"
ENDPOINTS = {
    "sleep": "/sleep-service/sleep/dailySleep",
    "pulse": "/wellness-service/wellness/dailyHeartRate",
    "hrv": "/hrv-service/hrv/{day}",
    "stress": "/usersummary-service/stats/stress/daily/{day}/{day}",
    "battery": "/wellness-service/wellness/bodyBattery/reports/daily",
}


class GarminError(Exception):
    """Sanitized errors only. Never expose a request, headers or response."""


class GarminClient:
    def __init__(self, http: httpx.Client, key: str):
        self._http = http
        self._key = key
        self._expires = 0.0
        self._token = ""

    def _request(self, method: str, path: str, authorization: str, params: dict[str, str]) -> bytes:
        try:
            with self._http.stream(
                method,
                HOST + path,
                params=params,
                headers={"Authorization": authorization, "Accept": "*/*"},
                follow_redirects=False,
            ) as response:
                if response.status_code == 401 and method == "GET":
                    raise PermissionError
                if response.status_code == 429:
                    wait = response.headers.get("Retry-After", "")
                    raise GarminError(
                        "Rate limited. Stop and retry later"
                        + (f" ({wait}s)" if wait.isdecimal() else "")
                    )
                if response.status_code == 204 and method == "GET":
                    return b""
                if response.status_code != 200:
                    raise GarminError(f"Garmin HTTP {response.status_code}")
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    data.extend(chunk)
                    if len(data) > 16 * 1024 * 1024:
                        raise GarminError("Response exceeds size limit")
                return bytes(data)
        except httpx.HTTPError:
            raise GarminError("Garmin connection failed") from None

    def _authenticate(self) -> None:
        raw = self._request("POST", TOKEN, "ApiKey " + self._key, {})
        try:
            token = raw.decode("ascii").strip()
            if token.startswith("{"):
                token = json.loads(token).get("access_token")
            if (
                not isinstance(token, str)
                or not token
                or len(token) > 16384
                or not token.isprintable()
                or " " in token
                or token.startswith("<")
            ):
                raise ValueError
        except ValueError:
            raise GarminError("Invalid token response") from None
        self._token = token
        self._expires = monotonic() + 23 * 3600

    def fetch(self, name: str, day: date) -> bytes:
        value = day.isoformat()
        path = ENDPOINTS[name].format(day=value)
        params: dict[str, str] = {}
        if name in ("sleep", "pulse"):
            params = {"date": value}
        if name == "battery":
            params = {"startDate": value, "endDate": value}
        for _ in range(2):
            if not self._token or monotonic() >= self._expires:
                self._authenticate()
            try:
                return self._request("GET", path, "Bearer " + self._token, params)
            except PermissionError:
                self._token = ""
        raise GarminError("Garmin authorization failed")


def _publish(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            try:
                os.link(tmp, path)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes() != data:
                    raise GarminError("Archive integrity mismatch") from None
        finally:
            temp.close()
            tmp.unlink(missing_ok=True)


def collect(client: GarminClient, name: str, day: date, root: Path | None = None) -> dict[str, Any]:
    raw = client.fetch(name, day)
    if not raw:
        return {"source": name, "status": "no_content"}
    try:
        payload = json.loads(raw)
        if payload is not None and not isinstance(payload, (list, dict)):
            raise ValueError
    except (ValueError, RecursionError):
        raise GarminError("Unexpected data format") from None
    if root is not None:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or (os.name == "posix" and root.stat().st_mode & 0o077):
            raise GarminError("Archive directory must be private (0700)")
        digest = hashlib.sha256(raw).hexdigest()
        _publish(root / (digest + ".json"), raw)
        manifest = {
            "source": name,
            "day": day.isoformat(),
            "sha256": digest,
            "bytes": len(raw),
            "received_at": datetime.now(UTC).isoformat(),
            "endpoint": ENDPOINTS[name],
        }
        record = json.dumps(manifest, sort_keys=True).encode()
        _publish(root / (hashlib.sha256(record).hexdigest() + ".manifest.json"), record)
    return profile_json_payload(name, payload).to_dict() | {
        "status": "empty" if payload in (None, [], {}) else "ok"
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    parser.add_argument("metrics", choices=tuple(ENDPOINTS), nargs="+")
    parser.add_argument(
        "--archive", type=Path, help="Explicitly persist response bytes in a private directory"
    )
    args = parser.parse_args()
    try:
        key = secret("CROW_HEALTH_GARMIN_KEY")
        if not key:
            parser.error("Configure CROW_HEALTH_GARMIN_KEY_FILE")
        with httpx.Client(timeout=20, trust_env=False) as http:
            client = GarminClient(http, key)
            for name in dict.fromkeys(args.metrics):
                print(json.dumps(collect(client, name, args.day, args.archive)))
    except GarminError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, ValueError, RecursionError):
        raise SystemExit("Check private files, permissions and response format") from None
