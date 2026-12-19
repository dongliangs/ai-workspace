from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.security import HTTPAuthorizationCredentials

import api.auth as auth_api
import core.security as security
from schemas.auth import LoginRequest


class _ScalarResult:
    def __init__(self, user):
        self._user = user

    def scalar_one_or_none(self):
        return self._user


class _FakeDb:
    def __init__(self, user):
        self._user = user

    async def execute(self, _statement):
        return _ScalarResult(self._user)


def _make_user():
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=7,
        email="user@example.com",
        nickname="tester",
        password_hash="hashed-password",
        is_active=True,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_login_returns_access_token(monkeypatch):
    user = _make_user()

    monkeypatch.setattr(auth_api, "decrypt_password", lambda _value: "password")
    monkeypatch.setattr(auth_api, "verify_password", lambda _raw, _hashed: True)
    monkeypatch.setattr(
        auth_api,
        "create_access_token",
        lambda user_id: f"token-{user_id}",
    )

    result = await auth_api.login(
        LoginRequest(
            email=user.email,
            password="encrypted-password",
        ),
        db=_FakeDb(user),
    )

    assert result.data.access_token == f"token-{user.id}"
    assert result.data.user.id == user.id


@pytest.mark.asyncio
async def test_get_current_user_accepts_bearer_token():
    token = security.create_access_token(user_id=7)
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials=token,
    )

    user = await security.get_current_user(
        credentials=credentials,
        db=_FakeDb(_make_user()),
    )

    assert user.id == 7
