"""The browser review queue: a thin layer over ``ReviewSession`` (increment 5, ADR 0007).

* ``queue``: view models (pure Python, no web framework): one row per TB account,
  amounts as strings, status counts, sort order, the line picker's options.
* ``state``: the ``Workspace`` of one run (empty, working, ready, failed), the upload form
  and the upload reader (increment 6).
* ``events``: the in-memory audit log of what the reviewer did.
* ``app``: the FastAPI application: JSON routes guarded by a per-run token and an
  origin check, plus the static page.
* ``server``: the uvicorn runner (loopback only, access log off).

The layer never computes an amount, never changes a status except through
``ReviewSession.apply``, never releases except through ``ReviewSession.release``,
and never writes a file except through ``finalize_sign_off``.
"""
