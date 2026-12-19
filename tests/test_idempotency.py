from datetime import datetime, timedelta, timezone

import pytest

from contracts.common import ErrorCode
from contracts.idempotency import IdempotencyError, IdempotencyStore

KEY = "rec-CLM-2024-1873-0193f1c2a7b84e2a"
BODY = {"claim_id": "CLM-2024-1873", "outcome": "FLAG"}


def _counter():
    calls = {"n": 0}

    def handler():
        calls["n"] += 1
        return {"recommendation_id": f"r{calls['n']}"}

    return calls, handler


def test_replay_same_body_returns_stored_response_without_side_effect():
    s, (calls, h) = IdempotencyStore(), _counter()
    r1, rep1 = s.execute(user_id="carol", operation="submit_recommendation", key=KEY, body=BODY, handler=h)
    r2, rep2 = s.execute(user_id="carol", operation="submit_recommendation", key=KEY, body=dict(reversed(BODY.items())), handler=h)
    assert (r1, rep1) == ({"recommendation_id": "r1"}, False)
    assert (r2, rep2) == ({"recommendation_id": "r1"}, True)
    assert calls["n"] == 1


def test_same_key_different_body_conflicts():
    s, (_, h) = IdempotencyStore(), _counter()
    s.execute(user_id="carol", operation="submit_recommendation", key=KEY, body=BODY, handler=h)
    with pytest.raises(IdempotencyError) as e:
        s.execute(user_id="carol", operation="submit_recommendation", key=KEY, body={**BODY, "outcome": "APPROVE"}, handler=h)
    assert e.value.code is ErrorCode.IDEMPOTENCY_CONFLICT


def test_missing_key_rejected():
    with pytest.raises(IdempotencyError) as e:
        IdempotencyStore().execute(user_id="carol", operation="x", key=None, body=BODY, handler=lambda: {})
    assert e.value.code is ErrorCode.VALIDATION


def test_keys_scoped_per_user():
    s, (calls, h) = IdempotencyStore(), _counter()
    s.execute(user_id="carol", operation="op", key=KEY, body=BODY, handler=h)
    s.execute(user_id="bob", operation="op", key=KEY, body=BODY, handler=h)
    assert calls["n"] == 2


def test_failed_handler_is_not_stored_so_retry_reexecutes():
    s = IdempotencyStore()

    def boom():
        raise RuntimeError("upstream 503")

    with pytest.raises(RuntimeError):
        s.execute(user_id="carol", operation="op", key=KEY, body=BODY, handler=boom)
    r, replayed = s.execute(user_id="carol", operation="op", key=KEY, body=BODY, handler=lambda: {"ok": 1})
    assert r == {"ok": 1} and replayed is False


def test_entry_expires_after_ttl():
    s, (calls, h) = IdempotencyStore(), _counter()
    t0 = datetime(2024, 2, 1, tzinfo=timezone.utc)
    s.execute(user_id="carol", operation="op", key=KEY, body=BODY, handler=h, now=t0)
    s.execute(user_id="carol", operation="op", key=KEY, body=BODY, handler=h, now=t0 + timedelta(days=31))
    assert calls["n"] == 2
