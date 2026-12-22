# QueueDesk

A FastAPI support queue with priority deadlines, role permissions, version checks and a ticket history.

## Quick start

Install Python 3.11+ and run `python -m pip install -r requirements.txt`. Set DESK_CUSTOMER, DESK_AGENT and DESK_MANAGER to different private passwords in your shell. A role without a configured password cannot sign in. Run `python -m uvicorn desk:app` and open http://localhost:8000/docs. Use Authorize to sign in with the role name in lowercase and its password.

1. As customer, POST /tickets with `{"title":"Printer offline","priority":"urgent"}`.
2. As agent, PATCH /tickets/1 with `{"state":"active","version":1,"note":"Checking connectivity"}` on a fresh database. Resolve with the returned version and a note describing the fix.
3. A manager can reopen a resolved ticket. Inspect GET /tickets/1/history to see all successful changes.
4. Filter GET /tickets by state, overdue and page. Each page contains at most 25 tickets, earliest deadline first.

## Design decisions

Urgent, normal and low deadlines are 4, 24 and 72 elapsed hours from creation in UTC. Reopening keeps the original deadline. A conditional SQL UPDATE checks both the previous state and version, so two simultaneous edits cannot both win. A failed write returns HTTP 409 and creates no audit entry. SQLite commits the change and history event together.

This is a shared local demonstration queue. Each role has one login and can see every ticket. Use synthetic data. It does not provide tenant isolation or individual accounts. The default database is desk.db. Set DESK_DB to change its location.

Run `python -m pytest -q` to exercise roles, deadlines, stale edits and history without a live service.
