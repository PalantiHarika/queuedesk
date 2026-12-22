"""A small ticket queue for a single support team."""
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

app = FastAPI(title="QueueDesk", description="Create, claim and resolve tickets. Inspect the event log for every change.")
auth = HTTPBasic()
SLA = {"urgent": 4, "normal": 24, "low": 72}


def now():
    return datetime.now(timezone.utc)


def actor(credentials: HTTPBasicCredentials = Depends(auth)):
    role = credentials.username
    if role in ("customer", "agent", "manager"):
        key = os.getenv("DESK_" + role.upper())
        if key and secrets.compare_digest(key.encode(), credentials.password.encode()):
            return role
    raise HTTPException(401, "Invalid desk login", headers={"WWW-Authenticate": "Basic"})


@contextmanager
def database():
    db = sqlite3.connect(os.getenv("DESK_DB", "desk.db"), timeout=5)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tickets(
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL, priority TEXT NOT NULL,
                    due TEXT NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1);
                CREATE INDEX IF NOT EXISTS queue_order ON tickets(state,due);
                CREATE TABLE IF NOT EXISTS events(
                    id INTEGER PRIMARY KEY, ticket INTEGER, actor TEXT, state TEXT, at TEXT, note TEXT);
                CREATE INDEX IF NOT EXISTS ticket_log ON events(ticket,id);
            """)
            yield db
    finally:
        db.close()


class NewTicket(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    priority: Literal["urgent", "normal", "low"] = "normal"


class Change(BaseModel):
    state: Literal["active", "resolved", "open"]
    version: int = Field(ge=1)
    note: str = Field(min_length=1, max_length=500)


def log(db, ticket, role, state, note):
    db.execute("INSERT INTO events(ticket,actor,state,at,note) VALUES(?,?,?,?,?)",
               (ticket, role, state, now().isoformat(), note))


@app.post("/tickets", status_code=201)
def create(data: NewTicket, role=Depends(actor)):
    if not data.title.strip():
        raise HTTPException(422, "Provide a title")
    due = now() + timedelta(hours=SLA[data.priority])
    with database() as db:
        row = db.execute("INSERT INTO tickets(title,priority,due,state) VALUES(?,?,?,'open') RETURNING *",
                         (data.title.strip(), data.priority, due.isoformat())).fetchone()
        log(db, row["id"], role, "open", "Created")
        return dict(row)


@app.get("/tickets")
def tickets(state: Literal["open", "active", "resolved"] | None = None,
            overdue: bool = False, page: int = 1, role=Depends(actor)):
    if not 1 <= page <= 100000:
        raise HTTPException(422, "Invalid page")
    with database() as db:
        rows = db.execute("""
            SELECT * FROM tickets WHERE (? IS NULL OR state=?)
            AND (?=0 OR (state!='resolved' AND due<?))
            ORDER BY due,id LIMIT 25 OFFSET ?""",
            (state, state, overdue, now().isoformat(), 25*(page-1)))
        return [dict(row) for row in rows]


@app.patch("/tickets/{ticket}")
def transition(ticket: int, change: Change, role=Depends(actor)):
    if role == "customer" or (change.state == "open" and role != "manager"):
        raise HTTPException(403, "Insufficient permissions")
    if not change.note.strip():
        raise HTTPException(422, "Explain the change")
    previous = {"active": "open", "resolved": "active", "open": "resolved"}
    with database() as db:
        row = db.execute("""
            UPDATE tickets SET state=?,version=version+1
            WHERE id=? AND state=? AND version=? RETURNING *""",
            (change.state, ticket, previous[change.state], change.version)).fetchone()
        if not row:
            if not db.execute("SELECT 1 FROM tickets WHERE id=?", (ticket,)).fetchone():
                raise HTTPException(404, "Unknown ticket")
            raise HTTPException(409, "Refresh the ticket and check the transition")
        log(db, ticket, role, change.state, change.note.strip())
        return dict(row)


@app.get("/tickets/{ticket}/history")
def history(ticket: int, role=Depends(actor)):
    with database() as db:
        events = db.execute("SELECT * FROM events WHERE ticket=? ORDER BY id", (ticket,)).fetchall()
        if not events:
            raise HTTPException(404, "Unknown ticket")
        return [dict(row) for row in events]
