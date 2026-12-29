"""Tests for v1.12.0: Saved Quick Replies (/shortcut), Contact CRM Tags, and SQLite WAL tuning."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.database import Database
from app.main import create_app


def _setup_admin_and_agent(client: TestClient) -> None:
    setup = client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "StrongPassword123!"},
    )
    assert setup.status_code == 200
    agent = client.post(
        "/api/users",
        json={"username": "agent1", "password": "AgentPassword123!", "role": "agent"},
    )
    assert agent.status_code in (200, 201)


def _login(client: TestClient, username: str, password: str) -> None:
    client.post("/api/auth/logout")
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200


def test_canned_replies_crud_and_validation(tmp_path: Path) -> None:
    db_file = tmp_path / "canned.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)
    _setup_admin_and_agent(client)

    # Create with leading slash and uppercase -> normalized
    res = client.post(
        "/api/canned-replies",
        json={
            "shortcut": "/Delivery_Fee",
            "title": "Delivery Charge",
            "category": "shipping",
            "content": "Hi {name}, Dhaka delivery is 60 BDT.",
        },
    )
    assert res.status_code == 201
    created = res.json()
    assert created["shortcut"] == "delivery_fee"
    reply_id = created["id"]

    # Duplicate shortcut -> 409
    dup = client.post(
        "/api/canned-replies",
        json={
            "shortcut": "delivery_fee",
            "title": "Duplicate",
            "content": "Dup content",
        },
    )
    assert dup.status_code == 409

    # Invalid shortcut -> 400
    bad = client.post(
        "/api/canned-replies",
        json={
            "shortcut": "!!!",
            "title": "Bad",
            "content": "Invalid",
        },
    )
    assert bad.status_code == 400

    # Update
    upd = client.put(
        f"/api/canned-replies/{reply_id}",
        json={
            "shortcut": "shipping",
            "title": "Updated Delivery",
            "category": "shipping",
            "content": "Updated for {name}",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["shortcut"] == "shipping"

    # List & search
    listed = client.get("/api/canned-replies?search=ship")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    # Delete
    deleted = client.delete(f"/api/canned-replies/{reply_id}")
    assert deleted.status_code == 200
    assert client.get("/api/canned-replies").json() == []


def test_canned_replies_usage_sorting_and_rbac(tmp_path: Path) -> None:
    db_file = tmp_path / "rbac_canned.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)
    _setup_admin_and_agent(client)

    r1 = client.post(
        "/api/canned-replies",
        json={"shortcut": "hi", "title": "Greeting", "content": "Hello {name}!"},
    ).json()
    r2 = client.post(
        "/api/canned-replies",
        json={"shortcut": "price", "title": "Pricing", "content": "Check price list."},
    ).json()

    _login(client, "agent1", "AgentPassword123!")

    # Agent can list and increment usage
    assert client.get("/api/canned-replies").status_code == 200
    assert client.post(f"/api/canned-replies/{r2['id']}/use").status_code == 200
    assert client.post(f"/api/canned-replies/{r2['id']}/use").status_code == 200

    items = client.get("/api/canned-replies").json()
    assert items[0]["id"] == r2["id"]
    assert items[0]["usage_count"] == 2

    # Agent cannot create, update, or delete
    assert (
        client.post(
            "/api/canned-replies",
            json={"shortcut": "x", "title": "X", "content": "X"},
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/canned-replies/{r1['id']}",
            json={"shortcut": "x", "title": "X", "content": "X"},
        ).status_code
        == 403
    )
    assert client.delete(f"/api/canned-replies/{r1['id']}").status_code == 403


def test_contact_crm_tags_normalization_and_filtering(tmp_path: Path) -> None:
    db_file = tmp_path / "tags.db"
    app = create_app(db_path=db_file)
    db = Database(db_file)
    c1 = db.upsert_contact("whatsapp", "8801711111111", "Karim")
    db.upsert_contact("messenger", "fb-222222", "Rahim")

    client = TestClient(app)
    _setup_admin_and_agent(client)
    _login(client, "agent1", "AgentPassword123!")

    res = client.patch(
        f"/api/contacts/{c1['id']}/tags",
        json={"tags": "VIP, vip, Pending, , " + ("x" * 50)},
    )
    assert res.status_code == 200
    tags_str = res.json()["tags"]
    assert "VIP" in tags_str
    assert "Pending" in tags_str
    assert ",vip," not in f",{tags_str},"
    assert all(len(t) <= 32 for t in tags_str.split(","))

    # Exact tag filter
    vip_contacts = client.get("/api/contacts?tag=vip").json()
    assert [c["id"] for c in vip_contacts] == [c1["id"]]

    # Partial tag name should NOT match exact tag filter
    assert client.get("/api/contacts?tag=vi").json() == []

    # Search matches tags
    searched = client.get("/api/contacts?search=pending").json()
    assert [c["id"] for c in searched] == [c1["id"]]


def test_sqlite_wal_tuning_and_indexes(tmp_path: Path) -> None:
    db_file = tmp_path / "wal.db"
    db = Database(db_file)
    with db.connect() as conn:
        journal = conn.execute("PRAGMA journal_mode;").fetchone()[0].lower()
        sync = conn.execute("PRAGMA synchronous;").fetchone()[0]
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index';"
            ).fetchall()
        }
    assert journal == "wal"
    assert sync == 1  # NORMAL
    assert "idx_contacts_last_msg" in indexes
    assert "idx_webhook_logs_event_id" in indexes
