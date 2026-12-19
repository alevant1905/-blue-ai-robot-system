"""How Waitress serves Blue, for both ways of starting him (run.py, bluetools.py)."""

# Waitress deletes X-Forwarded-For unless it is told which proxy to trust, and
# that header is how `_is_local_request` knows a phone on Tailscale Serve from
# this PC: both arrive from 127.0.0.1. With it deleted, every device on the
# tailnet was let in without the password, from the day the check was written
# (2026-08-19) until it was tried through the real server (2026-12-19).
# Keeping it is safe: only its presence counts against a caller, so one who
# makes it up is asked for the password, never let off it.
WAITRESS_OPTIONS = {"threads": 8, "clear_untrusted_proxy_headers": False}
