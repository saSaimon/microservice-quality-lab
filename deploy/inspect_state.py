"""Read-only SQLite inspection inside the owning service, independent of its API."""
import argparse,json,sqlite3
from pathlib import Path
def main():
    p=argparse.ArgumentParser();p.add_argument("service",choices=("inventory","order"));p.add_argument("--db",type=Path);a=p.parse_args()
    db_path=a.db or Path("/data/inventory.sqlite" if a.service=="inventory" else "/data/orders.sqlite")
    tables=(("stock","sku"),("reservations","id")) if a.service=="inventory" else (("orders","id"),)
    with sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        result={table:{row[key]:dict(row) for row in db.execute("SELECT * FROM "+table)} for table,key in tables}
    print(json.dumps(result))
if __name__=="__main__":main()
