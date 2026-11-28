# SplitSmart

SplitSmart is a local group expense ledger built with Python, Streamlit, and SQLite. Create a group, enter shared expenses, and see the fewest payments needed to settle everyone's balances.

## Run locally

With uv and Python 3.11 or newer, run this command from the checkout.

```sh
uv run --frozen streamlit run app.py --server.address 127.0.0.1
```

Open the local URL printed by Streamlit. The first launch creates **Cabin weekend**, a labeled demo group with four members and five expenses. Choose **New group** for a blank ledger. Each group supports 2–12 members and uses US dollars.

SQLite stores the ledger in `data/splitsmart.sqlite3` across restarts. Set `SPLITSMART_DB` to choose another file. Anyone with access to a running instance can view and edit its groups.

## Try the edit-after-payment demo

Start with an isolated database for each rehearsal. Run this in a fresh shell from the checkout.

```sh
demo_dir=$(mktemp -d)
SPLITSMART_DB="$demo_dir/splitsmart.sqlite3" uv run --frozen streamlit run app.py --server.address 127.0.0.1
```

1. Create a group with Alice and Bob. Add a $20 dinner paid by Alice and split it equally. Bob owes Alice $10.
2. Open **Settle up** to see the suggested transfer. Use **Record payment** to enter Bob's $10 payment to Alice. Both balances reach zero.
3. Under **Expenses**, choose **Edit expense** and change dinner to $8. Alice now owes Bob $6.
4. Delete the dinner from its edit dialog. Alice now owes Bob $10. **Payments** retains his original transfer, and **Edit history** shows all three versions of dinner.

To show a rejected split, create a second group with Alice, Bob, and Charlie. Enter a $15 expense with custom shares of $5, $4, and $5. The form reports a $14 share total, and the ledger stays empty. Change Bob's share to $5 and save to show that the corrected split is accepted.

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

The final demo suite passes 18 tests. Run these focused checks to reproduce the results from the writeup.

| Claim | Command | Input and expected result |
| --- | --- | --- |
| Edits and deletes preserve past payments | `uv run --frozen pytest -q -k edit_after_payment_demo` | Alice pays $20 and Bob reimburses $10. The suggested transfers go from Bob → Alice $10, to zero, to Alice → Bob $6 after the edit, then $10 after deletion. |
| Integer cents and expense history are preserved | `uv run --frozen pytest -q -k 'saved_order_rounding or survive_restart or invalid_split_rolls_back'` | $10 splits into $3.34, $3.33, and $3.33. A $14 split of a $15 expense leaves the ledger unchanged. The original $10 payment and all revisions survive reopening SQLite. |
| Settlement plans use the fewest transfers | `uv run --frozen pytest -q -k 'optimal_against_exhaustive_transfers or cycle or pair_match'` | Try every debtor, creditor, and whole-cent transfer in an independent solver on 750 four- and five-person balance vectors. Each proposed plan must clear all balances and match the minimum. A three-person cycle needs zero payments and the matching $6/$4 case needs two. |
| Invalid input is rejected through the UI | `uv run --frozen pytest -q -k 'invalid_custom_split_then_edit_and_delete or group_member_limit'` | The $14 custom split and 13-member group fail without a write. Correcting the inputs allows both to save. |

During MVP development, submitting **Create group** in the Streamlit test left the group missing from SQLite. The dialog originally opened only in the button-click branch, so the test's submission rerun skipped its handler. Codex retained the active dialog in session state across reruns and cleared it after a successful submission or dismissal. The current demo test still checks that the new group is saved and usable immediately.

The [MVP commit](https://github.com/minicar10/SplitSmart/commit/704a0480b290bf1bf76e4e797c5ebd638dc7d831) integrates [Python](https://www.python.org/), [Streamlit](https://streamlit.io/), [SQLite via Python](https://docs.python.org/3/library/sqlite3.html), and [pytest](https://docs.pytest.org/). The documented MVP run used Python 3.11.15, Streamlit 1.67.0, SQLite 3.53.1, and pytest 9.2.0. Direct dependencies are declared in `pyproject.toml` and resolved in `uv.lock`. The ledger and settlement logic are project code.

The project brief assigns interface and demo work to Zachariah Joseph and the database, calculations, and backend checks to Pranav Dodda. Codex implemented the MVP from their brief and extended the automated demo checks for the final deliverables.
