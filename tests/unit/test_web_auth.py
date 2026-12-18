from __future__ import annotations

from pathlib import Path

from emberos.web import auth
from emberos.web.db import Database


def test_password_hash_roundtrip() -> None:
    h = auth.hash_password("correct horse")
    assert h.startswith("scrypt$") or "$" in h
    assert "correct horse" not in h
    assert auth.verify_password("correct horse", h)
    assert not auth.verify_password("correct hors", h)
    assert not auth.verify_password("x", "")
    assert not auth.verify_password("x", "garbage$$$")
    assert auth.hash_password("correct horse") != h  # salted


def test_password_rules() -> None:
    assert auth.password_problem(None) == "password_invalid"
    assert auth.password_problem("short") == "password_too_short"
    assert auth.password_problem("aaaaaaaaaa") == "password_too_simple"
    assert auth.password_problem("x" * 300 + "abcd") == "password_too_long"
    assert auth.password_problem("ember-fire-42") is None


def test_pairing_code() -> None:
    p = auth.PairingCode()
    assert len(p.code) == 6 and p.code.isdigit()
    assert p.display == f"{p.code[:3]} {p.code[3:]}"
    assert p.check(p.display)  # spaces are fine
    first = p.code
    wrong = "000000" if first != "000000" else "111111"
    for _ in range(5):
        assert not p.check(wrong)
    assert p.code != first or not p.check(first)  # regenerated after too many failures
    assert not p.check(None) and not p.check(123456)


def test_rate_limiter_backoff() -> None:
    rl = auth.RateLimiter()
    for i in range(5):
        assert rl.retry_after("a", 100.0 + i) == 0
        rl.failure("a", 100.0 + i)
    wait = rl.retry_after("a", 105.0)
    assert wait > 0
    assert rl.retry_after("b", 105.0) == 0  # per client
    rl.success("a")
    assert rl.retry_after("a", 105.0) == 0


def test_database_sessions_and_audit(tmp_path: Path) -> None:
    db = Database(tmp_path / "web.db")
    assert db.admin_hash() is None
    db.set_admin_hash("h1")
    assert db.admin_hash() == "h1"
    db.create_session("t1", "c1", 10.0, 100.0, "ua")
    db.create_session("t2", "c2", 10.0, 100.0, None)
    assert db.get_session("t1", 50.0)["csrf"] == "c1"
    assert db.get_session("t1", 150.0) is None  # expired
    db.delete_other_sessions("t1")
    assert db.get_session("t2", 50.0) is None
    db.delete_admin()
    assert db.admin_hash() is None and db.get_session("t1", 50.0) is None  # reset logs everyone out
    for i in range(520):
        db.audit("e", str(i))
    log = db.audit_log(1000)
    assert len(log) <= 500 and log[0]["detail"] == "519"
    db.set_setting("k", {"a": 1})
    assert db.get_setting("k", None) == {"a": 1}
