![QueueDesk](docs/banner.svg)

# QueueDesk

**[Open the live tool](https://palantiharika.github.io/queuedesk/)** · [Portfolio](https://palantiharika.github.io/ai/)

[Open QueueDesk · SLA review on GitHub Pages](https://palantiharika.github.io/queuedesk/)

Export a snapshot from the QueueDesk dashboard to review overdue work by priority. The snapshot excludes titles, comments and usernames.

A FastAPI support queue with priority deadlines, role permissions, version checks and a ticket history.

## Start the support desk

Use Python 3.11 or newer. From the repository folder run:

    python -m pip install -r requirements.txt
    python desk.py
    python -m uvicorn desk:app

The second command prompts for your initial manager username and password. Run it once. Open http://127.0.0.1:8000, log in and choose **Add account** to create individual agent and customer logins.

1. A customer opens a request with a title, description and priority. They see only their own requests and can reply to updates.
2. An agent claims it with a note. Other agents can reply. Only the assigned agent or a manager can resolve it.
3. A manager can reopen resolved work. A stale version returns HTTP 409. Reload the conversation to see what changed.
4. Download **Export snapshot** and open the Pages viewer above for deadline review. Only ticket IDs, priorities, deadlines, states and export time are included.

## Storage and access

SQLite stores requests, events and individual Argon2 password hashes in desk.db. Set DESK_DB to change its location. Role-based access checks also cover history and exports. Sessions expire after eight hours. The browser uses an HTTP-only SameSite cookie. API clients must include X-Desk: 1 on writes. Use /openapi.json for the schema.

Run locally on a trusted machine. Before exposing a shared server, configure HTTPS, DESK_HTTPS=1, rate limiting and database backups. The Pages viewer does not operate a shared server. Legacy tickets without an owner remain visible only to staff.

## Deadlines and consistency

Urgent, normal and low deadlines are 4, 24 and 72 elapsed hours from creation in UTC. Reopening keeps the original deadline. A conditional SQL UPDATE checks the version under a write lock. The history event and change commit together. Run `python -m pytest -q` to check account boundaries, stale edits, assignment and deadlines.
