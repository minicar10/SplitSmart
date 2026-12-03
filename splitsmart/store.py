import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path

from splitsmart.money import CATEGORIES, MAX_MEMBERS, shares_for, valid_amount

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, members TEXT NOT NULL, demo INTEGER DEFAULT 0
);
-- Keep retired IDs out of circulation while other sessions may still hold them.
CREATE TABLE IF NOT EXISTS deleted_group_ids (id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS expenses (
 id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups
);
CREATE TABLE IF NOT EXISTS revisions (
 expense_id INTEGER NOT NULL REFERENCES expenses, version INTEGER NOT NULL,
 title TEXT NOT NULL, amount INTEGER NOT NULL, payer TEXT NOT NULL, shares TEXT NOT NULL,
 mode TEXT NOT NULL, category TEXT NOT NULL, day TEXT NOT NULL, deleted INTEGER NOT NULL,
 saved TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(expense_id, version)
);
CREATE TABLE IF NOT EXISTS payments (
 id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups,
 sender TEXT NOT NULL, receiver TEXT NOT NULL, amount INTEGER NOT NULL, day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
 id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt BLOB NOT NULL, digest BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS access (
 group_id INTEGER NOT NULL REFERENCES groups, account_id INTEGER NOT NULL REFERENCES accounts,
 owner INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(group_id, account_id)
);
CREATE TABLE IF NOT EXISTS member_claims (
 group_id INTEGER NOT NULL, account_id INTEGER NOT NULL, member TEXT NOT NULL,
 PRIMARY KEY(group_id, account_id), UNIQUE(group_id, member),
 FOREIGN KEY(group_id,account_id) REFERENCES access(group_id,account_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS invitations (
 digest BLOB PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups, expires INTEGER NOT NULL
);
"""


class GroupAccessError(ValueError):
    """The account lacks the requested group permission."""


class Ledger:
    def __init__(self, path, *, require_sign_in=True):
        self.path = Path(path)
        self.require_sign_in = require_sign_in
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
        with self.transaction() as db:
            if (
                not require_sign_in
                and db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()
            ):
                raise ValueError("Demo mode requires a database without accounts.")
            if (
                not require_sign_in
                and not db.execute("SELECT 1 FROM groups LIMIT 1").fetchone()
                and not db.execute("SELECT 1 FROM deleted_group_ids LIMIT 1").fetchone()
            ):
                members = ["Alex Morgan", "Jamie Chen", "Sam Rivera", "Taylor Reed"]
                group = self.insert_group(db, "Cabin weekend", members, True)
                examples = [
                    ("Lakeside cabin", 36000, 0, 3, 3),
                    ("Weekend groceries", 8640, 1, 1, 2),
                    ("Gas for the drive", 4800, 2, 2, 2),
                    ("Dinner at Pine House", 12800, 0, 0, 1),
                    ("Trailhead coffees", 2400, 3, 0, 0),
                ]
                for title, amount, who, category, days in examples:
                    self.write_expense(
                        db,
                        group,
                        members,
                        title,
                        amount,
                        members[who],
                        None,
                        CATEGORIES[category],
                        (date.today() - timedelta(days=days)).isoformat(),
                    )

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self, write=True):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def insert_group(self, db, name, members, demo=False):
        return db.execute(
            """INSERT INTO groups(id,name,members,demo)
               SELECT MAX(COALESCE((SELECT MAX(id) FROM groups),0),
                          COALESCE((SELECT MAX(id) FROM deleted_group_ids),0)) + 1, ?, ?, ?""",
            (name, json.dumps(members), demo),
        ).lastrowid

    def register(self, username, password):
        username = username.strip().lower()
        if (
            not 3 <= len(username) <= 40
            or not username.isascii()
            or not all(char.isalnum() or char in "_.-" for char in username)
        ):
            raise ValueError(
                "Use 3–40 letters, digits, periods, underscores, or hyphens for the username."
            )
        if not 4 <= len(password) <= 128:
            raise ValueError("Use a password between 4 and 128 characters.")
        salt = secrets.token_bytes(16)
        digest = self.password_digest(password, salt)
        with self.transaction() as db:
            row = db.execute(
                "INSERT INTO accounts(username,salt,digest) VALUES (?,?,?) ON CONFLICT(username) DO NOTHING RETURNING id",
                (username, salt, digest),
            ).fetchone()
            if not row:
                raise ValueError("That username is already taken.")
            return row["id"]

    @staticmethod
    def password_digest(password, salt):
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2
        )

    def authenticate(self, username, password):
        if len(password) > 128:
            raise ValueError("Incorrect username or password.")
        with self.transaction(False) as db:
            row = db.execute(
                "SELECT id,salt,digest FROM accounts WHERE username=?",
                (username.strip().lower(),),
            ).fetchone()
        digest = self.password_digest(password, row["salt"] if row else bytes(16))
        if not row or not hmac.compare_digest(digest, row["digest"]):
            raise ValueError("Incorrect username or password.")
        return row["id"]

    def authorize(self, db, gid, actor, *, owner=False):
        if not self.require_sign_in and not owner:
            return
        if not db.execute(
            "SELECT 1 FROM access WHERE group_id=? AND account_id=? AND owner>=?",
            (gid, actor, int(owner)),
        ).fetchone():
            raise GroupAccessError("You do not have access to this group.")

    def access_summary(self, gid, actor):
        with self.transaction(False) as db:
            self.authorize(db, gid, actor, owner=True)
            accounts = db.execute(
                """SELECT a.id,a.username,m.owner FROM access m
                   JOIN accounts a ON a.id=m.account_id WHERE m.group_id=?
                   ORDER BY m.owner DESC,a.username""",
                (gid,),
            ).fetchall()
            pending = db.execute(
                "SELECT COUNT(*) FROM invitations WHERE group_id=? AND expires>?",
                (gid, int(time.time())),
            ).fetchone()[0]
            return accounts, pending

    def remove_access(self, gid, actor, account_id):
        with self.transaction() as db:
            self.authorize(db, gid, actor, owner=True)
            if actor == account_id:
                raise ValueError("The group owner cannot be removed.")
            removed = db.execute(
                "DELETE FROM access WHERE group_id=? AND account_id=? AND owner=0",
                (gid, account_id),
            )
            if not removed.rowcount:
                raise ValueError("That account no longer has member access.")

    def cancel_invitations(self, gid, actor):
        with self.transaction() as db:
            self.authorize(db, gid, actor, owner=True)
            return db.execute(
                "DELETE FROM invitations WHERE group_id=? AND expires>?",
                (gid, int(time.time())),
            ).rowcount

    def create_invite(self, gid, actor):
        token = secrets.token_urlsafe(32)
        with self.transaction() as db:
            self.authorize(db, gid, actor, owner=True)
            db.execute(
                "INSERT INTO invitations(digest,group_id,expires) VALUES (?,?,?)",
                (
                    hashlib.sha256(token.encode()).digest(),
                    gid,
                    int(time.time()) + 86400,
                ),
            )
        return token

    def accept_invite(self, token, actor):
        digest = hashlib.sha256(token.strip().encode()).digest()
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id=?", (actor,)).fetchone():
                raise ValueError("Sign in to accept an invitation.")
            row = db.execute(
                "SELECT group_id FROM invitations WHERE digest=? AND expires>?",
                (digest, int(time.time())),
            ).fetchone()
            if not row:
                raise ValueError(
                    "This invitation is invalid, expired, or already used."
                )
            gid = row["group_id"]
            added = db.execute(
                "INSERT INTO access(group_id,account_id) VALUES (?,?) ON CONFLICT DO NOTHING",
                (gid, actor),
            )
            if not added.rowcount:
                raise ValueError("You already have access to this group.")
            db.execute("DELETE FROM invitations WHERE digest=?", (digest,))
            return gid

    @staticmethod
    def validate_group(name, members):
        name = name.strip()
        members = [m.strip() for m in members]
        if not name or len(name) > 80:
            raise ValueError("Give the group a name of 1–80 characters.")
        if not 2 <= len(members) <= MAX_MEMBERS:
            raise ValueError(f"Add between 2 and {MAX_MEMBERS} members.")
        if any(not m or len(m) > 60 for m in members) or len(
            {m.casefold() for m in members}
        ) != len(members):
            raise ValueError("Use distinct member names, each 1–60 characters long.")
        return name, members

    def edit_group(self, gid, name, members, *, original, actor=None):
        name, members = self.validate_group(name, members)
        with self.transaction() as db:
            self.authorize(db, gid, actor, owner=self.require_sign_in)
            group = self.group(db, gid)
            if (group["name"], group["members"]) != original:
                raise ValueError("The group changed. Reopen Edit group and try again.")
            removed = set(group["members"]) - set(members)
            if removed:
                used = db.execute(
                    """SELECT member FROM member_claims WHERE group_id=?
                       UNION SELECT sender FROM payments WHERE group_id=?
                       UNION SELECT receiver FROM payments WHERE group_id=?
                       UNION SELECT j.key FROM expenses e JOIN revisions r ON r.expense_id=e.id,
                       json_each(r.shares) j WHERE e.group_id=?""",
                    (gid,) * 4,
                )
                if removed.intersection(row[0] for row in used):
                    raise ValueError(
                        "Keep names linked to an account, expense history, or payment."
                    )
            db.execute(
                "UPDATE groups SET name=?,members=? WHERE id=?",
                (name, json.dumps(members), gid),
            )

    def delete_group(self, gid, confirmation, *, actor=None):
        with self.transaction() as db:
            self.authorize(db, gid, actor, owner=self.require_sign_in)
            if self.group(db, gid)["name"] != confirmation:
                raise ValueError("Enter the current group name to confirm deletion.")
            db.execute("INSERT INTO deleted_group_ids(id) VALUES (?)", (gid,))
            db.execute(
                """DELETE FROM revisions WHERE expense_id IN
                          (SELECT id FROM expenses WHERE group_id=?)""",
                (gid,),
            )
            db.execute("DELETE FROM expenses WHERE group_id=?", (gid,))
            db.execute("DELETE FROM payments WHERE group_id=?", (gid,))
            db.execute("DELETE FROM invitations WHERE group_id=?", (gid,))
            db.execute("DELETE FROM access WHERE group_id=?", (gid,))
            db.execute("DELETE FROM groups WHERE id=?", (gid,))

    def claim_member(self, gid, actor, member):
        member = member.strip()
        with self.transaction() as db:
            self.authorize(db, gid, actor)
            group = self.group(db, gid)
            names = group["members"]
            member = next(
                (name for name in names if name.casefold() == member.casefold()), member
            )
            if member not in names:
                _, names = self.validate_group(group["name"], [*names, member])
                db.execute(
                    "UPDATE groups SET members=? WHERE id=?", (json.dumps(names), gid)
                )
            existing = db.execute(
                "SELECT account_id FROM member_claims WHERE group_id=? AND member=?",
                (gid, member),
            ).fetchone()
            if existing and existing[0] != actor:
                raise ValueError("Another account already claimed that name.")
            db.execute(
                """INSERT INTO member_claims(group_id,account_id,member) VALUES (?,?,?)
                          ON CONFLICT(group_id,account_id) DO UPDATE SET member=excluded.member""",
                (gid, actor, member),
            )

    def create_group(self, name, members, *, actor=None):
        name, members = self.validate_group(name, members)
        with self.transaction() as db:
            if (
                self.require_sign_in
                and not db.execute(
                    "SELECT 1 FROM accounts WHERE id=?", (actor,)
                ).fetchone()
            ):
                raise ValueError("Sign in to create a group.")
            gid = self.insert_group(db, name, members)
            if self.require_sign_in:
                db.execute("INSERT INTO access VALUES (?,?,1)", (gid, actor))
            return gid

    def groups(self, *, actor=None):
        with self.transaction(False) as db:
            if self.require_sign_in:
                rows = db.execute(
                    "SELECT g.id,g.name FROM groups g JOIN access a ON a.group_id=g.id WHERE a.account_id=? ORDER BY g.id",
                    (actor,),
                )
            else:
                rows = db.execute("SELECT id,name FROM groups ORDER BY id")
            return {r["id"]: r["name"] for r in rows}

    def owns_group(self, gid, actor):
        with self.transaction(False) as db:
            return (
                db.execute(
                    "SELECT 1 FROM access WHERE group_id=? AND account_id=? AND owner=1",
                    (gid, actor),
                ).fetchone()
                is not None
            )

    def group(self, db, gid):
        row = db.execute("SELECT * FROM groups WHERE id=?", (gid,)).fetchone()
        if not row:
            raise GroupAccessError("Group no longer exists.")
        return {**row, "members": json.loads(row["members"])}

    def snapshot(self, gid, *, actor=None):
        with self.transaction(False) as db:
            self.authorize(db, gid, actor)
            group = self.group(db, gid)
            group["claims"] = {
                r["member"]: r["account_id"]
                for r in db.execute(
                    "SELECT member,account_id FROM member_claims WHERE group_id=?",
                    (gid,),
                )
            }
            rows = db.execute(
                """SELECT r.* FROM revisions r JOIN expenses e ON e.id=r.expense_id
                WHERE e.group_id=? ORDER BY r.day DESC, e.id DESC, r.version DESC""",
                (gid,),
            )
            history = [{**r, "shares": json.loads(r["shares"])} for r in rows]
            latest = {}
            for r in sorted(history, key=lambda r: r["version"]):
                latest[r["expense_id"]] = r
            expenses = [
                r for r in history if r is latest[r["expense_id"]] and not r["deleted"]
            ]
            payments = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM payments WHERE group_id=? ORDER BY day DESC,id DESC",
                    (gid,),
                )
            ]
            return (
                group,
                expenses,
                payments,
                sorted(
                    history,
                    key=lambda r: (r["saved"], r["expense_id"], r["version"]),
                    reverse=True,
                ),
            )

    def save_expense(
        self,
        gid,
        title,
        amount,
        payer,
        shares,
        category,
        day,
        *,
        actor=None,
        expense_id=None,
        version=None,
        expected_members=None,
    ):
        with self.transaction() as db:
            self.authorize(db, gid, actor)
            members = self.group(db, gid)["members"]
            if (
                expense_id is None
                and expected_members is not None
                and members != expected_members
            ):
                raise ValueError("The group members changed. Reopen the expense form.")
            return self.write_expense(
                db,
                gid,
                members,
                title,
                amount,
                payer,
                shares,
                category,
                day,
                expense_id,
                version,
            )

    def current_revision(self, db, gid, eid, version):
        row = db.execute(
            """SELECT r.* FROM revisions r JOIN expenses e ON e.id=r.expense_id
            WHERE e.group_id=? AND e.id=? ORDER BY version DESC LIMIT 1""",
            (gid, eid),
        ).fetchone()
        if not row or row["deleted"] or row["version"] != version:
            raise ValueError(
                "This expense changed. Close the form and reopen the latest version."
            )
        return row

    def write_expense(
        self,
        db,
        gid,
        members,
        title,
        amount,
        payer,
        shares,
        category,
        day,
        eid=None,
        version=None,
    ):
        title = title.strip()
        if not title or len(title) > 100:
            raise ValueError("Give the expense a description of 1–100 characters.")
        if eid is not None:
            prior = self.current_revision(db, gid, eid, version)
            members = list(json.loads(prior["shares"]))
        if payer not in members or category not in CATEGORIES:
            raise ValueError("Select a group member and a valid category.")
        day = date.fromisoformat(day).isoformat()
        split = shares_for(members, amount, shares)
        if eid is None:
            eid = db.execute(
                "INSERT INTO expenses(group_id) VALUES (?)", (gid,)
            ).lastrowid
            version = 0
        db.execute(
            """INSERT INTO revisions(expense_id,version,title,amount,payer,shares,mode,category,day,deleted)
                       VALUES (?,?,?,?,?,?,?,?,?,0)""",
            (
                eid,
                version + 1,
                title,
                amount,
                payer,
                json.dumps({m: split[m] for m in members}),
                "Equal" if shares is None else "Custom",
                category,
                day,
            ),
        )
        return eid

    def delete_expense(self, gid, eid, version, *, actor=None):
        with self.transaction() as db:
            self.authorize(db, gid, actor)
            self.current_revision(db, gid, eid, version)
            db.execute(
                """INSERT INTO revisions(expense_id,version,title,amount,payer,shares,mode,category,day,deleted)
                SELECT expense_id,version+1,title,amount,payer,shares,mode,category,day,1 FROM revisions
                WHERE expense_id=? AND version=?""",
                (eid, version),
            )

    def pay(self, gid, sender, receiver, amount, day, *, actor=None):
        valid_amount(amount)
        day = date.fromisoformat(day).isoformat()
        with self.transaction() as db:
            self.authorize(db, gid, actor)
            members = self.group(db, gid)["members"]
            if sender == receiver or sender not in members or receiver not in members:
                raise ValueError("Choose two different members for the payment.")
            db.execute(
                "INSERT INTO payments(group_id,sender,receiver,amount,day) VALUES (?,?,?,?,?)",
                (gid, sender, receiver, amount, day),
            )
