from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

import jwt
import pytest

from app.api.dependencies import get_email_client
from app.config import settings
from app.index import app
from app.schemas.users import UserCreate
from app.utils import security
from app.utils.security import create_access_token, verify_password
from tests.unit.utils.fakes import FakeEmailClient
from tests.unit.utils.user import EMAIL_TEST_USER
from tests.unit.utils.utils import random_email, random_lower_string

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from pytest_mock import MockerFixture

    from app.services.crud import CrudService


def test_get_users_superuser_me(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    r = client.get(f"{settings.API_V1_STR}/users/me", headers=superuser_token_headers)
    current_user = r.json()
    assert current_user
    assert current_user["is_active"] is True
    assert current_user["is_superuser"]
    assert current_user["email"] == settings.FIRST_SUPERUSER


async def test_get_users_normal_user_me(client: TestClient, normal_user_token_headers: dict[str, str]) -> None:
    r = client.get(f"{settings.API_V1_STR}/users/me", headers=normal_user_token_headers)
    current_user = r.json()
    assert current_user
    assert current_user["is_active"] is True
    assert current_user["is_superuser"] is False
    assert current_user["email"] == EMAIL_TEST_USER


def test_get_users_me_with_unknown_user_returns_401(
    client: TestClient, caplog: pytest.LogCaptureFixture, mocker: MockerFixture
) -> None:
    mocker.patch.object(logging.getLogger("app"), "propagate", True)
    token = create_access_token(uuid.uuid4(), expires_delta=timedelta(minutes=5))
    r = client.get(f"{settings.API_V1_STR}/users/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"
    records = [record for record in caplog.records if record.name == "app.api.dependencies"]
    assert {record.levelno for record in records} == {logging.WARNING}
    assert all(record.getMessage().startswith("User not found for id:") for record in records)


@pytest.mark.parametrize(
    ("token_kind", "expected_log"),
    [
        ("malformed", "Token decode error: DecodeError"),
        ("signature_mismatch", "Token decode error: InvalidSignatureError"),
        ("expired", "Token decode error: ExpiredSignatureError"),
        ("missing_subject", "Token has no sub claim"),
        ("invalid_subject", "Token decode error: ValidationError"),
    ],
)
def test_get_users_me_with_invalid_token_returns_401(
    client: TestClient,
    token_kind: str,
    expected_log: str,
    caplog: pytest.LogCaptureFixture,
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(logging.getLogger("app"), "propagate", True)
    if token_kind == "signature_mismatch":
        token = jwt.encode(
            {"sub": str(uuid.uuid4())}, "unrelated-signing-key-only-for-testing", algorithm=security.ALGORITHM
        )
    elif token_kind == "expired":
        token = create_access_token(uuid.uuid4(), expires_delta=timedelta(minutes=-5))
    elif token_kind in {"missing_subject", "invalid_subject"}:
        payload = {} if token_kind == "missing_subject" else {"sub": "not-a-uuid"}
        token = jwt.encode(payload, settings.SECRET_KEY, algorithm=security.ALGORITHM)
    else:
        token = "invalid_token"
    response = client.get(f"{settings.API_V1_STR}/users/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Could not validate credentials"}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    records = [record for record in caplog.records if record.name == "app.api.dependencies"]
    assert {record.levelno for record in records} == {logging.WARNING}
    assert {record.getMessage() for record in records} == {expected_log}


async def test_create_user_new_email(
    client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService, mocker: MockerFixture
) -> None:
    app.dependency_overrides[get_email_client] = FakeEmailClient
    mocker.patch.object(settings, "SMTP_HOST", "smtp.example.com")
    mocker.patch.object(settings, "SMTP_USER", "admin@example.com")
    username = random_email()
    password = random_lower_string()
    data = {"email": username, "password": password}
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=superuser_token_headers,
        json=data,
    )
    assert 200 <= r.status_code < 300
    created_user = r.json()
    user = await crud.get_user_by_email(email=username)
    assert user
    assert user.email == created_user["email"]


async def test_create_user_existing_username(
    client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    await crud.create_user(user_create=user_in)
    data = {"email": username, "password": password}
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=superuser_token_headers,
        json=data,
    )
    created_user = r.json()
    assert r.status_code == 400
    assert "_id" not in created_user


async def test_create_user_by_normal_user(client: TestClient, normal_user_token_headers: dict[str, str]) -> None:
    username = random_email()
    password = random_lower_string()
    data = {"email": username, "password": password}
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=normal_user_token_headers,
        json=data,
    )
    assert r.status_code == 403


async def test_retrieve_users(client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    await crud.create_user(user_create=user_in)

    username2 = random_email()
    password2 = random_lower_string()
    user_in2 = UserCreate(email=username2, password=password2)
    await crud.create_user(user_create=user_in2)

    r = client.get(f"{settings.API_V1_STR}/users/", headers=superuser_token_headers)
    all_users = r.json()

    assert len(all_users["data"]) > 1
    assert "count" in all_users
    for item in all_users["data"]:
        assert "email" in item


async def test_update_user_me(client: TestClient, normal_user_token_headers: dict[str, str], crud: CrudService) -> None:
    display_name = "Updated Name"
    email = random_email()
    data = {"display_name": display_name, "email": email}
    r = client.patch(
        f"{settings.API_V1_STR}/users/me",
        headers=normal_user_token_headers,
        json=data,
    )
    assert r.status_code == 200
    updated_user = r.json()
    assert updated_user["email"] == email
    assert updated_user["display_name"] == display_name

    user_db = await crud.user_store.get_by_email(email=email)
    assert user_db
    assert user_db.email == email
    assert user_db.display_name == display_name


async def test_update_password_me(
    client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService
) -> None:
    new_password = random_lower_string()
    data = {
        "current_password": settings.FIRST_SUPERUSER_PASSWORD,
        "new_password": new_password,
    }
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 204

    user_db = await crud.user_store.get_by_email(email=settings.FIRST_SUPERUSER)
    assert user_db
    assert user_db.email == settings.FIRST_SUPERUSER
    verified, _ = verify_password(new_password, user_db.hashed_password)
    assert verified

    # Revert to the old password to keep consistency in test
    old_data = {
        "current_password": new_password,
        "new_password": settings.FIRST_SUPERUSER_PASSWORD,
    }
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=superuser_token_headers,
        json=old_data,
    )
    await crud.user_store.refresh(user_db)

    assert r.status_code == 204
    verified, _ = verify_password(settings.FIRST_SUPERUSER_PASSWORD, user_db.hashed_password)
    assert verified


def test_update_password_me_incorrect_password(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    new_password = random_lower_string()
    data = {"current_password": new_password, "new_password": new_password}
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 400
    updated_user = r.json()
    assert updated_user["detail"] == "Incorrect password"


async def test_update_user_me_email_exists(
    client: TestClient, normal_user_token_headers: dict[str, str], crud: CrudService
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = await crud.create_user(user_create=user_in)

    data = {"email": user.email}
    r = client.patch(
        f"{settings.API_V1_STR}/users/me",
        headers=normal_user_token_headers,
        json=data,
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "User with this email already exists"


def test_update_password_me_same_password_error(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    data = {
        "current_password": settings.FIRST_SUPERUSER_PASSWORD,
        "new_password": settings.FIRST_SUPERUSER_PASSWORD,
    }
    r = client.patch(
        f"{settings.API_V1_STR}/users/me/password",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 400
    updated_user = r.json()
    assert updated_user["detail"] == "New password cannot be the same as the current one"


async def test_register_user(client: TestClient, crud: CrudService) -> None:
    username = random_email()
    password = random_lower_string()
    display_name = random_lower_string()
    data = {"email": username, "password": password, "display_name": display_name}
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json=data,
    )
    assert r.status_code == 200
    created_user = r.json()
    assert created_user["email"] == username
    assert created_user["display_name"] == display_name

    user_db = await crud.user_store.get_by_email(email=username)
    assert user_db
    assert user_db.email == username
    assert user_db.display_name == display_name
    verified, _ = verify_password(password, user_db.hashed_password)
    assert verified


def test_register_user_signups_disabled(client: TestClient, mocker: MockerFixture) -> None:
    mocker.patch.object(settings, "SIGNUPS_ENABLED", False)
    data = {"email": random_email(), "password": random_lower_string(), "display_name": random_lower_string()}
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json=data,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Sign-ups are disabled"


def test_register_user_already_exists_error(client: TestClient) -> None:
    password = random_lower_string()
    display_name = random_lower_string()
    data = {
        "email": settings.FIRST_SUPERUSER,
        "password": password,
        "display_name": display_name,
    }
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json=data,
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "The user with this email already exists in the system"


async def test_update_user(client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = await crud.create_user(user_create=user_in)

    data = {"display_name": "Updated_display_name"}
    r = client.patch(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 200
    updated_user = r.json()

    assert updated_user["display_name"] == "Updated_display_name"

    user_db = await crud.user_store.get_by_email(email=username)
    assert user_db
    assert user_db.display_name == "Updated_display_name"


def test_update_user_not_exists(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    data = {"display_name": "Updated_display_name"}
    r = client.patch(
        f"{settings.API_V1_STR}/users/{uuid.uuid4()}",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "User not found"


async def test_update_user_email_exists(
    client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = await crud.create_user(user_create=user_in)

    username2 = random_email()
    password2 = random_lower_string()
    user_in2 = UserCreate(email=username2, password=password2)
    user2 = await crud.create_user(user_create=user_in2)

    data = {"email": user2.email}
    r = client.patch(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=superuser_token_headers,
        json=data,
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "User with this email already exists"


async def test_delete_user_me(client: TestClient, crud: CrudService) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = await crud.create_user(user_create=user_in)
    user_id = user.id

    login_data = {
        "username": username,
        "password": password,
    }
    r = client.post(f"{settings.API_V1_STR}/login/access-token", data=login_data)
    tokens = r.json()
    a_token = tokens["access_token"]
    headers = {"Authorization": f"Bearer {a_token}"}

    r = client.delete(
        f"{settings.API_V1_STR}/users/me",
        headers=headers,
    )
    assert r.status_code == 204
    user_db = await crud.user_store.find(user_id)
    assert user_db is None


def test_delete_user_me_as_superuser(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    r = client.delete(
        f"{settings.API_V1_STR}/users/me",
        headers=superuser_token_headers,
    )
    assert r.status_code == 403
    response = r.json()
    assert response["detail"] == "Super users are not allowed to delete themselves"


async def test_delete_user_super_user(
    client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = await crud.create_user(user_create=user_in)
    user_id = user.id
    r = client.delete(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 204
    user_db = await crud.user_store.find(user_id)
    assert user_db is None


def test_delete_user_not_found(client: TestClient, superuser_token_headers: dict[str, str]) -> None:
    r = client.delete(
        f"{settings.API_V1_STR}/users/{uuid.uuid4()}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "User not found"


async def test_delete_user_current_super_user_error(
    client: TestClient, superuser_token_headers: dict[str, str], crud: CrudService
) -> None:
    super_user = await crud.get_user_by_email(email=settings.FIRST_SUPERUSER)
    assert super_user
    user_id = super_user.id

    r = client.delete(
        f"{settings.API_V1_STR}/users/{user_id}",
        headers=superuser_token_headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Super users are not allowed to delete themselves"


async def test_delete_user_without_privileges(
    client: TestClient, normal_user_token_headers: dict[str, str], crud: CrudService
) -> None:
    username = random_email()
    password = random_lower_string()
    user_in = UserCreate(email=username, password=password)
    user = await crud.create_user(user_create=user_in)

    r = client.delete(
        f"{settings.API_V1_STR}/users/{user.id}",
        headers=normal_user_token_headers,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "The user doesn't have enough privileges"
