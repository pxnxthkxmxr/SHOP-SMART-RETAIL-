"""Command line integration for ShopSmart (Member 4)."""

from datetime import date
from pathlib import Path

import analytics
import inventory
import sales


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"
PRODUCTS_PATH = DATA_DIR / "products.csv"
SALES_PATH = DATA_DIR / "sales.json"


def _choice(prompt, choices):
    ordered = sorted(choices, key=lambda c: (int(c) if c.isdigit() else 999, c))
    while True:
        value = input(prompt).strip()
        if value in choices:
            return value
        print("Please enter one of: " + ", ".join(ordered))


def _number(prompt, cast, positive=False):
    while True:
        raw = input(prompt).strip()
        try:
            value = cast(raw)
        except ValueError:
            kind = "whole number" if cast is int else "number"
            print(f"Enter a valid {kind}.")
            continue
        if positive and value <= 0:
            print("Value must be greater than 0.")
            continue
        if not positive and value < 0:
            print("Value cannot be negative.")
            continue
        return value


def _date_input(prompt="Date (YYYY-MM-DD): "):
    while True:
        raw = input(prompt).strip()
        try:
            parsed = date.fromisoformat(raw)
            if parsed.isoformat() != raw:
                raise ValueError
            return raw
        except ValueError:
            print("Enter a valid date in YYYY-MM-DD format.")


def _print_products(products):
    if not products:
        print("No products found.")
        return
    print(f"{'ID':<12} {'Name':<24} {'Category':<18} {'Price':>10} {'Qty':>6}")
    print("-" * 74)
    for p in products:
        print(
            f"{p['product_id']:<12} {p['name']:<24} {p['category']:<18} "
            f"{p['price']:>10.2f} {p['quantity']:>6}"
        )


def _print_category_wise(products):
    if not products:
        print("No products found.")
        return
    grouped = {}
    for product in products:
        grouped.setdefault(product["category"], []).append(product)
    for category in sorted(grouped, key=str.lower):
        print(f"\nCategory: {category} ({len(grouped[category])} item(s))")
        _print_products(grouped[category])


def _print_bill(bill):
    discount_pct = float(sales.DISCOUNT_RATE * 100)
    tax_pct = float(sales.TAX_RATE * 100)
    discount_text = f"-{bill['discount']:.2f}"
    print("\n" + "=" * 60)
    print("SHOPSMART SALES BILL")
    print("=" * 60)
    print(f"Bill Number : {bill['bill_number']}")
    print(f"Date        : {bill['date']}")
    print(f"Customer    : {bill['customer']['name']} ({bill['customer']['phone']})")
    print("-" * 60)
    print(f"{'ID':<8} {'Item':<22} {'Qty':>5} {'Price':>10} {'Total':>11}")
    print("-" * 60)
    for item in bill["items"]:
        print(
            f"{item['product_id']:<8} {item['name']:<22} "
            f"{item['quantity']:>5} {item['unit_price']:>10.2f} {item['line_total']:>11.2f}"
        )
    print("-" * 60)
    print(f"{'Subtotal':<46} {bill['subtotal']:>12.2f}")
    print(f"{f'Discount ({discount_pct:g}%)':<46} {discount_text:>12}")
    print(f"{f'Tax ({tax_pct:g}% after discount)':<46} {bill['tax']:>12.2f}")
    print("=" * 60)
    print(f"{'TOTAL':<46} {bill['total']:>12.2f}")
    print("=" * 60)


def _print_top_products(top_products):
    if not top_products:
        print("No sales recorded yet.")
        return
    print(f"\nTop Products (by quantity sold):")
    print(f"{'#':<4} {'ID':<10} {'Name':<24} {'Qty':>6} {'Revenue':>12}")
    print("-" * 60)
    for idx, item in enumerate(top_products, start=1):
        print(
            f"{idx:<4} {item['product_id']:<10} {item['name']:<24} "
            f"{item['quantity_sold']:>6} {item['revenue']:>12.2f}"
        )


def _print_analytics(summary):
    print("\n" + "=" * 60)
    print("SHOPSMART ANALYTICS")
    print("=" * 60)
    print(f"Total Bills           : {summary['total_bills']}")
    print(f"Total Units Sold      : {summary['total_units_sold']}")
    print(f"Total Subtotal        : {summary['total_subtotal']:.2f}")
    print(f"Total Discount        : {summary['total_discount']:.2f}")
    print(f"Total Tax             : {summary['total_tax']:.2f}")
    print(f"Total Revenue (Net)   : {summary['total_revenue']:.2f}")
    print(f"Gross Item Revenue    : {summary['gross_item_revenue']:.2f}")
    print(f"Average Bill Value    : {summary['average_bill']:.2f}")

    top_rev = summary["highest_revenue_product"]
    if top_rev:
        print(
            f"Highest-Revenue Item  : {top_rev['name']} ({top_rev['product_id']}) - "
            f"{top_rev['revenue']:.2f} ({top_rev['quantity_sold']} units)"
        )
    else:
        print("Highest-Revenue Item  : None")

    _print_top_products(summary["top_products"])

    print("\nCategory-wise Sales (pre-discount/pre-tax item totals):")
    if summary["category_sales"]:
        for category, stats in summary["category_sales"].items():
            print(
                f"  - {category}: Units Sold: {stats['units_sold']}, "
                f"Item Revenue: {stats['revenue']:.2f}"
            )
    else:
        print("  No category sales recorded.")

    inv = summary["inventory_summary"]
    print("\nInventory Summary:")
    print(f"  Products            : {inv['total_products']}")
    print(f"  Total Stock Units   : {inv['total_stock_units']}")
    print(f"  Inventory Value     : {inv['inventory_value']:.2f}")
    print(f"  Low Stock (<{inventory.LOW_STOCK_THRESHOLD})      : {inv['low_stock_count']}")
    if inv["low_stock_products"]:
        print("  Low-Stock Items:")
        for product in inv["low_stock_products"]:
            print(
                f"    - {product['name']} ({product['product_id']}) "
                f"[{product['category']}]: {product['quantity']} left"
            )
    else:
        print("  All products are sufficiently stocked.")
    print("=" * 60)


def _save_products(products):
    try:
        inventory.save_products(products, PRODUCTS_PATH)
    except OSError as exc:
        print(f"Could not save {PRODUCTS_PATH}: {exc}")
        raise


def _checkout(products, sales_history):
    customer = {
        "name": input("Customer name: ").strip(),
        "phone": input("Customer phone (7-15 digits): ").strip(),
    }
    requested_items = []
    while True:
        product_id = input("Product ID (or 'done' to checkout, 'cancel' to cancel): ").strip()
        if not product_id:
            print("Enter a product ID, 'done', or 'cancel'.")
            continue
        if product_id.lower() == "cancel":
            print("Sale cancelled.")
            return
        if product_id.lower() == "done":
            break
        quantity = _number("Quantity: ", int, positive=True)
        requested_items.append({"product_id": product_id, "quantity": quantity})

    if not requested_items:
        print("Cart is empty; sale not completed.")
        return

    cart = sales.create_cart(products, requested_items)
    details = sales.calculate_bill(cart, sales.DISCOUNT_RATE, sales.TAX_RATE)
    # complete_sale validates everything before writing, persists sales.json,
    # saves updated inventory via inventory.save_products, and updates products in place.
    bill = sales.complete_sale(products, customer, cart, details)
    sales_history.append(bill)
    _print_bill(bill)


def _menu():
    print("\nShopSmart")
    print("1 List products  2 Add product  3 Search  4 Update")
    print("5 Filter category  6 Low stock  7 New sale  8 Top products")
    print("9 Analytics  10 Daily report  11 Summary report  0 Exit")
    return _choice("Select: ", {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"})


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        products = inventory.load_products(PRODUCTS_PATH)
        sales_history = sales.load_sales(SALES_PATH)
    except (OSError, ValueError) as exc:
        print(f"Could not load ShopSmart data: {exc}")
        return

    while True:
        choice = _menu()
        try:
            if choice == "0":
                print("Thank you for using ShopSmart!")
                return
            if choice == "1":
                _print_products(products)
            elif choice == "2":
                product = {
                    "product_id": input("Product ID: ").strip(),
                    "name": input("Name: ").strip(),
                    "category": input("Category: ").strip(),
                    "price": _number("Price: ", float),
                    "quantity": _number("Quantity: ", int),
                }
                inventory.add_product(products, product)
                _save_products(products)
                print("Product added.")
            elif choice == "3":
                _print_products(inventory.search_products(products, input("Search ID or name: ").strip()))
            elif choice == "4":
                product_id = input("Product ID: ").strip()
                price_text = input("New price (blank to keep): ").strip()
                quantity_text = input("New quantity (blank to keep): ").strip()
                price = float(price_text) if price_text else None
                quantity = int(quantity_text) if quantity_text else None
                inventory.update_product(products, product_id, price=price, quantity=quantity)
                _save_products(products)
                print("Product updated.")
            elif choice == "5":
                category = input("Category (blank for all grouped by category): ").strip()
                if category:
                    _print_products(inventory.get_by_category(products, category))
                else:
                    _print_category_wise(products)
            elif choice == "6":
                low = inventory.get_low_stock(products)
                if low:
                    print(f"\nLow-stock products (quantity < {inventory.LOW_STOCK_THRESHOLD}):")
                _print_products(low)
            elif choice == "7":
                _checkout(products, sales_history)
            elif choice == "8":
                _print_top_products(analytics.get_top_products(sales_history, limit=3))
            elif choice == "9":
                _print_analytics(analytics.calculate_analytics(sales_history, products))
            elif choice == "10":
                report_date = _date_input()
                report = analytics.generate_daily_report(
                    sales_history, report_date, products=products
                )
                report_text = analytics.format_daily_report(report)
                print(report_text)
                daily_path = REPORTS_DIR / f"daily_{report_date}.txt"
                daily_path.parent.mkdir(parents=True, exist_ok=True)
                daily_path.write_text(report_text + "\n", encoding="utf-8")
                print(f"Daily report written to {daily_path}")
            elif choice == "11":
                destination = REPORTS_DIR / "summary.txt"
                analytics.write_summary_report(products, sales_history, destination)
                print(f"Summary report written to {destination}")
        except ValueError as exc:
            print(f"Invalid input: {exc}")
        except RuntimeError as exc:
            print(f"Operation failed: {exc}")
        except OSError as exc:
            print(f"Could not save or access a ShopSmart file: {exc}")
            return


if __name__ == "__main__":
    main()
