"""Assign an existing local group to an account using filesystem access."""

import argparse
from pathlib import Path

from splitsmart.store import Ledger


def assign_owner(ledger, group_id, username):
    with ledger.transaction() as db:
        ledger.group(db, group_id)
        account = db.execute(
            "SELECT id FROM accounts WHERE username=?", (username.strip().lower(),)
        ).fetchone()
        if account is None:
            raise ValueError("Create the account in SplitSmart first.")
        existing = db.execute(
            "SELECT account_id,owner FROM access WHERE group_id=?", (group_id,)
        ).fetchall()
        if existing:
            if any(
                row["owner"] and row["account_id"] == account["id"] for row in existing
            ):
                return
            raise ValueError("This group already has an owner.")
        db.execute(
            "INSERT INTO access(group_id,account_id,owner) VALUES (?,?,1)",
            (group_id, account["id"]),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--assign", nargs=2, metavar=("GROUP_ID", "USERNAME"))
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Specify an existing SQLite database.")
    ledger = Ledger(args.database, require_sign_in=True)
    if args.assign:
        group_id, username = args.assign
        try:
            assign_owner(ledger, int(group_id), username)
        except ValueError as err:
            parser.error(str(err))
        print(f"Group {group_id} is available to {username}.")
    else:
        with ledger.transaction(False) as db:
            for row in db.execute(
                """SELECT id,name FROM groups WHERE NOT EXISTS
                   (SELECT 1 FROM access WHERE group_id=groups.id) ORDER BY id"""
            ):
                print(f"{row['id']}\t{row['name']}")


if __name__ == "__main__":
    main()
