"""CSV-backed inventory operations for ShopSmart."""

from __future__ import annotations

import csv
from contextlib import contextmanager
import math
import os
import tempfile
from threading import RLock, local
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows has no fcntl module.
    fcntl = None

BASE_DIR = Path(__file__).resolve().parent
PRODUCTS_FILE = BASE_DIR / "data" / "products.csv"
FIELDS = ("product_id", "name", "category", "price", "quantity")
_PROCESS_LOCK = RLock()
_LOCK_STATE = local()


def _path(path=None) -> Path:
    return Path(path) if path is not None else PRODUCTS_FILE


@contextmanager
def data_lock():
    """Serialize ShopSmart data changes across threads and POSIX processes."""
    with _PROCESS_LOCK:
        depth = getattr(_LOCK_STATE, "depth", 0)
        if depth:
            _LOCK_STATE.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_STATE.depth -= 1
            return

        lock_path = _path().parent / ".shopsmart.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+b") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            _LOCK_STATE.depth = 1
            try:
                yield
            finally:
                _LOCK_STATE.depth = 0
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def load_products(path=None) -> list[dict]:
    with data_lock():
        return _load_products_unlocked(path)


def _load_products_unlocked(path=None) -> list[dict]:
    """Load and validate product rows; create an empty CSV if it is missing."""
    source = _path(path)
    source.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        save_products([], source)
        return []
    products = []
    try:
        with source.open("r", newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames is None or not set(FIELDS).issubset(reader.fieldnames):
                raise ValueError(f"{source} must contain columns: {', '.join(FIELDS)}")
            for row_number, row in enumerate(reader, start=2):
                try:
                    product = {
                        "product_id": row["product_id"].strip(),
                        "name": row["name"].strip(),
                        "category": row["category"].strip(),
                        "price": round(float(row["price"]), 2),
                        "quantity": int(row["quantity"]),
                    }
                    _validate_product(product)
                    products.append(product)
                except (AttributeError, TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid product row {row_number} in {source}: {exc}") from exc
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV in {source}: {exc}") from exc
    ids = [product["product_id"] for product in products]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Duplicate product_id found in {source}")
    return products


def save_products(products: list[dict], path=None) -> None:
    with data_lock():
        _save_products_unlocked(products, path)


def _save_products_unlocked(products: list[dict], path=None) -> None:
    """Atomically save product dictionaries using the shared CSV schema."""
    destination = _path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    for product in products:
        _validate_product(product)
    ids = [product["product_id"] for product in products]
    if len(ids) != len(set(ids)):
        raise ValueError("Product IDs must be unique.")
    fd, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            for product in products:
                writer.writerow({**product, "price": f"{product['price']:.2f}"})
        os.replace(temp_name, destination)
    except OSError:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _validate_product(product: dict) -> None:
    if not isinstance(product, dict) or not all(field in product for field in FIELDS):
        raise ValueError("Product must include product_id, name, category, price, and quantity.")
    for field in ("product_id", "name", "category"):
        if not isinstance(product[field], str) or not product[field].strip():
            raise ValueError(f"{field} must be a non-empty string.")
    if isinstance(product["price"], bool) or not isinstance(product["price"], (int, float)):
        raise ValueError("price must be numeric.")
    if not math.isfinite(product["price"]):
        raise ValueError("price must be finite.")
    if product["price"] < 0:
        raise ValueError("price cannot be negative.")
    if isinstance(product["quantity"], bool) or not isinstance(product["quantity"], int) or product["quantity"] < 0:
        raise ValueError("quantity must be a non-negative integer.")


def add_product(products: list[dict], product: dict) -> dict:
    if not isinstance(product, dict):
        raise ValueError("Product must be a dictionary.")
    clean = {
        **product,
        "product_id": product.get("product_id", "").strip() if isinstance(product.get("product_id"), str) else product.get("product_id"),
        "name": product.get("name", "").strip() if isinstance(product.get("name"), str) else product.get("name"),
        "category": product.get("category", "").strip() if isinstance(product.get("category"), str) else product.get("category"),
    }
    _validate_product(clean)
    if any(p["product_id"].strip().casefold() == clean["product_id"].casefold() for p in products):
        raise ValueError(f"Product ID {clean['product_id']!r} already exists.")
    category_match = next((p["category"].strip() for p in products if p["category"].strip().casefold() == clean["category"].casefold()), None)
    clean["category"] = category_match or clean["category"]
    clean["price"] = round(float(clean["price"]), 2)
    products.append(clean)
    return clean


def search_products(products: list[dict], query: str) -> list[dict]:
    term = query.strip().casefold()
    return [p for p in products if term in p["product_id"].casefold() or term in p["name"].casefold()]


def update_product(products: list[dict], product_id: str, price=None, quantity=None) -> dict:
    product = next((p for p in products if p["product_id"] == product_id), None)
    if product is None:
        raise ValueError(f"Unknown product ID: {product_id}")
    clean_price = None
    clean_quantity = None
    if price is not None:
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price < 0:
            raise ValueError("Price must be a non-negative number.")
        clean_price = round(float(price), 2)
    if quantity is not None:
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
            raise ValueError("Quantity must be a non-negative integer.")
        clean_quantity = quantity
    if clean_price is not None:
        product["price"] = clean_price
    if clean_quantity is not None:
        product["quantity"] = clean_quantity
    return product


def get_low_stock(products: list[dict]) -> list[dict]:
    return [p for p in products if p["quantity"] < 10]


def delete_product(products: list[dict], product_id: str) -> dict:
    """Remove one product from the in-memory catalog and return the removed row."""
    for index, product in enumerate(products):
        if product["product_id"] == product_id:
            return products.pop(index)
    raise ValueError(f"Unknown product ID: {product_id}")


def get_by_category(products: list[dict], category: str) -> list[dict]:
    term = category.strip().casefold()
    return [p for p in products if p["category"].casefold() == term]
