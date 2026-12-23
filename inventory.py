"""CSV-backed inventory operations for ShopSmart."""

from __future__ import annotations

import csv
import math
import os
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PRODUCTS_FILE = BASE_DIR / "data" / "products.csv"
FIELDS = ("product_id", "name", "category", "price", "quantity")


def _path(path=None) -> Path:
    return Path(path) if path is not None else PRODUCTS_FILE


def load_products(path=None) -> list[dict]:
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
    _validate_product(product)
    if any(p["product_id"].casefold() == product["product_id"].casefold() for p in products):
        raise ValueError(f"Product ID {product['product_id']!r} already exists.")
    category_match = next((p["category"] for p in products if p["category"].casefold() == product["category"].strip().casefold()), None)
    clean = {**product, "category": category_match or product["category"].strip(), "price": round(float(product["price"]), 2)}
    products.append(clean)
    return clean


def search_products(products: list[dict], query: str) -> list[dict]:
    term = query.strip().casefold()
    return [p for p in products if term in p["product_id"].casefold() or term in p["name"].casefold()]


def update_product(products: list[dict], product_id: str, price=None, quantity=None) -> dict:
    product = next((p for p in products if p["product_id"] == product_id), None)
    if product is None:
        raise ValueError(f"Unknown product ID: {product_id}")
    if price is not None:
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price < 0:
            raise ValueError("Price must be a non-negative number.")
        product["price"] = round(float(price), 2)
    if quantity is not None:
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
            raise ValueError("Quantity must be a non-negative integer.")
        product["quantity"] = quantity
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
