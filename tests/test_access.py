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
