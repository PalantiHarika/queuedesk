"""Single-team support desk with individual accounts and private requests."""
import hashlib
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="QueueDesk")
SLA = {"urgent": 4, "normal": 24, "low": 72}
hasher = PasswordHasher()


def now():
    return datetime.now(timezone.utc)


@contextmanager
def database():
    db = sqlite3.connect(os.getenv("DESK_DB", "desk.db"), timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users(
                    name TEXT PRIMARY KEY, password TEXT NOT NULL, role TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions(
                    token TEXT PRIMARY KEY, name TEXT REFERENCES users, expires TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tickets(
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL, priority TEXT NOT NULL,
                    due TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
                    customer TEXT REFERENCES users, assignee TEXT REFERENCES users);
                CREATE INDEX IF NOT EXISTS queue_order ON tickets(state,due);
                CREATE TABLE IF NOT EXISTS events(
                    id INTEGER PRIMARY KEY, ticket INTEGER, actor TEXT, state TEXT, at TEXT, note TEXT);
                CREATE INDEX IF NOT EXISTS ticket_log ON events(ticket,id);
            """)
            if "customer" not in [c[1] for c in db.execute("PRAGMA table_info(tickets)")]:
                db.execute("BEGIN IMMEDIATE")
                if "customer" not in [c[1] for c in db.execute("PRAGMA table_info(tickets)")]:
                    db.execute("ALTER TABLE tickets ADD customer TEXT REFERENCES users")
                    db.execute("ALTER TABLE tickets ADD assignee TEXT REFERENCES users")
            yield db
    finally:
        db.close()


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in {"GET", "HEAD"} and request.headers.get("x-desk") != "1":
        return JSONResponse({"detail": "Set X-Desk to 1"}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).with_name("index.html"))


class Login(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9._-]{3,40}$")
    password: str = Field(min_length=12, max_length=256)


class Account(Login):
    role: Literal["customer", "agent", "manager"] = "customer"


def add_account(data):
    password = hasher.hash(data.password)
    with database() as db:
        try:
            db.execute("INSERT INTO users VALUES(?,?,?)", (data.name, password, data.role))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Name already in use")
    return {"name": data.name, "role": data.role}


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def actor(desk_session: str = Cookie(default="")):
    with database() as db:
        user = db.execute("""SELECT u.name,u.role FROM users u JOIN sessions s ON u.name=s.name
                            WHERE s.token=? AND s.expires>?""",
                          (digest(desk_session), now().isoformat())).fetchone()
        if not user:
            raise HTTPException(401, "Sign in to continue")
        return dict(user)


@app.post("/login")
def login(data: Login, response: Response):
    with database() as db:
        row = db.execute("SELECT * FROM users WHERE name=?", (data.name,)).fetchone()
        try:
            if not row or not hasher.verify(row["password"], data.password):
                raise HTTPException(401, "Check username and password")
        except VerifyMismatchError:
            raise HTTPException(401, "Check username and password")
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM sessions WHERE expires<=?", (now().isoformat(),))
        db.execute("INSERT INTO sessions VALUES(?,?,?)",
                   (digest(token), data.name, (now()+timedelta(hours=8)).isoformat()))
        response.set_cookie("desk_session", token, httponly=True, samesite="strict",
                            secure=os.getenv("DESK_HTTPS") == "1", max_age=28800)
        return {"name": data.name, "role": row["role"]}


@app.post("/logout")
def logout(response: Response, desk_session: str = Cookie(default="")):
    with database() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (digest(desk_session),))
    response.delete_cookie("desk_session")
    return {"signed_out": True}


@app.get("/me")
def me(user=Depends(actor)):
    return user


@app.post("/accounts", status_code=201)
def invite(data: Account, user=Depends(actor)):
    if user["role"] != "manager":
        raise HTTPException(403, "Manager access required")
    return add_account(data)


class NewTicket(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(min_length=1, max_length=3000)
    priority: Literal["urgent", "normal", "low"] = "normal"


class Change(BaseModel):
    state: Literal["active", "resolved", "open", "comment"]
    version: int = Field(ge=1)
    note: str = Field(min_length=1, max_length=3000)


def log(db, ticket, name, state, note):
    db.execute("INSERT INTO events(ticket,actor,state,at,note) VALUES(?,?,?,?,?)",
               (ticket, name, state, now().isoformat(), note.strip()))


def visible(db, ticket, user):
    row = db.execute("SELECT * FROM tickets WHERE id=?", (ticket,)).fetchone()
    if not row or (user["role"] == "customer" and row["customer"] != user["name"]):
        raise HTTPException(404, "Unknown request")
    return row


@app.post("/tickets", status_code=201)
def create(data: NewTicket, user=Depends(actor)):
    if not data.title.strip() or not data.description.strip():
        raise HTTPException(422, "Describe the issue")
    due = now() + timedelta(hours=SLA[data.priority])
    with database() as db:
        row = db.execute("""INSERT INTO tickets(title,priority,due,state,customer)
                            VALUES(?,?,?,'open',?) RETURNING *""",
                         (data.title.strip(), data.priority, due.isoformat(), user["name"])).fetchone()
        log(db, row["id"], user["name"], "open", data.description)
        return dict(row)


@app.get("/tickets")
def tickets(state: Literal["open", "active", "resolved"] | None = None,
            overdue: bool = False, page: int = 1, q: str = "", user=Depends(actor)):
    if not 1 <= page <= 100000:
        raise HTTPException(422, "Invalid page")
    with database() as db:
        rows = db.execute("""
            SELECT * FROM tickets WHERE (? IS NULL OR state=?)
            AND (?=0 OR (state!='resolved' AND due<?))
            AND (?!='customer' OR customer=?)
            AND (instr(lower(title),lower(?)) OR CAST(id AS TEXT)=?)
            ORDER BY state='resolved',due,id LIMIT 26 OFFSET ?""",
            (state, state, overdue, now().isoformat(), user["role"], user["name"], q, q, 25*(page-1)))
        items = [dict(row) for row in rows]
        return {"items":items[:25], "more":len(items)>25}


@app.patch("/tickets/{ticket}")
def transition(ticket: int, change: Change, user=Depends(actor)):
    if not change.note.strip():
        raise HTTPException(422, "Explain the change")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = visible(db, ticket, user)
        state, assigned = change.state, row["assignee"]
        if state == "comment":
            state = row["state"]
        else:
            if user["role"] == "customer" or (state == "open" and user["role"] != "manager"):
                raise HTTPException(403, "Insufficient permissions")
            if row["state"] != {"active":"open","resolved":"active","open":"resolved"}[state]:
                raise HTTPException(409, "Invalid transition. Refresh the request.")
            if state == "resolved" and user["role"] != "manager" and assigned != user["name"]:
                raise HTTPException(403, "Only the assigned agent or a manager can resolve this")
            if state == "active":
                assigned = user["name"]
            elif state == "open":
                assigned = None
        changed = db.execute("""
            UPDATE tickets SET state=?,assignee=?,version=version+1
            WHERE id=? AND version=? RETURNING *""", (state, assigned, ticket, change.version)).fetchone()
        if not changed:
            raise HTTPException(409, "New activity. Reload the thread before sending.")
        log(db, ticket, user["name"], change.state, change.note)
        return dict(changed)


@app.get("/tickets/{ticket}/history")
def history(ticket: int, user=Depends(actor)):
    with database() as db:
        db.execute("BEGIN")
        row = visible(db, ticket, user)
        events = db.execute("SELECT * FROM events WHERE ticket=? ORDER BY id", (ticket,))
        return {"ticket":dict(row), "events":[dict(event) for event in events]}


if __name__ == "__main__":
    from getpass import getpass
    with database() as conn:
        if conn.execute("SELECT 1 FROM users").fetchone():
            raise SystemExit("Use the manager dashboard to create further accounts.")
    name = input("Manager username (lowercase): ").strip()
    password = getpass("Password (12+ characters): ")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords differ")
    if len(password) < 12 or len(password) > 256:
        raise SystemExit("Password must have 12 to 256 characters")
    add_account(Account(name=name, password=password, role="manager"))
    print("Manager created. Start with python -m uvicorn desk:app")

@app.get("/snapshot")
def snapshot(user=Depends(actor)):
    with database() as db:
        rows = db.execute("""SELECT id,priority,due,state FROM tickets
                             WHERE ?!='customer' OR customer=? ORDER BY id""",
                          (user["role"], user["name"]))
        return {"generated": now().isoformat(), "tickets": [dict(row) for row in rows]}
