"""Local browser app for ShopSmart; uses only the Python standard library."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import hmac
import json
from pathlib import Path
import secrets
from threading import Lock
from urllib.parse import parse_qs, unquote, urlparse

import analytics
import inventory
import sales

APP_DIR = Path(__file__).resolve().parent
FRONTEND = APP_DIR / "code.html"
HOST, PORT = "127.0.0.1", 8000
STAFF_FILE = APP_DIR / "data" / "staff.json"
SALE_OWNERS_FILE = APP_DIR / "data" / "sale_owners.json"
SALE_REQUESTS_FILE = APP_DIR / "data" / "sale_requests.json"
SESSIONS: dict[str, tuple[str, datetime]] = {}
PIN_ITERATIONS = 180_000
SALES_LOCK = Lock()


def _pin_record(pin: str) -> dict:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), PIN_ITERATIONS).hex()
    return {"salt": salt, "hash": digest}


def _staff() -> list[dict]:
    STAFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not STAFF_FILE.exists():
        starter = [
            {"user_id": "manager", "name": "Store Manager", "role": "manager", "counter": None, "pin": _pin_record("6428")},
            *[
                {"user_id": f"counter{i}", "name": f"Counter {i}", "role": "counter", "counter": i, "pin": _pin_record(f"{1000+i}")}
                for i in range(1, 4)
            ],
        ]
        STAFF_FILE.write_text(json.dumps(starter, indent=2), encoding="utf-8")
    records = json.loads(STAFF_FILE.read_text(encoding="utf-8"))
    if not isinstance(records, list) or len(records) != 4:
        raise ValueError(f"{STAFF_FILE} must contain a manager and three counter accounts.")
    return records


def _sale_owners() -> dict[str, str]:
    if not SALE_OWNERS_FILE.exists():
        return {}
    value = json.loads(SALE_OWNERS_FILE.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{SALE_OWNERS_FILE} must contain a JSON object.")
    return value


def _store_sale_owner(bill_number: str, user_id: str) -> None:
    owners = _sale_owners()
    owners[bill_number] = user_id
    sales._atomic_write_bytes(SALE_OWNERS_FILE, json.dumps(owners, indent=2).encode("utf-8"))


def _sale_requests() -> dict:
    if not SALE_REQUESTS_FILE.exists():
        return {}
    value = json.loads(SALE_REQUESTS_FILE.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{SALE_REQUESTS_FILE} must contain a JSON object.")
    return value


def _store_sale_request(request_id: str, bill_number: str, user_id: str) -> None:
    records = _sale_requests()
    records[request_id] = {"bill_number": bill_number, "user_id": user_id}
    sales._atomic_write_bytes(SALE_REQUESTS_FILE, json.dumps(records, indent=2).encode("utf-8"))


def _rollback_checkout(snapshots: dict[Path, bytes | None], bill_number: str) -> None:
    failures = []
    for path, snapshot in snapshots.items():
        try:
            sales._restore_file_snapshot(path, snapshot, bill_number)
        except sales.SalesRollbackError as exc:
            failures.append(str(exc))
    if failures:
        raise sales.SalesRollbackError("; ".join(failures))


def _reset_sales_history() -> None:
    """Clear sales, ownership, and replay records, restoring all files on failure."""
    old_sales = sales.load_sales()
    snapshots = {
        SALE_OWNERS_FILE: SALE_OWNERS_FILE.read_bytes() if SALE_OWNERS_FILE.exists() else None,
        SALE_REQUESTS_FILE: SALE_REQUESTS_FILE.read_bytes() if SALE_REQUESTS_FILE.exists() else None,
    }
    try:
        sales.save_sales([])
        sales._atomic_write_bytes(SALE_OWNERS_FILE, b"{}\n")
        sales._atomic_write_bytes(SALE_REQUESTS_FILE, b"{}\n")
    except OSError as reset_error:
        try:
            sales.save_sales(old_sales)
            for path, snapshot in snapshots.items():
                sales._restore_file_snapshot(path, snapshot, "history reset")
        except OSError as rollback_error:
            raise sales.SalesRollbackError(
                f"Sales history reset failed and rollback could not restore data: {rollback_error}"
            ) from reset_error
        raise


def _receipt_with_counter(bill: dict, counter_name: str) -> str:
    receipt = sales.format_receipt(bill)
    return receipt.replace(f"Date: {bill['date']}\n", f"Date: {bill['date']}\nCounter: {counter_name}\n", 1)


def _verify_pin(user: dict, pin: str) -> bool:
    record = user.get("pin", {})
    try:
        candidate = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(record["salt"]), PIN_ITERATIONS).hex()
    except (KeyError, ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, str(record.get("hash", "")))


def _session_user(handler) -> dict | None:
    cookie = handler.headers.get("Cookie", "")
    token = next((part.split("=", 1)[1] for part in cookie.split(";") if part.strip().startswith("shopsmart_session=")), None)
    if not token or token not in SESSIONS:
        return None
    user_id, expires = SESSIONS[token]
    if datetime.now(timezone.utc) >= expires:
        SESSIONS.pop(token, None)
        return None
    return next((u for u in _staff() if u["user_id"] == user_id), None)


class ShopSmartHandler(BaseHTTPRequestHandler):
    server_version = "ShopSmart/1.0"

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def _send(self, status: int, body: bytes, content_type="application/json; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value, extra=None):
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), extra=extra)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise ValueError("Request body is too large.")
        payload = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
        return payload

    def _state(self, user=None):
        products = inventory.load_products()
        sales_history = sales.load_sales()
        owners = _sale_owners()
        if user and user["role"] == "counter":
            sales_history = [sale for sale in sales_history if owners.get(sale["bill_number"]) == user["user_id"]]
        counter_names = {account["user_id"]: account["name"] for account in _staff()}
        return {
            "products": products,
            "sales": sales_history,
            "analytics": analytics.calculate_analytics(sales_history, products),
            "today": date.today().isoformat(),
            "discount_rate": sales.DISCOUNT_RATE,
            "tax_rate": sales.TAX_RATE,
            "sale_counters": {
                sale["bill_number"]: counter_names.get(owners.get(sale["bill_number"]), "Counter not recorded")
                for sale in sales_history
            },
            "user": {key: user.get(key) for key in ("user_id", "name", "role", "counter")} if user else None,
        }

    def do_HEAD(self):
        if self.path in ("/", "/index.html"):
            try:
                body = FRONTEND.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
            except OSError as exc:
                self._json(500, {"error": f"Cannot open Stitch frontend: {exc}"})
        else:
            self._json(404, {"error": "Not found."})

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/" or parsed.path == "/index.html":
            try:
                self._send(200, FRONTEND.read_bytes(), "text/html; charset=utf-8")
            except OSError as exc:
                self._json(500, {"error": f"Cannot open Stitch frontend: {exc}"})
            return
        try:
            if parsed.path == "/api/login-options":
                self._json(200, [{"user_id": u["user_id"], "name": u["name"], "role": u["role"], "counter": u["counter"]} for u in _staff()])
                return
            if parsed.path == "/api/session":
                user = _session_user(self)
                if user:
                    self._json(200, {"user": {key: user.get(key) for key in ("user_id", "name", "role", "counter")}})
                else:
                    self._json(401, {"error": "Sign in required."})
                return
            user = _session_user(self)
            if not user:
                self._json(401, {"error": "Sign in required."})
                return
            if parsed.path == "/api/state":
                self._json(200, self._state(user))
            elif parsed.path == "/api/staff":
                if user["role"] != "manager":
                    self._json(403, {"error": "Manager access required."})
                    return
                self._json(200, [{key: u.get(key) for key in ("user_id", "name", "role", "counter")} for u in _staff()])
            elif parsed.path == "/api/reports/daily":
                if user["role"] != "manager":
                    self._json(403, {"error": "Reports are available to the manager."})
                    return
                params = parse_qs(parsed.query)
                target = params.get("date", [date.today().isoformat()])[0]
                data = self._state(user)
                self._json(200, analytics.generate_daily_report(data["sales"], target, data["products"]))
            elif parsed.path == "/api/reports/daily.txt":
                if user["role"] != "manager":
                    self._json(403, {"error": "Reports are available to the manager."})
                    return
                params = parse_qs(parsed.query)
                target = params.get("date", [date.today().isoformat()])[0]
                data = self._state(user)
                report = analytics.generate_daily_report(data["sales"], target, data["products"])
                content = (analytics.format_daily_report(report) + "\n").encode("utf-8")
                self._send(200, content, "text/plain; charset=utf-8", {
                    "Content-Disposition": f'attachment; filename="daily-{target}.txt"'
                })
            elif parsed.path == "/api/data/products.csv":
                if user["role"] != "manager":
                    self._json(403, {"error": "Manager access required."})
                    return
                content = inventory.PRODUCTS_FILE.read_bytes()
                self._send(200, content, "text/csv; charset=utf-8", {"Content-Disposition": 'attachment; filename="products.csv"'})
            elif parsed.path == "/api/data/sales.json":
                if user["role"] != "manager":
                    self._json(403, {"error": "Manager access required."})
                    return
                content = sales.SALES_FILE.read_bytes()
                self._send(200, content, "application/json; charset=utf-8", {"Content-Disposition": 'attachment; filename="sales.json"'})
            elif parsed.path.startswith("/api/receipts/"):
                bill_no = unquote(parsed.path.rsplit("/", 1)[-1])
                record = next((s for s in self._state(user)["sales"] if s["bill_number"] == bill_no), None)
                if record is None:
                    self._json(404, {"error": "Receipt not found."})
                else:
                    owner = _sale_owners().get(bill_no)
                    counter_name = next((u["name"] for u in _staff() if u["user_id"] == owner), "Counter not recorded")
                    content = _receipt_with_counter(record, counter_name).encode("utf-8")
                    self._send(200, content, "text/plain; charset=utf-8", {
                        "Content-Disposition": f'attachment; filename="{bill_no}.txt"'
                    })
            elif parsed.path == "/api/reports/summary":
                if user["role"] != "manager":
                    self._json(403, {"error": "Reports are available to the manager."})
                    return
                data = self._state(user)
                destination = APP_DIR / "reports" / "summary.txt"
                analytics.write_summary_report(data["products"], data["sales"], destination)
                self._send(200, destination.read_bytes(), "text/plain; charset=utf-8", {
                    "Content-Disposition": 'attachment; filename="summary.txt"'
                })
            else:
                self._json(404, {"error": "Not found."})
        except (OSError, ValueError, sales.SalesError) as exc:
            self._json(400, {"error": str(exc)})

    def do_POST(self):
        try:
            payload = self._body()
            if self.path == "/api/login":
                user = next((u for u in _staff() if u["user_id"] == payload.get("user_id")), None)
                pin = str(payload.get("pin", ""))
                if not user or not _verify_pin(user, pin):
                    self._json(401, {"error": "Incorrect account or PIN."})
                    return
                token = secrets.token_urlsafe(32)
                SESSIONS[token] = (user["user_id"], datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=12))
                self._json(200, {"user": {key: user.get(key) for key in ("user_id", "name", "role", "counter")}}, {
                    "Set-Cookie": f"shopsmart_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200"
                })
                return
            if self.path == "/api/logout":
                user = _session_user(self)
                token = next((part.split("=", 1)[1] for part in self.headers.get("Cookie", "").split(";") if part.strip().startswith("shopsmart_session=")), None)
                if token:
                    SESSIONS.pop(token, None)
                self._json(200, {"ok": True}, {"Set-Cookie": "shopsmart_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
                return
            user = _session_user(self)
            if not user:
                self._json(401, {"error": "Sign in required."})
                return
            if self.path == "/api/staff/pin":
                if user["role"] != "manager":
                    self._json(403, {"error": "Manager access required."})
                    return
                with inventory.data_lock():
                    records = _staff()
                    target = next((u for u in records if u["user_id"] == payload.get("user_id")), None)
                    pin = str(payload.get("pin", ""))
                    if not target or not pin.isdigit() or len(pin) != 4:
                        self._json(400, {"error": "Choose an account and enter a new four-digit PIN."})
                        return
                    target["pin"] = _pin_record(pin)
                    temp = STAFF_FILE.with_suffix(".tmp")
                    temp.write_text(json.dumps(records, indent=2), encoding="utf-8")
                    temp.replace(STAFF_FILE)
                self._json(200, {"ok": True})
                return
            if self.path == "/api/sales":
                request_id = self.headers.get("Idempotency-Key", "").strip()
                if len(request_id) > 200:
                    self._json(400, {"error": "Idempotency-Key is too long."})
                    return
                with SALES_LOCK:
                    with inventory.data_lock():
                        requests = _sale_requests() if request_id else {}
                        prior = requests.get(request_id) if request_id else None
                        if prior:
                            if prior.get("user_id") != user["user_id"]:
                                self._json(409, {"error": "This checkout key belongs to another account."})
                                return
                            bill = next((row for row in sales.load_sales()
                                         if row["bill_number"] == prior.get("bill_number")), None)
                            if bill is None:
                                self._json(409, {"error": "The saved checkout result is unavailable; contact the manager."})
                                return
                            self._json(200, {
                                "bill": bill,
                                "counter": user["name"],
                                "receipt": _receipt_with_counter(bill, user["name"]),
                            })
                            return

                        snapshots = {
                            inventory.PRODUCTS_FILE: inventory.PRODUCTS_FILE.read_bytes(),
                            sales.SALES_FILE: sales.SALES_FILE.read_bytes() if sales.SALES_FILE.exists() else None,
                            SALE_OWNERS_FILE: SALE_OWNERS_FILE.read_bytes() if SALE_OWNERS_FILE.exists() else None,
                            SALE_REQUESTS_FILE: SALE_REQUESTS_FILE.read_bytes() if SALE_REQUESTS_FILE.exists() else None,
                        }
                        products = inventory.load_products()
                        customer = payload.get("customer", {})
                        cart = sales.create_cart(products, payload.get("items", []))
                        details = sales.calculate_bill(cart, sales.DISCOUNT_RATE, sales.TAX_RATE)
                        bill = sales.complete_sale(products, customer, cart, details)
                        try:
                            _store_sale_owner(bill["bill_number"], user["user_id"])
                            if request_id:
                                _store_sale_request(request_id, bill["bill_number"], user["user_id"])
                        except OSError as persist_error:
                            try:
                                _rollback_checkout(snapshots, bill["bill_number"])
                            except sales.SalesRollbackError as rollback_error:
                                raise rollback_error from persist_error
                            raise OSError(f"Checkout attribution failed; sale {bill['bill_number']} was rolled back: {persist_error}") from persist_error
                self._json(201, {"bill": bill, "counter": user["name"], "receipt": _receipt_with_counter(bill, user["name"])})
            elif urlparse(self.path).path == "/api/products":
                if user["role"] != "manager":
                    self._json(403, {"error": "Counters can view inventory but only the manager can add products."})
                    return
                with inventory.data_lock():
                    products = inventory.load_products()
                    product = inventory.add_product(products, payload)
                    inventory.save_products(products)
                self._json(201, {"product": product})
            elif urlparse(self.path).path.startswith("/api/products/"):
                if user["role"] != "manager":
                    self._json(403, {"error": "Counters can view inventory but only the manager can update products."})
                    return
                parsed = urlparse(self.path)
                product_id = unquote(parsed.path.rsplit("/", 1)[-1])
                with inventory.data_lock():
                    products = inventory.load_products()
                    product = next((p for p in products if p["product_id"] == product_id), None)
                    restock = parse_qs(parsed.query).get("restock", [])
                    if restock:
                        try:
                            increment = int(restock[0])
                        except ValueError as exc:
                            raise ValueError("Restock amount must be a positive integer.") from exc
                        if increment <= 0:
                            raise ValueError("Restock amount must be a positive integer.")
                        if product is None:
                            raise ValueError(f"Unknown product ID: {product_id}")
                        product = inventory.update_product(products, product_id, quantity=product["quantity"] + increment)
                    else:
                        product = inventory.update_product(
                            products, product_id, price=payload.get("price"), quantity=payload.get("quantity")
                        )
                    inventory.save_products(products)
                self._json(200, {"product": product})
            else:
                self._json(404, {"error": "Not found."})
        except (json.JSONDecodeError, TypeError, ValueError, OSError, sales.SalesError) as exc:
            self._json(400, {"error": str(exc)})

    def do_DELETE(self):
        user = _session_user(self)
        if not user:
            self._json(401, {"error": "Sign in required."})
            return
        if user["role"] != "manager":
            self._json(403, {"error": "Manager access required."})
            return
        try:
            path = urlparse(self.path).path
            if path.startswith("/api/products/"):
                product_id = unquote(path.rsplit("/", 1)[-1])
                with inventory.data_lock():
                    products = inventory.load_products()
                    removed = inventory.delete_product(products, product_id)
                    inventory.save_products(products)
                self._json(200, {"deleted": removed["product_id"]})
            elif path == "/api/sales":
                with SALES_LOCK:
                    with inventory.data_lock():
                        _reset_sales_history()
                self._json(200, {"ok": True, "message": "Sales history cleared."})
            else:
                self._json(404, {"error": "Not found."})
        except (ValueError, OSError, sales.SalesError) as exc:
            self._json(400, {"error": str(exc)})


def main():
    print(f"ShopSmart is running at http://{HOST}:{PORT}")
    print("Press Ctrl+C to stop the server.")
    ThreadingHTTPServer((HOST, PORT), ShopSmartHandler).serve_forever()


if __name__ == "__main__":
    main()
