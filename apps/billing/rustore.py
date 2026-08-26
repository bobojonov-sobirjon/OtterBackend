"""RuStore Pay SDK helpers (auth token + subscription verification).

Android in-app purchases: Flutter buys in RuStore Pay SDK, then backend
verifies via Public API. No checkout URL — unlike Robokassa.
"""

from __future__ import annotations

import base64
import logging
from datetime import datetime, timezone as dt_timezone
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

AUTH_URL = "https://public-api.rustore.ru/public/auth"
CACHE_KEY = "billing:rustore:public_token"
# Refresh a bit before RuStore TTL ends.
TOKEN_SKEW_SECONDS = 60


class RuStoreError(Exception):
    """Provider / configuration / HTTP failure."""


class RuStoreVerificationError(RuStoreError):
    """Purchase not valid for activation."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _cfg(name: str, default: str = "") -> str:
    return str(getattr(settings, name, default) or default)


def is_configured() -> bool:
    return bool(
        _cfg("RUSTORE_KEY_ID")
        and _cfg("RUSTORE_PRIVATE_KEY")
        and _cfg("RUSTORE_PACKAGE_NAME")
    )


def is_sandbox() -> bool:
    return _cfg("RUSTORE_IS_SANDBOX", "1").lower() in ("1", "true", "yes")


def package_name() -> str:
    return _cfg("RUSTORE_PACKAGE_NAME")


def app_id() -> str:
    return _cfg("RUSTORE_APP_ID")


def _private_key_pem() -> bytes:
    raw = _cfg("RUSTORE_PRIVATE_KEY")
    # Support .env with literal \n
    pem = raw.replace("\\n", "\n").strip()
    if "BEGIN" not in pem:
        # RuStore console sometimes gives base64 body without PEM headers.
        pem = (
            "-----BEGIN PRIVATE KEY-----\n"
            + "\n".join(pem[i : i + 64] for i in range(0, len(pem), 64))
            + "\n-----END PRIVATE KEY-----"
        )
    return pem.encode("utf-8")


def _sign_auth_payload(key_id: str, timestamp: str) -> str:
    """SHA512withRSA over keyId+timestamp, Base64."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError as exc:  # pragma: no cover
        raise RuStoreError(
            "Установите пакет cryptography для подписи RuStore Public API."
        ) from exc

    private_key = serialization.load_pem_private_key(_private_key_pem(), password=None)
    message = f"{key_id}{timestamp}".encode("utf-8")
    signature = private_key.sign(message, padding.PKCS1v15(), hashes.SHA512())
    return base64.b64encode(signature).decode("ascii")


def _auth_timestamp() -> str:
    # RuStore examples use offset datetime; ±60s window.
    return datetime.now(dt_timezone.utc).astimezone().isoformat(timespec="milliseconds")


def fetch_public_token(*, force: bool = False) -> str:
    if not force:
        cached = cache.get(CACHE_KEY)
        if cached:
            return str(cached)

    if not is_configured():
        raise RuStoreError("RuStore ещё не настроена на сервере (проверьте .env).")

    key_id = _cfg("RUSTORE_KEY_ID")
    timestamp = _auth_timestamp()
    signature = _sign_auth_payload(key_id, timestamp)
    payload = {"keyId": key_id, "timestamp": timestamp, "signature": signature}

    try:
        resp = requests.post(AUTH_URL, json=payload, timeout=20)
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        logger.exception("rustore.auth_failed")
        raise RuStoreError(f"RuStore auth request failed: {exc}") from exc

    if resp.status_code >= 400 or str(data.get("code", "")).upper() != "OK":
        logger.error("rustore.auth_rejected status=%s body=%s", resp.status_code, data)
        raise RuStoreError(data.get("message") or "RuStore auth rejected")

    body = data.get("body") or {}
    token = body.get("jwe")
    if not token:
        raise RuStoreError("RuStore auth response without jwe token")

    ttl = int(body.get("ttl") or 900)
    cache.set(CACHE_KEY, token, max(ttl - TOKEN_SKEW_SECONDS, 60))
    logger.info("rustore.auth_ok ttl=%s", ttl)
    return str(token)


def _subscription_url(package: str, product_id: str, purchase_id: str) -> str:
    base = "https://public-api.rustore.ru/public"
    if is_sandbox():
        return f"{base}/sandbox/v4/subscription/{package}/{product_id}/{purchase_id}"
    return f"{base}/v4/subscription/{package}/{product_id}/{purchase_id}"


def _acknowledge_url(package: str, product_id: str, purchase_id: str) -> str:
    base = "https://public-api.rustore.ru/public"
    if is_sandbox():
        return f"{base}/sandbox/v2/subscription/{package}/{product_id}/{purchase_id}:acknowledge"
    return f"{base}/v2/subscription/{package}/{product_id}/{purchase_id}:acknowledge"


def _cancel_url(purchase_id: str) -> str:
    aid = app_id()
    if not aid:
        raise RuStoreError("RUSTORE_APP_ID не задан — отмена в RuStore невозможна.")
    base = "https://public-api.rustore.ru/public"
    if is_sandbox():
        return f"{base}/sandbox/v1/applications/{aid}/subscriptions/{purchase_id}:cancel"
    return f"{base}/v1/applications/{aid}/subscriptions/{purchase_id}:cancel"


def _get_with_token(url: str) -> dict[str, Any]:
    token = fetch_public_token()
    headers = {"Public-Token": token, "Content-Type": "application/json"}
    try:
        resp = requests.get(url, headers=headers, timeout=25)
        if resp.status_code == 401:
            token = fetch_public_token(force=True)
            headers["Public-Token"] = token
            resp = requests.get(url, headers=headers, timeout=25)
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        logger.exception("rustore.request_failed url=%s", url)
        raise RuStoreError(f"RuStore request failed: {exc}") from exc

    if resp.status_code == 404 or str(data.get("message", "")).lower().find("not found") >= 0:
        raise RuStoreVerificationError("PURCHASE_NOT_FOUND", "Purchase not found in RuStore.")

    if resp.status_code >= 400 or str(data.get("code", "")).upper() == "ERROR":
        logger.warning("rustore.verify_failed status=%s body=%s", resp.status_code, data)
        raise RuStoreVerificationError(
            "VERIFICATION_FAILED",
            data.get("message") or "RuStore verification failed",
        )
    return data


def get_subscription(
    *,
    package_name: str,
    product_id: str,
    purchase_id: str,
) -> dict[str, Any]:
    """GET v4 subscription data. Returns RuStore `body` dict."""
    url = _subscription_url(package_name, product_id, purchase_id)
    data = _get_with_token(url)
    body = data.get("body")
    if not isinstance(body, dict):
        raise RuStoreVerificationError("VERIFICATION_FAILED", "Empty RuStore subscription body")
    logger.info(
        "rustore.verify_ok product=%s purchase=%s paymentState=%s autoRenewing=%s",
        product_id,
        purchase_id,
        body.get("paymentState"),
        body.get("autoRenewing"),
    )
    return body


def acknowledge_subscription(
    *,
    package_name: str,
    product_id: str,
    purchase_id: str,
) -> None:
    """Best-effort acknowledge after successful backend activation."""
    url = _acknowledge_url(package_name, product_id, purchase_id)
    token = fetch_public_token()
    headers = {"Public-Token": token, "Content-Type": "application/json"}
    try:
        resp = requests.post(url, headers=headers, timeout=20)
        if resp.status_code == 401:
            headers["Public-Token"] = fetch_public_token(force=True)
            resp = requests.post(url, headers=headers, timeout=20)
        if resp.status_code >= 400:
            logger.warning(
                "rustore.acknowledge_failed status=%s body=%s",
                resp.status_code,
                resp.text[:500],
            )
        else:
            logger.info("rustore.acknowledge_ok purchase=%s", purchase_id)
    except requests.RequestException:
        logger.exception("rustore.acknowledge_error purchase=%s", purchase_id)


def cancel_remote_subscription(*, purchase_id: str) -> None:
    """Disable auto-renew in RuStore (premium remains until expiry)."""
    url = _cancel_url(purchase_id)
    token = fetch_public_token()
    headers = {"Public-Token": token, "Content-Type": "application/json"}
    try:
        resp = requests.patch(url, headers=headers, timeout=20)
        if resp.status_code == 401:
            headers["Public-Token"] = fetch_public_token(force=True)
            resp = requests.patch(url, headers=headers, timeout=20)
    except requests.RequestException as exc:
        raise RuStoreError(f"RuStore cancel failed: {exc}") from exc

    if resp.status_code >= 400:
        try:
            data = resp.json()
            msg = data.get("message") or resp.text
        except ValueError:
            msg = resp.text
        raise RuStoreError(msg or "RuStore cancel rejected")
    logger.info("rustore.cancel_ok purchase=%s", purchase_id)


def millis_to_datetime(value: str | int | None):
    if value is None or value == "":
        return None
    from django.utils import timezone

    ms = int(value)
    return datetime.fromtimestamp(ms / 1000.0, tz=dt_timezone.utc).astimezone(
        timezone.get_current_timezone()
    )


def assert_purchase_payable(body: dict[str, Any], *, expected_user_id: int | str | None = None) -> None:
    """Validate RuStore body before granting premium."""
    payment_state = body.get("paymentState")
    # 1 = paid, 2 = free trial. Missing often means cancelled/expired.
    if payment_state not in (1, 2, "1", "2"):
        raise RuStoreVerificationError(
            "VERIFICATION_FAILED",
            f"paymentState={payment_state} is not payable",
        )

    expiry = millis_to_datetime(body.get("expiryTimeMillis"))
    if expiry is not None:
        from django.utils import timezone

        if expiry <= timezone.now():
            raise RuStoreVerificationError("SUBSCRIPTION_EXPIRED", "RuStore subscription already expired")

    external = body.get("externalAccountId")
    if expected_user_id is not None and external not in (None, ""):
        if str(external) != str(expected_user_id):
            logger.warning(
                "rustore.external_account_mismatch expected=%s got=%s",
                expected_user_id,
                external,
            )
            raise RuStoreVerificationError(
                "VERIFICATION_FAILED",
                "Purchase belongs to another account (externalAccountId mismatch)",
            )
