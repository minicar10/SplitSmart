import pytest

from splitsmart.migrate import assign_owner
from splitsmart.store import Ledger


def test_private_ledger_requires_membership(tmp_path, monkeypatch):
    db = Ledger(tmp_path / "shared.sqlite", require_sign_in=True)
    owner = db.register("alice", "correct horse battery")
    guest = db.register("bob", "another good password")
    gid = db.create_group("House", ["Alice", "Bob"], actor=owner)
    fields = ("Dinner", 2000, "Alice", None, "Food & drink", "2026-11-28")
    eid = db.save_expense(gid, *fields, actor=owner)
    for actor in (None, guest):
        assert db.groups(actor=actor) == {}
        for operation in (
            lambda actor: db.snapshot(gid, actor=actor),
            lambda actor: db.save_expense(gid, *fields, actor=actor),
            lambda actor: db.save_expense(
                gid, *fields, expense_id=eid, version=1, actor=actor
            ),
            lambda actor: db.delete_expense(gid, eid, 1, actor=actor),
            lambda actor: db.pay(gid, "Bob", "Alice", 1000, fields[-1], actor=actor),
            lambda actor: db.create_invite(gid, actor),
        ):
            with pytest.raises(ValueError, match="access"):
                operation(actor)

    token = db.create_invite(gid, owner)
    assert db.accept_invite(token, guest) == gid
    with pytest.raises(ValueError, match="already used"):
        db.accept_invite(token, guest)
    with pytest.raises(ValueError, match="access"):
        db.create_invite(gid, guest)
    db.pay(gid, "Bob", "Alice", 1000, fields[-1], actor=guest)
    assert db.snapshot(gid, actor=owner)[2][0]["amount"] == 1000

    monkeypatch.setattr("splitsmart.store.time.time", lambda: 100)
    expiring_token = db.create_invite(gid, owner)
    monkeypatch.setattr("splitsmart.store.time.time", lambda: 86500)
    with pytest.raises(ValueError, match="expired"):
        db.accept_invite(expiring_token, guest)


def test_legacy_groups_require_operator_assignment(tmp_path):
    path = tmp_path / "legacy.sqlite"
    old = Ledger(path, require_sign_in=False)
    gid = old.create_group("Legacy", ["Alice", "Bob"])
    old.save_expense(gid, "Dinner", 2000, "Alice", None, "Food & drink", "2026-11-28")
    new = Ledger(path, require_sign_in=True)
    owner = new.register("Alice", "correct horse battery")
    assert new.groups(actor=owner) == {}
    with pytest.raises(ValueError, match="access"):
        new.snapshot(gid, actor=owner)
    assign_owner(new, gid, "Alice")
    assert new.snapshot(gid, actor=owner)[1][0]["amount"] == 2000
    guest = new.register("bob", "another good password")
    with pytest.raises(ValueError, match="already has an owner"):
        assign_owner(new, gid, "bob")
    assert new.groups(actor=guest) == {}
    with pytest.raises(ValueError, match="database without accounts"):
        Ledger(path, require_sign_in=False)


def test_owner_can_revoke_access_without_changing_the_ledger(tmp_path):
    db = Ledger(tmp_path / "shared.sqlite")
    owner = db.register("alice", "correct horse battery")
    guest = db.register("bob", "another good password")
    gid = db.create_group("House", ["Alice", "Bob"], actor=owner)
    other_gid = db.create_group("Trip", ["Alice", "Bob"], actor=owner)
    db.accept_invite(db.create_invite(gid, owner), guest)
    db.accept_invite(db.create_invite(other_gid, owner), guest)
    token = db.create_invite(gid, owner)
    other_token = db.create_invite(other_gid, owner)
    db.pay(gid, "Bob", "Alice", 1000, "2026-11-28", actor=guest)
    initial = db.snapshot(gid, actor=owner)
    accounts, pending = db.access_summary(gid, owner)
    assert [(a["username"], a["owner"]) for a in accounts] == [("alice", 1), ("bob", 0)]
    assert pending == 1
    with pytest.raises(ValueError, match="access"):
        db.access_summary(gid, guest)
    with pytest.raises(ValueError, match="access"):
        db.remove_access(gid, guest, owner)
    with pytest.raises(ValueError, match="access"):
        db.cancel_invitations(gid, guest)
    with pytest.raises(ValueError, match="cannot be removed"):
        db.remove_access(gid, owner, owner)

    assert db.cancel_invitations(gid, owner) == 1
    assert db.cancel_invitations(gid, owner) == 0
    assert db.groups(actor=guest) == {gid: "House", other_gid: "Trip"}
    db.remove_access(gid, owner, guest)
    assert db.groups(actor=guest) == {other_gid: "Trip"}
    with pytest.raises(ValueError, match="access"):
        db.snapshot(gid, actor=guest)
    with pytest.raises(ValueError, match="access"):
        db.pay(gid, "Bob", "Alice", 1000, "2026-11-28", actor=guest)
    with pytest.raises(ValueError, match="invalid"):
        db.accept_invite(token, guest)
    assert db.snapshot(gid, actor=owner) == initial

    newcomer = db.register("charlie", "another good password")
    assert db.accept_invite(other_token, newcomer) == other_gid
    assert db.accept_invite(db.create_invite(gid, owner), guest) == gid


def test_edit_group_and_claim_names_after_payment(tmp_path):
    db = Ledger(tmp_path / "shared.sqlite")
    owner = db.register("owner", "correct horse battery")
    guest = db.register("guest", "another good password")
    gid = db.create_group("House", ["A", "B"], actor=owner)
    original = ("House", ["A", "B"])
    db.claim_member(gid, owner, "A")
    args = ("A", None, "Food & drink", "2026-11-30")
    eid = db.save_expense(gid, "Dinner", 2000, *args, actor=owner)
    db.pay(gid, "B", "A", 1000, args[-1], actor=owner)
    db.accept_invite(db.create_invite(gid, owner), guest)
    with pytest.raises(ValueError, match="already claimed"):
        db.claim_member(gid, guest, "a")
    db.claim_member(gid, guest, "C")
    with pytest.raises(ValueError, match="group changed"):
        db.edit_group(gid, "Trip", ["A", "B"], original=original, actor=owner)
    original = ("House", ["A", "B", "C"])
    with pytest.raises(ValueError, match="access"):
        db.edit_group(gid, "Trip", original[1], original=original, actor=guest)
    with pytest.raises(ValueError, match="Keep names"):
        db.edit_group(gid, "Trip", ["A", "C"], original=original, actor=owner)
    db.edit_group(gid, "Trip", ["C", "B", "A", "D"], original=original, actor=owner)
    db.save_expense(gid, "Dinner", 801, *args, actor=owner, expense_id=eid, version=1)
    group, expenses, payments, history = Ledger(db.path).snapshot(gid, actor=guest)
    assert group["name"] == "Trip" and group["claims"] == {"A": owner, "C": guest}
    assert expenses[0]["shares"] == {"A": 401, "B": 400}
    assert len(history) == 2 and payments[0]["amount"] == 1000
    db.remove_access(gid, owner, guest)
    assert db.snapshot(gid, actor=owner)[0]["claims"] == {"A": owner}


def test_delete_group_requires_owner_and_removes_only_its_ledger(tmp_path):
    db = Ledger(tmp_path / "groups.sqlite")
    owner = db.register("owner", "correct horse battery")
    guest = db.register("guest", "another good password")
    keep, gid = [
        db.create_group(name, ["A", "B"], actor=owner) for name in ("Keep", "Delete")
    ]
    for group in (keep, gid):
        db.accept_invite(db.create_invite(group, owner), guest)
        db.claim_member(group, guest, "B")
        db.save_expense(
            group, "Dinner", 1000, "A", None, "Food & drink", "2026-12-02", actor=owner
        )
        db.pay(group, "B", "A", 500, "2026-12-02", actor=guest)
    invite = db.create_invite(gid, owner)
    saved = db.snapshot(keep, actor=owner)
    with pytest.raises(ValueError, match="access"):
        db.delete_group(gid, "Delete", actor=guest)
    with pytest.raises(ValueError, match="confirm"):
        db.delete_group(gid, "", actor=owner)
    db.delete_group(gid, "Delete", actor=owner)
    with pytest.raises(ValueError, match="invalid"):
        db.accept_invite(invite, guest)
    assert db.groups(actor=guest) == {keep: "Keep"}
    assert db.snapshot(keep, actor=owner) == saved
    assert db.create_group("Delete", ["A", "B"], actor=owner) != gid


def test_four_character_password_minimum(tmp_path):
    db = Ledger(tmp_path / "accounts.sqlite")
    with pytest.raises(ValueError, match="between 4 and 128"):
        db.register("user", "abc")
    account = db.register("user", "abcd")
    assert db.authenticate("user", "abcd") == account
