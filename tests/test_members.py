from collections.abc import Callable
from uuid import uuid4

from fastapi.testclient import TestClient

from tests.helpers import Account

MEMBERS_URL = "/api/v1/members"


def add_member(client: TestClient, admin: Account, email: str, role: str = "member") -> None:
    response = client.post(
        MEMBERS_URL, json={"email": email, "role": role}, headers=admin.headers
    )
    assert response.status_code == 201, response.text


def test_list_members_includes_creator_as_admin(client: TestClient, admin: Account) -> None:
    response = client.get(MEMBERS_URL, headers=admin.headers)

    assert response.status_code == 200
    [member] = response.json()
    assert member["email"] == admin.email
    assert member["role"] == "admin"


def test_admin_adds_existing_user(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")

    response = client.post(
        MEMBERS_URL, json={"email": "BOB@other.example.com", "role": "approver"}, headers=admin.headers
    )

    assert response.status_code == 201
    assert response.json()["role"] == "approver"
    # Bob can now act inside Acme.
    assert client.get(MEMBERS_URL, headers=bob.headers_for(admin.org_id)).status_code == 200


def test_add_unknown_user_returns_404(client: TestClient, admin: Account) -> None:
    response = client.post(MEMBERS_URL, json={"email": "nobody@x.example.com"}, headers=admin.headers)
    assert response.status_code == 404


def test_add_existing_member_returns_409(client: TestClient, admin: Account) -> None:
    response = client.post(MEMBERS_URL, json={"email": admin.email}, headers=admin.headers)
    assert response.status_code == 409


def test_non_admin_cannot_add_members(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    make_account("carol@other.example.com", "Carol's Org")
    add_member(client, admin, bob.email, role="approver")

    response = client.post(
        MEMBERS_URL, json={"email": "carol@other.example.com"}, headers=bob.headers_for(admin.org_id)
    )

    assert response.status_code == 403


def test_admin_changes_member_role(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    add_member(client, admin, bob.email)

    response = client.patch(
        f"{MEMBERS_URL}/{bob.user_id}", json={"role": "admin"}, headers=admin.headers
    )

    assert response.status_code == 200
    assert response.json()["role"] == "admin"


def test_cannot_demote_last_admin(client: TestClient, admin: Account) -> None:
    response = client.patch(
        f"{MEMBERS_URL}/{admin.user_id}", json={"role": "member"}, headers=admin.headers
    )
    assert response.status_code == 409


def test_can_demote_admin_when_another_admin_exists(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    add_member(client, admin, bob.email, role="admin")

    response = client.patch(
        f"{MEMBERS_URL}/{admin.user_id}", json={"role": "member"}, headers=admin.headers
    )

    assert response.status_code == 200


def test_change_role_of_non_member_returns_404(client: TestClient, admin: Account) -> None:
    response = client.patch(
        f"{MEMBERS_URL}/{uuid4()}", json={"role": "admin"}, headers=admin.headers
    )
    assert response.status_code == 404


# Organization access control (applies to every org-scoped endpoint)


def test_outsider_gets_403_for_other_org(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    outsider = make_account("eve@evil.example.com", "Evil Corp")
    response = client.get(MEMBERS_URL, headers=outsider.headers_for(admin.org_id))
    assert response.status_code == 403


def test_missing_organization_header_returns_422(client: TestClient, admin: Account) -> None:
    response = client.get(MEMBERS_URL, headers={"Authorization": f"Bearer {admin.token}"})
    assert response.status_code == 422
