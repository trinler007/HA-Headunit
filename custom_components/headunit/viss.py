"""Verbindung zu LIVIs API ab v11 (COVESA VISS über HTTPS, Port 6443).

LIVI erzeugt sein Zertifikat bei jedem Start neu (selbst signiert), der Schlüssel bleibt.
Vertraut wird deshalb über den Pin (sha256 des öffentlichen Schlüssels), wie bei
`livi-core api --pin`: Ein eigener TLS-Handshake holt das Zertifikat und prüft den Pin;
danach sichert aiohttp jede Verbindung über den Fingerabdruck genau dieses Zertifikats
ab. Startet LIVI neu (neues Zertifikat), schlägt der Fingerabdruck fehl, und der Pin
wird erneut geprüft.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from typing import Any

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import serialization

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 6443
FEED = "/_livi/feed"


def viss_value(value: Any) -> Any:
    """VISS erwartet bei set jeden Wert als Text: 40 → "40", True → "true"."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [viss_value(v) for v in value]
    return value


class PinMismatch(aiohttp.ClientError):
    """Zertifikat von LIVI passt nicht zum erwarteten Pin."""


class TokenRejected(aiohttp.ClientError):
    """LIVI lehnt das Token ab (abgelaufen, falscher Schlüssel, fehlender Scope)."""


def pin_of_der(der: bytes) -> str:
    cert = x509.load_der_x509_certificate(der)
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return "sha256//" + base64.b64encode(hashlib.sha256(spki).digest()).decode()


class VissClient:
    def __init__(self, session: aiohttp.ClientSession, ssl_ctx: Any, host: str,
                 token: str, pin: str, port: int = DEFAULT_PORT, timeout: float = 3.0) -> None:
        self._session = session
        self._ssl = ssl_ctx
        self.base = f"https://{host}:{port}"
        self.token = token
        self.pin = pin
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self.refused: list[str] = []
        self._fingerprint: aiohttp.Fingerprint | None = None

    async def async_trust(self) -> None:
        """Zertifikat holen, gegen den Pin prüfen, Fingerabdruck für aiohttp merken."""
        host, port = self.base.removeprefix("https://").rsplit(":", 1)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host.strip("[]"), int(port), ssl=self._ssl,
                                    server_hostname=host.strip("[]")),
            timeout=self._timeout.total,
        )
        try:
            sslobj = writer.get_extra_info("ssl_object")
            der = sslobj.getpeercert(binary_form=True) if sslobj else None
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):
                pass
        if not der:
            raise PinMismatch("kein Zertifikat von LIVI")
        got = pin_of_der(der)
        if got != self.pin:
            raise PinMismatch(f"Zertifikat passt nicht zum Pin ({got})")
        self._fingerprint = aiohttp.Fingerprint(hashlib.sha256(der).digest())

    async def _request(self, method: str, path: str, data: Any = None,
                       auth: bool = True) -> tuple[int, Any]:
        for attempt in (1, 2):
            if self._fingerprint is None:
                await self.async_trust()
            try:
                return await self._do(method, path, data, auth)
            except aiohttp.ServerFingerprintMismatch:
                # LIVI neu gestartet: neues Zertifikat – Pin erneut prüfen, einmal wiederholen
                self._fingerprint = None
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    async def _do(self, method: str, path: str, data: Any, auth: bool) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {self.token}"} if auth else {}
        async with self._session.request(
            method, self.base + path, json=data, headers=headers,
            ssl=self._fingerprint, timeout=self._timeout,
        ) as resp:
            try:
                body = await resp.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError):
                body = None
            if resp.status == 401:
                raise TokenRejected(_reason(body) or "HTTP 401")
            return resp.status, body

    async def feed(self, values: dict[str, Any]) -> bool:
        """Fahrzeugwerte (Scope provide). Einzelne ungültige Werte lehnt LIVI ab, der
        Rest gilt trotzdem – das zählt als Erfolg, die Ablehnungen stehen in refused."""
        status, body = await self._request("POST", FEED, values)
        self.refused = []
        if status < 300:
            return True
        reason = _reason(body)
        if status == 400 and reason and "invalid" in str((body or {}).get("error", {})).lower():
            self.refused = [line for line in reason.splitlines() if line.strip()]
            return True
        raise aiohttp.ClientResponseError(
            aiohttp.RequestInfo(self.base + FEED, "POST", {}),  # type: ignore[arg-type]
            (), status=status, message=reason or f"HTTP {status}",
        )

    async def set_many(self, values: dict[str, Any]) -> bool:
        """LIVIs eigene Signale (Scope actuate) in einer Anfrage."""
        data = {"data": [{"path": p, "value": viss_value(v)} for p, v in values.items()]}
        status, body = await self._request("POST", "/", data)
        if status < 300:
            return True
        raise aiohttp.ClientResponseError(
            aiohttp.RequestInfo(self.base + "/", "POST", {}),  # type: ignore[arg-type]
            (), status=status, message=_reason(body) or f"HTTP {status}",
        )

    async def get(self, path: str) -> Any:
        """Einen Wert lesen (ohne Token). VISS liefert Werte als Text."""
        status, body = await self._request("GET", "/" + path.replace(".", "/"), auth=False)
        if status >= 300 or not isinstance(body, dict):
            return None
        data = body.get("data")
        if isinstance(data, list):
            data = data[0] if data else None
        dp = (data or {}).get("dp") if isinstance(data, dict) else None
        if isinstance(dp, list):
            dp = dp[0] if dp else None
        return dp.get("value") if isinstance(dp, dict) else None


def _reason(body: Any) -> str | None:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("description") or err.get("message") or err.get("reason") or err)
        if err:
            return str(err)
    return None
