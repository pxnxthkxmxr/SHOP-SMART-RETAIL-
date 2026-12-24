# ShopSmart

ShopSmart is a Python 3.11+ retail inventory and sales app. It uses only the
Python standard library. Run the command-line app from any working directory:

```sh
python3 /path/to/shopsmart/main.py
```

The browser POS uses the Stitch frontend and reads/writes `data/products.csv`
and `data/sales.json`. Start it from the project folder:

```sh
cd /path/to/shopsmart
python3 webapp.py
```

Open `http://127.0.0.1:8000`. The manager can manage inventory, view every
sale, access reports, download the CSV/JSON files, and reset staff PINs.
Counter 1, Counter 2, and Counter 3 can search inventory, make sales, and view
their own sales and receipts. Sales ownership is kept in `data/sale_owners.json`
so the shared sale record contract stays unchanged. Summary and daily text
reports are written to `reports/`. Managers can delete products and reset the
sales history from the browser; reset clears sales and counter attributions.
The Sales table and receipt show which counter billed each sale.

First-run demo sign-ins (change them from **Counters** after signing in as
manager):

| Account | PIN |
| --- | ---: |
| Store Manager | `0001` |
| Counter 1 | `1001` |
| Counter 2 | `1002` |
| Counter 3 | `1003` |

## Demo script

1. Choose **1** to show the starting inventory.
2. Choose **7**, enter a customer, add `P101` quantity `2` and `P104` quantity
   `1`, then enter `done`. Show the returned bill.
3. Choose **1** and show the reduced quantities.
4. Choose **8** for top products and **10** for today's daily report.
5. Choose **11** to write the summary report, then **0** to exit.
6. Restart and choose **1** to show persisted inventory; the sale remains in
   `data/sales.json`.

Billing uses the shared rule defined in `sales.py`: a 5% discount followed by
18% tax. Checkout validates all cart lines before atomically saving the sale and
updated inventory. The top level app keeps those loaded objects in memory and
passes them into the inventory and analytics functions.
