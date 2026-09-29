"""Operator emails for the momentum tracker: shortlist changes, backup runs, failures.

One channel, one reader. The recipient is fixed in code, NOT read from a secret or
the environment, so a misconfigured secret can never route a traceback or a run
link to anyone else -- the same rule as the deals pipeline's reports/ops_log.py,
whose Gmail SMTP setup this reuses (SMTP_USER / SMTP_PASSWORD, an app password).

What gets sent:
  SHORTLIST CHANGED   the intraday re-scan saw names enter or leave (live-scan)
  OFFICIAL LIST       the 16:30 scan published: new / dropped / carried (notify-eod)
  NO CHANGE           the 16:30 run found nothing new to build
  BACKUP RAN          a fallback trigger did work the primary should have done
  LOGGED IN           the morning Kite login stored today's token
  FAILED              any job, any step -- including a job that died before Python
  RECOVERED           the live scan works again after failing

The live scan runs every 15 minutes, so it emails the TRANSITION into failure and
the recovery, not every failed run in between: a Kite outage is one email, not 25.

Standard library only, and importable without the app: a workflow's `if: failure()`
step runs `python -m momentum.notify ...` after `pip install` may itself have been
what failed.

    python -m momentum.notify --job "Live scan" --status FAILED \
        --headline "The job failed before the scan ran" --if-not-sent
"""

from __future__ import annotations

import argparse
import os
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from html import escape

RECIPIENT = "parv.bangar@brindco.com"
SENT_MARKER = "notify_sent.marker"
IST = timezone(timedelta(hours=5, minutes=30))

COLOURS = {
    "SHORTLIST CHANGED": "#2f6b3a",
    "OFFICIAL LIST": "#2f6b3a",
    "LOGGED IN": "#2f6b3a",
    "RECOVERED": "#2f6b3a",
    "NO CHANGE": "#5b6470",
    "SKIPPED": "#8a6d1f",
    "BACKUP RAN": "#8a6d1f",
    "PARTIAL": "#8a6d1f",
    "FAILED": "#9b2c2c",
}


def run_url() -> str:
    server = os.environ.get("GITHUB_SERVER_URL")
    repo = os.environ.get("GITHUB_REPOSITORY")
    run = os.environ.get("GITHUB_RUN_ID")
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run else ""


def trigger() -> str:
    """How this run started. cron-job.org fires workflow_dispatch; the GitHub
    schedule is the backup, so a 'schedule' run doing real work is a backup run."""
    ev = os.environ.get("GITHUB_EVENT_NAME")
    return {"workflow_dispatch": "primary (cron-job.org / manual)",
            "schedule": "backup (GitHub schedule)"}.get(ev or "", ev or "local")


def is_backup() -> bool:
    return os.environ.get("GITHUB_EVENT_NAME") == "schedule"


def send(job: str, status: str, headline: str, lines: list[str] | None = None,
         table: list[list[str]] | None = None, table_head: list[str] | None = None) -> bool:
    """Email one run's outcome. Never raises; True if it went out."""
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    now = datetime.now(IST)
    subject = f"[Momentum] {job}: {status} — {now:%a %d %b %H:%M} IST"
    lines = list(lines or [])
    lines.append(f"Trigger: {trigger()}")
    if run_url():
        lines.append(f"Run: {run_url()}")
    if not user or not password:
        print(f"notify: not sent (no SMTP_USER/SMTP_PASSWORD): {subject} -- {headline}",
              file=sys.stderr)
        return False

    colour = COLOURS.get(status, "#5b6470")
    items = "".join(f"<li style='margin:2px 0'>{escape(x)}</li>" for x in lines)
    grid = ""
    if table:
        th = "".join(f"<th style='text-align:left;padding:3px 8px;border-bottom:1px solid #ccc'>"
                     f"{escape(h)}</th>" for h in (table_head or []))
        trs = "".join(
            "<tr>" + "".join(f"<td style='padding:3px 8px;border-bottom:1px solid #eee'>"
                             f"{escape(str(v))}</td>" for v in r) + "</tr>"
            for r in table
        )
        grid = (f"<table style='border-collapse:collapse;font-size:13px;margin:10px 0'>"
                f"<tr>{th}</tr>{trs}</table>")
    html = (
        "<div style='font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2328'>"
        f"<p style='margin:0 0 8px'><b style='color:{colour}'>{escape(status)}</b>"
        f" &middot; {escape(job)} &middot; {now:%d %b %Y %H:%M} IST</p>"
        f"<p style='margin:0 0 8px'>{escape(headline)}</p>{grid}"
        + (f"<ul style='margin:0;padding-left:18px;color:#444'>{items}</ul>" if items else "")
        + "<p style='margin:12px 0 0;color:#888;font-size:12px'>Momentum tracker operator "
          "log &mdash; sent only to the operator.</p></div>"
    )
    text = [f"{status} — {job}", headline]
    if table:
        text += ["", "  ".join(table_head or [])] + ["  ".join(map(str, r)) for r in table]
    text += [""] + lines

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"Momentum Tracker <{user}>"
    msg["To"] = RECIPIENT
    msg.set_content("\n".join(text))
    msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        print(f"notify: email failed: {exc}", file=sys.stderr)
        return False
    if status == "FAILED":
        # So the workflow's catch-all failure step does not send a second one.
        try:
            with open(SENT_MARKER, "w", encoding="utf-8") as fh:
                fh.write(subject)
        except OSError:
            pass
    print(f"notify: sent to {RECIPIENT}: {subject}")
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Email the operator one status line")
    ap.add_argument("--job", required=True)
    ap.add_argument("--status", default="FAILED")
    ap.add_argument("--headline", default="The workflow failed before it could report.")
    ap.add_argument("--detail", action="append", default=[])
    ap.add_argument("--if-not-sent", action="store_true",
                    help="do nothing if this run already emailed a failure")
    a = ap.parse_args()
    if a.if_not_sent and os.path.exists(SENT_MARKER):
        print("notify: this run already emailed its failure; nothing to do")
        sys.exit(0)
    sys.exit(0 if send(a.job, a.status, a.headline, a.detail) else 1)
