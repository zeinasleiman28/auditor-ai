# ADR 0010: One trial balance at a time, several per run; the review is saved as it goes

- Status: Accepted
- Date: 2026-11-14
- Supersedes: decision 2 of [ADR 0009](0009-upload-in-the-browser-and-group-approval.md)
  ("One trial balance per run of the server") and its consequence "Decisions still live in
  memory until the sign-off". The other decisions of ADR 0009 stand.

## Context

Increment 6 let the accountant upload a trial balance in the browser, with one review per run
of the program: for the next client the browser and the black window were closed and the
shortcut double-clicked again. Every decision lived in memory until the sign-off, so a closed
window, a restart or a power cut lost the review, and the page said so. A 300-account file is
about an hour of model time before the review starts. Neither is acceptable for a pilot on real
files with no developer in the room.

## Decisions

1. **One review at a time, any number per run.** After a sign-off the accountant presses "New
   trial balance": `POST /api/new` empties the workspace (the review, its counters, its file
   name, its messages) and the page loads itself again. An upload while a review is open is
   still refused (409), and `/api/new` is refused until the review is signed off.
   *Rejected:* several reviews open at once. It needs a way to pick one, isolation between
   them and a larger threat model, for a firm where one accountant reviews one file at a time.
   It stays on the roadmap (increment 10). *Rejected:* keeping the restart; it was the first
   complaint of the product review.

2. **The review is saved to one file after every accepted change.**
   `<private folder>/review-in-progress.json`, written to a temporary file in the same folder,
   flushed, then moved into place with `os.replace`, so a crash leaves the old file or the new
   one. It is deleted after the sign-off. With a saved file present the start screen offers to
   continue it or to discard it, and a new upload is refused until one of the two is done.
   *Rejected:* a database. ADR 0005 chose files for the saved mappings (one machine, one user,
   files a person can back up); the same reasons hold. *Rejected:* one file per review. One
   review at a time needs one file, and a second would need a screen to choose between them.

3. **The file holds the suggestions as the review opened and the list of what the accountant
   did, not the current decisions.** Opening it re-applies each recorded action, in order,
   through the same `ReviewSession` methods the live review used.
   *Rejected:* saving the current decisions. A file could then claim "approved" for an account
   nobody approved, and the loader would need its own rules for what a legal state is: a second
   copy of the session's logic that could drift from the first. With the replay, a file cannot
   describe a review that the accountant's own actions could not have produced, and a resumed
   review equals an uninterrupted one by construction (a test compares the signed statements
   byte for byte).

4. **A saved file that cannot be used is moved aside, never half-loaded, never deleted.** It
   carries a format version and a SHA-256 of its trial balance and is validated through the
   domain types; any failure, or an action that cannot be applied, keeps the review out of
   memory, renames the file inside the private folder, logs the error's class and place only,
   and tells the accountant in plain words.
   *Rejected:* deleting it. The file is the only copy of an hour of work; someone may be able
   to repair it. *Rejected:* loading what can be loaded. A partly restored review looks whole.

5. **A review started with the file on the command line (`serve FILE`) is not saved as it
   goes** and has no "New trial balance". That path is for the demo and the tests; it never
   shows the start screen, which is where a saved review is continued. The page is told which
   case it is in and words its lost-connection message accordingly.

## Consequences

- The firm starts the program once a day. `scripts/Start Auditor AI.cmd` is unchanged.
- The saved file is client data: private folder only, never logged, in the threat model.
- The suggestions are on disk the moment they exist, so an hour of model time survives a
  restart; the model is not asked again on resume.
- What the file does not protect against: a person with access to the private folder who edits
  the suggestions consistently. The same is true of every file in that folder; the accountant
  still sees every account, and every check is recomputed from the trial balance.
- The audit trail now has a "Review continued" entry for each resume.
