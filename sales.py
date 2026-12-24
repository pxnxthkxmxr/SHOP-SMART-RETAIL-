"""Sales and billing module for ShopSmart (Member 2).

Responsibilities:
    - Validate and build shopping carts from available inventory.
    - Calculate bills using exact ``Decimal`` arithmetic.
    - Validate and finalize sales, persist transactions to ``data/sales.json``,
      and coordinate persistent stock updates through ``inventory.py``.

Assumptions on shared inputs:
    - ``products``: A sequence of product dictionaries matching the shared
      Product contract (``product_id``, ``name``, ``category``, ``price``,
      ``quantity``), with unique ``product_id`` values.
    - ``requested_items``: A non-empty sequence of dictionaries, each having
      ``{"product_id": str, "quantity": int}``.
    - ``discount_rate`` and ``tax_rate``: Decimal fractions in ``[0, 1]``
      (for example, ``0.10`` means 10%, ``0.18`` means 18%), NOT percentages.
    - ``inventory.py`` integration: When ``inventory`` is importable, this
      module persists stock deductions by calling
      ``inventory.save_products(updated_products)``. If ``inventory.py`` is
      not yet available on ``sys.path``, a ``RuntimeWarning`` is emitted and
      only the in-memory ``products`` collection is updated after checkout.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import importlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, TypedDict

import inventory
import warnings

# Paths resolved relative to this file (shopsmart/sales.py).
BASE_DIR: Path = Path(__file__).resolve().parent
DATA_DIR: Path = BASE_DIR / "data"
SALES_FILE: Path = DATA_DIR / "sales.json"

# Team billing rule, centralized here: 5% discount, then 18% tax.
DISCOUNT_RATE: float = 0.05
TAX_RATE: float = 0.18

# Centralized billing rules.
MONEY_QUANTUM: Decimal = Decimal("0.01")
ROUNDING_MODE: str = ROUND_HALF_UP
APPLY_DISCOUNT_BEFORE_TAX: bool = True
BILL_PREFIX: str = "BILL"

# Expected persistence function name on Member 1's inventory.py module.
INVENTORY_MODULE_NAME: str = "inventory"
INVENTORY_SAVE_FUNCTION: str = "save_products"

_PHONE_ALLOWED_RE = re.compile(r"^[0-9+\-\s().]+$")
_MIN_PHONE_DIGITS = 7
_MAX_PHONE_DIGITS = 15


class Product(TypedDict):
    """Shared Product contract."""

    product_id: str
    name: str
    category: str
    price: float
    quantity: int


class Customer(TypedDict):
    """Shared Customer contract."""

    name: str
    phone: str


class SaleItem(TypedDict):
    """Shared sale-item contract used in carts and completed sales."""

    product_id: str
    name: str
    quantity: int
    unit_price: float
    line_total: float


class BillDetails(TypedDict):
    """Return contract for ``calculate_bill``."""

    subtotal: float
    discount: float
    tax: float
    total: float


class Sale(TypedDict):
    """Shared Sale transaction contract stored in ``data/sales.json``."""

    bill_number: str
    date: str
    customer: Customer
    items: list[SaleItem]
    subtotal: float
    discount: float
    tax: float
    total: float


class SalesError(Exception):
    """Base exception for errors raised by the sales module."""


class ValidationError(SalesError, ValueError):
    """Raised when inputs fail validation (items, stock, customer, rates, bill)."""


class CorruptSalesDataError(SalesError, ValueError):
    """Raised when ``data/sales.json`` contains malformed or invalid JSON data."""


class SalesPersistenceError(SalesError, OSError):
    """Raised when reading or writing ``data/sales.json`` fails."""


class InventorySyncError(SalesError, RuntimeError):
    """Raised when persisting updated inventory via ``inventory.py`` fails."""


class SalesRollbackError(SalesError, OSError):
    """Raised when a failed checkout cannot restore a previously written file."""


def load_sales(path: str | Path | None = None) -> list[dict[str, Any]]:
    """Load sale records, initializing a missing file as an empty list."""
    source = Path(path) if path is not None else SALES_FILE
    try:
        records, _ = _load_existing_sales(source)
        return records
    except CorruptSalesDataError:
        raise
    except OSError as exc:
        raise SalesPersistenceError(f"Could not read sales file {source}: {exc}") from exc


def save_sales(records: list[dict[str, Any]], path: str | Path | None = None) -> None:
    """Atomically save sale records using the shared JSON format."""
    if not isinstance(records, list):
        raise ValidationError("sales must be a list.")
    destination = Path(path) if path is not None else SALES_FILE
    try:
        _atomic_write_bytes(destination, json.dumps(records, indent=2, ensure_ascii=False).encode("utf-8"))
    except OSError as exc:
        raise SalesPersistenceError(f"Could not write sales file {destination}: {exc}") from exc


def format_receipt(bill: Mapping[str, Any]) -> str:
    """Format a completed shared-contract sale as a compact printable receipt."""
    lines = [
        "SHOPSMART / PESU MART",
        "=" * 38,
        f"Bill: {bill['bill_number']}",
        f"Date: {bill['date']}",
        f"Customer: {bill['customer']['name']}",
        f"Phone: {bill['customer']['phone']}",
        "-" * 38,
        f"{'ITEM':<20} {'QTY':>4} {'AMOUNT':>11}",
    ]
    for item in bill["items"]:
        lines.append(f"{item['name'][:20]:<20} {item['quantity']:>4} ₹{item['line_total']:>9.2f}")
    lines.extend([
        "-" * 38,
        f"{'Subtotal':<25} ₹{bill['subtotal']:>11.2f}",
        f"{'Discount':<25} -₹{bill['discount']:>10.2f}",
        f"{'Tax':<25} ₹{bill['tax']:>11.2f}",
        f"{'TOTAL':<25} ₹{bill['total']:>11.2f}",
        "=" * 38,
        "Thank you for shopping with us!",
    ])
    return "\n".join(lines) + "\n"


def _is_non_bool_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _to_decimal(value: Any, field_name: str) -> Decimal:
    """Convert a numeric value (non-bool int, float, or Decimal) to finite Decimal."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValidationError(
            f"{field_name} must be a number (int, float, or Decimal), got {type(value).__name__}."
        )
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"{field_name} is not a valid decimal value: {value!r}.") from exc
    if not dec.is_finite():
        raise ValidationError(f"{field_name} must be finite, got {value!r}.")
    return dec


def _round_money(amount: Decimal) -> Decimal:
    """Quantize a Decimal amount to two decimal places using ROUND_HALF_UP."""
    rounded = amount.quantize(MONEY_QUANTUM, rounding=ROUNDING_MODE)
    if rounded == Decimal("0.00"):
        return Decimal("0.00")
    return rounded


def _to_money_float(amount: Decimal) -> float:
    """Convert a Decimal monetary value to a float rounded to two decimal places."""
    return float(_round_money(amount))


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a string, got {type(value).__name__}.")
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"{field_name} cannot be empty.")
    return cleaned


def _require_sequence(value: Any, field_name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValidationError(f"{field_name} must be a sequence, got {type(value).__name__}.")
    return value


def _validate_and_index_products(products: Sequence[Product]) -> dict[str, tuple[Product, Decimal]]:
    """Validate ``products`` and return ``{product_id: (product_ref, unit_price_dec)}``.

    Does not mutate ``products`` or any element inside it.
    """
    product_seq = _require_sequence(products, "products")
    required_keys = {"product_id", "name", "category", "price", "quantity"}
    indexed: dict[str, tuple[Product, Decimal]] = {}

    for idx, product in enumerate(product_seq):
        if not isinstance(product, Mapping):
            raise ValidationError(
                f"products[{idx}] must be a dictionary, got {type(product).__name__}."
            )
        missing = required_keys - product.keys()
        if missing:
            raise ValidationError(
                f"products[{idx}] is missing required field(s): {sorted(missing)}."
            )

        product_id = _require_non_empty_str(product["product_id"], f"products[{idx}].product_id")
        if product_id in indexed:
            raise ValidationError(f"Duplicate product_id {product_id!r} found in products.")

        _require_non_empty_str(product["name"], f"products[{idx}].name")
        _require_non_empty_str(product["category"], f"products[{idx}].category")

        price_dec = _to_decimal(product["price"], f"products[{idx}].price")
        if price_dec < Decimal("0.00"):
            raise ValidationError(
                f"products[{idx}].price cannot be negative, got {product['price']!r}."
            )
        unit_price_dec = _round_money(price_dec)

        stock = product["quantity"]
        if not _is_non_bool_int(stock) or stock < 0:
            raise ValidationError(
                f"products[{idx}].quantity must be a non-negative integer, got {stock!r}."
            )

        indexed[product_id] = (product, unit_price_dec)

    return indexed


def _validate_rate(rate: float | int | Decimal, name: str) -> Decimal:
    """Validate a fractional rate in ``[0, 1]``."""
    rate_dec = _to_decimal(rate, name)
    if rate_dec < Decimal("0") or rate_dec > Decimal("1"):
        raise ValidationError(
            f"{name} must be a fraction between 0 and 1 inclusive (e.g., 0.10 for 10%), got {rate!r}."
        )
    return rate_dec


def _validate_cart_items(cart: Sequence[SaleItem]) -> tuple[list[SaleItem], list[Decimal]]:
    """Validate sale items in ``cart`` and return normalized copies and line totals."""
    cart_seq = _require_sequence(cart, "cart")
    if not cart_seq:
        raise ValidationError("cart cannot be empty.")

    required_keys = {"product_id", "name", "quantity", "unit_price", "line_total"}
    normalized_items: list[SaleItem] = []
    line_totals: list[Decimal] = []

    for idx, item in enumerate(cart_seq):
        if not isinstance(item, Mapping):
            raise ValidationError(f"cart[{idx}] must be a dictionary, got {type(item).__name__}.")
        missing = required_keys - item.keys()
        if missing:
            raise ValidationError(f"cart[{idx}] is missing required field(s): {sorted(missing)}.")

        product_id = _require_non_empty_str(item["product_id"], f"cart[{idx}].product_id")
        name = _require_non_empty_str(item["name"], f"cart[{idx}].name")

        quantity = item["quantity"]
        if not _is_non_bool_int(quantity) or quantity <= 0:
            raise ValidationError(
                f"cart[{idx}].quantity must be a positive integer, got {quantity!r}."
            )

        unit_price_dec = _to_decimal(item["unit_price"], f"cart[{idx}].unit_price")
        if unit_price_dec < Decimal("0.00"):
            raise ValidationError(
                f"cart[{idx}].unit_price cannot be negative, got {item['unit_price']!r}."
            )
        if _round_money(unit_price_dec) != unit_price_dec:
            raise ValidationError(
                f"cart[{idx}].unit_price must be rounded to two decimal places, got {item['unit_price']!r}."
            )

        line_total_dec = _to_decimal(item["line_total"], f"cart[{idx}].line_total")
        if line_total_dec < Decimal("0.00"):
            raise ValidationError(
                f"cart[{idx}].line_total cannot be negative, got {item['line_total']!r}."
            )
        if _round_money(line_total_dec) != line_total_dec:
            raise ValidationError(
                f"cart[{idx}].line_total must be rounded to two decimal places, got {item['line_total']!r}."
            )

        expected_line_total = _round_money(unit_price_dec * Decimal(quantity))
        if line_total_dec != expected_line_total:
            raise ValidationError(
                f"cart[{idx}].line_total mismatch for {product_id!r}: "
                f"expected {expected_line_total}, got {line_total_dec}."
            )

        normalized_items.append(
            {
                "product_id": product_id,
                "name": name,
                "quantity": quantity,
                "unit_price": _to_money_float(unit_price_dec),
                "line_total": _to_money_float(expected_line_total),
            }
        )
        line_totals.append(expected_line_total)

    return normalized_items, line_totals


def _validate_customer(customer: Customer) -> Customer:
    """Validate and return a clean copy of the Customer dictionary."""
    if not isinstance(customer, Mapping):
        raise ValidationError(f"customer must be a dictionary, got {type(customer).__name__}.")
    for key in ("name", "phone"):
        if key not in customer:
            raise ValidationError(f"customer is missing required field: {key!r}.")

    name = _require_non_empty_str(customer["name"], "customer.name")
    phone = _require_non_empty_str(customer["phone"], "customer.phone")

    if not _PHONE_ALLOWED_RE.match(phone):
        raise ValidationError(f"customer.phone contains invalid characters: {phone!r}.")
    digits = "".join(ch for ch in phone if ch.isdigit())
    if not (_MIN_PHONE_DIGITS <= len(digits) <= _MAX_PHONE_DIGITS):
        raise ValidationError(
            f"customer.phone must contain between {_MIN_PHONE_DIGITS} and "
            f"{_MAX_PHONE_DIGITS} digits, got {phone!r}."
        )

    return {"name": name, "phone": phone}


def _compute_bill_decimals(
    subtotal: Decimal, discount_rate: Decimal, tax_rate: Decimal
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Apply centralized discount and tax rules using ``Decimal``."""
    subtotal_dec = _round_money(subtotal)
    discount_dec = _round_money(subtotal_dec * discount_rate)
    taxable_amount = (subtotal_dec - discount_dec) if APPLY_DISCOUNT_BEFORE_TAX else subtotal_dec
    tax_dec = _round_money(taxable_amount * tax_rate)
    total_dec = _round_money(subtotal_dec - discount_dec + tax_dec)
    return subtotal_dec, discount_dec, tax_dec, total_dec


def _validate_bill_details(bill_details: BillDetails, expected_subtotal: Decimal) -> BillDetails:
    """Verify ``bill_details`` structure, rounding, and consistency with ``expected_subtotal``."""
    if not isinstance(bill_details, Mapping):
        raise ValidationError(
            f"bill_details must be a dictionary, got {type(bill_details).__name__}."
        )

    required_keys = {"subtotal", "discount", "tax", "total"}
    missing = required_keys - bill_details.keys()
    if missing:
        raise ValidationError(f"bill_details is missing required field(s): {sorted(missing)}.")

    parsed: dict[str, Decimal] = {}
    for key in ("subtotal", "discount", "tax", "total"):
        dec = _to_decimal(bill_details[key], f"bill_details.{key}")
        if dec < Decimal("0.00"):
            raise ValidationError(f"bill_details.{key} cannot be negative, got {bill_details[key]!r}.")
        if _round_money(dec) != dec:
            raise ValidationError(
                f"bill_details.{key} must be rounded to two decimal places, got {bill_details[key]!r}."
            )
        parsed[key] = _round_money(dec)

    expected_subtotal_rounded = _round_money(expected_subtotal)
    if parsed["subtotal"] != expected_subtotal_rounded:
        raise ValidationError(
            f"bill_details.subtotal mismatch: expected {expected_subtotal_rounded}, "
            f"got {parsed['subtotal']}."
        )
    if parsed["discount"] > expected_subtotal_rounded:
        raise ValidationError(
            f"bill_details.discount ({parsed['discount']}) cannot exceed subtotal "
            f"({expected_subtotal_rounded})."
        )

    expected_total = _round_money(expected_subtotal_rounded - parsed["discount"] + parsed["tax"])
    if parsed["total"] != expected_total:
        raise ValidationError(
            f"bill_details.total mismatch: expected {expected_total} "
            f"(subtotal - discount + tax), got {parsed['total']}."
        )

    return {
        "subtotal": _to_money_float(parsed["subtotal"]),
        "discount": _to_money_float(parsed["discount"]),
        "tax": _to_money_float(parsed["tax"]),
        "total": _to_money_float(parsed["total"]),
    }


def _load_existing_sales(sales_file: Path) -> tuple[list[dict[str, Any]], bytes | None]:
    """Load existing transactions from ``sales_file``.

    Returns ``(transactions, original_bytes)``. If ``sales_file`` does not exist,
    returns ``([], None)``. Malformed JSON raises ``CorruptSalesDataError`` without
    modifying the file.
    """
    if not sales_file.exists():
        return [], None

    try:
        raw_bytes = sales_file.read_bytes()
    except OSError as exc:
        raise SalesPersistenceError(f"Failed to read sales file {sales_file}: {exc}") from exc

    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CorruptSalesDataError(
            f"Sales file {sales_file} is not valid UTF-8 and will not be overwritten."
        ) from exc

    if not raw_text.strip():
        raise CorruptSalesDataError(
            f"Sales file {sales_file} is empty/corrupt and will not be overwritten."
        )

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise CorruptSalesDataError(
            f"Sales file {sales_file} contains malformed JSON and will not be overwritten: {exc}"
        ) from exc

    if not isinstance(data, list):
        raise CorruptSalesDataError(
            f"Sales file {sales_file} must contain a JSON array of sale records, "
            f"got {type(data).__name__}."
        )

    for idx, record in enumerate(data):
        if not isinstance(record, Mapping):
            raise CorruptSalesDataError(
                f"Sales file {sales_file} record at index {idx} must be a JSON object."
            )

    return data, raw_bytes


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    """Write ``payload`` to ``path`` atomically via a temporary file and ``os.replace``."""
    temp_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except OSError as exc:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise SalesPersistenceError(f"Failed to write sales file {path}: {exc}") from exc


def _restore_file_snapshot(path: Path, previous_bytes: bytes | None, sale_number: str) -> None:
    """Restore one checkout file or report the exact rollback failure."""
    try:
        if previous_bytes is None:
            if path.exists():
                path.unlink()
        else:
            _atomic_write_bytes(path, previous_bytes)
    except OSError as exc:
        raise SalesRollbackError(
            f"Sale {sale_number} failed and rollback could not restore {path}: {exc}"
        ) from exc


def _restore_sales_file(sales_file: Path, previous_bytes: bytes | None, sale_number: str) -> None:
    """Rollback sales.json, surfacing any error instead of hiding it."""
    _restore_file_snapshot(sales_file, previous_bytes, sale_number)


def _generate_bill_number(existing_sales: Sequence[Mapping[str, Any]], sale_date: date) -> str:
    """Generate a unique bill number in ``BILL-YYYYMMDD-NNNN`` format."""
    date_part = sale_date.strftime("%Y%m%d")
    prefix = f"{BILL_PREFIX}-{date_part}-"
    existing_numbers: set[str] = set()
    max_seq = 0

    for record in existing_sales:
        bill_no = record.get("bill_number")
        if isinstance(bill_no, str):
            existing_numbers.add(bill_no)
            if bill_no.startswith(prefix):
                suffix = bill_no[len(prefix):]
                if suffix.isdigit():
                    max_seq = max(max_seq, int(suffix))

    next_seq = max_seq + 1
    while True:
        candidate = f"{prefix}{next_seq:04d}"
        if candidate not in existing_numbers:
            return candidate
        next_seq += 1


def _persist_inventory_updates(updated_products: list[Product]) -> bool:
    """Persist updated product quantities via Member 1's ``inventory.py`` interface.

    Returns ``True`` if ``inventory.save_products`` was called and succeeded,
    or ``False`` if the ``inventory`` module is not yet available (warning emitted).
    Raises ``InventorySyncError`` if ``inventory`` exists but lacks the expected
    interface or fails while persisting.
    """
    module_name = f"{__package__}.{INVENTORY_MODULE_NAME}" if __package__ else INVENTORY_MODULE_NAME
    try:
        inventory_module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name in (module_name, INVENTORY_MODULE_NAME):
            warnings.warn(
                f"{INVENTORY_MODULE_NAME}.py is not available; persistent inventory "
                f"update ({INVENTORY_MODULE_NAME}.{INVENTORY_SAVE_FUNCTION}) was skipped. "
                "Only the in-memory products list was updated.",
                RuntimeWarning,
                stacklevel=3,
            )
            return False
        raise InventorySyncError(
            f"Failed to import {module_name} while persisting inventory: {exc}"
        ) from exc

    save_fn = getattr(inventory_module, INVENTORY_SAVE_FUNCTION, None)
    if not callable(save_fn):
        raise InventorySyncError(
            f"{INVENTORY_MODULE_NAME}.py does not define callable "
            f"'{INVENTORY_SAVE_FUNCTION}(products)'. Coordinate the persistence "
            "interface with Member 1."
        )

    try:
        save_fn(updated_products)
    except Exception as exc:
        raise InventorySyncError(
            f"{INVENTORY_MODULE_NAME}.{INVENTORY_SAVE_FUNCTION} failed: {exc}"
        ) from exc
    return True


def create_cart(
    products: Sequence[Product],
    requested_items: Sequence[Mapping[str, Any]],
) -> list[SaleItem]:
    """Build and validate a shopping cart without modifying inventory.

    Assumptions:
        - ``products`` is a sequence of dicts with keys ``product_id``, ``name``,
          ``category``, ``price``, and ``quantity``.
        - ``requested_items`` is a non-empty sequence of dicts, each containing
          ``{"product_id": str, "quantity": int}``. Duplicate ``product_id``
          entries are combined before checking available stock.

    Args:
        products: Available inventory records.
        requested_items: Requested product IDs and positive integer quantities.

    Returns:
        A list of sale-item dicts using the shared Sale item structure:
        ``{"product_id", "name", "quantity", "unit_price", "line_total"}``.

    Raises:
        ValidationError: If inputs are malformed, a product does not exist, a
            quantity is not a positive integer, or combined quantity exceeds stock.
    """
    indexed_products = _validate_and_index_products(products)
    requests = _require_sequence(requested_items, "requested_items")
    if not requests:
        raise ValidationError("requested_items cannot be empty.")

    combined_quantities: dict[str, int] = {}
    for idx, req in enumerate(requests):
        if not isinstance(req, Mapping):
            raise ValidationError(
                f"requested_items[{idx}] must be a dictionary with 'product_id' and 'quantity', "
                f"got {type(req).__name__}."
            )
        missing = {"product_id", "quantity"} - req.keys()
        if missing:
            raise ValidationError(
                f"requested_items[{idx}] is missing required field(s): {sorted(missing)}."
            )

        product_id = _require_non_empty_str(
            req["product_id"], f"requested_items[{idx}].product_id"
        )
        if product_id not in indexed_products:
            raise ValidationError(f"Product {product_id!r} does not exist in inventory.")

        quantity = req["quantity"]
        if not _is_non_bool_int(quantity) or quantity <= 0:
            raise ValidationError(
                f"Quantity for product {product_id!r} must be a positive integer, got {quantity!r}."
            )

        combined_quantities[product_id] = combined_quantities.get(product_id, 0) + quantity

    cart: list[SaleItem] = []
    for product_id, total_qty in combined_quantities.items():
        product, unit_price_dec = indexed_products[product_id]
        available_stock = product["quantity"]
        if total_qty > available_stock:
            raise ValidationError(
                f"Insufficient stock for product {product_id!r}: "
                f"requested {total_qty}, available {available_stock}."
            )
        line_total_dec = _round_money(unit_price_dec * Decimal(total_qty))
        cart.append(
            {
                "product_id": product_id,
                "name": product["name"].strip(),
                "quantity": total_qty,
                "unit_price": _to_money_float(unit_price_dec),
                "line_total": _to_money_float(line_total_dec),
            }
        )

    return cart


def calculate_bill(
    cart: Sequence[SaleItem],
    discount_rate: float | int | Decimal,
    tax_rate: float | int | Decimal,
) -> BillDetails:
    """Calculate bill totals from a validated cart using ``Decimal`` arithmetic.

    Rate format:
        Both ``discount_rate`` and ``tax_rate`` are **decimal fractions** in
        ``[0, 1]`` (e.g., ``0.10`` for 10%, ``0.18`` for 18%), not percentages.

    Billing rules (centralized in this module):
        - Discount is applied **before** tax (``APPLY_DISCOUNT_BEFORE_TAX = True``).
        - All monetary values are rounded to two decimal places using
          ``ROUND_HALF_UP`` and returned as floats.
        - ``total`` is computed as ``subtotal - discount + tax`` using the
          rounded components so line items on the receipt always reconcile.

    Args:
        cart: Non-empty list of sale-item dicts matching the shared contract.
        discount_rate: Discount fraction in ``[0, 1]``.
        tax_rate: Tax fraction in ``[0, 1]``.

    Returns:
        Dictionary with keys ``subtotal``, ``discount``, ``tax``, and ``total``.

    Raises:
        ValidationError: If the cart or either rate is invalid.
    """
    _, line_totals = _validate_cart_items(cart)
    discount_rate_dec = _validate_rate(discount_rate, "discount_rate")
    tax_rate_dec = _validate_rate(tax_rate, "tax_rate")

    raw_subtotal = sum(line_totals, Decimal("0.00"))
    subtotal_dec, discount_dec, tax_dec, total_dec = _compute_bill_decimals(
        raw_subtotal, discount_rate_dec, tax_rate_dec
    )

    return {
        "subtotal": _to_money_float(subtotal_dec),
        "discount": _to_money_float(discount_dec),
        "tax": _to_money_float(tax_dec),
        "total": _to_money_float(total_dec),
    }


def complete_sale(
    products: list[Product],
    customer: Customer,
    cart: Sequence[SaleItem],
    bill_details: BillDetails,
) -> Sale:
    """Finalize a sale, record it in ``data/sales.json``, and deduct stock.

    Validation and atomicity guarantees:
        - Validates ``customer``, ``products``, ``cart``, and ``bill_details``
          before touching disk or mutating any input data.
        - Revalidates product IDs, names, unit prices, quantities, combined
          duplicate cart quantities, and available stock against ``products``.
        - Verifies ``bill_details`` matches the recalculated cart subtotal,
          non-negative discount (``<= subtotal``), non-negative tax, and
          ``total == subtotal - discount + tax`` (all rounded to 2 decimals).
        - Because ``discount_rate`` and ``tax_rate`` are not part of the shared
          signature for ``complete_sale``, callers must supply the output of
          ``calculate_bill`` directly.
        - Initializes an empty list if ``data/sales.json`` is missing, but
          refuses to overwrite malformed/corrupt JSON.
        - Writes ``data/sales.json`` atomically and deducts inventory only
          after checkout succeeds. If ``inventory.save_products`` fails,
          ``data/sales.json`` is rolled back and in-memory ``products`` are
          left unmodified.

    Args:
        products: Mutable list of current inventory product dicts. Updated in
            place only after ``data/sales.json`` and persistent inventory
            updates succeed.
        customer: Customer dict with non-empty ``name`` and valid ``phone``.
        cart: Cart items returned by ``create_cart``.
        bill_details: Bill summary dict returned by ``calculate_bill``.

    Returns:
        Completed Sale dictionary matching the shared Sale contract.

    Raises:
        ValidationError: On invalid customer, cart, stock, price, or bill data.
        CorruptSalesDataError: If ``data/sales.json`` contains malformed JSON.
        SalesPersistenceError: If reading or writing ``data/sales.json`` fails.
        InventorySyncError: If ``inventory.py`` persistence fails or lacks
            ``save_products(products)``.
    """
    clean_customer = _validate_customer(customer)
    clean_cart, _ = _validate_cart_items(cart)
    requested_items = [
        {"product_id": item["product_id"], "quantity": item["quantity"]}
        for item in clean_cart
    ]

    # The lock covers current inventory/sales reads, bill number allocation, and
    # both writes. inventory.data_lock is also used by inventory and web routes.
    with inventory.data_lock():
        current_products = inventory.load_products()
        current_index = _validate_and_index_products(current_products)
        clean_cart = create_cart(current_products, requested_items)

        # Reject a cart built from a stale price/name; never silently bill it at
        # an amount different from the cashier's displayed cart.
        for item in clean_cart:
            prior = next((old for old in _validate_cart_items(cart)[0]
                          if old["product_id"] == item["product_id"]), None)
            if prior is None:
                continue
            product, current_price = current_index[item["product_id"]]
            if _to_decimal(prior["unit_price"], "cart.unit_price") != current_price:
                raise ValidationError(f"Price changed for product {item['product_id']!r}; refresh the cart and retry.")
            if prior["name"] != product["name"].strip():
                raise ValidationError(f"Product details changed for {item['product_id']!r}; refresh the cart and retry.")

        clean_cart, line_totals = _validate_cart_items(clean_cart)
        expected_subtotal = _round_money(sum(line_totals, Decimal("0.00")))
        clean_bill = _validate_bill_details(bill_details, expected_subtotal)
        _, expected_discount, expected_tax, expected_total = _compute_bill_decimals(
            expected_subtotal,
            _validate_rate(DISCOUNT_RATE, "DISCOUNT_RATE"),
            _validate_rate(TAX_RATE, "TAX_RATE"),
        )
        expected_components = {
            "discount": expected_discount,
            "tax": expected_tax,
            "total": expected_total,
        }
        for key, expected in expected_components.items():
            if _to_decimal(clean_bill[key], f"bill_details.{key}") != expected:
                raise ValidationError(f"bill_details.{key} must match the shared discount/tax rule ({expected}).")

        deductions = {item["product_id"]: item["quantity"] for item in clean_cart}
        existing_sales, previous_sales_bytes = _load_existing_sales(SALES_FILE)
        today = date.today()
        bill_number = _generate_bill_number(existing_sales, today)
        sale: Sale = {
            "bill_number": bill_number,
            "date": today.isoformat(),
            "customer": clean_customer,
            "items": clean_cart,
            "subtotal": clean_bill["subtotal"],
            "discount": clean_bill["discount"],
            "tax": clean_bill["tax"],
            "total": clean_bill["total"],
        }
        updated_products: list[Product] = []
        for product in current_products:
            product_copy: Product = dict(product)  # type: ignore[assignment]
            if product_copy["product_id"] in deductions:
                product_copy["quantity"] -= deductions[product_copy["product_id"]]
            updated_products.append(product_copy)

        previous_products_bytes = inventory.PRODUCTS_FILE.read_bytes()
        _atomic_write_bytes(
            SALES_FILE,
            json.dumps([*existing_sales, sale], indent=2, ensure_ascii=False).encode("utf-8"),
        )
        try:
            _persist_inventory_updates(updated_products)
        except Exception as inventory_exc:
            try:
                _restore_file_snapshot(inventory.PRODUCTS_FILE, previous_products_bytes, bill_number)
                _restore_sales_file(SALES_FILE, previous_sales_bytes, bill_number)
            except SalesRollbackError as rollback_exc:
                raise rollback_exc from inventory_exc
            raise

        products[:] = updated_products
        return {
            "bill_number": sale["bill_number"],
            "date": sale["date"],
            "customer": dict(sale["customer"]),  # type: ignore[typeddict-item]
            "items": [dict(item) for item in sale["items"]],  # type: ignore[misc]
            "subtotal": sale["subtotal"],
            "discount": sale["discount"],
            "tax": sale["tax"],
            "total": sale["total"],
        }
