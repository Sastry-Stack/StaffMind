
from __future__ import annotations

import asyncio
import uuid

import pytest

from src.core.exceptions import Unauthorized
from src.services import auth_service as A

pytestmark = pytest.mark.integration


async def _redis():
    return await A._redis()


@pytest.fixture
async def user(session, seeded_world):
    return seeded_world.user_exec_a


@pytest.mark.asyncio
async def test_two_tabs_refreshing_at_once_both_survive(session, user):
    _access, refresh = await A.issue_tokens(user)

    a, b = await asyncio.gather(
        A.refresh_tokens(session, refresh),
        A.refresh_tokens(session, refresh),
        return_exceptions=True,
    )
    for who, res in (('first', a), ('second', b)):
        assert not isinstance(res, Exception), (
            f"{who} concurrent refresh was rejected: {res!r}"
        )
    assert a[1] != b[1]


@pytest.mark.asyncio
async def test_a_concurrent_refresh_does_not_revoke_other_devices(session, user):
    _a1, laptop = await A.issue_tokens(user)
    _a2, phone = await A.issue_tokens(user)

    await asyncio.gather(
        A.refresh_tokens(session, laptop),
        A.refresh_tokens(session, laptop),
        return_exceptions=True,
    )
    access, _new, uid = await A.refresh_tokens(session, phone)
    assert access and uid == user.id


@pytest.mark.asyncio
async def test_the_losing_tab_gets_a_usable_token(session, user):
    _access, refresh = await A.issue_tokens(user)
    a, b = await asyncio.gather(
        A.refresh_tokens(session, refresh),
        A.refresh_tokens(session, refresh),
    )
    for tok in (a[1], b[1]):
        again = await A.refresh_tokens(session, tok)
        assert again[0]


@pytest.mark.asyncio
async def test_the_slower_sibling_arriving_after_rotation_still_works(session, user):
    _access, refresh = await A.issue_tokens(user)
    await A.refresh_tokens(session, refresh)

    r = await _redis()
    try:
        h = A.hash_refresh_token(refresh)
        assert await r.get(A._refresh_index_key(h)) is None, 'index should be consumed'
        assert await r.get(A._refresh_grace_key(h)) is not None, 'grace should be set'
    finally:
        await r.aclose()

    access, new_refresh, uid = await A.refresh_tokens(session, refresh)
    assert access and uid == user.id
    assert (await A.refresh_tokens(session, new_refresh))[0]


@pytest.mark.asyncio
async def test_an_unknown_token_is_still_refused(session, user):
    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, 'not-a-token-we-ever-issued')


@pytest.mark.asyncio
async def test_a_replay_after_the_grace_window_is_still_refused(session, user):
    _access, refresh = await A.issue_tokens(user)
    await A.refresh_tokens(session, refresh)

    r = await _redis()
    try:
        await r.delete(A._refresh_grace_key(A.hash_refresh_token(refresh)))
    finally:
        await r.aclose()

    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, refresh)


@pytest.mark.asyncio
async def test_an_ambiguous_short_delete_still_revokes_everything(session, user):
    _access, refresh = await A.issue_tokens(user)
    _a2, other_session_token = await A.issue_tokens(user)
    h = A.hash_refresh_token(refresh)
    r = await _redis()
    try:
        await r.delete(A._refresh_key(user.id, h))
        await r.delete(A._refresh_grace_key(h))
    finally:
        await r.aclose()

    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, refresh)

    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, other_session_token)


@pytest.mark.asyncio
async def test_logout_still_ends_the_session(session, user):
    _access, refresh = await A.issue_tokens(user)
    await A.revoke_refresh_token(user.id, refresh)
    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, refresh)


@pytest.mark.asyncio
async def test_the_grace_window_is_short(session, user):
    assert 5 <= A.REFRESH_GRACE_TTL_SECONDS <= 30

    _access, refresh = await A.issue_tokens(user)
    await A.refresh_tokens(session, refresh)
    r = await _redis()
    try:
        ttl = await r.ttl(A._refresh_grace_key(A.hash_refresh_token(refresh)))
    finally:
        await r.aclose()
    assert 0 < ttl <= A.REFRESH_GRACE_TTL_SECONDS
