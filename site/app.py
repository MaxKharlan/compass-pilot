import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
from io import BytesIO
import logging
import mimetypes
import os
import secrets
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field
from reportlab.graphics.barcode.qr import QrCodeWidget

from db import BASE, CONFIG, connect, digest, initialize, password_hash
from rag_review import process_next_review
from notifications import EVENTS, alert_seconds, dispatch_notifications, target_seconds

FRONTEND = BASE / "frontend" / "dist"
GUEST = "compass_guest"
STAFF = "compass_staff"
SESSION_SECONDS = 12 * 3600
GUEST_SECONDS = 7 * 86400
LOGGER = logging.getLogger("compass")
LIMITS = {"/api/staff/login": (10, 60), "/api/chat/message": (60, 60),
          "/api/chat/urgent": (12, 60), "/api/chat/reset": (12, 60)}
rate_limits = {}
rate_cleanup_at = 0.0


@asynccontextmanager
async def lifespan(_application):
    initialize()
    worker = asyncio.create_task(notification_loop())
    reviewer = asyncio.create_task(review_loop())
    try:
        yield
    finally:
        reviewer.cancel()
        with suppress(asyncio.CancelledError):
            await reviewer
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker


async def review_loop():
    while True:
        try:
            if await asyncio.to_thread(process_next_review):
                continue
        except Exception:
            LOGGER.exception("RAG review worker failed")
        await asyncio.sleep(1)


async def notification_loop():
    while True:
        try:
            await asyncio.to_thread(dispatch_notifications)
        except Exception:
            LOGGER.exception("Notification worker encountered an error")
        await asyncio.sleep(2)


mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/assets", StaticFiles(directory=FRONTEND / "assets", check_dir=False), name="assets")


@app.middleware("http")
async def protect_requests(request, call_next):
    global rate_cleanup_at
    path = request.url.path
    if request.method == "POST":
        origin = request.headers.get("origin")
        configured = urlsplit(os.getenv("COMPASS_PUBLIC_URL", ""))
        public_origin = f"{configured.scheme}://{configured.netloc}" if configured.netloc else (
            f"{request.url.scheme}://{request.url.netloc}")
        if (origin and origin != public_origin) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Запрос с другого сайта отклонён."}, status_code=403)
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > 24000:
            return JSONResponse({"detail": "Сообщение слишком длинное."}, status_code=413)
        if path in LIMITS:
            now = time.monotonic()
            if now >= rate_cleanup_at:
                for key in list(rate_limits):
                    if rate_limits[key][-1] < now - 60:
                        del rate_limits[key]
                rate_cleanup_at = now + 60
            client = request.client.host if request.client else "local"
            limit, window = LIMITS[path]
            events = rate_limits.setdefault((client, path), deque())
            while events and events[0] <= now - window:
                events.popleft()
            if len(events) >= limit:
                return JSONResponse({"detail": "Слишком много запросов. Попробуйте через минуту."},
                                    status_code=429)
            events.append(now)
    response = await call_next(request)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if not path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store"
    return response


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class Message(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    request_id: str = Field(min_length=8, max_length=80)


class GuestMessage(Message):
    option_id: str | None = Field(default=None, max_length=60)


class Priority(BaseModel):
    urgent: bool


def cookie(response, request, name, token, seconds):
    secure = request.url.scheme == "https" or urlsplit(os.getenv("COMPASS_PUBLIC_URL", "")).scheme == "https"
    response.set_cookie(name, token, max_age=seconds, httponly=True,
                        secure=secure, samesite="lax", path="/")


def guest_token(request, response):
    token = request.cookies.get(GUEST, "")
    if not 24 <= len(token) <= 80:
        token = secrets.token_urlsafe(32)
        cookie(response, request, GUEST, token, GUEST_SECONDS)
    return digest(token)


def staff_user(request):
    token = request.cookies.get(STAFF, "")
    if not 24 <= len(token) <= 80:
        raise HTTPException(401, "Войдите в кабинет.")
    with connect() as connection:
        user = connection.execute(
            """SELECT staff.username, staff.role FROM staff_sessions JOIN staff USING (username)
               WHERE token = ? AND expires_at > ?""",
            (digest(token), int(time.time())),
        ).fetchone()
    if user is None:
        raise HTTPException(401, "Сессия закончилась. Войдите снова.")
    return user


def clean_message(raw):
    text = raw.strip()
    if not text:
        raise HTTPException(422, "Введите сообщение.")
    return text


def lines(filename):
    return [line.strip() for line in (CONFIG / filename).read_text(encoding="utf-8-sig").splitlines()
            if line.strip()]


def serialize_ticket(ticket):
    return {key: ticket[key] for key in ("id", "created_at", "urgent", "topic", "assigned_to",
                                         "first_read_at", "first_reply_at", "closed_at")}


def conversation(connection, ticket, *, guest=False):
    if ticket is None:
        return {"ticket": None, "messages": []}
    messages = connection.execute(
        "SELECT id, sender, body, sent_at FROM messages WHERE ticket_id = ? ORDER BY id",
        (ticket["id"],),
    ).fetchall()
    details = serialize_ticket(ticket)
    if guest:
        details.pop("assigned_to")
    return {"ticket": details, "messages": [dict(row) for row in messages]}


def ticket_for_guest(connection, token):
    return connection.execute("SELECT * FROM tickets WHERE guest_token = ?", (token,)).fetchone()


def ensure_ticket(connection, token, now, topic=None):
    connection.execute(
        """INSERT INTO tickets (guest_token, created_at, topic) VALUES (?, ?, ?)
           ON CONFLICT(guest_token) DO NOTHING""",
        (token, now, topic),
    )
    return ticket_for_guest(connection, token)


def check_open(ticket):
    if ticket["closed_at"] is not None:
        raise HTTPException(409, "Обращение закрыто. Можно начать новый разговор.")


@app.get("/")
@app.get("/volunteer")
@app.get("/coordinator")
@app.get("/qr")
def frontend_page():
    page = FRONTEND / "index.html"
    if not page.is_file():
        return Response("Соберите интерфейс COMPASS: npm ci и npm run build в папке frontend.",
                        status_code=503, media_type="text/plain")
    return FileResponse(page)


def share_url(request):
    public = os.getenv("COMPASS_PUBLIC_URL", "").rstrip("/")
    return (public or str(request.base_url).rstrip("/")) + "/"


@app.get("/api/share")
def share_settings(request: Request):
    return {"url": share_url(request), "public_configured": bool(os.getenv("COMPASS_PUBLIC_URL"))}


@app.get("/qr.png")
def qr_image(request: Request):
    widget = QrCodeWidget(share_url(request), barLevel="M")
    matrix = widget.qr
    matrix.make()
    count = matrix.getModuleCount()
    tile = 12
    quiet = 4
    size = (count + quiet * 2) * tile
    image = Image.new("L", (size, size), 255)
    drawing = ImageDraw.Draw(image)
    for row in range(count):
        for column in range(count):
            if matrix.isDark(row, column):
                left, top = (column + quiet) * tile, (row + quiet) * tile
                drawing.rectangle((left, top, left + tile - 1, top + tile - 1), fill=0)
    output = BytesIO()
    image.save(output, format="PNG")
    return Response(output.getvalue(), media_type="image/png")


@app.get("/api/config")
def chat_settings():
    with connect() as connection:
        options = connection.execute(
            "SELECT id, parent_id, label, prompt FROM quick_options ORDER BY position, id"
        ).fetchall()
    roots = {row["id"]: {"id": row["id"], "label": row["label"], "children": []}
             for row in options if row["parent_id"] is None}
    for row in options:
        if row["parent_id"] is not None:
            roots[row["parent_id"]]["children"].append(
                {"id": row["id"], "label": row["label"], "prompt": row["prompt"]}
            )
    return {"background": lines("chat_background.txt"), "options": list(roots.values())}


@app.get("/api/chat")
def guest_chat(request: Request, response: Response):
    token = guest_token(request, response)
    with connect() as connection:
        return conversation(connection, ticket_for_guest(connection, token), guest=True)


@app.post("/api/chat/message")
def guest_message(payload: GuestMessage, request: Request, response: Response):
    body = clean_message(payload.body)
    token = guest_token(request, response)
    now = int(time.time())
    with connect(write=True) as connection:
        topic = None
        if payload.option_id:
            option = connection.execute(
                """SELECT parent.label AS topic FROM quick_options child
                   JOIN quick_options parent ON parent.id = child.parent_id WHERE child.id = ?""",
                (payload.option_id,),
            ).fetchone()
            if option is None:
                raise HTTPException(422, "Обновите страницу и выберите вариант снова.")
            topic = option["topic"]
        ticket = ensure_ticket(connection, token, now, topic)
        check_open(ticket)
        message = add_message(connection, ticket["id"], "guest", body, now, payload.request_id)
        if message is not None:
            connection.execute(
                "INSERT INTO rag_reviews (ticket_id, message_id) VALUES (?, ?)",
                (ticket["id"], message["id"]),
            )
        return conversation(connection, ticket, guest=True)


@app.post("/api/chat/urgent")
def urgent_request(request: Request, response: Response):
    token = guest_token(request, response)
    now = int(time.time())
    with connect(write=True) as connection:
        ticket = ensure_ticket(connection, token, now)
        check_open(ticket)
        mark_urgent(connection, ticket["id"], True, now, "guest")
        return conversation(connection, ticket_for_guest(connection, token), guest=True)


@app.post("/api/chat/reset")
def reset_chat(request: Request, response: Response):
    with connect() as connection:
        ticket = ticket_for_guest(connection, digest(request.cookies.get(GUEST, "")))
    if ticket is not None and ticket["closed_at"] is None:
        raise HTTPException(409, "Текущий разговор ещё открыт.")
    cookie(response, request, GUEST, secrets.token_urlsafe(32), GUEST_SECONDS)
    return {"ticket": None, "messages": []}


def add_message(connection, ticket_id, sender, body, now, request_id):
    return connection.execute(
        """INSERT INTO messages (ticket_id, sender, body, sent_at, request_id)
           VALUES (?, ?, ?, ?, ?) ON CONFLICT(ticket_id, sender, request_id) DO NOTHING
           RETURNING id""",
        (ticket_id, sender, body, now, request_id),
    ).fetchone()


def mark_urgent(connection, ticket_id, urgent, now, actor):
    changed = connection.execute(
        "UPDATE tickets SET urgent = ? WHERE id = ? AND urgent <> ?",
        (urgent, ticket_id, urgent),
    ).rowcount
    if changed:
        connection.execute(
            "INSERT INTO priority_history (ticket_id, urgent, changed_at, actor) VALUES (?, ?, ?, ?)",
            (ticket_id, urgent, now, actor),
        )
    if changed and urgent:
        connection.execute(
            """INSERT INTO outbox (ticket_id, kind, created_at, next_attempt_at)
               VALUES (?, 'urgent', ?, ?)""",
            (ticket_id, now, now),
        )


@app.post("/api/staff/login")
def login(payload: Login, request: Request, response: Response):
    username = payload.username.strip().lower()
    with connect() as connection:
        user = connection.execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()
    encoded = password_hash(payload.password, user["salt"] if user else "0" * 32)
    expected = user["password"] if user else "0" * 128
    if not secrets.compare_digest(encoded, expected) or user is None:
        raise HTTPException(401, "Проверьте логин и пароль.")
    token = secrets.token_urlsafe(32)
    with connect(write=True) as connection:
        connection.execute("INSERT INTO staff_sessions VALUES (?, ?, ?)",
                           (digest(token), username, int(time.time()) + SESSION_SECONDS))
    cookie(response, request, STAFF, token, SESSION_SECONDS)
    return {"username": username, "role": user["role"]}


@app.get("/api/staff/session")
def session(request: Request):
    return dict(staff_user(request))


@app.post("/api/staff/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(STAFF, "")
    with connect(write=True) as connection:
        connection.execute("DELETE FROM staff_sessions WHERE token = ?", (digest(token),))
    response.delete_cookie(STAFF)
    return {"ok": True}


@app.get("/api/staff/queue")
def queue(request: Request):
    user = staff_user(request)
    now = int(time.time())
    with connect() as connection:
        tickets = connection.execute(
            """SELECT tickets.*, rag_reviews.level AS rag_level, rag_reviews.state AS rag_state, (SELECT body FROM messages
                   WHERE ticket_id = tickets.id AND sender = 'guest' ORDER BY id DESC LIMIT 1) AS preview
               FROM tickets LEFT JOIN rag_reviews ON rag_reviews.message_id = (
                   SELECT message_id FROM rag_reviews WHERE ticket_id = tickets.id
                   ORDER BY message_id DESC LIMIT 1
               )
               WHERE ? = 'coordinator' OR assigned_to IS NULL OR assigned_to = ?
               ORDER BY closed_at IS NOT NULL, urgent DESC, created_at, id""",
            (user["role"], user["username"]),
        ).fetchall()
    rows = [{**serialize_ticket(ticket), "preview": ticket["preview"],
             "rag_level": ticket["rag_level"], "rag_state": ticket["rag_state"]} for ticket in tickets]
    alert = alert_seconds()
    return {"tickets": rows, "now": now, "screen_seconds": max(1, min(300, alert * 5 // 8)),
            "alert_seconds": alert,
            "target_seconds": target_seconds(), "instructions": lines("volunteer_instructions.txt")}


def visible_ticket(connection, ticket_id, user):
    ticket = connection.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
    if ticket is None or (user["role"] != "coordinator" and
                          ticket["assigned_to"] not in (None, user["username"])):
        raise HTTPException(404, "Обращение недоступно.")
    return ticket


def owned_ticket(connection, ticket_id, user):
    ticket = visible_ticket(connection, ticket_id, user)
    check_open(ticket)
    if ticket["assigned_to"] != user["username"]:
        raise HTTPException(409, "Сначала возьмите обращение в работу.")
    return ticket


@app.get("/api/staff/tickets/{ticket_id}")
def staff_ticket(ticket_id: int, request: Request):
    user = staff_user(request)
    with connect() as connection:
        return conversation(connection, visible_ticket(connection, ticket_id, user))


@app.post("/api/staff/tickets/{ticket_id}/take")
def take(ticket_id: int, request: Request):
    user = staff_user(request)
    with connect(write=True) as connection:
        ticket = visible_ticket(connection, ticket_id, user)
        check_open(ticket)
        if ticket["assigned_to"] not in (None, user["username"]):
            raise HTTPException(409, "Обращение уже взял другой участник.")
        connection.execute("UPDATE tickets SET assigned_to = ? WHERE id = ?", (user["username"], ticket_id))
        return conversation(connection, visible_ticket(connection, ticket_id, user))


@app.post("/api/staff/tickets/{ticket_id}/read")
def acknowledge(ticket_id: int, request: Request):
    user = staff_user(request)
    with connect(write=True) as connection:
        owned_ticket(connection, ticket_id, user)
        connection.execute("UPDATE tickets SET first_read_at = COALESCE(first_read_at, ?) WHERE id = ?",
                           (int(time.time()), ticket_id))
        return conversation(connection, visible_ticket(connection, ticket_id, user))


@app.post("/api/staff/tickets/{ticket_id}/message")
def staff_message(ticket_id: int, payload: Message, request: Request):
    user = staff_user(request)
    now = int(time.time())
    body = clean_message(payload.body)
    with connect(write=True) as connection:
        owned_ticket(connection, ticket_id, user)
        add_message(connection, ticket_id, "volunteer", body, now, payload.request_id)
        connection.execute(
            """UPDATE tickets SET first_reply_at = COALESCE(first_reply_at, ?),
               first_read_at = COALESCE(first_read_at, ?) WHERE id = ?""",
            (now, now, ticket_id),
        )
        return conversation(connection, visible_ticket(connection, ticket_id, user))


@app.post("/api/staff/tickets/{ticket_id}/priority")
def staff_priority(ticket_id: int, payload: Priority, request: Request):
    user = staff_user(request)
    with connect(write=True) as connection:
        owned_ticket(connection, ticket_id, user)
        mark_urgent(connection, ticket_id, payload.urgent, int(time.time()), user["username"])
        return conversation(connection, visible_ticket(connection, ticket_id, user))


@app.post("/api/staff/tickets/{ticket_id}/close")
def close_ticket(ticket_id: int, request: Request):
    user = staff_user(request)
    with connect(write=True) as connection:
        ticket = owned_ticket(connection, ticket_id, user)
        if ticket["first_read_at"] is None:
            raise HTTPException(409, "Подтвердите прочтение перед завершением.")
        if ticket["urgent"] and ticket["first_reply_at"] is None:
            raise HTTPException(409, "Отправьте участнику ответ перед завершением срочного обращения.")
        connection.execute("UPDATE tickets SET closed_at = ? WHERE id = ?", (int(time.time()), ticket_id))
        return conversation(connection, visible_ticket(connection, ticket_id, user))


def require_coordinator(request):
    if staff_user(request)["role"] != "coordinator":
        raise HTTPException(403, "Этот раздел доступен координатору.")


@app.get("/api/coordinator/inbox")
def inbox(request: Request):
    require_coordinator(request)
    with connect() as connection:
        events = connection.execute(
            """SELECT id, ticket_id, kind, created_at, attempts, delivered_at, delivery_channel
               FROM outbox ORDER BY id DESC LIMIT 100"""
        ).fetchall()
    return {"events": [{**dict(event), "title": EVENTS[event["kind"]]} for event in events],
            "channel": "email" if os.getenv("COMPASS_SMTP_HOST") else "demo"}


@app.get("/api/coordinator/report")
def coordinator_report(request: Request, start: int, end: int):
    require_coordinator(request)
    if not (0 <= start < end <= 253402300800 and end - start <= 93 * 86400):
        raise HTTPException(422, "Выберите период от одной секунды до 93 дней.")
    now = int(time.time())
    with connect() as connection:
        counts = connection.execute(
            """WITH arrivals AS (
                   SELECT id, created_at, urgent, first_read_at, first_reply_at, closed_at
                   FROM tickets WHERE created_at >= :start AND created_at < :end AND created_at <= :now
               ), urgent_arrivals AS (
                   SELECT first_read_at - created_at AS read_seconds,
                          first_reply_at - created_at AS reply_seconds,
                          COALESCE(closed_at, :now) - created_at AS elapsed_seconds
                   FROM arrivals AS t
                   WHERE t.urgent = 1 OR EXISTS (
                       SELECT 1 FROM priority_history WHERE ticket_id = t.id AND urgent = 1
                   ) OR EXISTS (
                       SELECT 1 FROM outbox WHERE ticket_id = t.id AND kind = 'urgent'
                   )
               )
               SELECT (SELECT COUNT(*) FROM arrivals) AS total, COUNT(*) AS urgent,
                      COUNT(*) FILTER (WHERE read_seconds <= 600) AS read_within_10m,
                      COUNT(*) FILTER (WHERE reply_seconds <= 600) AS reply_within_10m,
                      COUNT(*) FILTER (WHERE COALESCE(read_seconds, elapsed_seconds) > 3600) AS read_over_1h,
                      COUNT(*) FILTER (WHERE COALESCE(reply_seconds, elapsed_seconds) > 3600) AS reply_over_1h,
                      COUNT(*) FILTER (WHERE read_seconds IS NULL) AS unread,
                      COUNT(*) FILTER (WHERE reply_seconds IS NULL) AS unanswered
               FROM urgent_arrivals""",
            {"start": start, "end": end, "now": now},
        ).fetchone()
    return {"start": start, "end": end, "as_of": now, **dict(counts)}
