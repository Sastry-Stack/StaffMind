"""Two tabs refreshing at once is not token theft.

Reported twice as "intermittent logout". Rotation deleted both refresh keys and
read a short delete as reuse:

    deleted = await redis.delete(pair_key, index_key)
    if deleted < 2:
        await _revoke_all_sessions(user_id)   # every session, every device
        raise Unauthorized(...)

The client single-flights refresh per TAB (`refreshPromise` is module state),
so two open tabs share one cookie and hit the same 15-minute expiry together:

  A: get(index) -> user      B: get(index) -> user
  A: delete -> 2  (rotates)
  B: delete -> 0  -> deleted < 2 -> revoke EVERY session -> 401

The other interleaving (B's GET after A's DELETE) gives B index=None and a
plain 401. Either way the tab that arrived second is thrown out; in the first
one, so is every other tab and device.

The branch was also almost unreachable by real theft: replaying a rotated token
later finds both keys gone, which is index=None -> "unknown" 401, revoking
nothing. So revoke-all fired mostly on false positives.

Fix: a short grace window (OAuth 2.0 Security BCP §4.13.2). A hash rotated
within REFRESH_GRACE_TTL_SECONDS is a concurrent sibling and gets its own pair.
Outside it, nothing changed.

These run against the REAL Redis — the bug lives in the semantics of a
multi-key DELETE returning a count, which a fake would only imitate.
"""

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


# ── the reported bug ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_two_tabs_refreshing_at_once_both_survive(session, user):
    """The exact race. Both callers present the same cookie simultaneously;
    both must come away with a working session."""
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
    # Two DIFFERENT tokens — each tab holds its own, individually revocable.
    assert a[1] != b[1]


@pytest.mark.asyncio
async def test_a_concurrent_refresh_does_not_revoke_other_devices(session, user):
    """The blast radius. A phone and a laptop are separate sessions; a race in
    the browser must not sign the phone out."""
    _a1, laptop = await A.issue_tokens(user)
    _a2, phone = await A.issue_tokens(user)

    await asyncio.gather(
        A.refresh_tokens(session, laptop),
        A.refresh_tokens(session, laptop),
        return_exceptions=True,
    )
    # The phone's token was never presented and must still work.
    access, _new, uid = await A.refresh_tokens(session, phone)
    assert access and uid == user.id


@pytest.mark.asyncio
async def test_the_losing_tab_gets_a_usable_token(session, user):
    """Not just "no exception" — the second caller's token must actually
    refresh again afterwards, or we only moved the logout one step later."""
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
    """The OTHER interleaving. `asyncio.gather` above happens to land both GETs
    before either DELETE, exercising only the short-delete branch. Here the
    sibling arrives strictly AFTER rotation finished: the index is gone and the
    grace marker is the only thing that can tell it from a replay. Without this
    the losing tab still 401s and the bug is only half fixed."""
    _access, refresh = await A.issue_tokens(user)
    await A.refresh_tokens(session, refresh)          # sibling A completes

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


# ── what must NOT change ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_unknown_token_is_still_refused(session, user):
    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, 'not-a-token-we-ever-issued')


@pytest.mark.asyncio
async def test_a_replay_after_the_grace_window_is_still_refused(session, user):
    """Sequential reuse outside the window: the old token must not work. The
    grace marker is dropped here rather than sleeping 15s in a test."""
    _access, refresh = await A.issue_tokens(user)
    await A.refresh_tokens(session, refresh)          # rotate

    r = await _redis()
    try:
        await r.delete(A._refresh_grace_key(A.hash_refresh_token(refresh)))
    finally:
        await r.aclose()

    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, refresh)


@pytest.mark.asyncio
async def test_an_ambiguous_short_delete_still_revokes_everything(session, user):
    """The security control survives. Index present, pair gone, and NO grace
    marker — genuinely ambiguous, so the hammer still falls."""
    _access, refresh = await A.issue_tokens(user)
    _a2, other_session_token = await A.issue_tokens(user)   # a second device
    h = A.hash_refresh_token(refresh)
    r = await _redis()
    try:
        await r.delete(A._refresh_key(user.id, h))     # pair gone
        await r.delete(A._refresh_grace_key(h))        # no sibling explanation
    finally:
        await r.aclose()

    with pytest.raises(Unauthorized):
        await A.refresh_tokens(session, refresh)

    # ...and it must actually REVOKE, not merely refuse. Asserting only the
    # exception let a mutant that deleted `_revoke_all_sessions` pass: the
    # security control would have been gone with the tests still green.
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
    """A dial someone could quietly turn into "an hour" and call it fixed."""
    assert 5 <= A.REFRESH_GRACE_TTL_SECONDS <= 30

    _access, refresh = await A.issue_tokens(user)
    await A.refresh_tokens(session, refresh)
    r = await _redis()
    try:
        ttl = await r.ttl(A._refresh_grace_key(A.hash_refresh_token(refresh)))
    finally:
        await r.aclose()
    assert 0 < ttl <= A.REFRESH_GRACE_TTL_SECONDS
