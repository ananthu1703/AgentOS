from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient

from tests.helpers import PASSWORD, Account, login

REGISTER_URL = "/api/v1/auth/register"
TOKEN_URL = "/api/v1/auth/token"
ME_URL = "/api/v1/users/me"


def register_payload(**overrides: str) -> dict[str, str]:
    return {
        "email": "new@acme.example.com",
        "password": PASSWORD,
        "full_name": "New User",
        "organization_name": "NewCo",
        **overrides,
    }


# Registration


def test_register_returns_user_without_password(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=register_payload(email="Mixed@Acme.example.com"))

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "mixed@acme.example.com"  # normalized
    assert body["is_active"] is True
    assert "password" not in body and "hashed_password" not in body


def test_register_duplicate_email_returns_409(client: TestClient) -> None:
    client.post(REGISTER_URL, json=register_payload())
    response = client.post(REGISTER_URL, json=register_payload(email="NEW@acme.example.com"))
    assert response.status_code == 409


def test_register_short_password_returns_422(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=register_payload(password="short"))
    assert response.status_code == 422


def test_register_invalid_email_returns_422(client: TestClient) -> None:
    response = client.post(REGISTER_URL, json=register_payload(email="not-an-email"))
    assert response.status_code == 422


# Login


def test_login_returns_bearer_token(client: TestClient, admin: Account) -> None:
    response = client.post(TOKEN_URL, data={"username": admin.email, "password": PASSWORD})
    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"


def test_login_is_case_insensitive_on_email(client: TestClient, admin: Account) -> None:
    assert login(client, admin.email.upper())


def test_login_wrong_password_returns_401(client: TestClient, admin: Account) -> None:
    response = client.post(TOKEN_URL, data={"username": admin.email, "password": "wrong-pass"})
    assert response.status_code == 401


def test_login_unknown_email_returns_401(client: TestClient) -> None:
    response = client.post(TOKEN_URL, data={"username": "ghost@x.example.com", "password": PASSWORD})
    assert response.status_code == 401


# Current user


def test_me_lists_organizations_with_role(client: TestClient, admin: Account) -> None:
    response = client.get(ME_URL, headers={"Authorization": f"Bearer {admin.token}"})

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == admin.email
    assert body["organizations"] == [
        {"organization_id": admin.org_id, "organization_name": "Acme", "role": "admin"}
    ]


def test_me_without_token_returns_401(client: TestClient) -> None:
    assert client.get(ME_URL).status_code == 401


def test_me_with_invalid_token_returns_401(client: TestClient) -> None:
    response = client.get(ME_URL, headers={"Authorization": "Bearer garbage"})
    assert response.status_code == 401


def test_me_with_expired_token_returns_401(client: TestClient, admin: Account) -> None:
    expired = jwt.encode(
        {"sub": admin.user_id, "exp": datetime.now(UTC) - timedelta(minutes=1)},
        "test-secret-key-not-for-production-use-0123456789",
        algorithm="HS256",
    )
    response = client.get(ME_URL, headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401


def test_me_with_token_signed_by_other_key_returns_401(
    client: TestClient, admin: Account
) -> None:
    forged = jwt.encode(
        {"sub": admin.user_id, "exp": datetime.now(UTC) + timedelta(minutes=5)},
        "attacker-key-that-is-long-enough-for-hs256-0123456789",
        algorithm="HS256",
    )
    response = client.get(ME_URL, headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401
