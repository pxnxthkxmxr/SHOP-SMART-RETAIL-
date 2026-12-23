products = []
LOW_STOCK_LIMIT = 10


def get_non_empty(prompt):
    while True:
        value = input(prompt).strip()
        if value:
            return value
        print("Input cannot be empty. Try again.")


def get_non_negative_float(prompt):
    while True:
        try:
            value = float(input(prompt))
            if value >= 0:
                return value
            print("Value cannot be negative. Try again.")
        except ValueError:
            print("Invalid number! Please enter a valid price.")


def get_non_negative_int(prompt):
    while True:
        try:
            value = int(input(prompt))
            if value >= 0:
                return value
            print("Value cannot be negative. Try again.")
        except ValueError:
            print("Invalid number! Please enter a whole number.")


def print_table(items):
    print(f"\n{'ID':<10} {'Name':<20} {'Category':<15} {'Price':>10} {'Qty':>6}")
    print("-" * 65)
    for p in items:
        print(f"{p['id']:<10} {p['name']:<20} {p['category']:<15} {p['price']:>10.2f} {p['quantity']:>6}")


# 1. Add new product
def add_product():
    pid = get_non_empty("Enter Product ID: ")

    for product in products:
        if product["id"].lower() == pid.lower():
            print("Product ID already exists!")
            return

    name = get_non_empty("Enter Product Name: ")
    category = get_non_empty("Enter Category: ")
    price = get_non_negative_float("Enter Price: ")
    quantity = get_non_negative_int("Enter Quantity: ")

    products.append({
        "id": pid,
        "name": name,
        "category": category,
        "price": price,
        "quantity": quantity
    })
    print("Product added successfully!")


# 2. Display all products
def display_products():
    if not products:
        print("No products available!")
        return

    print_table(products)


# 3. Search product using ID or name
def search_product():
    key = input("Enter Product ID or Name: ").strip().lower()
    if not key:
        print("Search key cannot be empty!")
        return

    matches = [
        p for p in products
        if p["id"].lower() == key or p["name"].lower() == key
    ]

    if matches:
        print("Product Found:")
        print_table(matches)
    else:
        print("Product not found!")


# 4. Update product quantity and price
def update_product():
    pid = input("Enter Product ID to update: ").strip().lower()

    for p in products:
        if p["id"].lower() == pid:
            new_quantity = get_non_negative_int("Enter new quantity: ")
            new_price = get_non_negative_float("Enter new price: ")
            p["quantity"] = new_quantity
            p["price"] = new_price
            print("Product updated successfully!")
            return

    print("Product not found!")


# 5. Identify products with low stock
def low_stock():
    if not products:
        print("No products available!")
        return

    low_items = [p for p in products if p["quantity"] < LOW_STOCK_LIMIT]

    if low_items:
        print(f"\nProducts with quantity less than {LOW_STOCK_LIMIT}:")
        print_table(low_items)
    else:
        print("No low-stock products!")


# 6. Display category-wise products
def category_wise():
    cat = input("Enter Category: ").strip().lower()
    if not cat:
        print("Category cannot be empty!")
        return

    matches = [p for p in products if p["category"].lower() == cat]

    if matches:
        print_table(matches)
    else:
        print("No products found in this category!")


def main():
    while True:
        print("\n===== SHOPSMART INVENTORY MANAGEMENT =====")
        print("1. Add Product")
        print("2. Display All Products")
        print("3. Search Product")
        print("4. Update Product")
        print("5. Display Low Stock Products")
        print("6. Display Category-wise Products")
        print("7. Exit")

        choice = input("Enter your choice: ").strip()

        if choice == "1":
            add_product()
        elif choice == "2":
            display_products()
        elif choice == "3":
            search_product()
        elif choice == "4":
            update_product()
        elif choice == "5":
            low_stock()
        elif choice == "6":
            category_wise()
        elif choice == "7":
            print("Thank you for using ShopSmart!")
            break
        else:
            print("Invalid choice! Try again.")


if __name__ == "__main__":
    main()
