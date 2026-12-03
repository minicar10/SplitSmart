from pathlib import Path

from streamlit.testing.v1 import AppTest

from splitsmart.store import Ledger


def widget(items, label):
    return next(item for item in items if item.label == label)


def test_edit_after_payment_demo(tmp_path, monkeypatch):
    monkeypatch.setenv("SPLITSMART_LOCAL_DEMO", "1")
    path = tmp_path / "ui.sqlite"
    monkeypatch.setenv("SPLITSMART_DB", str(path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    assert not app.exception
    widget(app.button, "New group").click().run()
    widget(app.text_input, "Group name").set_value("House")
    widget(app.text_area, "Members").set_value("Alice\nBob")
    widget(app.button, "Create group").click().run()
    assert not app.exception
    db = Ledger(path, require_sign_in=False)
    gid = next(k for k, v in db.groups().items() if v == "House")
    widget(app.button, "Add expense").click().run()
    widget(app.text_input, "Description").set_value("Dinner")
    widget(app.text_input, "Amount ($)").set_value("20")
    widget(app.button, "Save expense").click().run()
    assert not app.exception
    assert db.snapshot(gid)[1][0]["shares"] == {"Alice": 1000, "Bob": 1000}
    widget(app.button, "Settle up").click().run()
    assert any(
        "Bob pays Alice" in html.proto.body and "$10.00" in html.proto.body
        for html in app.get("html")
    )
    widget(app.button, "Record payment").click().run()
    widget(app.button, "Save payment").click().run()
    assert not app.exception
    assert db.snapshot(gid)[2][0]["amount"] == 1000
    widget(app.button, "Settle up").click().run()
    assert app.success[0].value == "Everyone is settled up."

    widget(app.button, "Edit expense").click().run()
    widget(app.text_input, "Amount ($)").set_value("8")
    widget(app.button, "Save changes").click().run()
    widget(app.button, "Settle up").click().run()
    assert any(
        "Alice pays Bob" in html.proto.body and "$6.00" in html.proto.body
        for html in app.get("html")
    )

    widget(app.button, "Edit expense").click().run()
    widget(app.button, "Confirm deletion").click().run()
    widget(app.button, "Settle up").click().run()
    assert not app.exception
    assert any(
        "Alice pays Bob" in html.proto.body and "$10.00" in html.proto.body
        for html in app.get("html")
    )
    _, expenses, payments, history = db.snapshot(gid)
    assert expenses == []
    assert [(p["sender"], p["receiver"], p["amount"]) for p in payments] == [
        ("Bob", "Alice", 1000)
    ]
    assert [r["version"] for r in history] == [3, 2, 1]

    reopened = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "app.py")
    ).run()
    widget(reopened.selectbox, "Current group").set_value(gid).run()
    assert any(
        "Bob paid Alice" in item.proto.body and "$10.00" in item.proto.body
        for item in reopened.get("html")
    )
    assert [item.label for item in reopened.expander] == [
        "Deleted · Dinner · v3",
        "Edited · Dinner · v2",
        "Added · Dinner · v1",
    ]
    widget(reopened.button, "Settle up").click().run()
    assert any(
        "Alice pays Bob" in item.proto.body and "$10.00" in item.proto.body
        for item in reopened.get("html")
    )
    assert not reopened.exception


def test_invalid_custom_split_then_edit_and_delete(tmp_path, monkeypatch):
    monkeypatch.setenv("SPLITSMART_LOCAL_DEMO", "1")
    path = tmp_path / "edit.sqlite"
    monkeypatch.setenv("SPLITSMART_DB", str(path))
    db = Ledger(path, require_sign_in=False)
    gid = db.create_group("Roommates", ["Alice", "Bob", "Charlie"])
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    widget(app.selectbox, "Current group").set_value(gid).run()
    widget(app.button, "Add expense").click().run()
    widget(app.radio, "Split method").set_value("Custom").run()
    widget(app.text_input, "Description").set_value("Groceries")
    widget(app.text_input, "Amount ($)").set_value("15")
    for member, value in [("Alice", "5"), ("Bob", "4"), ("Charlie", "5")]:
        widget(app.text_input, f"{member}’s share ($)").set_value(value)
    widget(app.button, "Save expense").click().run()
    assert "Shares total $14.00" in app.error[0].value
    assert db.snapshot(gid)[1] == []
    widget(app.text_input, "Bob’s share ($)").set_value("5")
    widget(app.button, "Save expense").click().run()
    widget(app.button, "Edit expense").click().run()
    widget(app.text_input, "Description").set_value("Groceries and snacks")
    widget(app.button, "Save changes").click().run()
    assert db.snapshot(gid)[1][0]["title"] == "Groceries and snacks"
    widget(app.button, "Edit expense").click().run()
    widget(app.button, "Confirm deletion").click().run()
    assert not app.exception
    assert db.snapshot(gid)[1] == []
    assert len(db.snapshot(gid)[3]) == 3


def test_group_member_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("SPLITSMART_LOCAL_DEMO", "1")
    path = tmp_path / "limit.sqlite"
    monkeypatch.setenv("SPLITSMART_DB", str(path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    widget(app.button, "New group").click().run()
    widget(app.text_input, "Group name").set_value("Club")
    names = [f"Member {i}" for i in range(1, 14)]
    widget(app.text_area, "Members").set_value("\n".join(names))
    widget(app.button, "Create group").click().run()
    assert not app.exception
    assert "between 2 and 12 members" in app.error[0].value
    db = Ledger(path, require_sign_in=False)
    assert "Club" not in db.groups().values()

    widget(app.text_area, "Members").set_value("\n".join(names[:-1]))
    widget(app.button, "Create group").click().run()
    assert not app.exception
    gid = next(gid for gid, name in db.groups().items() if name == "Club")
    assert db.snapshot(gid)[0]["members"] == names[:-1]


def test_invite_flow(tmp_path, monkeypatch):
    path = tmp_path / "shared.sqlite"
    monkeypatch.setenv("SPLITSMART_DB", str(path))
    monkeypatch.delenv("SPLITSMART_LOCAL_DEMO", raising=False)
    app_path = str(Path(__file__).resolve().parents[1] / "app.py")
    owner = AppTest.from_file(app_path).run()
    widget(owner.radio, "Account").set_value("Create account").run()
    widget(owner.text_input, "Username").set_value("alice")
    widget(owner.text_input, "Password").set_value("correct horse battery")
    widget(owner.button, "Create account").click().run()
    assert not owner.selectbox
    assert widget(owner.text_input, "Group name").value == ""
    widget(owner.text_input, "Group name").set_value("House")
    widget(owner.text_area, "Members").set_value("Alice\nBob")
    widget(owner.button, "Create group").click().run()
    widget(owner.selectbox, "Your name on this ledger").set_value("Alice")
    widget(owner.button, "Link my name").click().run()
    widget(owner.button, "Edit group").click().run()
    widget(owner.text_input, "Group name").set_value("Shared house")
    widget(owner.button, "Save group").click().run()
    assert not owner.exception
    widget(owner.button, "Invite").click().run()
    widget(owner.button, "Generate invite").click().run()
    token = owner.code[0].value

    guest = AppTest.from_file(app_path)
    guest.query_params["invite"] = token
    guest.run()
    assert "invite" not in guest.query_params
    widget(guest.radio, "Account").set_value("Create account").run()
    widget(guest.text_input, "Username").set_value("bob")
    widget(guest.text_input, "Password").set_value("another good password")
    widget(guest.button, "Create account").click().run()
    assert not guest.selectbox
    assert widget(guest.text_input, "Invite code").value == token
    widget(guest.button, "Accept invitation").click().run()
    assert widget(guest.selectbox, "Current group").options == ["Shared house"]
    assert all(item.label != "Invite" for item in guest.button)
    chooser = widget(guest.selectbox, "Your name on this ledger")
    assert chooser.options == ["Bob"]
    chooser.set_value("Bob")
    widget(guest.button, "Link my name").click().run()
    assert all(item.label != "Edit group" for item in guest.button)
    widget(guest.button, "Add expense").click().run()
    assert widget(guest.selectbox, "Paid by").value == "Bob"
    widget(guest.text_input, "Description").set_value("Dinner")
    widget(guest.text_input, "Amount ($)").set_value("20")
    widget(guest.button, "Save expense").click().run()
    assert not guest.exception
    assert any("Dinner" in html.proto.body for html in guest.get("html"))
    assert any("Bob (you)" in html.proto.body for html in guest.get("html"))
    widget(guest.button, "Record payment").click().run()
    assert widget(guest.selectbox, "From").value == "Bob"
    assert widget(guest.selectbox, "To").value is None
    assert widget(guest.text_input, "Amount ($)").value == ""
    owner.run()
    widget(owner.button, "Record payment").click().run()
    assert widget(owner.selectbox, "From").value == "Alice"
    assert widget(owner.selectbox, "To").value == "Bob"
    assert widget(owner.text_input, "Amount ($)").value == "10.00"
    widget(guest.sidebar.button, "Sign out").click().run()
    assert not guest.selectbox
    widget(guest.text_input, "Username").set_value("bob")
    widget(guest.text_input, "Password").set_value("another good password")
    widget(guest.button, "Sign in").click().run()
    assert widget(guest.selectbox, "Current group").options == ["Shared house"]
    assert all(item.label != "Manage access" for item in guest.button)

    widget(owner.button, "Manage access").click().run()
    assert any(item.value == "bob" for item in owner.text)
    account = widget(owner.selectbox, "Account to remove")
    assert account.options == ["bob"]
    account.set_value(Ledger(path).authenticate("bob", "another good password"))
    widget(owner.button, "Remove access").click().run()
    assert not owner.exception
    assert any("Dinner" in html.proto.body for html in owner.get("html"))
    guest.run()
    assert not guest.exception
    assert not guest.selectbox
    assert all("Dinner" not in html.proto.body for html in guest.get("html"))

    widget(owner.button, "Invite").click().run()
    widget(owner.button, "Generate invite").click().run()
    cancelled_token = owner.code[0].value
    widget(owner.button, "Manage access").click().run()
    widget(owner.button, "Cancel all unused invites").click().run()
    widget(guest.button, "Join group").click().run()
    widget(guest.text_input, "Invite code").set_value(cancelled_token)
    widget(guest.button, "Accept invitation").click().run()
    assert "invalid" in guest.error[0].value


def test_delete_last_demo_group(tmp_path, monkeypatch):
    path = tmp_path / "delete.sqlite"
    monkeypatch.setenv("SPLITSMART_LOCAL_DEMO", "1")
    monkeypatch.setenv("SPLITSMART_DB", str(path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
    widget(app.button, "Edit group").click().run()
    widget(app.button, "Permanently delete group").click().run()
    assert "confirm deletion" in app.error[0].value
    widget(app.text_input, "Type the group name to confirm").set_value("Cabin weekend")
    widget(app.button, "Permanently delete group").click().run()
    assert not app.exception
    assert widget(app.text_input, "Group name").value == ""
    assert Ledger(path, require_sign_in=False).groups() == {}
