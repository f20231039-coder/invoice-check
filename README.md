# Invoice check

Takes an invoice PDF, finds the matching order, and says whether to pay it, with the reason and the evidence.

**AI reads the invoice, fixed rules make the decision, and a person handles anything doubtful.**

Live demo: https://invoice-check-beta.vercel.app

Every vendor, order and bill here is made up. Please upload made-up bills only: everyone with the link shares the same demo.

Anyone can look around and run bills. To approve, reject, mark as paid, add an order or change the limit, sign in.
The sign-in box has two demo accounts, one tap each.

## How it works
1. **Receive** the PDF and give it a case number
2. **Read** it with AI (Gemini). This is the only step that uses AI
3. **Check** that nothing is missing and the sums add up
4. **Find** the order
5. **Compare** item, quantity, price and what is left on the order
6. **Check history** for the same bill sent before
7. **Decide**, using a fixed table in `app/rules.py`
8. **Act**: draft the email. A person checks and sends it

## What is in each folder
| Folder or file | What it holds |
|---|---|
| `app/main.py` | The web app: receives clicks and uploads, and calls the steps in order |
| `app/reader.py` | Step 2: the AI reads the invoice |
| `app/rules.py` | Steps 3 to 7: the decision table and every check |
| `app/emails.py` | Step 8: the email drafts |
| `app/people.py` | Signing in and out |
| `app/store.py` | Saves the bills, results and settings |
| `app/dashboard.py` | Works out the dashboard numbers and what is left on each order |
| `app/static/` | The screens |
| `data/` | The made-up vendors, orders and demo accounts |
| `samples/` | The eight demo invoices, named by case |
| `test-invoices/` | The 30 test bills, the right answers and the results |
| `tests/` | Automatic tests |
| `tools/` | Scripts that made the made-up bills and ran the 30-bill test |

## Test on 30 made-up bills
The right answers were written down first (`test-invoices/answers.csv`).

| | First run | After one fix, same bills |
|---|---|---|
| Right decision | 28 of 30 | 28 of 30 |
| Bad bills wrongly approved | 1 of 15 | 0 of 15 |
| Good bills wrongly stopped | 1 of 15 | 1 of 15 |

The bad bill was a blurry copy: the AI misread one digit of its number, so it looked new.
Now the same vendor, date and amount is enough to put a bill on hold.

## Run it on your computer
Needs Python 3.13. Copy `.env.example` to `.env` and paste in a free Gemini key.

    pip install -r requirements.txt
    python -m uvicorn app.main:app --port 8000

Then open http://127.0.0.1:8000. To run the automatic tests: `pip install pytest`, then `python -m pytest`.

## Where it keeps things
On a laptop, in one SQLite file. Online (Vercel), in a small Postgres database, because Vercel does not keep files.
It needs two settings there: `GEMINI_API_KEY` and `DATABASE_URL`.

## Where the orders come from
A company makes an order before the bill arrives, so only the bill is uploaded. The six made-up orders are in
`data/purchase_orders.csv`. The Orders page lists them, with how much is billed and how much is left.

A signed-in person can add an order there, for an approved vendor. The next bill is compared with it too.
"Reset demo" removes added orders and keeps the first six.

## The API
Every button on the screens calls the app's own API. The full list is at https://invoice-check-beta.vercel.app/docs.
The app also uses one outside API: Gemini, to read the bill.

## What the dashboard shows
- Where every bill is now: paid, to be paid, on hold, sent back or rejected
- What is waiting for a person, and what is approved but not paid yet (late ones in red)
- A track record of every action: what, when, and whether the rules or which person did it

## What it can't do
- It doesn't know whether the goods arrived
- It isn't connected to an email inbox or a company's order system yet. People upload bills and add orders
- It isn't connected to a bank, so a person marks bills as paid
- Its two accounts are shared demo accounts, and both can do the same things. Real use needs private accounts
- It doesn't check for changed bank details
