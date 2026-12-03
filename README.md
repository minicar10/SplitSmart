# SplitSmart

SplitSmart is a group expense ledger built with Python, Streamlit, and SQLite. Create a private group, invite other people, enter shared expenses, and see the fewest payments needed to settle everyone's balances.

## Run locally

With uv and Python 3.11 or newer, run this command from the checkout.

```sh
uv run --frozen streamlit run app.py --server.address 127.0.0.1
```

Open the local URL printed by Streamlit, choose **Create account**, and fill in **Create your first group**. Each group supports 2–12 names for splitting expenses and uses US dollars. After creating or joining a group, choose **Your name on this ledger**. Select an unclaimed name to use its existing balance, or type a new name to start at zero. Click **Link my name**. The balance list marks your name with “(you)”. New expenses and outgoing payments default to you. When the settlement plan includes a payment from you, the payment form also fills in the recipient and amount. You can change your ledger name from the sidebar.

Under **Edit group → Delete group**, the owner can type the group name to permanently remove its ledger and invitations for everyone.

The owner can open **Edit group** to change the group title or update the member list. Names attached to accounts, payments, or expense history must stay on the roster. New members participate in new expenses. Editing an older expense keeps its original participants and rounding order.

The owner can choose **Invite** and send the generated link to one person privately. The recipient opens the link, signs in or creates an account, and confirms **Accept invitation**. Anyone holding the link can redeem it once within 24 hours. Accepted accounts can read and edit the group's ledger. Only the owner can generate invitations.

Under **Manage access**, the owner can see which accounts have joined, remove a member's access, and cancel all unused invitation links for the group. Removing access preserves expenses, payments, edit history, and the names used to split expenses. If the person still has an unused link, cancel the group's unused links to prevent them from using it to rejoin. Cancelling links leaves existing members' access in place.

SQLite stores accounts, group access, and the ledger in `data/splitsmart.sqlite3` across restarts. Set `SPLITSMART_DB` to choose another file. Sign-in lasts for the current Streamlit session. To share the app beyond localhost, use an HTTPS deployment with login rate limiting and restrict filesystem access to the SQLite database.

### Bring forward an existing ledger

Sign in or create an account first. From the machine hosting SQLite, list the unassigned groups and assign each one to its intended owner. This keeps expenses, revisions, and payments in the existing database.

```sh
uv run --frozen python -m splitsmart.migrate data/splitsmart.sqlite3
uv run --frozen python -m splitsmart.migrate data/splitsmart.sqlite3 --assign 2 person1
```

Replace `2` and `person1` with the intended group ID and username. Use the path configured by `SPLITSMART_DB` if different. The owner can see the group on the next page load and invite others.

## Try the edit-after-payment demo

From the checkout, launch a fresh local rehearsal with a dedicated SQLite file. Open the local URL Streamlit prints. The app creates the tables and seeds **Cabin weekend** on first connection.

```sh
sh demo.sh
```

Create a new group called **House** for the live sequence.

1. Create a group with Person 1 and Person 2. Add a $20 dinner paid by Person 1 and split it equally. Person 2 owes Person 1 $10.
2. Open **Settle up** to see the suggested transfer. Close the settlement dialog. Use **Record payment** to enter Person 2's $10 payment to Person 1. Both balances reach zero.
3. Under **Expenses**, choose **Edit expense** and change dinner to $8. Person 1 now owes Person 2 $6.
4. Delete the dinner from its edit dialog. Person 1 now owes Person 2 $10. **Payments** shows Person 2's original payment, and **Edit history** shows all three versions of dinner.

Stop Streamlit with Ctrl+C. Run `sh demo.sh "/path/to/rehearsal-directory"` using the directory printed at launch. Open the local URL, select **House**, and show the $10 payment, all three revisions, and the $10 settlement from Person 1 to Person 2. A plain `sh demo.sh` starts a separate rehearsal.

Person 1 is owed $8 and Person 2 $7. Person 3 owes $7, Person 4 $5, and Person 5 $3. Matching the largest debtor with the largest creditor takes four payments: Person 3 pays Person 1 $7, Person 4 pays Person 2 $5, and Person 5 pays Person 2 $2 and Person 1 $1. SplitSmart settles in three: Person 3 pays Person 2 $7, while Person 4 and Person 5 pay Person 1 $5 and $3. Each of the three debtors must pay at least once, so three is the minimum. Run `uv run --frozen pytest -q -k largest_first_greedy_counterexample` to compare both algorithms against the independent solver. The test uses the same amounts in cents so it can enumerate every possible transfer.

To show a rejected split, create a second group with Person 1, Person 2, and Person 3. Enter a $15 expense with custom shares of $5, $4, and $5. The form reports a $14 share total, and the ledger stays empty. Change Person 2's share to $5 and save to show that the corrected split is accepted.

To show the group-size limit, try creating a group with 13 distinct names. The form rejects it before saving. Remove one name and the 12-member group can be saved.

## Calculation rules

- The ledger stores integer cents. Equal splits distribute leftover cents in saved member order. Custom splits can include zero shares and must sum to the expense total.
- Each expense revision preserves its payer, amount, date, category, and shares. Balances use the latest active revision plus all recorded payments. A version check prevents an older edit form from overwriting a newer change.
- The settlement planner uses subset dynamic programming to maximize the number of disjoint zero-balance groups. A connected group of `k` nonzero balances needs at least `k − 1` transfers. Clearing each block in a maximum partition attains that bound. Planning takes `O(n × 2ⁿ)` time and `O(2ⁿ)` space.

## Verification and implementation

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
```

| Claim | Command | Input and expected result |
| --- | --- | --- |
| Edits and deletes preserve past payments | `uv run --frozen pytest -q -k edit_after_payment_demo` | Person 1 pays $20 and Person 2 reimburses $10. The suggested transfers go from Person 2 → Person 1 $10, to zero, to Person 1 → Person 2 $6 after the edit, then $10 after deletion. |
| Integer cents and expense history are preserved | `uv run --frozen pytest -q -k 'saved_order_rounding or survive_restart or invalid_split_rolls_back'` | $10 splits into $3.34, $3.33, and $3.33. A $14 split of a $15 expense leaves the ledger unchanged. The original $10 payment and all revisions survive reopening SQLite. |
| Settlement plans use the fewest transfers | `uv run --frozen pytest -q -k 'optimal_against_exhaustive_transfers or largest_first_greedy_counterexample or cycle or pair_match'` | Try every debtor, creditor, and whole-cent transfer in an independent solver on 750 four- and five-person balance vectors. Each proposed plan must clear all balances and match the minimum. A three-person cycle needs zero payments and the matching $6/$4 case needs two. |
| Invalid input is rejected through the UI | `uv run --frozen pytest -q -k 'invalid_custom_split_then_edit_and_delete or group_member_limit'` | The $14 custom split and 13-member group fail without a write. Correcting the inputs allows both to save. |
| Only authorized accounts can use a group | `uv run --frozen pytest -q tests/test_access.py tests/test_app.py::test_invite_flow` | A second account gains access on acceptance and loses it when the owner removes the account. Its expense stays in the ledger. Cancelled links fail, and other groups retain their own access and links. |

During MVP development, submitting **Create group** in the Streamlit test left the group missing from SQLite. The dialog originally opened only in the button-click branch, so the test's submission rerun skipped its handler. Codex retained the active dialog in session state across reruns and cleared it after a successful submission or dismissal. The current demo test still checks that the new group is saved and usable immediately.

The [starting scaffold](https://github.com/minicar10/SplitSmart/commit/5c08632) contained the README and ignore rules. The [implementation diff](https://github.com/minicar10/SplitSmart/compare/5c08632...5615431) shows the ledger, interface, and tests added since that baseline.

The [MVP commit](https://github.com/minicar10/SplitSmart/commit/704a0480b290bf1bf76e4e797c5ebd638dc7d831) integrates [Python](https://www.python.org/), [Streamlit](https://streamlit.io/), [SQLite via Python](https://docs.python.org/3/library/sqlite3.html), and [pytest](https://docs.pytest.org/). The documented MVP run used Python 3.11.15, Streamlit 1.67.0, SQLite 3.53.1, and pytest 9.2.0. Direct dependencies are declared in `pyproject.toml` and resolved in `uv.lock`.
