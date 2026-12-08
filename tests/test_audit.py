from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.helpers import Account

AUDIT_URL = "/api/v1/audit-events"


def actions(client: TestClient, account: Account, **params: str | int) -> list[str]:
    response = client.get(AUDIT_URL, params=params, headers=account.headers)
    assert response.status_code == 200, response.text
    return [event["action"] for event in response.json()]


def test_registration_is_audited(client: TestClient, admin: Account) -> None:
    [event] = client.get(AUDIT_URL, headers=admin.headers).json()

    assert event["action"] == "organization.created"
    assert event["actor_type"] == "user"
    assert event["actor_id"] == admin.user_id
    assert event["details"] == {"name": "Acme", "admin_email": admin.email}


def test_task_creation_is_audited(client: TestClient, admin: Account) -> None:
    task = client.post("/api/v1/tasks", json={"title": "Audit me"}, headers=admin.headers).json()

    event = client.get(AUDIT_URL, headers=admin.headers).json()[0]  # newest first

    assert event["action"] == "task.created"
    assert event["resource_type"] == "task"
    assert event["resource_id"] == task["id"]
    assert event["actor_id"] == admin.user_id
    assert event["details"] == {"title": "Audit me", "status": "pending"}


def test_membership_changes_are_audited(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    client.post("/api/v1/members", json={"email": bob.email}, headers=admin.headers)
    client.patch(f"/api/v1/members/{bob.user_id}", json={"role": "approver"}, headers=admin.headers)

    [role_event] = client.get(
        AUDIT_URL, params={"action": "member.role_changed"}, headers=admin.headers
    ).json()

    assert actions(client, admin) == [
        "member.role_changed",
        "member.added",
        "organization.created",
    ]
    assert role_event["details"] == {"email": bob.email, "from": "member", "to": "approver"}


def test_failed_action_leaves_no_audit_event(client: TestClient, admin: Account) -> None:
    # Demoting the last admin is rejected, so nothing should be recorded.
    client.patch(f"/api/v1/members/{admin.user_id}", json={"role": "member"}, headers=admin.headers)
    assert actions(client, admin) == ["organization.created"]


def test_pagination(client: TestClient, admin: Account) -> None:
    for i in range(3):
        client.post("/api/v1/tasks", json={"title": f"T{i}"}, headers=admin.headers)

    assert len(actions(client, admin, limit=2)) == 2
    assert actions(client, admin, limit=2, offset=3) == ["organization.created"]


def test_audit_log_is_isolated_between_organizations(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    other = make_account("other@globex.example.com", "Globex")
    client.post("/api/v1/tasks", json={"title": "Acme only"}, headers=admin.headers)

    assert actions(client, other) == ["organization.created"]


def test_non_admin_cannot_read_audit_log(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    client.post(
        "/api/v1/members", json={"email": bob.email, "role": "approver"}, headers=admin.headers
    )

    response = client.get(AUDIT_URL, headers=bob.headers_for(admin.org_id))

    assert response.status_code == 403
