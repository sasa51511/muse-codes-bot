#!/usr/bin/env python3
"""Muse invite-code swap bot for Telegram.

A user sends their own Muse invite code; the bot hands them somebody
else's code that nobody has received yet, and records who redeemed whose.
No tokens are created here and no numbers are promised beyond Meta's
official programme (1B tokens for each side).
"""
import base64
import json
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"
CODE_RE = re.compile(r"^[A-Z0-9]{6}$")

WELCOME = (
    "بتبعت كود دعوتك، والبوت يديك كود حد تاني تدخله في ميوز "
    "(Settings → Redeem invite code) خلال ٤٨ ساعة من إنشاء حسابك.\n"
    "كل واحد بيدخل كود التاني، والاتنين بياخدوا مليار توكن من برنامج Meta الرسمي.\n\n"
    "ابعت كودك دلوقتي (٦ حروف أو أرقام):"
)
NOT_A_CODE = "ابعت الكود بس — ٦ حروف أو أرقام زي ABC123."
ASK_CONFIRM = (
    "كودك: {code}\n"
    "متأكد إنه صح؟ لو فيه غلطة، اللي هياخده مش هيقدر يدخله."
)
ASSIGNED = (
    "تم ✅ سجّلنا كودك.\n\n"
    "خد الكود ده وادخله في ميوز:\n"
    "Settings → Redeem invite code\n\n"
    "{code}\n"
    "من: {owner}\n\n"
    "ادخله في أقرب وقت — برنامج ميوز بيطلب إنك تدخل الكود خلال ٤٨ ساعة من إنشاء الحساب."
)
NO_CODE_YET = (
    "تم ✅ سجّلنا كودك.\n"
    "بس لسه مفيش كود متاح من حد تاني — أول ما حد يبعت كوده، هنبعتهولك هنا على طول."
)
OWNER_NOTICE = "حد استلم كودك: {name}\nهيبقى يدخله في ميوز قريب."
OWNER_CONFIRMED = "{name} أكد إنه دخل كودك ✅"
CODE_TAKEN = "الكود ده متسجل بالفعل عند حد تاني. لو ده كودك الحقيقي ومحدش سجله قبلك، كلم ساسا."
ALREADY_REGISTERED = "انت مسجل كودك خلاص: {code}\nكود واحد لكل شخص."
ALREADY_GOT = "انت استلمت كود خلاص: {code}\nلو عايز تعرف حالتك اكتب /status"
STATUS = (
    "كودك: {my_code}\n"
    "الكود اللي استلمته: {got}\n"
    "اللي استلموا كودك: {given}\n"
    "اللي أكدوا إنهم دخلوه: {confirmed}"
)
STATUS_EMPTY = "لسه مبعتش كودك. ابعت كودك (٦ حروف أو أرقام) وأنا أديك كود حد تاني."


# ---------------------------------------------------------------- telegram

def api(token, method, **params):
    url = API.format(token=token, method=method)
    body = json.dumps(params).encode()
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode())
    if not payload.get("ok"):
        raise RuntimeError("telegram %s failed: %s" % (method, payload))
    return payload["result"]


def send(token, chat_id, text, buttons=None):
    params = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    try:
        return api(token, "sendMessage", **params)
    except Exception as exc:  # a blocked bot must not kill the run
        print("sendMessage failed for %s: %s" % (chat_id, exc), file=sys.stderr)
        return None


def answer_callback(token, callback_id, text=""):
    try:
        api(token, "answerCallbackQuery", callback_query_id=callback_id, text=text)
    except Exception as exc:
        print("answerCallbackQuery failed: %s" % exc, file=sys.stderr)


# ------------------------------------------------------------------- state

def new_state():
    return {"users": {}, "codes": {}, "pending": {}, "last_update": 0, "touched": 0}


def load_state(path, key):
    if not os.path.exists(path):
        return new_state()
    raw = open(path, "rb").read()
    if path.endswith(".enc"):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        data = AESGCM(key).decrypt(raw[:12], raw[12:], b"muse-codes-bot")
    else:
        data = raw
    state = new_state()
    state.update(json.loads(data.decode()))
    return state


def save_state(path, key, state):
    data = json.dumps(state, ensure_ascii=False, sort_keys=True).encode()
    if path.endswith(".enc"):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        import os as _os

        nonce = _os.urandom(12)
        data = nonce + AESGCM(key).encrypt(nonce, data, b"muse-codes-bot")
    tmp = path + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def key_from_env():
    raw = os.environ.get("STATE_KEY", "")
    if not raw:
        return None
    return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))


# ------------------------------------------------------------------ domain

def display_name(user):
    name = (user.get("name") or "حد").strip()
    uname = user.get("uname")
    return "%s (@%s)" % (name, uname) if uname else name


def normalize_code(text):
    code = (text or "").strip().upper().replace(" ", "")
    return code if CODE_RE.match(code) else None


def register(state, uid, code):
    """Store a confirmed code. Returns 'ok' or a reason string."""
    uid = str(uid)
    existing = state["codes"].get(code)
    if existing and existing["owner"] != uid:
        return "taken"
    user = state["users"].setdefault(uid, {"code": None, "got": None, "joined": int(time.time())})
    if user.get("code") and user["code"] != code:
        return "already"
    if not existing:
        state["codes"][code] = {"owner": uid, "to": None, "at": None}
    user["code"] = code
    user.setdefault("joined", int(time.time()))
    state["pending"].pop(uid, None)
    return "ok"


def waiting_users(state):
    users = [
        (info.get("joined", 0), uid)
        for uid, info in state["users"].items()
        if info.get("code") and not info.get("got")
    ]
    return [uid for _, uid in sorted(users)]


def serve(state):
    """Assign an unused code to every waiting user. Returns assignments."""
    made = []
    for uid in waiting_users(state):
        user = state["users"][uid]
        pick = None
        for code, info in state["codes"].items():
            if info["to"] is None and info["owner"] != uid:
                pick = code
                break
        if not pick:
            continue
        now = int(time.time())
        state["codes"][pick]["to"] = uid
        state["codes"][pick]["at"] = now
        user["got"] = {"code": pick, "owner": state["codes"][pick]["owner"], "at": now, "confirmed": False}
        made.append((uid, pick, state["codes"][pick]["owner"]))
    return made


def status_text(state, uid):
    uid = str(uid)
    user = state["users"].get(uid)
    if not user or not user.get("code"):
        return STATUS_EMPTY
    got = user.get("got")
    if got:
        owner = state["users"].get(got["owner"], {})
        got_line = "%s من %s %s" % (
            got["code"],
            display_name(owner),
            "(دخلته ✅)" if got.get("confirmed") else "(لسه)",
        )
    else:
        got_line = "لسه مفيش — انت في الطابور"
    given = [c for c, info in state["codes"].items() if info["owner"] == uid and info["to"]]
    confirmed = [
        c
        for c, info in state["codes"].items()
        if info["owner"] == uid and info["to"] and state["users"].get(info["to"], {}).get("got", {}).get("confirmed")
    ]
    return STATUS.format(
        my_code=user["code"], got=got_line, given=len(given), confirmed=len(confirmed)
    )


# ------------------------------------------------------------------ events

def notify_assignments(token, state, made):
    for uid, code, owner_id in made:
        owner = state["users"].get(str(owner_id), {})
        send(
            token,
            uid,
            ASSIGNED.format(code=code, owner=display_name(owner)),
            [[{"text": "✅ دخلت الكود", "callback_data": "done"}]],
        )
        send(token, owner_id, OWNER_NOTICE.format(name=display_name(state["users"].get(uid, {}))))


def handle_message(token, state, message):
    chat_id = message["chat"]["id"]
    uid = str(message["from"]["id"])
    user = state["users"].setdefault(
        uid,
        {
            "code": None,
            "got": None,
            "joined": int(time.time()),
            "name": message["from"].get("first_name", ""),
            "uname": message["from"].get("username"),
        },
    )
    user["name"] = message["from"].get("first_name") or user.get("name") or ""
    user["uname"] = message["from"].get("username") or user.get("uname")

    text = (message.get("text") or "").strip()
    low = text.lower()

    if low.startswith("/start") or low.startswith("/help"):
        send(token, chat_id, WELCOME)
        return True

    if low.startswith("/status"):
        send(token, chat_id, status_text(state, uid))
        return True

    code = normalize_code(text)
    if not code:
        send(token, chat_id, NOT_A_CODE)
        return True

    if user.get("got"):
        send(token, chat_id, ALREADY_GOT.format(code=user["got"]["code"]))
        return True
    if user.get("code"):
        send(token, chat_id, ALREADY_REGISTERED.format(code=user["code"]))
        return True
    if state["codes"].get(code) and state["codes"][code]["owner"] != uid:
        send(token, chat_id, CODE_TAKEN)
        return True

    state["pending"][uid] = code
    send(
        token,
        chat_id,
        ASK_CONFIRM.format(code=code),
        [[
            {"text": "✅ صح", "callback_data": "ok:" + code},
            {"text": "✏️ غلط", "callback_data": "no"},
        ]],
    )
    return True


def handle_callback(token, state, callback):
    uid = str(callback["from"]["id"])
    chat_id = callback["message"]["chat"]["id"]
    data = callback.get("data") or ""
    user = state["users"].setdefault(
        uid,
        {
            "code": None,
            "got": None,
            "joined": int(time.time()),
            "name": callback["from"].get("first_name", ""),
            "uname": callback["from"].get("username"),
        },
    )
    user["name"] = callback["from"].get("first_name") or user.get("name") or ""
    user["uname"] = callback["from"].get("username") or user.get("uname")

    if data == "no":
        state["pending"].pop(uid, None)
        answer_callback(token, callback["id"], "ابعت الكود تاني")
        send(token, chat_id, "تمام، ابعت الكود الصحيح (٦ حروف أو أرقام).")
        return True

    if data.startswith("ok:"):
        code = normalize_code(data[3:])
        pending = state["pending"].get(uid)
        if not code or (pending and pending != code):
            answer_callback(token, callback["id"], "الكود اتغير، ابعت كودك تاني")
            send(token, chat_id, "الكود اتغير. ابعت كودك تاني.")
            return True
        result = register(state, uid, code)
        if result == "taken":
            answer_callback(token, callback["id"], "الكود متسجل بالفعل")
            send(token, chat_id, CODE_TAKEN)
            return True
        if result == "already":
            answer_callback(token, callback["id"], "مسجل بالفعل")
            send(token, chat_id, ALREADY_REGISTERED.format(code=user["code"]))
            return True
        answer_callback(token, callback["id"], "تمام ✅")
        made = serve(state)
        mine = [m for m in made if m[0] == uid]
        if not mine:
            send(token, chat_id, NO_CODE_YET)
        notify_assignments(token, state, made)
        return True

    if data == "done":
        got = user.get("got")
        if not got:
            answer_callback(token, callback["id"], "مفيش كود مستلم")
            return True
        got["confirmed"] = True
        answer_callback(token, callback["id"], "تمام ✅")
        send(token, chat_id, "تمام ✅ اتسجل إنك دخلت الكود.\nشكراً إنك خلّصت بسرعة.")
        send(
            token,
            got["owner"],
            OWNER_CONFIRMED.format(name=display_name(user)),
        )
        return True

    answer_callback(token, callback["id"])
    return True


# -------------------------------------------------------------------- loop

def run(token, state_path, key, seconds, poll_timeout=25):
    fresh_file = not os.path.exists(state_path)
    state = load_state(state_path, key)
    if fresh_file:
        save_state(state_path, key, state)
    deadline = time.time() + seconds
    dirty = False
    first = True

    def flush():
        if dirty:
            state["touched"] = int(time.time())
            save_state(state_path, key, state)

    def on_term(signum, frame):
        flush()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    while first or time.time() < deadline:
        first = False
        try:
            updates = api(
                token,
                "getUpdates",
                offset=int(state.get("last_update", 0)) + 1,
                timeout=poll_timeout,
                allowed_updates=["message", "callback_query"],
            )
        except urllib.error.HTTPError as exc:
            body = exc.read().decode(errors="replace")[:200]
            print("getUpdates HTTP %s: %s" % (exc.code, body), file=sys.stderr)
            if exc.code == 409:
                print("another instance is polling; stopping", file=sys.stderr)
                break
            time.sleep(5)
            continue
        except Exception as exc:
            print("getUpdates failed: %s" % exc, file=sys.stderr)
            time.sleep(5)
            continue

        for update in updates:
            state["last_update"] = max(int(state.get("last_update", 0)), update["update_id"])
            try:
                if "message" in update:
                    handle_message(token, state, update["message"])
                elif "callback_query" in update:
                    handle_callback(token, state, update["callback_query"])
            except Exception as exc:
                print("update %s failed: %s" % (update.get("update_id"), exc), file=sys.stderr)
            dirty = True
            flush()
        if not updates:
            flush()

    flush()
    return 0


def main(argv):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default="state.enc")
    parser.add_argument("--seconds", type=int, default=int(os.environ.get("RUN_SECONDS", "240")))
    parser.add_argument("--drain", action="store_true", help="single pass, no long poll")
    args = parser.parse_args(argv)

    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        print("BOT_TOKEN is missing", file=sys.stderr)
        return 2
    key = key_from_env() if args.state.endswith(".enc") else None
    if args.state.endswith(".enc") and not key:
        print("STATE_KEY is missing", file=sys.stderr)
        return 2
    if args.drain:
        return run(token, args.state, key, 0, poll_timeout=0)
    return run(token, args.state, key, args.seconds)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
