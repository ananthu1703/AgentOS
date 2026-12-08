from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from tests.helpers import Account

TASKS_URL = "/api/v1/tasks"


def create(client: TestClient, account: Account, **fields: str) -> dict[str, Any]:
    response = client.post(TASKS_URL, json={"title": "Task", **fields}, headers=account.headers)
    assert response.status_code == 201, response.text
    return response.json()


# POST /api/v1/tasks


def test_create_task_returns_201_with_defaults(client: TestClient, admin: Account) -> None:
    response = client.post(TASKS_URL, json={"title": "Write docs"}, headers=admin.headers)

    assert response.status_code == 201
    body = response.json()
    UUID(body["id"])
    assert body["title"] == "Write docs"
    assert body["description"] is None
    assert body["status"] == "pending"
    assert body["organization_id"] == admin.org_id
    assert body["created_by_id"] == admin.user_id


def test_create_task_with_all_fields(client: TestClient, admin: Account) -> None:
    payload = {"title": "Deploy", "description": "Ship v1", "status": "in_progress"}
    body = create(client, admin, **payload)
    assert {k: body[k] for k in payload} == payload


def test_create_task_strips_whitespace(client: TestClient, admin: Account) -> None:
    assert create(client, admin, title="  Padded  ")["title"] == "Padded"


def test_create_task_validation_errors_return_422(client: TestClient, admin: Account) -> None:
    for payload in (
        {"description": "no title"},
        {"title": "   "},
        {"title": "x", "status": "done"},
        {"title": "x", "id": str(uuid4())},
        {"title": "x", "organization_id": str(uuid4())},
    ):
        response = client.post(TASKS_URL, json=payload, headers=admin.headers)
        assert response.status_code == 422, payload


def test_create_task_requires_authentication(client: TestClient) -> None:
    response = client.post(TASKS_URL, json={"title": "x"})
    assert response.status_code == 401


# GET /api/v1/tasks


def test_list_tasks_empty(client: TestClient, admin: Account) -> None:
    response = client.get(TASKS_URL, headers=admin.headers)
    assert response.status_code == 200
    assert response.json() == []


def test_list_tasks_returns_created_tasks_in_order(client: TestClient, admin: Account) -> None:
    first = create(client, admin, title="A")
    second = create(client, admin, title="B")

    response = client.get(TASKS_URL, headers=admin.headers)

    assert response.json() == [first, second]


def test_list_tasks_filters_by_status(client: TestClient, admin: Account) -> None:
    create(client, admin, title="A", status="pending")
    done = create(client, admin, title="B", status="completed")

    response = client.get(TASKS_URL, params={"status": "completed"}, headers=admin.headers)

    assert response.json() == [done]


def test_list_tasks_invalid_status_filter_returns_422(client: TestClient, admin: Account) -> None:
    response = client.get(TASKS_URL, params={"status": "bogus"}, headers=admin.headers)
    assert response.status_code == 422


# GET /api/v1/tasks/{task_id}


def test_get_task(client: TestClient, admin: Account) -> None:
    task = create(client, admin, title="Find me")
    response = client.get(f"{TASKS_URL}/{task['id']}", headers=admin.headers)
    assert response.status_code == 200
    assert response.json() == task


def test_get_task_not_found_returns_404(client: TestClient, admin: Account) -> None:
    missing_id = uuid4()
    response = client.get(f"{TASKS_URL}/{missing_id}", headers=admin.headers)
    assert response.status_code == 404
    assert response.json() == {"detail": f"Task {missing_id} not found"}


def test_get_task_invalid_id_returns_422(client: TestClient, admin: Account) -> None:
    response = client.get(f"{TASKS_URL}/not-a-uuid", headers=admin.headers)
    assert response.status_code == 422


# Multi-tenancy


def test_tasks_are_isolated_between_organizations(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    other = make_account("other@globex.example.com", "Globex")
    acme_task = create(client, admin, title="Acme secret")
    globex_task = create(client, other, title="Globex secret")

    acme_list = client.get(TASKS_URL, headers=admin.headers).json()
    globex_list = client.get(TASKS_URL, headers=other.headers).json()
    cross_get = client.get(f"{TASKS_URL}/{acme_task['id']}", headers=other.headers)

    assert acme_list == [acme_task]
    assert globex_list == [globex_task]
    assert cross_get.status_code == 404  # looks like it doesn't exist


def test_member_of_two_orgs_sees_tasks_of_selected_org(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    client.post("/api/v1/members", json={"email": bob.email}, headers=admin.headers)
    acme_task = create(client, admin, title="Acme task")
    bob_task = create(client, bob, title="Bob task")

    in_acme = client.get(TASKS_URL, headers=bob.headers_for(admin.org_id)).json()
    in_own = client.get(TASKS_URL, headers=bob.headers).json()

    assert in_acme == [acme_task]
    assert in_own == [bob_task]
