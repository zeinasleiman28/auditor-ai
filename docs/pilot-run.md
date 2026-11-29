# Pilot run sheet: the firm's real files, on the firm's machine

For Zeina, at the firm, with the local model. One sheet per visit. The setup is
`docs/firm-deployment.md`; this page is what to do once it works, what may leave the firm, and
what never may.

## Before the first file

1. Double-click the desktop shortcut. A black window opens ("Keep this window open while you
   work") and the browser shows **Home**.
2. If the page shows **Before you start** instead, it names what is missing and the step of
   the setup guide that fixes it. Fix it, press **Check again**.
3. If Home shows an **Open engagement**, someone closed the window in the middle of one:
   continue it, or discard it, before anything else.

## Each trial balance

1. On Home press **New engagement** (or **Start next period** on a client signed off
   before: its name, its code and the next period are filled in). For a new client type the
   name and a short code; enter the period, the currency and your name under **Prepared by**.
   Press **Create engagement**. This is entered once per client and period.
2. The engagement opens in **Data**. Choose the export, press **Check the file**, check the
   worksheet and the columns on the next screen, press **Import trial balance**. Wait for
   "Classifying accounts, N of M". A file takes about 12 seconds per account on a
   machine without a graphics card. The window may be closed meanwhile only after the review
   has opened: from then on every decision is saved.
3. Review: the accounts to check one by one first, then each statement line with **Approve
   group**. If the page says the AI could not suggest a line for some accounts, press **Try
   again** once; if it still cannot, choose their lines by hand.
4. Open **Financial statements**. Read the draft statements. Compare at least one total
   with the firm's own working paper. When every check is OK, sign off.
5. Press **Download Excel** and save the file where the firm keeps the client's files.
6. Press **Download run summary** and keep the text file for the table below.
7. Press **Go to Home** for the next client. Close the black window only at the end of the
   day.

A wrong file can be changed before the sign-off: **Replace the trial balance** in Data. It
asks first, because every decision made on the current file is lost.

## What may leave the firm

**Only the run summary** (`run-summary.txt`). It is built from a fixed list of fields and holds
counts and durations: how many accounts, how many were accepted automatically, how many needed
a check and why (by kind of reason), how many suggestions were changed, how many accounts had
no suggestion, each check as passed or failed, the seconds the AI took, the minutes from upload
to sign-off, the model's name, the prompt version and the program version. It has no account
code, account name, amount, total, client name, client code, file name or date. Open it in
Notepad before sending it: it is about twenty short lines, and you can read every one.

## What may never leave the firm

Everything else:

- the trial balance, in any form (the file, a screenshot, a photo of the screen, a row typed
  into a chat);
- the Excel file of the signed statements;
- anything under `data\private\` (saved mappings, signed statements, sign-off records, the
  unfinished review);
- the black window's text, if it shows anything other than "Keep this window open";
- account names or amounts described "from memory" to anyone outside the firm, an AI chat
  included. To report a problem, describe its **shape** ("a code with a letter in it", "a row
  where debit and credit are both filled"), never its content.

If in doubt, it stays.

## The table to fill in, one row per trial balance

Copy the numbers from each `run-summary.txt`. The first column is your own label for the
file ("A", "B", ...), never the client's name.

| File | Accounts | Accepted automatically | Needed a check | No suggestion | Changed by the accountant | Checks passed | Seconds the AI took | Minutes upload to sign-off | Model | Notes (shape only) |
|---|---|---|---|---|---|---|---|---|---|---|
| A | | | | | | | | | | |
| B | | | | | | | | | | |
| C | | | | | | | | | | |

What the table answers: how long a real review takes (the eval's 20 seconds per item is an
assumption until this is filled in), how often the accountant overrides a suggestion (the
number that decides whether anything may ever be accepted automatically), and how many
accounts the model leaves without a suggestion on real charts of accounts.
