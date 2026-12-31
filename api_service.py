import logging
import os
import time
from typing import Any
import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_URL = (
    os.getenv("KAIZE_API_URL")
    or os.getenv("KAIZE_API_BASE_URL")
    or "https://kaizetopup.com/api/v1"
).strip().rstrip("/")

API_KEY = (os.getenv("KAIZE_API_KEY") or "").strip()


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "KaiPluckTopupBot/1.0",
    }
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    return headers


def _is_ok_response(data: dict[str, Any], status_code: int) -> bool:
    if status_code >= 400:
        return False
    if "ok" in data:
        return bool(data.get("ok"))
    if "success" in data:
        return bool(data.get("success"))
    return True


def _call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout: int = 40,
) -> dict[str, Any]:
    if not API_KEY:
        return {"ok": False, "error": "missing_api_key", "message": "Missing KAIZE_API_KEY in .env"}

    clean_path = path if path.startswith("/") else f"/{path}"
    url = f"{BASE_URL}{clean_path}"
    last_err = "no_answer"

    for _ in range(4):
        try:
            res = requests.request(
                method,
                url,
                json=body,
                headers=_headers(),
                timeout=timeout,
            )
            if res.status_code == 429 or res.status_code >= 500:
                retry_after = res.headers.get("Retry-After", "4")
                delay = int(retry_after) if str(retry_after).isdigit() else 4
                time.sleep(max(1, min(delay, 20)))
                continue

            try:
                data = res.json()
            except ValueError:
                return {
                    "ok": False,
                    "error": f"http_{res.status_code}",
                    "message": res.text[:250] or "Invalid JSON",
                }

            if isinstance(data, dict):
                ok = _is_ok_response(data, res.status_code)
                data.setdefault("ok", ok)
                if not ok:
                    logger.warning("Kaize %s %s failed (%s): %s", method, clean_path, res.status_code, data)
                return data
            return {"ok": False, "error": "invalid_json", "message": "Non-object JSON response"}
        except requests.RequestException as exc:
            last_err = str(exc)
            time.sleep(3)

    return {
        "ok": False,
        "error": "no_answer",
        "message": f"{last_err} — Try again later with the same reference.",
    }


def _find_balance(payload: dict[str, Any]) -> tuple[Any, str]:
    containers: list[dict[str, Any]] = [payload]
    for k in ("data", "user", "account", "profile", "wallet"):
        sub = payload.get(k)
        if isinstance(sub, dict):
            containers.append(sub)
            for k2 in ("wallet", "balance_info"):
                sub2 = sub.get(k2)
                if isinstance(sub2, dict):
                    containers.append(sub2)

    bal = None
    currency = None
    for obj in containers:
        if bal is None:
            for key in ("balance", "credit", "credits", "amount", "usd_balance"):
                if obj.get(key) is not None and str(obj.get(key)).strip() != "":
                    bal = obj.get(key)
                    break
        if currency is None:
            for key in ("currency", "curr", "unit"):
                if obj.get(key) is not None and str(obj.get(key)).strip() != "":
                    currency = obj.get(key)
                    break

    return bal, str(currency or "USD").strip().upper()


def get_profile() -> dict[str, Any]:
    data = _call("GET", "/me", timeout=15)
    if data.get("ok") is False:
        return {
            "status": "ERROR",
            "message": data.get("message") or data.get("error") or "Request failed",
            "raw": data,
        }
    return data


def get_kaize_balance_summary() -> tuple[str, dict[str, Any]]:
    data = get_profile()
    if str(data.get("status", "")).upper() == "ERROR":
        return f"Error ({data.get('message', 'Unknown error')})", {}

    bal, currency = _find_balance(data)
    if bal is not None:
        bal_str = str(bal).strip()
        if currency == "USD" and not bal_str.startswith("$"):
            return f"Kaize: ${bal_str}", data
        return f"Kaize: {bal_str} {currency}", data

    return "Connected (No balance key found)", data


# Backward-compatible alias until bot.py import is updated
get_bay2game_balance_summary = get_kaize_balance_summary


def get_kaize_products() -> dict[str, Any]:
    return _call("GET", "/products", timeout=20)


def get_kaize_robux_stock() -> int | None:
    data = _call("GET", "/stock", timeout=15)
    if data.get("ok") is True and data.get("robux") is not None:
        try:
            return int(data["robux"])
        except (TypeError, ValueError):
            return None
    return None


def check_account_name(
    product: str,
    account: str,
    zone: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "product": product.strip(),
        "account": account.strip(),
    }
    if zone and zone.strip():
        payload["zone"] = zone.strip()
    return _call("POST", "/check", body=payload, timeout=20)


def _split_product_package(product_code: str) -> tuple[str, str]:
    raw = (product_code or "").strip()
    for sep in (":", "/", "|", "__"):
        if sep in raw:
            prod, pkg = raw.split(sep, 1)
            return prod.strip().lower(), pkg.strip()

    low = raw.lower()
    if low.startswith("robux"):
        return "robux", raw
    if low.startswith("mlbb") or low.startswith("ml_"):
        return "mlbb", raw
    if low.startswith("ff_") or low.startswith("freefire"):
        return "freefire", raw
    return "robux", raw


def create_order(
    product_code: str,
    player_id: str,
    zone_id: str | None = None,
    ref_id: str | None = None,
    amount: int | None = None,
    max_price: float | str | None = None,
    poll_timeout_sec: int = 120,
) -> dict[str, Any]:
    if not API_KEY:
        return {
            "success": False,
            "status": "FAILED",
            "message": "Missing KAIZE_API_KEY in .env",
        }

    base_ref = (ref_id or "ORD").strip()
    unique_ref = f"{base_ref}-{int(time.time())}"
    product, package = _split_product_package(product_code)

    body: dict[str, Any] = {
        "reference": unique_ref,
        "product": product,
        "account": str(player_id).strip(),
    }
    if amount is not None:
        body["amount"] = int(amount)
    elif package:
        body["package"] = package

    if zone_id and str(zone_id).strip():
        body["zone"] = str(zone_id).strip()
    if max_price is not None:
        body["max_price"] = str(max_price)

    res = _call("POST", "/orders", body=body, timeout=40)
    if res.get("ok") is not True:
        err_code = res.get("error") or "order_failed"
        msg = res.get("message") or str(err_code)
        return {
            "success": False,
            "status": "FAILED",
            "message": str(msg),
            "external_ref": unique_ref,
            "raw": res,
        }

    order = res.get("order") if isinstance(res.get("order"), dict) else {}
    order_id = str(order.get("id") or "").strip()

    deadline = time.monotonic() + poll_timeout_sec
    while order_id and not bool(order.get("final")) and time.monotonic() < deadline:
        time.sleep(7)
        poll = _call("GET", f"/orders/{order_id}", timeout=30)
        if poll.get("ok") is True and isinstance(poll.get("order"), dict):
            order = poll["order"]

    status_txt = str(order.get("status") or "").strip().lower()
    is_final = bool(order.get("final"))
    is_ok = status_txt in {"completed", "success", "paid", "delivered"} or (
        is_final and status_txt not in {"failed", "cancelled", "canceled", "refunded", "error"}
    )

    return {
        "success": is_ok,
        "status": "COMPLETED" if is_ok else "FAILED",
        "external_ref": order_id or unique_ref,
        "message": str(order.get("message") or status_txt or "pending"),
        "raw": order or res,
    }
