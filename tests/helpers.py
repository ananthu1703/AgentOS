"""Shared test helpers (fixtures live in conftest.py)."""

from dataclasses import dataclass

from fastapi.testclient import TestClient


@dataclass
class Account:
    """A registered user, logged in, acting in the organization they created."""

    user_id: str
    email: str
    org_id: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "X-Organization-ID": self.org_id}

    def headers_for(self, org_id: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "X-Organization-ID": org_id}


PASSWORD = "correct-horse-battery"


def login(client: TestClient, email: str, password: str = PASSWORD) -> str:
    response = client.post("/api/v1/auth/token", data={"username": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]
