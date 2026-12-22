"""Explicit phase 01 importer for a quiescent database."""
import argparse
import json

from sqlalchemy.orm import Session

from app.database import engine, init_db
from app.services.asset_inventory import backfill, legacy_conflicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="initialize schema and import legacy inventory")
    args = parser.parse_args()
    if args.apply:
        init_db()
        conflicts = backfill(engine)
    else:
        with Session(engine) as db:
            conflicts = legacy_conflicts(db)
    print(json.dumps([{"setting_id": key, "reason": reason} for key, reason in conflicts]))


if __name__ == "__main__":
    main()
