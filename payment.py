import asyncio
import base64
import io
import logging
import os
from pathlib import Path
from typing import Any, Awaitable, Callable

import requests
from aiogram.types import BufferedInputFile, FSInputFile

try:
    import qrcode
except ImportError:
    qrcode = None

logger = logging.getLogger(__name__)
QR_TTL_SECONDS = 120


def get_paylink_config() -> tuple[str, str]:
    raw_url = (os.getenv("PAYLINK_API_URL") or "").strip().rstrip("/")
    api_key = (os.getenv("PAYLINK_API_KEY") or "").strip()
    if not raw_url or not api_key:
        raise RuntimeError("Missing PAYLINK_API_URL or PAYLINK_API_KEY in .env")

    if raw_url.endswith("/api"):
        raw_url = raw_url[:-4]

    return raw_url, api_key


def _paylink_headers() -> dict[str, str]:
    _, api_key = get_paylink_config()
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def _post_paylink_sync(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    base_url, _ = get_paylink_config()
    clean_path = path if path.startswith("/") else f"/{path}"
    url = f"{base_url}{clean_path}"
    res = requests.post(url, json=payload, headers=_paylink_headers(), timeout=20)
    res.raise_for_status()
    return res.json()


async def generate_qr(amount: float, currency: str = "USD") -> dict[str, Any]:
    payload = {
        "amount": round(float(amount), 2),
        "currency": currency.upper(),
    }
    return await asyncio.to_thread(_post_paylink_sync, "/api/aba/generate-qr", payload)


async def check_payment(tran_id: str, md5: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"tranId": tran_id}
    if md5:
        payload["md5"] = md5
    return await asyncio.to_thread(_post_paylink_sync, "/api/aba/check-payment", payload)


def extract_tran_id(data: dict[str, Any]) -> str | None:
    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    for key in ("tranId", "transactionId", "tran_id", "transaction_id", "order_id", "id"):
        val = data.get(key) or nested.get(key)
        if val:
            return str(val)
    return None


def extract_md5(data: dict[str, Any]) -> str | None:
    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    val = data.get("md5") or nested.get("md5")
    return str(val).strip() if val else None


def extract_qr_string(data: dict[str, Any]) -> str | None:
    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    for key in ("qrString", "qr_string", "emv", "khqr", "payload"):
        val = data.get(key) or nested.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def extract_status(data: dict[str, Any]) -> str:
    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    for container in (data, nested):
        for flag_key in ("paid", "is_paid", "isPaid"):
            if container.get(flag_key) is True:
                return "paid"

    raw = (
        data.get("status")
        or data.get("payment_status")
        or nested.get("status")
        or nested.get("payment_status")
        or ""
    )
    return str(raw).strip().lower()


def _render_qr_png(qr_text: str, order_id: int) -> BufferedInputFile | None:
    if qrcode is None:
        return None
    try:
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=4,
        )
        qr.add_data(qr_text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return BufferedInputFile(buf.getvalue(), filename=f"khqr_order_{order_id}.png")
    except Exception:
        return None


def qr_photo_from_paylink_response(data: dict[str, Any], order_id: int) -> BufferedInputFile | None:
    if not isinstance(data, dict):
        return None

    qr_string = extract_qr_string(data)
    if qr_string:
        rendered = _render_qr_png(qr_string, order_id)
        if rendered:
            return rendered

    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    for key in ("qr_image", "qrImage", "qr_base64", "qrBase64", "image_base64", "qr"):
        raw = data.get(key) or nested.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        b64 = raw.split(",", 1)[1] if "," in raw and "base64" in raw else raw
        try:
            img_bytes = base64.b64decode(b64, validate=False)
            if img_bytes:
                return BufferedInputFile(img_bytes, filename=f"qr_order_{order_id}.png")
        except Exception:
            continue

    return None


def get_merchant_qr_photo(order_id: int, amount: float) -> FSInputFile | BufferedInputFile | None:
    qr_path_raw = os.getenv("MERCHANT_QR_PATH", "").strip()
    if qr_path_raw:
        qr_file = Path(qr_path_raw)
        if not qr_file.is_absolute():
            qr_file = Path(__file__).with_name(qr_path_raw)
        if qr_file.exists() and qr_file.is_file():
            return FSInputFile(str(qr_file))

    if qrcode is None:
        return None

    payload = f"NEXUSFLURY|ORDER:{order_id}|AMT:{amount:.2f}|TTL:120S"
    return _render_qr_png(payload, order_id)


async def wait_for_paid_and_fulfill(
    tran_id: str,
    on_paid: Callable[[dict[str, Any]], Awaitable[None]],
    on_terminal_fail: Callable[[str], Awaitable[None]] | None = None,
    interval_sec: int = 5,
    max_attempts: int = 24,
    md5: str | None = None,
) -> bool:
    for attempt in range(1, max_attempts + 1):
        try:
            data = await check_payment(tran_id, md5=md5)
        except Exception as exc:
            logger.warning("PayLink check_payment failed (tran_id=%s, attempt=%s): %s", tran_id, attempt, exc)
            await asyncio.sleep(interval_sec)
            continue

        status = extract_status(data)
        logger.info("PayLink poll tran_id=%s attempt=%s status=%s", tran_id, attempt, status or "empty")
        if status in {"paid", "success", "completed", "approved"}:
            await on_paid(data)
            return True

        if status in {"failed", "expired", "cancelled", "canceled"}:
            if on_terminal_fail:
                await on_terminal_fail(status)
            return False

        await asyncio.sleep(interval_sec)

    logger.warning("PayLink poll timeout for tran_id=%s after %s attempts", tran_id, max_attempts)
    if on_terminal_fail:
        await on_terminal_fail("timeout")
    return False
