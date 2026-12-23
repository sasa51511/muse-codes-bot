#!/usr/bin/env python3
"""Logic tests for bot.py that never touch Telegram."""
import bot


def fresh():
    return bot.new_state()


def user(state, uid, name):
    return state["users"].setdefault(
        uid, {"code": None, "got": None, "joined": 0, "name": name, "uname": None}
    )


def register_and_serve(state, uid, code, name="x"):
    user(state, uid, name)
    assert bot.register(state, uid, code) == "ok", code
    return bot.serve(state)


def test_normalize():
    assert bot.normalize_code(" abc123 ") == "ABC123"
    assert bot.normalize_code("abc12") is None
    assert bot.normalize_code("abc 123") == "ABC123"
    assert bot.normalize_code("") is None
    assert bot.normalize_code("ABC-123") is None


def test_first_user_waits():
    s = fresh()
    made = register_and_serve(s, "1", "AAA111")
    assert made == []
    assert bot.waiting_users(s) == ["1"]


def test_second_user_swaps():
    s = fresh()
    register_and_serve(s, "1", "AAA111")
    made = register_and_serve(s, "2", "BBB222")
    got = {uid: code for uid, code, _ in made}
    assert got == {"1": "BBB222", "2": "AAA111"}, got
    assert s["codes"]["AAA111"]["to"] == "2"
    assert s["codes"]["BBB222"]["to"] == "1"
    assert bot.waiting_users(s) == []


def test_third_user_waits_then_fourth_swaps():
    s = fresh()
    register_and_serve(s, "1", "AAA111")
    register_and_serve(s, "2", "BBB222")
    assert register_and_serve(s, "3", "CCC333") == []
    made = register_and_serve(s, "4", "DDD444")
    got = {uid: code for uid, code, _ in made}
    assert got == {"3": "DDD444", "4": "CCC333"}, got


def test_no_self_code():
    s = fresh()
    made = register_and_serve(s, "1", "AAA111")
    assert made == []
    assert s["users"]["1"]["got"] is None


def test_duplicate_code_rejected():
    s = fresh()
    register_and_serve(s, "1", "AAA111")
    user(s, "2", "y")
    assert bot.register(s, "2", "AAA111") == "taken"
    assert s["codes"]["AAA111"]["owner"] == "1"


def test_one_code_per_user():
    s = fresh()
    register_and_serve(s, "1", "AAA111")
    assert bot.register(s, "1", "ZZZ999") == "already"
    assert s["users"]["1"]["code"] == "AAA111"


def test_status_counts():
    s = fresh()
    register_and_serve(s, "1", "AAA111")
    register_and_serve(s, "2", "BBB222")
    text = bot.status_text(s, "1")
    assert "AAA111" in text and "BBB222" in text, text
    assert "اللي استلموا كودك: 1" in text, text
    assert "اللي أكدوا إنهم دخلوه: 0" in text, text
    s["users"]["2"]["got"]["confirmed"] = True
    text = bot.status_text(s, "1")
    assert "اللي أكدوا إنهم دخلوه: 1" in text, text
    assert "(دخلته ✅)" in bot.status_text(s, "2"), bot.status_text(s, "2")


def test_unregistered_status():
    s = fresh()
    assert bot.status_text(s, "9") == bot.STATUS_EMPTY


def test_queue_order_is_fifo():
    s = fresh()
    s["users"]["1"] = {"code": "AAA111", "got": None, "joined": 100, "name": "a"}
    s["users"]["2"] = {"code": "BBB222", "got": None, "joined": 200, "name": "b"}
    s["codes"]["AAA111"] = {"owner": "1", "to": None, "at": None}
    s["codes"]["BBB222"] = {"owner": "2", "to": None, "at": None}
    made = bot.serve(s)
    got = {uid: code for uid, code, _ in made}
    assert got == {"1": "BBB222", "2": "AAA111"}, got


def test_encrypted_roundtrip(tmp="/tmp/state_test.enc"):
    import base64
    import os

    key = os.urandom(32)
    s = fresh()
    register_and_serve(s, "1", "AAA111")
    bot.save_state(tmp, key, s)
    raw = open(tmp, "rb").read()
    assert b"AAA111" not in raw, "state file must not hold plain codes"
    back = bot.load_state(tmp, key)
    assert back["codes"]["AAA111"]["owner"] == "1"
    os.remove(tmp)


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok   ", name)
            except AssertionError as exc:
                failures += 1
                print("FAIL ", name, exc)
    print("failures:", failures)
    raise SystemExit(1 if failures else 0)
