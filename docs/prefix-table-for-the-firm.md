# Chart rules for the firm to confirm

**Status: DRAFT. Written by the developer from memory of the Lebanese general chart of
accounts (decree 4665 of 1981) and of the French plan it is modelled on. Not checked against
the official text. Nothing here has been confirmed by an accountant.**

## What this table does

When a trial balance is uploaded, an account whose code starts with one of the prefixes below
is suggested for the statement line on the right, without asking the AI. The longest matching
prefix wins (an account 4111 matches 411). The suggestion is shown as "Chart rule" and, like
every new account, waits for your check; while this table is a draft, each one also says
"Chart rule not confirmed by your firm yet".

A prefix is in the table only if every account under it goes to the same line. Where the line
depends on something the code does not say (which side the balance is on, how long a loan
runs, what an expense was for), there is no rule and the AI suggests instead.

## Please confirm or correct each row

Write OK, or the right line, in the last column. One wrong row here becomes a wrong
suggestion on every client.

| Code starts with | In the chart | Suggested statement line | Confirmed? |
|---|---|---|---|
| 101 | Capital | Share capital | |
| 30 | Stocks (general) | Inventories | |
| 31 | Raw materials | Inventories | |
| 32 | Other supplies | Inventories | |
| 33 | Work in progress, goods | Inventories | |
| 34 | Work in progress, services | Inventories | |
| 35 | Finished products | Inventories | |
| 36 | Other stocks | Inventories | |
| 37 | Goods for resale | Inventories | |
| 38 | Stocks in transit or held by others | Inventories | |
| 39 | Write-down of stocks | Inventories | |
| 401 | Suppliers | Trade and other payables | |
| 411 | Customers | Trade and other receivables | |
| 512 | Banks, current accounts | Cash and cash equivalents | |
| 53 | Cash on hand | Cash and cash equivalents | |
| 601 | Purchases of goods or raw materials | Cost of sales | |
| 695 | Tax on profit | Income tax expense | |
| 701 | Sales | Revenue | |
| 707 | Sales of goods | Revenue | |

A bank account in credit (an overdraft) still matches 512; the review then shows "Balance on
the unusual side for this line" and you move it to Current borrowings.

## Questions the table depends on

The trial balances written to test the program follow the French numbering in some classes and
the Lebanese one in others. The answers below decide most of the rows that are still missing.

1. **Fixed assets.** Do your clients use 21 for intangible and 22 for tangible assets, with
   depreciation in 28 (281 intangible, 282 tangible)? Or 20 intangible, 21 tangible, 280 and
   281? No class 2 rule exists until this is known.
2. **Equity.** Is 11 reserves, 12 results carried forward and 13 the result of the year?
3. **Staff costs.** 63 or 64? And taxes other than on profit: 64 or 63?
4. **Finance costs and income.** 67 and 77, or 66 and 76?
5. **Loans.** Under 16, do deposits received sit beside bank loans? If every 16x account is a
   loan of more than a year, 16 can go to Non-current borrowings.
6. **Tax accounts in class 44.** Is there one account that is always a liability (tax on
   profit payable), or do they change side during the year?
7. **Expenses in general.** The statements present expenses by function (cost of sales,
   distribution, administrative, other). The chart records them by nature (rent, salaries,
   depreciation). Is there a split your firm applies by default, for example salaries to
   administrative expenses unless the client has a factory?

## Prefixes with no rule on purpose

| Code starts with | Why there is no rule |
|---|---|
| 11, 12, 13 | The two numberings differ (question 2) |
| 15 | Provisions: current, non-current or employee benefits |
| 16 | Loans and deposits received (question 5) |
| Class 2 | The two numberings differ (question 1); a building held to earn rent is Investment property |
| 409, 419 | Advances paid and received: the line depends on the side |
| 42 to 47 | Staff, social security, the State, partners, other debtors and creditors: either side |
| 519 | Bank overdrafts and short loans: to confirm the code |
| 61 to 68 | By nature in the chart, by function in the statements (questions 3, 4, 7) |
| 71 to 79 | Other income and finance income (question 4) |

## Where the table lives

`taxonomies/charts/lebanese.yaml`, under `prefixes:`. Each row carries its source and its
status. Changing a row is a change to that file, reviewed like any other; no program code
changes.
