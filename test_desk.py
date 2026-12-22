from datetime import datetime, timezone, timedelta
import pytest
from fastapi.testclient import TestClient
import desk


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_DB", str(tmp_path / "test.db"))
    for role in ["customer", "agent", "manager"]:
        monkeypatch.setenv("DESK_"+role.upper(), role+"-test")
    return TestClient(desk.app)


def login(role):
    return role, role+"-test"


def test_lifecycle(client):
    client.auth = login("customer")
    assert client.post("/tickets", json={"title":"Printer offline"}).status_code == 201
    def update(state, version):
        return client.patch("/tickets/1", json=dict(state=state, version=version, note="Updated"))
    assert update("active", 1).status_code == 403
    client.auth = login("agent")
    assert update("resolved", 1).status_code == 409
    assert update("active", 1).json()["version"] == 2
    assert update("resolved", 1).status_code == 409
    assert update("resolved", 2).status_code == 200
    assert update("open", 3).status_code == 403
    client.auth = login("manager")
    assert update("open", 3).status_code == 200
    assert len(client.get("/tickets/1/history").json()) == 4


def test_deadlines(client, monkeypatch):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(desk, "now", lambda: start)
    client.auth = login("agent")
    for p in ("normal", "urgent"):
        client.post("/tickets", json=dict(title="Setup", priority=p))
    monkeypatch.setattr(desk, "now", lambda: start+timedelta(hours=5))
    assert [x["priority"] for x in client.get("/tickets?overdue=true").json()] == ["urgent"]
    assert client.get("/tickets?page=2").json() == []


def test_access_and_input(client):
    assert client.get("/tickets").status_code == 401
    client.auth = login("customer")
    assert client.post("/tickets", json=dict(title=" ")).status_code == 422
    assert client.get("/tickets/99/history").status_code == 404
