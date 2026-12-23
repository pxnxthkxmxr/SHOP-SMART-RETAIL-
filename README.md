# ShopSmart

ShopSmart is a Python 3.11+ command-line retail inventory and sales management system built using only the Python standard library.

## Run

Run from the `shopsmart/` directory or from anywhere using the full/relative path:

```sh
cd shopsmart
python main.py
```

All data and report paths are resolved relative to the `shopsmart/` directory.

## Project Layout

```text
shopsmart/
  main.py            # CLI menu, input handling, and module integration
  inventory.py       # Product loading/saving (CSV), search, update, filters
  sales.py           # Cart validation, billing rules, atomic checkout, JSON storage
  analytics.py       # Sales analytics, daily report, text summary generation
  data/
    products.csv     # Product catalog (initialized with sample products)
    sales.json       # Sales transaction history (initialized as [])
  reports/
    summary.txt      # Generated plain-text summary report
    daily_*.txt      # Generated daily sales reports (per YYYY-MM-DD date)
```

## Shared Data Formats

### Product (`data/products.csv`)

Columns: `product_id,name,category,price,quantity`

```json
{
  "product_id": "P101",
  "name": "Notebook",
  "category": "Stationery",
  "price": 50.0,
  "quantity": 25
}
```

- Low-stock threshold is strictly below `10` units (`quantity < 10`).
- Product IDs are matched case-insensitively across search, updates, and cart creation, and stored in canonical form.
- Prices are non-negative finite numbers rounded to 2 decimal places (`ROUND_HALF_UP`).
- Quantities are non-negative integers (cart quantities must be positive integers).

### Sale (`data/sales.json`)

```json
{
  "bill_number": "B-20261223-0001",
  "date": "2026-12-23",
  "customer": {"name": "Asha", "phone": "9876543210"},
  "items": [
    {
      "product_id": "P101",
      "name": "Notebook",
      "quantity": 2,
      "unit_price": 50.0,
      "line_total": 100.0
    }
  ],
  "subtotal": 100.0,
  "discount": 5.0,
  "tax": 17.1,
  "total": 112.1
}
```

- Bill numbers follow `B-YYYYMMDD-NNNN` and stay unique across existing sales and restarts.
- Sale dates and daily report filters use strict `YYYY-MM-DD` format (e.g. `2026-12-23`).
- Customer phone numbers accept digits and `+ - ( ) .` formatting with 7 to 15 digits total.
- Repeated product lines in a single cart are merged by `product_id` before stock validation, billing, and deduction.
- Missing or empty `products.csv` and `sales.json` files are initialized safely; malformed/corrupt files fail with an error without being overwritten.

## Discount and Tax Rules

Billing rules are centralized in `sales.py` (`Decimal` arithmetic with `ROUND_HALF_UP` to 2 decimal places):

- `DISCOUNT_RATE = Decimal("0.05")` — **5% discount** applied to the subtotal.
- `TAX_RATE = Decimal("0.18")` — **18% tax (GST)** applied **after** the discount (`APPLY_DISCOUNT_BEFORE_TAX = True`).
- `discount = round(subtotal * DISCOUNT_RATE, 2)`
- `tax = round((subtotal - discount) * TAX_RATE, 2)`
- `total = round(subtotal - discount + tax, 2)`

Example: subtotal `100.00` -> discount `5.00` -> taxable `95.00` -> tax `17.10` -> total `112.10`.

## Analytics Notes

- `total_revenue` sums each bill's net `total` (after discount and tax).
- `gross_item_revenue`, `get_top_products`, `highest_revenue_product`, and `get_category_sales` sum item `line_total` values (pre-discount/pre-tax), because discounts and taxes are recorded at the bill level.
- `get_category_sales(sales, products=None)` and `generate_daily_report(sales, date, products=None)` accept optional `products` to resolve categories by `product_id` (since the shared Sale item contract does not duplicate `category`). If omitted, items without a category are grouped under `"Uncategorized"`.

## Demo Walkthrough

1. Choose **1** to display the starting inventory (8 sample products; `P102`, `P105`, and `P107` are low stock).
2. Choose **2** to optionally add a new product.
3. Choose **7** to start a sale, enter customer name and phone (e.g. `Asha`, `9876543210`), add `P101` quantity `2` and `P104` quantity `1`, then enter `done`. Review the printed bill.
4. Choose **1** to confirm stock quantities were reduced (`P101` from `25` to `23`, `P104` from `18` to `17`).
5. Choose **8** to view top products and **9** to view full revenue and inventory analytics.
6. Choose **10** and enter today's date (`YYYY-MM-DD`) to view and save `reports/daily_YYYY-MM-DD.txt`.
7. Choose **11** to generate `reports/summary.txt`, then **0** to exit.
8. Restart `python main.py` and choose **1** to verify changes persisted in `data/products.csv` and `data/sales.json`.
