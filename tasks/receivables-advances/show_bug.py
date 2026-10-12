"""
Creates the bug from task.toml in an OpenStock demo database, so it can be seen in the browser.

It records two bank-transfer sales paid from a customer's advance, exactly as the
Sales page does with "Apply advance" ticked:
  - DEMO Fully paid:  the advance covers the whole sale  -> should NOT be in Receivables
  - DEMO Partly paid: the advance covers 10.00 €         -> should show the rest only

Run it in an OpenStock copy that has the demo data (seed_demo.py), then open the
Receivables page. This writes to that copy's data/openstock.db; never use it on real data.
"""
import os
import sys

sys.path.insert(0, os.getcwd())  # import OpenStock from the current folder

from db import DB, load_config  # noqa: E402
from operations import Operations  # noqa: E402


def main():
    db = DB(load_config())
    db.connect()
    ops = Operations(db)
    cur = db.cursor()

    cur.execute("SELECT 1 FROM companies WHERE code='DEMO_FULL'")
    if cur.fetchone():
        print("The demo sales already exist. Open the Receivables page.")
        return 0

    cur.execute("SELECT item_code, supplier_code, cost_price FROM products "
                "WHERE stock1 >= 2 AND cost_price > 0 AND supplier_code <> '' LIMIT 1")
    product = cur.fetchone()
    if product is None:
        print("No product with stock found. Run seed_demo.py first.")
        return 2
    price = round(max(float(product["cost_price"]) * 2, 40.0), 2)

    def sale_paid_from_advance(code, name, advance):
        customer = db.create_company(code=code, name=name, payment_terms_days=14)
        db.register_advance(customer, advance, operator="DEMO")
        sale = ops.sell(customer_id=customer, invoice_date="2026-01-15", payment_method="transfer",
                        lines=[{"code": product["item_code"], "supplier_code": product["supplier_code"],
                                "price": price, "qty": 1}],
                        operator="DEMO", allow_below_min=True)
        used = db.use_advance(customer, sale["customer_debt"], doc_no=sale["invoice_no"],
                              operator="DEMO", document_id=sale["document_id"])
        return sale, used

    full, full_used = sale_paid_from_advance("DEMO_FULL", "DEMO Fully paid", 100000)
    part, part_used = sale_paid_from_advance("DEMO_PART", "DEMO Partly paid", 10)
    db.close()

    print(f"Created two sales of {full['customer_debt']:.2f} € each:")
    print(f"  {full['invoice_no']}  DEMO Fully paid   advance used {full_used:.2f} €"
          f"  -> should NOT appear in Receivables")
    print(f"  {part['invoice_no']}  DEMO Partly paid  advance used {part_used:.2f} €"
          f"  -> should appear with {part['customer_debt'] - part_used:.2f} €")
    print("\nOpen http://127.0.0.1:8080/receivables. With the bug, both are listed with the full amount.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
