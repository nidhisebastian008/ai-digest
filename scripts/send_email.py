#!/usr/bin/env python3
"""Mail the day's digest as HTML.

The SMTP password is never stored in this directory -- it lives in the macOS
login keychain and is read at send time:

    security add-generic-password -a <address> -s ai-digest-smtp -w

Usage:
    send_email.py                          # send today's digest now
    send_email.py --once                   # ...but at most once per day
    send_email.py --once --not-before 07:00  # ...and not before 7am
    send_email.py --date 2026-09-21        # send a specific day's
    send_email.py --preview out.html       # render only, write HTML, don't send
    send_email.py --dry-run                # render + check credentials, don't send
"""
import argparse
import datetime as dt
import os
import pathlib
import smtplib
import subprocess
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import render_email  # noqa: E402

HOME = pathlib.Path.home()
OUT_DIR = HOME / "ai-digest" / "out"
CONF_PATH = HOME / "ai-digest" / "scripts" / "email.conf"

DEFAULTS = {
    "TO": "",
    "FROM": "",
    "FROM_NAME": "AI/ML Digest",
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_PORT": "465",
    "KEYCHAIN_SERVICE": "ai-digest-smtp",
}


def load_conf():
    conf = dict(DEFAULTS)
    if CONF_PATH.exists():
        for line in CONF_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            conf[k.strip()] = v.strip().strip('"').strip("'")
    for k in conf:
        conf[k] = os.environ.get(f"DIGEST_{k}", conf[k])
    if not conf["FROM"]:
        conf["FROM"] = conf["TO"]
    return conf


def keychain_password(service, account):
    r = subprocess.run(
        ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise SystemExit(
            f"No keychain item for service '{service}' account '{account}'.\n"
            f"Add one with:\n"
            f"    security add-generic-password -a {account} -s {service} -w"
        )
    # Google prints app passwords in four groups of four; the spaces are for
    # reading, not for SMTP AUTH, and pasting them through varies by client.
    return "".join(r.stdout.split())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--preview", metavar="PATH")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--once", action="store_true",
                    help="send at most one mail per day (uses out/.emailed-DATE)")
    ap.add_argument("--not-before", metavar="HH:MM",
                    help="for today's digest only: stay quiet until this local time")
    args = ap.parse_args()

    marker = OUT_DIR / f".emailed-{args.date}"
    if args.once and marker.exists():
        print(f"Already emailed today ({marker.name}); nothing to do.")
        return

    if args.not_before and args.date == dt.date.today().isoformat():
        hh, mm = (int(x) for x in args.not_before.split(":"))
        if dt.datetime.now().time() < dt.time(hh, mm):
            print(f"Holding until {args.not_before}; the delivery job will send it.")
            return

    digest = OUT_DIR / f"digest-{args.date}.md"
    if not digest.exists() or digest.stat().st_size == 0:
        raise SystemExit(f"No digest to send: {digest} missing or empty.")

    md = digest.read_text()
    date_obj = dt.date.fromisoformat(args.date)
    pretty = date_obj.strftime("%A, %-d %B %Y")

    subject = render_email.subject(md, pretty)
    html_body = render_email.render(md, pretty, str(digest))

    if args.preview:
        pathlib.Path(args.preview).write_text(html_body)
        print(f"Preview written to {args.preview}")
        print(f"Subject: {subject}")
        return

    conf = load_conf()
    if not conf["TO"]:
        raise SystemExit(f"No recipient set. Add TO=you@example.com to {CONF_PATH}")

    password = keychain_password(conf["KEYCHAIN_SERVICE"], conf["FROM"])

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f'{conf["FROM_NAME"]} <{conf["FROM"]}>'
    msg["To"] = conf["TO"]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="ai-digest.local")
    msg.set_content(md)  # text/plain fallback: the raw markdown
    msg.add_alternative(html_body, subtype="html")

    if args.dry_run:
        print(f"Dry run OK. Would send to {conf['TO']} via "
              f"{conf['SMTP_HOST']}:{conf['SMTP_PORT']}")
        print(f"Subject: {subject}")
        print(f"HTML {len(html_body)} bytes, plain {len(md)} bytes, "
              f"password found in keychain ({len(password)} chars)")
        return

    try:
        with smtplib.SMTP_SSL(conf["SMTP_HOST"], int(conf["SMTP_PORT"]), timeout=45) as s:
            s.login(conf["FROM"], password)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise SystemExit(
            f"SMTP login rejected for {conf['FROM']}: {e.smtp_code} "
            f"{e.smtp_error.decode(errors='replace') if isinstance(e.smtp_error, bytes) else e.smtp_error}\n"
            "For Gmail this is normally a stale or mistyped app password. Regenerate\n"
            "at https://myaccount.google.com/apppasswords and replace the keychain item:\n"
            f"    security delete-generic-password -a {conf['FROM']} -s {conf['KEYCHAIN_SERVICE']}\n"
            f"    security add-generic-password -a {conf['FROM']} -s {conf['KEYCHAIN_SERVICE']} -w"
        )
    except (smtplib.SMTPException, OSError) as e:
        raise SystemExit(f"Could not send via {conf['SMTP_HOST']}:{conf['SMTP_PORT']}: {e}")
    if args.once:
        marker.touch()
    print(f"Digest emailed to {conf['TO']}: {subject}")


if __name__ == "__main__":
    main()
