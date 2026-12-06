from email.message import EmailMessage
import logging
import os
import smtplib
import ssl
import time

from db import connect

EVENTS = {
    "urgent": "Срочное обращение",
    "waiting": "Ожидает первого прочтения",
    "reply_overdue": "Нет первого ответа волонтёра в целевой срок",
}
LOGGER = logging.getLogger("compass.notifications")


def alert_seconds():
    return max(1, int(os.getenv("COMPASS_ALERT_SECONDS", "480")))


def target_seconds():
    return max(alert_seconds(), int(os.getenv("COMPASS_TARGET_SECONDS", "600")))


def enqueue_waiting(now):
    with connect(write=True) as connection:
        connection.execute(
            """INSERT INTO outbox (ticket_id, kind, created_at, next_attempt_at)
               SELECT id, 'waiting', ?, ? FROM tickets
               WHERE closed_at IS NULL AND first_read_at IS NULL AND created_at <= ?
               ON CONFLICT(ticket_id) WHERE kind = 'waiting' DO NOTHING""",
            (now, now, now - alert_seconds()),
        )
        # Check the recorded reply time as well: a late reply can arrive between worker ticks.
        deadline = target_seconds()
        connection.execute(
            """INSERT INTO outbox (ticket_id, kind, created_at, next_attempt_at)
               SELECT id, 'reply_overdue', created_at + :target, :now FROM tickets
               WHERE created_at + :target <= :now AND (
                   first_reply_at > created_at + :target OR
                   (first_reply_at IS NULL AND (closed_at IS NULL OR closed_at > created_at + :target))
               )
               ON CONFLICT(ticket_id) WHERE kind = 'reply_overdue' DO NOTHING""",
            {"target": deadline, "now": now},
        )


def dispatch_notifications():
    now = int(time.time())
    enqueue_waiting(now)
    with connect() as connection:
        events = connection.execute(
            """SELECT * FROM outbox WHERE delivered_at IS NULL AND next_attempt_at <= ?
               ORDER BY CASE kind WHEN 'urgent' THEN 0 ELSE 1 END, id LIMIT 10""",
            (now,),
        ).fetchall()
    for event in events:
        try:
            channel = deliver(event)
        except (OSError, smtplib.SMTPException, ValueError) as error:
            status = getattr(error, "smtp_code", "")
            LOGGER.warning("Notification %s failed (%s %s)", event["id"], type(error).__name__, status)
            retry_at = int(time.time()) + min(300, 10 * 2 ** min(event["attempts"], 5))
            with connect(write=True) as connection:
                connection.execute(
                    "UPDATE outbox SET attempts = attempts + 1, next_attempt_at = ? WHERE id = ?",
                    (retry_at, event["id"]),
                )
            continue
        with connect(write=True) as connection:
            connection.execute(
                """UPDATE outbox SET attempts = attempts + 1, delivered_at = ?, delivery_channel = ?
                   WHERE id = ?""",
                (int(time.time()), channel, event["id"]),
            )


def deliver(event):
    host = os.getenv("COMPASS_SMTP_HOST")
    if not host:
        return "demo"

    sender = os.environ["COMPASS_SMTP_FROM"]
    recipient = os.environ["COMPASS_COORDINATOR_EMAIL"]
    message = EmailMessage()
    message["Subject"] = f"COMPASS · {EVENTS[event['kind']]} #{event['ticket_id']}"
    message["From"] = sender
    message["To"] = recipient
    message["Message-ID"] = f"<compass-{event['id']}.{event['created_at']}@{sender.rsplit('@', 1)[-1]}>"
    url = os.getenv("COMPASS_PUBLIC_URL", "").rstrip("/")
    destination = f"{url}/volunteer?ticket={event['ticket_id']}" if url else "Откройте кабинет волонтёра."
    message.set_content(f"{EVENTS[event['kind']]} #{event['ticket_id']}.\n{destination}\n")
    mode = os.getenv("COMPASS_SMTP_TLS", "starttls")
    default_port = {"implicit": "465", "starttls": "587", "none": "1025"}[mode]
    port = int(os.getenv("COMPASS_SMTP_PORT", default_port))
    context = ssl.create_default_context()
    transport = (
        smtplib.SMTP_SSL(host, port, timeout=5, context=context)
        if mode == "implicit" else smtplib.SMTP(host, port, timeout=5)
    )
    with transport as connection:
        if mode == "starttls":
            connection.starttls(context=context)
        username = os.getenv("COMPASS_SMTP_USER")
        if username:
            connection.login(username, os.environ["COMPASS_SMTP_PASSWORD"])
        connection.send_message(message)
    return "email"
