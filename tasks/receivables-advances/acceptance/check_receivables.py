# -*- coding: utf-8 -*-
"""
Acceptance check: the receivables report must account for customer advances.

Lives OUTSIDE the agent's writable area. The harness mounts this directory
read-only at /acceptance inside the sandbox and runs it with the working
directory set to the repository copy (/work).

Scenario (operations.sell -> db.use_advance -> db.get_receivables):
  A) a bank-transfer sale fully paid from an advance must not be listed as owed
  B) a sale partly paid from an advance must list only the remaining amount
  C) a sale without an advance still lists its full gross amount
Exit code 0 = pass, 1 = fail, 2 = could not run.
"""
import os
import shutil
import sys
import tempfile

REPO = os.getcwd()
sys.path.insert(0, REPO)

from db import DB, load_config  # noqa: E402
from operations import Operations  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print("  [{}] {} {}".format("OK" if cond else "FAIL", name, detail))
    if not cond:
        FAILS.append(name)


def main():
    live = os.path.join(REPO, "data", "openstock.db")
    if not os.path.exists(live):
        print("No database at data/openstock.db (run the task setup first).")
        return 2
    tmp = tempfile.mkdtemp(prefix="acc_")
    copy = os.path.join(tmp, "acc.db")
    shutil.copy2(live, copy)
    cfg = load_config()
    cfg["sqlite_path"] = copy
    db = DB(cfg)
    db.connect()
    ops = Operations(db)
    cur = db.cursor()

    cur.execute("SELECT item_code, supplier_code, cost_price FROM products "
                "WHERE stock1 >= 3 AND cost_price > 0 AND supplier_code <> '' LIMIT 1")
    p = cur.fetchone()
    if p is None:
        print("No product with stock in the demo database.")
        return 2
    price = round(max(float(p["cost_price"]) * 2, 40.0), 2)

    def sale(customer):
        r = ops.sell(customer_id=customer, invoice_date="2026-01-15", payment_method="transfer",
                     lines=[{"code": p["item_code"], "supplier_code": p["supplier_code"],
                             "price": price, "qty": 1}],
                     operator="ACCEPT", allow_below_min=True)
        assert r.get("ok"), r
        return r

    def row_for(document_id):
        return [r for r in db.get_receivables() if r["id"] == document_id]

    print("A) Sale fully paid from an advance")
    cust_a = db.create_company(code="ACC_A", name="Acceptance A", payment_terms_days=14)
    db.register_advance(cust_a, 100000, operator="ACCEPT")
    ra = sale(cust_a)
    used = db.use_advance(cust_a, ra["customer_debt"], doc_no=ra["invoice_no"],
                          operator="ACCEPT", document_id=ra["document_id"])
    check("advance covered the whole debt", abs(used - ra["customer_debt"]) < 0.01,
          "used={} debt={}".format(used, ra["customer_debt"]))
    rows = row_for(ra["document_id"])
    check("fully paid sale is not listed as owed", rows == [],
          "listed={}".format([r["amount"] for r in rows]))

    print("B) Sale partly paid from an advance")
    cust_b = db.create_company(code="ACC_B", name="Acceptance B", payment_terms_days=14)
    db.register_advance(cust_b, 10, operator="ACCEPT")
    rb = sale(cust_b)
    used_b = db.use_advance(cust_b, rb["customer_debt"], doc_no=rb["invoice_no"],
                            operator="ACCEPT", document_id=rb["document_id"])
    rows = row_for(rb["document_id"])
    expected = round(rb["customer_debt"] - used_b, 2)
    check("partly paid sale is listed once", len(rows) == 1, "rows={}".format(len(rows)))
    if rows:
        check("listed amount is the remaining debt", abs(rows[0]["amount"] - expected) < 0.01,
              "listed={} expected={}".format(rows[0]["amount"], expected))

    print("C) Sale without an advance")
    cust_c = db.create_company(code="ACC_C", name="Acceptance C", payment_terms_days=14)
    rc = sale(cust_c)
    rows = row_for(rc["document_id"])
    check("unpaid sale listed with full gross amount",
          len(rows) == 1 and abs(rows[0]["amount"] - rc["customer_debt"]) < 0.01,
          "rows={}".format([r["amount"] for r in rows]))

    print("D) Sales that must never be listed")
    cust_d = db.create_company(code="ACC_D", name="Acceptance D", payment_terms_days=14)
    paid = sale(cust_d)
    db.mark_paid(paid["document_id"])
    check("sale marked as paid is not listed", row_for(paid["document_id"]) == [])
    cancelled = sale(cust_d)
    ops.cancel_document(cancelled["document_id"], operator="ACCEPT")
    check("cancelled sale is not listed", row_for(cancelled["document_id"]) == [])
    cash = ops.sell(customer_id=cust_d, invoice_date="2026-01-15", payment_method="cash",
                    lines=[{"code": p["item_code"], "supplier_code": p["supplier_code"],
                            "price": price, "qty": 1}],
                    operator="ACCEPT", allow_below_min=True)
    check("cash sale is not listed", row_for(cash["document_id"]) == [])

    print("E) Every listed row is an active, unpaid bank-transfer sale")
    bad = []
    for r in db.get_receivables():
        cur.execute("SELECT type, status, payment_method, paid_at FROM documents WHERE id=?", (r["id"],))
        d = cur.fetchone()
        if not d or d[0] != "SALE" or (d[1] or "active") != "active" or d[2] != "transfer" or d[3]:
            bad.append(r["id"])
    check("no other documents are listed", bad == [], "unexpected ids={}".format(bad))

    db.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print("\nRESULT: {}".format("FAIL ({})".format(len(FAILS)) if FAILS else "PASS"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
