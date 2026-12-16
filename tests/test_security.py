"""Security primitives — JWT encode/decode + refresh hashing."""

from __future__ import annotations

import time
import uuid

import pytest

from src.core.exceptions import Unauthorized
from src.core.security import (
    decode_access_token,
    encode_access_token,
    generate_refresh_token,
    hash_refresh_token,
)


def test_jwt_round_trip() -> None:
    user_id = uuid.uuid4()
    org_id = uuid.uuid4()
    region_id = uuid.uuid4()
    token, exp = encode_access_token(
        user_id=user_id,
        org_id=org_id,
        role="sales_rep",
        region_id=region_id,
        is_restricted_partner=False,
    )
    claims = decode_access_token(token)
    assert claims["sub"] == str(user_id)
    assert claims["org"] == str(org_id)
    assert claims["role"] == "sales_rep"
    assert claims["region"] == str(region_id)
    assert claims["rp"] is False
    assert claims["type"] == "access"
    assert exp.timestamp() > time.time()


def test_jwt_rejects_garbage() -> None:
    with pytest.raises(Unauthorized):
        decode_access_token("definitely.not.a.jwt")


def test_refresh_token_hash_is_deterministic() -> None:
    tok = generate_refresh_token()
    assert hash_refresh_token(tok) == hash_refresh_token(tok)
    assert len(hash_refresh_token(tok)) == 64  # SHA-256 hex


def test_refresh_tokens_are_unique() -> None:
    a = generate_refresh_token()
    b = generate_refresh_token()
    assert a != b
