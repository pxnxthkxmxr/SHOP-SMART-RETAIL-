"""Inventory management module for ShopSmart (Member 1).

Implements product loading/saving (CSV), addition, listing/search by ID or name,
price/quantity updates, low-stock detection (< 10 units), and category filtering
using the shared Product data contract:

    {
        "product_id": "P101",
        "name": "Notebook",
        "category": "Stationery",
        "price": 50.0,
        "quantity": 25,
    }
"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os
from pathlib import Path
import tempfile
from typing import Any

# Paths resolved relative to this file (shopsmart/inventory.py).
BASE_DIR: Path = Path(__file__).resolve().parent
DATA_DIR: Path = BASE_DIR / "data"
PRODUCTS_FILE: Path = DATA_DIR / "products.csv"

FIELDNAMES: tuple[str, ...] = ("product_id", "name", "category", "price", "quantity")
LOW_STOCK_THRESHOLD: int = 10
_MONEY_QUANT: Decimal = Decimal("0.01")


def _require_non_empty_str(value: Any, field_name: str) -> str:
    """Validate and strip a required non-empty string field."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string, got {type(value).__name__}.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")
    return cleaned


def _validate_price(value: Any, field_name: str = "price") -> float:
    """Validate a non-negative finite price rounded to two decimal places."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{field_name} must be a valid number, got {value!r}.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field_name} must be a valid number, got {value!r}.") from exc
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite, got {value!r}.")
    if dec < Decimal("0"):
        raise ValueError(f"{field_name} cannot be negative, got {value!r}.")
    rounded = dec.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)
    if rounded == Decimal("0.00"):
        return 0.0
    return float(rounded)


def _validate_quantity(value: Any, field_name: str = "quantity") -> int:
    """Validate a non-negative integer quantity."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be a whole number (int), got {value!r}.")
    if value < 0:
        raise ValueError(f"{field_name} cannot be negative, got {value!r}.")
    return value


def _parse_csv_price(raw_value: str, row_num: int) -> float:
    """Parse and validate a CSV price string."""
    text = raw_value.strip()
    if not text:
        raise ValueError(f"Row {row_num}: price cannot be empty.")
    try:
        dec = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Row {row_num}: invalid price {raw_value!r}.") from exc
    return _validate_price(dec, f"Row {row_num} price")


def _parse_csv_quantity(raw_value: str, row_num: int) -> int:
    """Parse and validate a CSV integer quantity string."""
    text = raw_value.strip()
    if not text:
        raise ValueError(f"Row {row_num}: quantity cannot be empty.")
    try:
        qty = int(text)
    except ValueError as exc:
        raise ValueError(f"Row {row_num}: invalid quantity {raw_value!r}.") from exc
    return _validate_quantity(qty, f"Row {row_num} quantity")


def _validate_product_record(product: Any) -> dict[str, Any]:
    """Validate and return a normalized copy of a Product dictionary."""
    if not isinstance(product, dict):
        raise ValueError(f"Product must be a dictionary, got {type(product).__name__}.")
    missing = [field for field in FIELDNAMES if field not in product]
    if missing:
        raise ValueError(f"Product is missing required field(s): {', '.join(missing)}.")

    return {
        "product_id": _require_non_empty_str(product["product_id"], "product_id"),
        "name": _require_non_empty_str(product["name"], "name"),
        "category": _require_non_empty_str(product["category"], "category"),
        "price": _validate_price(product["price"], "price"),
        "quantity": _validate_quantity(product["quantity"], "quantity"),
    }


def _atomic_write_csv(products: list[dict[str, Any]], path: Path) -> None:
    """Write product rows to CSV atomically with consistent columns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(FIELDNAMES))
            writer.writeheader()
            for item in products:
                writer.writerow(
                    {
                        "product_id": item["product_id"],
                        "name": item["name"],
                        "category": item["category"],
                        "price": f"{item['price']:.2f}",
                        "quantity": item["quantity"],
                    }
                )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except OSError:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise


def load_products(path: str | Path = PRODUCTS_FILE) -> list[dict[str, Any]]:
    """Load products from CSV, safely initializing missing or empty files.

    Args:
        path: CSV file path (defaults to ``data/products.csv``).

    Returns:
        List of product dictionaries following the shared Product contract.

    Raises:
        ValueError: If CSV headers or row values are invalid or contain duplicate IDs.
        OSError: If the file cannot be read or initialized.
    """
    csv_path = Path(path)
    if not csv_path.exists():
        _atomic_write_csv([], csv_path)
        return []

    raw_text = csv_path.read_text(encoding="utf-8-sig")
    if not raw_text.strip():
        _atomic_write_csv([], csv_path)
        return []

    products: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return []
        header_names = [name.strip() for name in reader.fieldnames if name is not None]
        missing_headers = [field for field in FIELDNAMES if field not in header_names]
        if missing_headers:
            raise ValueError(
                f"Products CSV {csv_path} is missing required column(s): "
                f"{', '.join(missing_headers)}."
            )

        for row_num, row in enumerate(reader, start=2):
            if not row or all((v is None or not str(v).strip()) for v in row.values()):
                continue
            normalized_row = {
                key.strip(): (value if value is not None else "")
                for key, value in row.items()
                if key is not None
            }
            product_id = _require_non_empty_str(
                normalized_row.get("product_id", ""), f"Row {row_num} product_id"
            )
            key = product_id.lower()
            if key in seen_ids:
                raise ValueError(f"Row {row_num}: duplicate product_id {product_id!r}.")
            seen_ids.add(key)

            products.append(
                {
                    "product_id": product_id,
                    "name": _require_non_empty_str(
                        normalized_row.get("name", ""), f"Row {row_num} name"
                    ),
                    "category": _require_non_empty_str(
                        normalized_row.get("category", ""), f"Row {row_num} category"
                    ),
                    "price": _parse_csv_price(normalized_row.get("price", ""), row_num),
                    "quantity": _parse_csv_quantity(normalized_row.get("quantity", ""), row_num),
                }
            )

    return products


def save_products(
    products: list[dict[str, Any]],
    path: str | Path = PRODUCTS_FILE,
) -> Path:
    """Validate and save products to CSV using consistent column ordering.

    Args:
        products: List of product dictionaries matching the shared contract.
        path: Destination CSV path (defaults to ``data/products.csv``).

    Returns:
        Path pointing to the written CSV file.
    """
    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for product in products:
        clean = _validate_product_record(product)
        key = clean["product_id"].lower()
        if key in seen_ids:
            raise ValueError(f"Duplicate product_id {clean['product_id']!r} in products.")
        seen_ids.add(key)
        validated.append(clean)

    csv_path = Path(path)
    _atomic_write_csv(validated, csv_path)
    return csv_path


def add_product(
    products: list[dict[str, Any]],
    product: dict[str, Any],
) -> dict[str, Any]:
    """Validate and append a new product to the in-memory inventory list.

    Rejects missing fields, invalid numeric values, and duplicate IDs
    (case-insensitive).
    """
    clean = _validate_product_record(product)
    new_key = clean["product_id"].lower()
    for existing in products:
        existing_id = str(existing.get("product_id", "")).strip()
        if existing_id.lower() == new_key:
            raise ValueError(f"Product ID {clean['product_id']!r} already exists.")

    products.append(clean)
    return dict(clean)


def search_products(
    products: list[dict[str, Any]],
    query: str,
) -> list[dict[str, Any]]:
    """Search products by ID or name (case-insensitive substring match)."""
    needle = _require_non_empty_str(query, "search query").lower()
    return [
        dict(product)
        for product in products
        if needle in str(product.get("product_id", "")).lower()
        or needle in str(product.get("name", "")).lower()
    ]


def update_product(
    products: list[dict[str, Any]],
    product_id: str,
    price: float | int | Decimal | None = None,
    quantity: int | None = None,
) -> dict[str, Any]:
    """Update a product's price and/or quantity in place.

    Validates all supplied fields before modifying the product record.
    """
    pid = _require_non_empty_str(product_id, "product_id")
    if price is None and quantity is None:
        raise ValueError("Provide at least a new price or quantity to update.")

    new_price = _validate_price(price, "price") if price is not None else None
    new_quantity = _validate_quantity(quantity, "quantity") if quantity is not None else None

    target_key = pid.lower()
    for product in products:
        existing_id = str(product.get("product_id", "")).strip()
        if existing_id.lower() == target_key:
            if new_price is not None:
                product["price"] = new_price
            if new_quantity is not None:
                product["quantity"] = new_quantity
            return dict(product)

    raise ValueError(f"Product ID {pid!r} not found.")


def get_low_stock(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return products with quantity strictly below ``LOW_STOCK_THRESHOLD`` (10)."""
    return [
        dict(product)
        for product in products
        if _validate_quantity(product.get("quantity", 0), "quantity") < LOW_STOCK_THRESHOLD
    ]


def get_by_category(
    products: list[dict[str, Any]],
    category: str,
) -> list[dict[str, Any]]:
    """Return products matching ``category`` (case-insensitive exact match)."""
    target = _require_non_empty_str(category, "category").lower()
    return [
        dict(product)
        for product in products
        if str(product.get("category", "")).strip().lower() == target
    ]
