# ADR 0014: The engagement file

- Status: Accepted
- Date: 2026-11-22

## Context

With Caseware Working Papers the firm owned its engagement files: one file per client and
year, which an accountant copied to a USB stick, kept as a backup and opened on another
computer. Here a signed period already lives as files, under
`<private folder>/releases/<client>/<period end>/` (the mappings, the statements, the
sign-off; [ADR 0005](0005-saved-mappings-are-files.md)), but the accountant could not take one
out or bring one in without knowing that folder, and nothing checked a period copied in by
hand before it was shown.

## Decisions

1. **One signed period is one file, `<client code>-<period end>.auditorai`.** It is a zip
   archive holding exactly the three files of the release folder, byte for byte, and a
   `manifest.json` (format version, client code, period end, SHA-256 of each file). Nothing
   in it is new or converted, so the digest in the sign-off still vouches for the statements
   wherever the file goes. The archive has a fixed entry order and timestamp: two copies of
   one period are the same file.
   *Rejected:* a new format with the statements re-serialised. A second representation of
   signed figures is a second thing to verify. *Rejected:* one file per client with every
   year. A year is what is signed, backed up and sent; the folder remains the whole.

2. **"Save a copy" hands it out; nothing in the request names a path.**
   `GET /api/history/{client}/{period_end}/file` reads the period back first, exactly as when
   it is shown (the statements must match the digest in the sign-off, the mappings must be the
   version the sign-off names). A period that fails is not handed out as if it were whole. The
   file name is generated from the client code and the date the store validated.

3. **"Open an engagement file" treats the file as untrusted input.**
   `POST /api/engagement-file` takes the raw bytes, capped while they are read, and checks, in
   this order (`review/package.py`):
   1. the size cap (the ingest cap for a file);
   2. it is a zip archive;
   3. the entry count, and the uncompressed size the archive declares (the ingest limit); no
      entry is read past its declared size;
   4. every entry name is a plain file name (no folder, no `..`, no absolute path, no drive
      letter), and the names are exactly the manifest and the three files allowed for the
      client and period in the manifest;
   5. every file's SHA-256 is the one in the manifest;
   6. the statements match the digest in the sign-off: `ReleaseStore.load` itself reads the
      files back, from a scratch folder outside the private folder, and the mappings are the
      version the sign-off names.

   Only then are the files written under `releases/`, by `ReleaseStore.adopt`, into a staging
   folder that is renamed into place in one step. Nothing is written to the private folder
   before every check has passed, and entry names are never used as paths: only the three
   allowed names are ever written.

4. **The store stays append-only.** A period already on this computer is never overwritten:
   the same content answers "already on this computer"; other content is refused, and the
   message names the period.

5. **Home shows where the firm's files are kept**, as text with a Copy button, and says to
   back that folder up. The path is on the screen only; it is never logged.

6. **A period kept in the earlier flat layout is not saved as one file.** It stays readable
   on its own computer. Its mappings lived in another folder, so it is not "the files of that
   release folder"; converting it is a separate, explicit step (roadmap).

## What the checks do not prove

The digests have no secret behind them. They detect damage and a careless edit, not a person
who rebuilds a whole consistent period (statements, sign-off, mappings and manifest) by hand:
that file opens, signed by whatever name it carries. The same is true of the release folder
itself ([ADR 0010](0010-one-trial-balance-at-a-time-several-per-run.md), consequences). What
would change it is a signature made with a key the firm keeps (roadmap); until then an
engagement file is as trustworthy as the person and the channel it came from, and the
program says who signed it and when.

## Consequences

- The firm can back up, move and archive a year without knowing the folder layout.
- A period opened from a file appears on Home like any signed period, opens read-only, and
  feeds next period's "Same as last period" and the year-over-year check.
- One more route accepts a file: it is in the threat model ("The engagement file") with one
  test per refusal.
- The file holds client data in the clear. It is the firm's to protect once it leaves the
  private folder, as a Caseware file was.
