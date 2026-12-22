#!/usr/bin/env python3
"""Send an experiment-watcher notification email (stdlib only).

SMTP config comes from the environment, or from the SMTP_* keys of a .env file given
with --env-file (only those keys are read). Body is read from stdin; subject from
--subject. Exit codes: 0 sent, 1 send failed, 2 bad usage, 4 SMTP not configured
(the watcher treats 4 as "nothing to retry").

  # test the SMTP path end-to-end (no job needed):
  python3 scripts/notify_email.py --env-file .env --test

  # preview without sending:
  echo "body" | python3 scripts/notify_email.py --env-file .env --subject "..." --dry-run
"""
import argparse
import os
import re
import ssl
import sys
from email.message import EmailMessage

KEYS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SMTP_PASSWORD", "SMTP_TO", "SMTP_FROM")


def read_env_file(path: str) -> dict:
    """SMTP_* keys of a KEY=value file (optional quotes, spaces around '=' allowed)."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"\s*(SMTP_[A-Z]+)\s*=\s*(.*?)\s*$", line)
                if m and m.group(1) in KEYS:
                    v = m.group(2)
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    out[m.group(1)] = v
    except OSError as e:
        print(f"notify_email: cannot read {path}: {e}", file=sys.stderr)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Send a watcher notification email.")
    ap.add_argument("--subject", help="email subject")
    ap.add_argument("--env-file", help="read SMTP_* from this .env file (the environment wins)")
    ap.add_argument("--test", action="store_true", help="send a canned test email")
    ap.add_argument("--dry-run", action="store_true", help="print the message instead of sending")
    args = ap.parse_args()

    cfg = read_env_file(args.env_file) if args.env_file else {}
    cfg.update({k: os.environ[k] for k in KEYS if os.environ.get(k)})
    host = cfg.get("SMTP_HOST") or "smtp.gmail.com"
    port = int(cfg.get("SMTP_PORT") or 465)
    user = cfg.get("SMTP_USER")
    pw = cfg.get("SMTP_PASS") or cfg.get("SMTP_PASSWORD")
    to = cfg.get("SMTP_TO") or user
    sender = cfg.get("SMTP_FROM") or user

    if args.test:
        subject = "[taxonomy] watcher test"
        body = "If you can read this, the watcher's SMTP path works."
    else:
        if not args.subject:
            print("notify_email: --subject required (or use --test)", file=sys.stderr)
            return 2
        subject = args.subject
        body = sys.stdin.read()

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender or "watcher@localhost"
    msg["To"] = to or "unknown"
    msg.set_content(body or "(no body)")

    if args.dry_run:
        print(f"--- DRY RUN ---\nFrom: {msg['From']}\nTo: {msg['To']}\nSubject: {subject}\n\n{body}")
        return 0

    if not (user and pw and to):
        print("notify_email: SMTP_USER / SMTP_PASS / SMTP_TO not set (.env)", file=sys.stderr)
        return 4

    try:
        # Use certifi's CA bundle if present — some macOS Pythons ship without
        # root certificates, which otherwise fails TLS with CERTIFICATE_VERIFY_FAILED.
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:
            ctx = ssl.create_default_context()
        import smtplib
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
                s.login(user, pw)
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=30) as s:
                s.starttls(context=ctx)
                s.login(user, pw)
                s.send_message(msg)
    except Exception as e:  # noqa: BLE001 — surface any SMTP/auth error as non-zero exit
        print(f"notify_email: send failed: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"notify_email: sent '{subject}' -> {to}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
