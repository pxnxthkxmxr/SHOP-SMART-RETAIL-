"""Analytics and reporting module for ShopSmart (Member 3).

Provides sales analytics, top-seller rankings, category-wise breakdowns,
daily sales reports, and plain-text summary report generation using only
the Python 3.11+ standard library.

Shared data contract:
    Product dict:
        {
            "product_id": str,
            "name": str,
            "category": str,
            "price": float,
            "quantity": int,
        }

    Sale dict:
        {
            "bill_number": str,
            "date": "YYYY-MM-DD",
            "customer": {"name": str, "phone": str},
            "items": [
                {
                    "product_id": str,
                    "name": str,
                    "quantity": int,
                    "unit_price": float,
                    "line_total": float,
                }
            ],
            "subtotal": float,
            "discount": float,
            "tax": float,
            "total": float,
        }
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date as date_cls, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

LOW_STOCK_THRESHOLD = 10
_MONEY_QUANT = Decimal("0.01")


def _to_decimal(value: Any, field_name: str = "value") -> Decimal:
    """Convert a numeric value to a finite Decimal."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid numeric value for '{field_name}': {value!r}")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid numeric value for '{field_name}': {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite numeric value for '{field_name}': {value!r}")
    return dec


def _to_int(value: Any, field_name: str = "value") -> int:
    """Convert an integer-like value to int without accepting booleans or fractions."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid integer value for '{field_name}': {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    raise ValueError(f"Invalid integer value for '{field_name}': {value!r}")


def _round_money(value: Decimal) -> float:
    """Round a Decimal monetary amount to two decimal places."""
    return float(value.quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP))


def _validate_date(date_str: str) -> str:
    """Validate and return a strict 'YYYY-MM-DD' date string."""
    if not isinstance(date_str, str):
        raise ValueError(f"Date must be a 'YYYY-MM-DD' string, got {type(date_str).__name__}.")
    cleaned = date_str.strip()
    if len(cleaned) != 10 or cleaned[4] != "-" or cleaned[7] != "-":
        raise ValueError(f"Date must be in 'YYYY-MM-DD' format, got {date_str!r}.")
    try:
        date_cls.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid calendar date {date_str!r}; expected 'YYYY-MM-DD'.") from exc
    return cleaned


def _build_product_index(products: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Build a lookup dict mapping product_id -> product record."""
    if not products:
        return {}
    index: dict[str, dict[str, Any]] = {}
    for product in products:
        pid = str(product.get("product_id", "")).strip()
        if pid:
            index[pid] = product
    return index


def _item_line_total(item: dict[str, Any]) -> Decimal:
    """Extract an item's line_total as Decimal, falling back to unit_price * quantity."""
    if "line_total" in item and item["line_total"] is not None:
        return _to_decimal(item["line_total"], "line_total")
    unit_price = _to_decimal(item.get("unit_price", 0), "unit_price")
    quantity = _to_int(item.get("quantity", 0), "quantity")
    return unit_price * quantity


def _aggregate_products(
    sales: list[dict[str, Any]],
    products: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Aggregate sold units and gross item revenue by product_id.

    Repeated lines for the same product (within one bill or across bills)
    are combined accurately.
    """
    product_index = _build_product_index(products)
    totals: dict[str, dict[str, Any]] = {}

    for sale in sales:
        for item in sale.get("items", []):
            product_id = str(item.get("product_id", "")).strip()
            if not product_id:
                raise ValueError(f"Sale item is missing 'product_id': {item!r}")

            quantity = _to_int(item.get("quantity", 0), "quantity")
            line_total = _item_line_total(item)

            catalog_name = ""
            if product_id in product_index:
                catalog_name = str(product_index[product_id].get("name", "")).strip()
            item_name = str(item.get("name", "")).strip() or catalog_name or product_id

            if product_id not in totals:
                totals[product_id] = {
                    "product_id": product_id,
                    "name": item_name,
                    "quantity_sold": 0,
                    "revenue": Decimal("0.00"),
                }
            elif item_name:
                totals[product_id]["name"] = item_name

            totals[product_id]["quantity_sold"] += quantity
            totals[product_id]["revenue"] += line_total

    return [
        {
            "product_id": entry["product_id"],
            "name": entry["name"],
            "quantity_sold": entry["quantity_sold"],
            "revenue": _round_money(entry["revenue"]),
        }
        for entry in totals.values()
    ]


def _summarize_sales_totals(
    sales: list[dict[str, Any]],
    products: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute core revenue, bill, product, and category metrics for a list of sales."""
    total_bills = len(sales)
    total_units_sold = 0
    total_subtotal = Decimal("0.00")
    total_discount = Decimal("0.00")
    total_tax = Decimal("0.00")
    total_revenue = Decimal("0.00")
    gross_item_revenue = Decimal("0.00")

    for sale in sales:
        total_subtotal += _to_decimal(sale.get("subtotal", 0), "subtotal")
        total_discount += _to_decimal(sale.get("discount", 0), "discount")
        total_tax += _to_decimal(sale.get("tax", 0), "tax")
        total_revenue += _to_decimal(sale.get("total", 0), "total")
        for item in sale.get("items", []):
            total_units_sold += _to_int(item.get("quantity", 0), "quantity")
            gross_item_revenue += _item_line_total(item)

    average_bill = (
        total_revenue / Decimal(total_bills) if total_bills > 0 else Decimal("0.00")
    )

    aggregated = _aggregate_products(sales, products=products)
    top_products = sorted(
        aggregated,
        key=lambda row: (-row["quantity_sold"], -row["revenue"], row["product_id"]),
    )[:3]
    highest_revenue_product = (
        sorted(
            aggregated,
            key=lambda row: (-row["revenue"], -row["quantity_sold"], row["product_id"]),
        )[0]
        if aggregated
        else None
    )

    return {
        "total_bills": total_bills,
        "total_units_sold": total_units_sold,
        "total_subtotal": _round_money(total_subtotal),
        "total_discount": _round_money(total_discount),
        "total_tax": _round_money(total_tax),
        "total_revenue": _round_money(total_revenue),
        "gross_item_revenue": _round_money(gross_item_revenue),
        "average_bill": _round_money(average_bill),
        "top_products": top_products,
        "highest_revenue_product": highest_revenue_product,
        "category_sales": get_category_sales(sales, products=products),
    }


def get_top_products(
    sales: list[dict[str, Any]],
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Return top-selling products ranked by quantity sold (then item revenue).

    Args:
        sales: List of sale dictionaries following the shared data contract.
        limit: Maximum number of products to return (defaults to 3).

    Returns:
        List of dicts with keys: product_id, name, quantity_sold, revenue.
        Item revenue is the summed gross line_total before bill-level discount/tax.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError(f"limit must be a non-negative integer, got {limit!r}.")
    if limit == 0 or not sales:
        return []

    aggregated = _aggregate_products(sales)
    ranked = sorted(
        aggregated,
        key=lambda row: (-row["quantity_sold"], -row["revenue"], row["product_id"]),
    )
    return ranked[:limit]


def get_category_sales(
    sales: list[dict[str, Any]],
    products: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, int | float]]:
    """Return category-wise units sold and gross item revenue.

    Category resolution order for each sale item:
        1. item["category"] if present and non-empty.
        2. Matching product["category"] from `products` (looked up by product_id).
        3. "Uncategorized" if neither source provides a category.

    Args:
        sales: List of sale dictionaries.
        products: Optional list of product dictionaries for category lookup
            (the shared Sale item contract does not store category directly).

    Returns:
        Dict mapping category name -> {"units_sold": int, "revenue": float},
        sorted by revenue descending then category name ascending.
    """
    if not sales:
        return {}

    product_index = _build_product_index(products)
    totals: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"units_sold": 0, "revenue": Decimal("0.00")}
    )

    for sale in sales:
        for item in sale.get("items", []):
            product_id = str(item.get("product_id", "")).strip()
            category = str(item.get("category", "")).strip()
            if not category and product_id in product_index:
                category = str(product_index[product_id].get("category", "")).strip()
            if not category:
                category = "Uncategorized"

            quantity = _to_int(item.get("quantity", 0), "quantity")
            line_total = _item_line_total(item)

            totals[category]["units_sold"] += quantity
            totals[category]["revenue"] += line_total

    sorted_items = sorted(
        totals.items(),
        key=lambda entry: (-entry[1]["revenue"], entry[0]),
    )
    return {
        category: {
            "units_sold": stats["units_sold"],
            "revenue": _round_money(stats["revenue"]),
        }
        for category, stats in sorted_items
    }


def calculate_analytics(
    sales: list[dict[str, Any]],
    products: list[dict[str, Any]],
) -> dict[str, Any]:
    """Calculate overall sales and inventory analytics.

    Note on revenue figures:
        - `total_revenue` sums each bill's final `total` (after discount and tax).
        - `gross_item_revenue`, `top_products[*]["revenue"]`,
          `highest_revenue_product["revenue"]`, and `category_sales[*]["revenue"]`
          sum item `line_total` values (pre-discount, pre-tax), since discount
          and tax are applied at the bill level in the shared data contract.

    Args:
        sales: List of sale dictionaries.
        products: List of current product dictionaries.

    Returns:
        Dictionary containing sales totals, average bill, top 3 products,
        highest-revenue product, category-wise sales, and inventory summary.
    """
    analytics = _summarize_sales_totals(sales, products=products)

    total_stock_units = 0
    inventory_value = Decimal("0.00")
    low_stock_products: list[dict[str, Any]] = []

    for product in products:
        qty = _to_int(product.get("quantity", 0), "quantity")
        price = _to_decimal(product.get("price", 0), "price")
        total_stock_units += qty
        inventory_value += price * qty
        if qty < LOW_STOCK_THRESHOLD:
            low_stock_products.append(dict(product))

    low_stock_products.sort(
        key=lambda item: (
            _to_int(item.get("quantity", 0), "quantity"),
            str(item.get("product_id", "")),
        )
    )

    analytics["inventory_summary"] = {
        "total_products": len(products),
        "total_stock_units": total_stock_units,
        "inventory_value": _round_money(inventory_value),
        "low_stock_count": len(low_stock_products),
        "low_stock_products": low_stock_products,
    }
    return analytics


def generate_daily_report(
    sales: list[dict[str, Any]],
    date: str,
    products: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate a structured sales report for a single calendar date.

    Args:
        sales: List of sale dictionaries.
        date: Target date string in strict 'YYYY-MM-DD' format.
        products: Optional list of product dictionaries for category resolution.

    Returns:
        Dictionary with date, bill totals, revenue breakdown, average bill,
        top products, highest-revenue product, category sales, bill_numbers,
        and matching sale records.
    """
    target_date = _validate_date(date)
    daily_sales = [
        sale for sale in sales if str(sale.get("date", "")).strip() == target_date
    ]

    summary = _summarize_sales_totals(daily_sales, products=products)
    return {
        "date": target_date,
        **summary,
        "bill_numbers": [str(sale.get("bill_number", "")) for sale in daily_sales],
        "sales": [dict(sale) for sale in daily_sales],
    }


def _format_product_lines(top_products: list[dict[str, Any]]) -> list[str]:
    """Format ranked product entries for plain-text reports."""
    if not top_products:
        return ["  No products sold."]
    lines: list[str] = []
    for idx, product in enumerate(top_products, start=1):
        lines.append(
            f"  {idx}. {product['name']} ({product['product_id']}) - "
            f"Qty: {product['quantity_sold']}, Item Revenue: {product['revenue']:.2f}"
        )
    return lines


def _format_category_lines(
    category_sales: dict[str, dict[str, int | float]],
    gross_item_revenue: float,
) -> list[str]:
    """Format category-wise sales entries with revenue share percentages."""
    if not category_sales:
        return ["  No category sales recorded."]
    gross_dec = _to_decimal(gross_item_revenue, "gross_item_revenue")
    lines: list[str] = []
    for category, stats in category_sales.items():
        rev_dec = _to_decimal(stats["revenue"], "revenue")
        share = (rev_dec / gross_dec * Decimal("100")) if gross_dec > 0 else Decimal("0")
        lines.append(
            f"  - {category}: Units Sold: {stats['units_sold']}, "
            f"Item Revenue: {stats['revenue']:.2f} ({_round_money(share):.2f}%)"
        )
    return lines


def format_daily_report(report: dict[str, Any]) -> str:
    """Format a daily report dict (from generate_daily_report) as readable text."""
    lines = [
        "=" * 60,
        f"SHOPSMART / PESU MART DAILY SALES REPORT - {report['date']}",
        "=" * 60,
        f"Total Bills           : {report['total_bills']}",
        f"Total Units Sold      : {report['total_units_sold']}",
        f"Subtotal              : {report['total_subtotal']:.2f}",
        f"Total Discount        : {report['total_discount']:.2f}",
        f"Total Tax             : {report['total_tax']:.2f}",
        f"Total Revenue (Net)   : {report['total_revenue']:.2f}",
        f"Average Bill Value    : {report['average_bill']:.2f}",
        "",
        "Highest-Revenue Product (by item line_total):",
    ]

    top_rev = report.get("highest_revenue_product")
    if top_rev:
        lines.append(
            f"  {top_rev['name']} ({top_rev['product_id']}) - "
            f"Item Revenue: {top_rev['revenue']:.2f}, Qty: {top_rev['quantity_sold']}"
        )
    else:
        lines.append("  None")

    lines.append("")
    lines.append("Top 3 Products (by quantity sold):")
    lines.extend(_format_product_lines(report.get("top_products", [])))

    lines.append("")
    lines.append("Category-wise Sales (pre-discount/pre-tax item totals):")
    lines.extend(
        _format_category_lines(
            report.get("category_sales", {}),
            float(report.get("gross_item_revenue", 0.0)),
        )
    )

    bill_numbers = report.get("bill_numbers", [])
    lines.append("")
    lines.append(
        f"Bill Numbers          : {', '.join(bill_numbers) if bill_numbers else 'None'}"
    )
    lines.append("")
    lines.append("Bills and Items:")
    if report.get("sales"):
        for sale in report["sales"]:
            item_text = ", ".join(
                f"{item['name']} x {item['quantity']}" for item in sale.get("items", [])
            ) or "No items"
            lines.append(
                f"  {sale['bill_number']} | {sale['customer']['name']} | "
                f"{item_text} | Total: {sale['total']:.2f}"
            )
    else:
        lines.append("  No bills for this date.")
    lines.append("=" * 60)
    return "\n".join(lines)


def format_summary_report(
    products: list[dict[str, Any]],
    sales: list[dict[str, Any]],
) -> str:
    """Build the full ShopSmart text summary report."""
    analytics = calculate_analytics(sales, products)
    inventory = analytics["inventory_summary"]
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Group daily totals sorted chronologically.
    daily_totals: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"bills": 0, "units": 0, "revenue": Decimal("0.00")}
    )
    for sale in sales:
        sale_date = str(sale.get("date", "Unknown")).strip() or "Unknown"
        daily_totals[sale_date]["bills"] += 1
        daily_totals[sale_date]["revenue"] += _to_decimal(sale.get("total", 0), "total")
        for item in sale.get("items", []):
            daily_totals[sale_date]["units"] += _to_int(item.get("quantity", 0), "quantity")

    lines = [
        "=" * 64,
        "SHOPSMART / PESU MART INVENTORY & SALES SUMMARY REPORT",
        f"Generated At: {generated_at}",
        "=" * 64,
        "",
        "SALES OVERVIEW",
        "-" * 64,
        f"Total Bills           : {analytics['total_bills']}",
        f"Total Units Sold      : {analytics['total_units_sold']}",
        f"Gross Subtotal        : {analytics['total_subtotal']:.2f}",
        f"Total Discount        : {analytics['total_discount']:.2f}",
        f"Total Tax             : {analytics['total_tax']:.2f}",
        f"Total Revenue (Net)   : {analytics['total_revenue']:.2f}",
        f"Gross Item Revenue    : {analytics['gross_item_revenue']:.2f}",
        f"Average Bill Value    : {analytics['average_bill']:.2f}",
        "",
        "HIGHEST-REVENUE PRODUCT (BY ITEM LINE TOTAL)",
        "-" * 64,
    ]

    top_rev = analytics["highest_revenue_product"]
    if top_rev:
        lines.append(
            f"  {top_rev['name']} ({top_rev['product_id']}) - "
            f"Item Revenue: {top_rev['revenue']:.2f}, Qty Sold: {top_rev['quantity_sold']}"
        )
    else:
        lines.append("  No sales recorded.")

    lines.extend(
        [
            "",
            "TOP 3 PRODUCTS (BY QUANTITY SOLD)",
            "-" * 64,
            *_format_product_lines(analytics["top_products"]),
            "",
            "CATEGORY-WISE SALES (PRE-DISCOUNT/PRE-TAX ITEM TOTALS)",
            "-" * 64,
            *_format_category_lines(
                analytics["category_sales"],
                analytics["gross_item_revenue"],
            ),
            "",
            "DAILY SALES BREAKDOWN",
            "-" * 64,
        ]
    )

    if daily_totals:
        for sale_date in sorted(daily_totals):
            entry = daily_totals[sale_date]
            lines.append(
                f"  - {sale_date}: Bills: {entry['bills']}, "
                f"Units: {entry['units']}, Revenue (Net): {_round_money(entry['revenue']):.2f}"
            )
    else:
        lines.append("  No sales recorded.")

    lines.extend(
        [
            "",
            "INVENTORY OVERVIEW",
            "-" * 64,
            f"Total Products        : {inventory['total_products']}",
            f"Total Stock Units     : {inventory['total_stock_units']}",
            f"Total Inventory Value : {inventory['inventory_value']:.2f}",
            f"Low Stock (<{LOW_STOCK_THRESHOLD})       : {inventory['low_stock_count']}",
        ]
    )

    if inventory["low_stock_products"]:
        lines.append("Low-Stock Items:")
        for product in inventory["low_stock_products"]:
            lines.append(
                f"  - {product.get('name', '')} ({product.get('product_id', '')}) "
                f"[{product.get('category', 'Uncategorized')}]: "
                f"{product.get('quantity', 0)} left"
            )
    else:
        lines.append("  All products are sufficiently stocked.")

    lines.extend(["", "=" * 64])
    return "\n".join(lines)


def write_summary_report(
    products: list[dict[str, Any]],
    sales: list[dict[str, Any]],
    output_path: str | Path,
) -> Path:
    """Generate and write the text summary report to `output_path`.

    Parent directories are created automatically if they do not exist.

    Args:
        products: List of current product dictionaries.
        sales: List of sale dictionaries.
        output_path: Destination file path for the text summary report.

    Returns:
        Path object pointing to the written report file.
    """
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    report_text = format_summary_report(products, sales)
    destination.write_text(report_text + "\n", encoding="utf-8")
    return destination
