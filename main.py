"""Command line integration for ShopSmart."""

from datetime import date
from pathlib import Path

import analytics
import inventory
import sales


ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"
PRODUCTS_PATH = DATA_DIR / "products.csv"
SALES_PATH = DATA_DIR / "sales.json"


def _choice(prompt, choices):
    while True:
        value = input(prompt).strip()
        if value in choices:
            return value
        print("Please enter one of: " + ", ".join(choices))


def _number(prompt, cast):
    while True:
        try:
            return cast(input(prompt).strip())
        except ValueError:
            print("Enter a valid number.")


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
    for p in products:
        print(f"{p['product_id']:<12} {p['name']:<24} {p['category']:<18} {p['price']:>10.2f} {p['quantity']:>6}")


def _save_products(products):
    try:
        inventory.save_products(products, PRODUCTS_PATH)
    except OSError as exc:
        print(f"Could not save {PRODUCTS_PATH}: {exc}")
        raise SystemExit(1)


def _checkout(products, sales_history):
    customer = {"name": input("Customer name: ").strip(), "phone": input("Customer phone: ").strip()}
    requested_items = []
    while True:
        product_id = input("Product ID (or 'done' to checkout, 'cancel' to cancel): ").strip()
        if product_id.lower() == "cancel":
            print("Sale cancelled.")
            return
        if product_id.lower() == "done":
            break
        quantity = _number("Quantity: ", int)
        requested_items.append({"product_id": product_id, "quantity": quantity})
    if not requested_items:
        print("Cart is empty; sale not completed.")
        return
    cart = sales.create_cart(products, requested_items)
    details = sales.calculate_bill(cart, sales.DISCOUNT_RATE, sales.TAX_RATE)
    bill = sales.complete_sale(products, customer, cart, details)
    sales_history.append(bill)
    receipt = sales.format_receipt(bill)
    receipt_path = REPORTS_DIR / f"{bill['bill_number']}.txt"
    try:
        receipt_path.write_text(receipt, encoding="utf-8")
    except OSError as exc:
        print(f"Could not save receipt file {receipt_path}: {exc}")
        raise SystemExit(1)
    print("\nSale complete:\n")
    print(receipt)
    print(f"Receipt saved to {receipt_path}")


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
                inventory.add_product(products, product) #Add product generator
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
                _print_products(inventory.get_by_category(products, input("Category: ").strip()))
            elif choice == "6":
                _print_products(inventory.get_low_stock(products))
            elif choice == "7":
                _checkout(products, sales_history)
            elif choice == "8":
                print(analytics.get_top_products(sales_history, limit=3)) #Top products generator
            elif choice == "9":
                print(analytics.calculate_analytics(sales_history, products)) #Analytics generator
            elif choice == "10":
                report_date = _date_input()
                report = analytics.generate_daily_report(sales_history, report_date, products)  #Daily report generator
                destination = REPORTS_DIR / f"daily-{report_date}.txt"
                destination.write_text(analytics.format_daily_report(report) + "\n", encoding="utf-8")
                print(analytics.format_daily_report(report))
                print(f"Daily report saved to {destination}")
            elif choice == "11":
                destination = REPORTS_DIR / "summary.txt"
                analytics.write_summary_report(products, sales_history, destination) #Summary report generator
                print(f"Summary report written to {destination}")
        except ValueError as exc:
            print(f"Invalid input: {exc}")
        except sales.SalesError as exc:
            print(f"Sale operation failed: {exc}")
            return
        except OSError as exc:
            print(f"Could not save or access a ShopSmart file: {exc}")
            return


if __name__ == "__main__":
    main()
