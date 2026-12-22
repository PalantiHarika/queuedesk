from datetime import datetime, timezone, timedelta
import pytest
from fastapi.testclient import TestClient
import desk


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_DB", str(tmp_path / "test.db"))
    c = TestClient(desk.app, headers={"X-Desk":"1"})
    desk.add_account(desk.Account(name="lead", role="manager", password="temporary-password"))
    sign(c,"lead")
    for name,role in [("alice","customer"),("bob","customer"),("sam","agent"),("leo","agent")]:
        assert c.post("/accounts",json=dict(name=name, password="temporary-password",role=role)).status_code==201
    sign(c,"alice")
    return c


def sign(client,name):
    assert client.post("/login",json=dict(name=name,password="temporary-password")).status_code==200


def create(client,priority="normal"):
    return client.post("/tickets",json=dict(title="Printer offline",description="No response",priority=priority)).json()


def update(client,state,version):
    return client.patch("/tickets/1",json=dict(state=state,version=version,note="Update"))


def test_lifecycle(client):
    create(client)
    assert update(client,"active",1).status_code==403
    sign(client,"sam")
    assert update(client,"active",1).json()["assignee"]=="sam"
    assert update(client,"resolved",1).status_code==409
    sign(client,"leo")
    assert update(client,"resolved",2).status_code==403
    sign(client,"alice")
    assert update(client,"comment",2).status_code==200
    sign(client,"sam")
    assert update(client,"resolved",3).status_code==200
    assert update(client,"open",4).status_code==403
    sign(client,"lead")
    assert update(client,"open",4).json()["assignee"] is None
    assert len(client.get("/tickets/1/history").json()["events"])==5


def test_isolation(client):
    create(client)
    sign(client,"bob")
    assert client.get("/tickets").json()["items"]==[]
    assert client.get("/snapshot").json()["tickets"]==[]
    assert client.get("/tickets/1/history").status_code==404
    assert update(client,"comment",1).status_code==404
    assert client.post("/accounts",json=dict(name="boss",password="temporary-password",role="manager")).status_code==403
    client.post("/logout")
    assert client.get("/me").status_code==401


def test_deadlines(client, monkeypatch):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(desk,"now",lambda:start)
    sign(client,"alice")
    for p in ("normal","urgent"):
        create(client,p)
    monkeypatch.setattr(desk,"now",lambda:start+timedelta(hours=5))
    assert [x["priority"] for x in client.get("/tickets?overdue=true").json()["items"]]==["urgent"]
    assert client.get("/tickets?page=2").json()["items"]==[]
    assert "Printer" not in client.get("/snapshot").text
    monkeypatch.setattr(desk,"now",lambda:start+timedelta(hours=9))
    assert client.get("/me").status_code==401
