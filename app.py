import os
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit

import streamlit as st

from splitsmart import views
from splitsmart.money import CATEGORIES, balances, cents, money, settlements
from splitsmart.store import GroupAccessError, Ledger

ROOT = Path(__file__).resolve().parent
st.set_page_config(
    page_title="SplitSmart · Group ledger", page_icon="🧾", layout="wide"
)
st.html(f"<style>{(ROOT / 'splitsmart/style.css').read_text()}</style>")


@st.cache_resource
def get_ledger(path, require_sign_in):
    return Ledger(path, require_sign_in=require_sign_in)


local_demo = os.environ.get("SPLITSMART_LOCAL_DEMO") == "1"
db = get_ledger(
    os.environ.get(
        "SPLITSMART_DB",
        str(ROOT / ("data/demo.sqlite3" if local_demo else "data/splitsmart.sqlite3")),
    ),
    not local_demo,
)


def sign_in():
    st.title("SplitSmart")
    st.caption("Sign in to see your groups and accept invitations.")
    action = st.radio("Account", ["Sign in", "Create account"], horizontal=True)
    with st.form("credentials"):
        username = st.text_input("Username", max_chars=40)
        password = st.text_input("Password", type="password", max_chars=128)
        if st.form_submit_button(action, type="primary"):
            submit = db.authenticate if action == "Sign in" else db.register
            try:
                st.session_state["signed_in_account_id"] = submit(username, password)
            except ValueError as err:
                st.error(str(err))
            else:
                st.rerun()


if not local_demo:
    if token := st.query_params.get("invite"):
        st.session_state["pending_invite"] = token
        st.session_state["dialog"] = "join"
        del st.query_params["invite"]
    if "signed_in_account_id" not in st.session_state:
        sign_in()
        st.stop()
    if st.sidebar.button("Sign out"):
        st.session_state.clear()
        st.rerun()

actor = st.session_state.get("signed_in_account_id")


def dismiss():
    st.session_state.pop("dialog", None)
    st.session_state.pop("editing", None)
    st.session_state.pop("generated_invite", None)
    st.session_state.pop("pending_invite", None)


def done(message):
    dismiss()
    st.session_state["notice"] = message
    st.rerun()


def dollars(amount):
    return f"{amount // 100}.{amount % 100:02d}"


@st.dialog("Create a group", on_dismiss=dismiss)
def new_group():
    with st.form("new-group"):
        name = st.text_input(
            "Group name", placeholder="e.g. Apartment 4B", max_chars=80
        )
        members = st.text_area(
            "Members",
            placeholder="Alice\nBob\nCharlie",
            help="One name per line. Extra cents go to members in this order.",
        )
        if st.form_submit_button("Create group", type="primary"):
            try:
                gid = db.create_group(
                    name, [m for m in members.splitlines() if m.strip()], actor=actor
                )
            except ValueError as err:
                st.error(str(err))
            else:
                st.session_state["next_group"] = gid
                done("Group created.")


@st.dialog("Invite to group", on_dismiss=dismiss)
def invite(gid):
    st.write("The link can be used once and expires in 24 hours.")
    if st.button("Generate invite", type="primary"):
        try:
            st.session_state["generated_invite"] = db.create_invite(gid, actor)
        except ValueError as err:
            st.error(str(err))
    if token := st.session_state.get("generated_invite"):
        url = urlsplit(st.context.url or "")
        query = urlencode({"invite": token})
        if url.netloc:
            st.code(urlunsplit((url.scheme, url.netloc, url.path, query, "")))
        else:
            st.caption("Share this code with the person you want to invite.")
            st.code(token)


@st.dialog("Join a group", on_dismiss=dismiss)
def join_group():
    with st.form("join-group"):
        token = st.text_input(
            "Invite code",
            value=st.session_state.get("pending_invite", ""),
            max_chars=100,
        )
        if st.form_submit_button("Accept invitation", type="primary"):
            try:
                gid = db.accept_invite(token, actor)
            except ValueError as err:
                st.error(str(err))
            else:
                st.session_state.pop("pending_invite", None)
                st.session_state["next_group"] = gid
                done("You joined the group.")


@st.dialog("Manage access", on_dismiss=dismiss)
def manage_access(gid):
    try:
        accounts, pending = db.access_summary(gid, actor)
    except GroupAccessError as err:
        done(str(err))
    st.subheader("Accounts with access")
    usernames = {}
    for account in accounts:
        if account["owner"]:
            st.text(f"{account['username']} (owner)")
        else:
            usernames[account["id"]] = account["username"]
            st.text(account["username"])
    if usernames:
        with st.form("remove-access"):
            account_id = st.selectbox(
                "Account to remove",
                usernames.keys(),
                format_func=usernames.get,
                index=None,
            )
            st.caption(
                "Removing access keeps the group's existing expenses and payments."
            )
            if st.form_submit_button("Remove access"):
                if account_id is None:
                    st.error("Choose an account to remove.")
                else:
                    try:
                        db.remove_access(gid, actor, account_id)
                    except GroupAccessError as err:
                        done(str(err))
                    except ValueError as err:
                        st.error(str(err))
                    else:
                        done("Account access removed.")

    st.subheader("Unused invitations")
    st.write(f"Active links: {pending}")
    if pending:
        st.caption(
            "Cancel every unused link for this group. People who already joined keep access."
        )
        if st.button("Cancel all unused invites"):
            try:
                count = db.cancel_invitations(gid, actor)
            except GroupAccessError as err:
                done(str(err))
            else:
                done(f"Cancelled {count} unused invitation(s).")


@st.dialog("Add expense", on_dismiss=dismiss)
def add_expense(gid, members):
    expense_fields(gid, members, None)


@st.dialog("Edit expense", on_dismiss=dismiss)
def edit_expense(gid, members, expenses):
    by_id = {e["expense_id"]: e for e in expenses}
    eid = st.selectbox(
        "Expense",
        by_id.keys(),
        format_func=lambda i: (
            f"{by_id[i]['title']} · {views.display_day(by_id[i]['day'])} · {money(by_id[i]['amount'])} (#{i})"
        ),
    )
    expense_fields(gid, members, by_id[eid])


def expense_fields(gid, members, e):
    e = e or {}
    key = f"expense-{gid}-{e.get('expense_id', 'new')}-{e.get('version', 0)}"
    mode = st.radio(
        "Split method",
        ["Equal", "Custom"],
        index=int(e.get("mode") == "Custom"),
        horizontal=True,
        key=key + "-mode",
    )
    with st.form(key):
        title = st.text_input(
            "Description",
            value=e.get("title", ""),
            max_chars=100,
            placeholder="e.g. Dinner at Pine House",
        )
        a, b = st.columns(2)
        amount = a.text_input(
            "Amount ($)", value=dollars(e["amount"]) if e else "", placeholder="0.00"
        )
        payer = b.selectbox(
            "Paid by", members, index=members.index(e["payer"]) if e else 0
        )
        a, b = st.columns(2)
        category = a.selectbox(
            "Category", CATEGORIES, index=CATEGORIES.index(e["category"]) if e else 0
        )
        day = b.date_input(
            "Expense date", value=date.fromisoformat(e["day"]) if e else date.today()
        )
        raw = {}
        if mode == "Custom":
            for m in members:
                raw[m] = st.text_input(
                    f"{m}’s share ($)",
                    value=dollars(e["shares"][m]) if e else "0.00",
                    key=f"{key}-share-{m}",
                )
        else:
            st.caption(
                "Split across all members. Extra cents follow the saved member order."
            )
        if st.form_submit_button(
            "Save changes" if e else "Save expense", type="primary"
        ):
            try:
                db.save_expense(
                    gid,
                    title,
                    cents(amount),
                    payer,
                    {m: cents(v) for m, v in raw.items()} if mode == "Custom" else None,
                    category,
                    day.isoformat(),
                    actor=actor,
                    expense_id=e.get("expense_id"),
                    version=e.get("version"),
                )
            except GroupAccessError as err:
                done(str(err))
            except ValueError as err:
                st.error(str(err))
            else:
                done("Expense updated." if e else "Expense added.")
    if e:
        with st.expander("Delete this expense"):
            st.write(
                "Deleting removes this expense from balances. Its revisions and any recorded payments stay in the ledger."
            )
            if st.button("Confirm deletion", key=key + "-delete"):
                try:
                    db.delete_expense(gid, e["expense_id"], e["version"], actor=actor)
                except GroupAccessError as err:
                    done(str(err))
                except ValueError as err:
                    st.error(str(err))
                else:
                    done("Expense deleted.")


@st.dialog("Settle up", on_dismiss=dismiss)
def settle(plan):
    if not plan:
        st.success("Everyone is settled up.")
        return
    count = len(plan)
    st.write(f"This group can settle in {count} payment{'s' if count != 1 else ''}.")
    st.html(
        views.listing(
            [
                views.row(
                    views.icon("↗", "#e2eddb"),
                    f"{a} pays {b}",
                    "Suggested payment",
                    money(v),
                )
                for a, b, v in plan
            ],
            "",
        )
    )
    st.caption("Once money changes hands, use Record payment to update the ledger.")


@st.dialog("Record payment", on_dismiss=dismiss)
def record_payment(gid, members, plan):
    sender, receiver, amount = plan[0] if plan else (*members[:2], 0)
    with st.form("record-payment"):
        a, b = st.columns(2)
        sender = a.selectbox("From", members, index=members.index(sender))
        receiver = b.selectbox("To", members, index=members.index(receiver))
        raw = st.text_input(
            "Amount ($)", value=dollars(amount) if amount else "", placeholder="0.00"
        )
        day = st.date_input("Payment date", value=date.today())
        if st.form_submit_button("Save payment", type="primary"):
            try:
                db.pay(gid, sender, receiver, cents(raw), day.isoformat(), actor=actor)
            except GroupAccessError as err:
                done(str(err))
            except ValueError as err:
                st.error(str(err))
            else:
                done("Payment recorded.")


groups = db.groups(actor=actor)
name_counts = Counter(groups.values())
group_labels = {
    gid: name if name_counts[name] == 1 else f"{name} (#{gid})"
    for gid, name in groups.items()
}
if "next_group" in st.session_state:
    st.session_state["active_group"] = st.session_state.pop("next_group")
if (
    selected := st.session_state.get("active_group")
) is not None and selected not in groups:
    del st.session_state["active_group"]
    if st.session_state.get("dialog") not in ("group", "join"):
        dismiss()
    st.warning("You no longer have access to the previously selected group.")
with st.container(horizontal=True, vertical_alignment="center"):
    with st.container(width="stretch"):
        st.html(
            '<div class="brand"><span class="brand-mark" aria-hidden="true"><i></i><b></b></span>SplitSmart</div>'
        )
    gid = st.selectbox(
        "Current group",
        groups.keys(),
        format_func=group_labels.get,
        key="active_group",
        label_visibility="collapsed",
        width=190,
        on_change=dismiss,
    )
    if st.button("New group", icon=":material/group_add:"):
        st.session_state["dialog"] = "group"
    if not local_demo and st.button("Join group"):
        st.session_state["dialog"] = "join"

if notice := st.session_state.pop("notice", None):
    st.toast(notice)

if gid is None:
    st.info("Create a group or join one with an invitation.")
    if st.session_state.get("dialog") == "group":
        new_group()
    if st.session_state.get("dialog") == "join":
        join_group()
    st.stop()

try:
    group, expenses, payments, history = db.snapshot(gid, actor=actor)
except GroupAccessError as err:
    done(str(err))
members = group["members"]
net = balances(members, expenses, payments)
plan = settlements(net)
st.html('<div class="top-rule"></div>')
st.html(views.hero(group, expenses))
st.html(
    views.summary(
        sum(e["amount"] for e in expenses), sum(v for v in net.values() if v > 0), plan
    )
)

left, right = st.columns([1.65, 1], gap="large")
with left:
    with st.container(horizontal=True, vertical_alignment="center"):
        with st.container():
            st.html('<h2 class="section-head">Group activity</h2>')
        if st.button("Add expense", icon=":material/add:", type="primary"):
            st.session_state["dialog"] = "add"
    expenses_tab, payments_tab, history_tab = st.tabs(
        ["Expenses", "Payments", "Edit history"]
    )
    with expenses_tab:
        st.html(views.expense_list(expenses))
        if expenses and st.button("Edit expense", icon=":material/edit:"):
            st.session_state["dialog"] = "edit"
            st.session_state["editing"] = expenses
    with payments_tab:
        st.html(
            views.listing(
                [
                    views.row(
                        views.icon("↗", "#dcebdc"),
                        f"{p['sender']} paid {p['receiver']}",
                        views.display_day(p["day"]),
                        money(p["amount"]),
                    )
                    for p in payments
                ],
                "Recorded payments will appear here.",
            )
        )
    with history_tab:
        if not history:
            st.caption("Saved versions will appear after you add an expense.")
        for r in history:
            action = (
                "Deleted"
                if r["deleted"]
                else "Added"
                if r["version"] == 1
                else "Edited"
            )
            with st.expander(f"{action} · {r['title']} · v{r['version']}"):
                st.text(
                    f"Expense #{r['expense_id']} · Saved {r['saved']} UTC\n{money(r['amount'])} paid by {r['payer']} · {r['category']}\n{views.display_day(r['day'])} · {r['mode']} split"
                )
                st.text("\n".join(f"{m}  {money(s)}" for m, s in r["shares"].items()))
with right:
    with st.container(horizontal=True, vertical_alignment="center"):
        with st.container():
            st.html('<h2 class="section-head">Member balances</h2>')
        if st.button("Settle up", icon=":material/compare_arrows:"):
            st.session_state["dialog"] = "settle"
    st.html(views.balance_list(net))
    if st.button("Record payment", icon=":material/payments:"):
        st.session_state["dialog"] = "pay"
    if not local_demo and db.owns_group(gid, actor):
        with st.container(horizontal=True):
            if st.button("Invite"):
                st.session_state["dialog"] = "invite"
            if st.button("Manage access"):
                st.session_state["dialog"] = "access"

match st.session_state.get("dialog"):
    case "group":
        new_group()
    case "join":
        join_group()
    case "invite":
        invite(gid)
    case "access":
        manage_access(gid)
    case "add":
        add_expense(gid, members)
    case "edit":
        edit_expense(gid, members, st.session_state["editing"])
    case "settle":
        settle(plan)
    case "pay":
        record_payment(gid, members, plan)
