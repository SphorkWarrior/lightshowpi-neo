"""Tests for JWT session validation and /api/auth/me endpoint."""

import asyncio
from datetime import timedelta

import pytest
from fastapi import HTTPException

from api.core.auth import AuthManager
from api.main import get_authenticated_user


class TestSessionVerification:
    """Verify valid, expired, and invalid JWT session tokens."""

    def test_get_authenticated_user_returns_user_info(self):
        result = asyncio.run(
            get_authenticated_user(current_user={"username": "admin", "id": 1})
        )
        assert result == {
            "authenticated": True,
            "username": "admin",
            "user_id": 1,
        }

    def test_valid_token_decodes_cleanly(self):
        token = AuthManager.create_access_token({"sub": "admin", "user_id": 1})
        payload = AuthManager.decode_token(token)
        assert payload["sub"] == "admin"
        assert payload["user_id"] == 1

    def test_expired_token_raises_401(self):
        token = AuthManager.create_access_token(
            {"sub": "admin", "user_id": 1},
            expires_delta=timedelta(seconds=-5),
        )
        with pytest.raises(HTTPException) as exc_info:
            AuthManager.decode_token(token)
        assert exc_info.value.status_code == 401

    def test_invalid_token_raises_401(self):
        with pytest.raises(HTTPException) as exc_info:
            AuthManager.decode_token("not.a.valid.jwt.token")
        assert exc_info.value.status_code == 401
