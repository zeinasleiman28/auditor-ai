# ADR 0013: An engagement is opened first; the trial balance is imported inside it

- Status: Accepted
- Date: 2026-11-22
- Supersedes: in decision 1 of [ADR 0009](0009-upload-in-the-browser-and-group-approval.md),
  the line "the fields as query parameters" as far as it means the client, the period, the
  currency and the reviewer: those no longer travel with the file. The rest of ADR 0009
  stands, and so does [ADR 0010](0010-one-trial-balance-at-a-time-several-per-run.md) (one
  engagement at a time; the review is saved as it goes).

## Context

The program opened on an upload form, "Review a trial balance", which asked for the client
name, the client code, the period, the currency and the reviewer's name with every file. The
firm's accountants come from Caseware Working Papers, which opens on the firm's files, then a
client, then an engagement, and imports the trial balance inside the open engagement. Typing
the details with every file also had a cost: a client code retyped with one different
character is a new client to the program, so last period's choices are not found and every
account is checked as new.

## Decisions

1. **Home is the first screen.** With no engagement open the page lists the firm's clients
   (name, code, latest signed period, signed by), the client signed most recently first, read
   from the release store by `GET /api/home`. A client opens its signed periods read-only, as
   before. A firm with nothing signed sees one sentence and the "New engagement" button.

2. **An engagement is created once, on the server, before any file.** "New engagement" opens a
   dialog: the client (one signed off before, or a new one with a name and a code), the
   period, the currency and "Prepared by". `POST /api/engagement/open` checks it
   (`web/engagements.py`) and only then opens it:
   - a client signed off before keeps its code, whatever is sent with it;
   - a new client's code is lowercased, must match `^[a-z0-9][a-z0-9_-]{0,63}$`, and is
     refused when it belongs to a client with another name, with a message naming that client;
   - the period must start before it ends, and a period end already signed for the client is
     refused here, not at the sign-off after the whole review.

   "Start next period" on Home opens the same dialog for that client, with the period from
   the day after its last signed period ended to one year later, worked out on the server.
   *Rejected:* keeping the details on the upload form and only pre-filling them. The code
   would still be typed text, and the mistake this decision removes would stay possible.

3. **The open engagement is one small file, beside the review in progress.**
   `<private folder>/open-engagement.json` holds the six details and nothing else; it is
   written atomically when the engagement is created and removed at the sign-off or when the
   engagement is discarded. The review of the imported trial balance keeps its own file,
   `review-in-progress.json`, with its format unchanged. After a restart the engagement waits
   on Home, with or without a trial balance, to be continued or discarded.
   *Rejected:* adding the engagement to the review's file with an optional trial balance. That
   file is validated as a whole (its hash, its suggestions, its replayed actions); making its
   central field optional would weaken every one of those checks for a convenience.
   An in-progress file written by the previous version has no engagement file: it still
   opens, and its engagement is read from the review itself. When both files exist and do not
   name the same client and period, the review speaks for itself, because it is what would
   be signed.

4. **The trial balance is imported inside the open engagement.** The Data section of an
   engagement with no trial balance shows the import panel (the file, then the check of the
   worksheet and the columns of ADR 0012). The import takes the client, the period, the
   currency and the preparer from the open engagement, never from the request; an import with
   no engagement open is refused. `auditor-ai serve FILE ...` is unchanged: it builds its
   review before the server starts and has no Home.

5. **"Prepared by" is a typed name, remembered on this computer.** The name alone is kept in
   `<private folder>/prepared-by.txt` and filled in the next time. It is still the name the
   sign-off must repeat. *Rejected for now:* sign-in with a preparer and a reviewer role; it is
   on the roadmap and needs accounts, which a one-computer program does not have yet.

6. **"Home" leaves the open engagement where it is.** `POST /api/engagement/close` takes it
   out of memory; nothing is deleted, every decision is already on the disk, and it waits on
   Home. Discarding is a separate, confirmed action there. *Rejected:* no way back to Home
   before the sign-off. An engagement created with a mistyped period could then only be left
   by closing the program.

## Consequences

- The accountant types a client's code once in the life of that client.
- A wrong period or an already signed one is caught before the import and the AI's work, not
  after an hour of review.
- Two more files hold client data or a person's name; both live only under the private
  folder, neither is logged, and both are in the threat model ("The open engagement").
- An engagement file that cannot be read is moved aside and said in plain words, as a saved
  review is (ADR 0010, decision 4).
- Still one engagement at a time. Several open at once stay on the roadmap.
