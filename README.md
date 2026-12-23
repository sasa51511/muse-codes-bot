# muse-codes-bot

Telegram bot that swaps Muse invite codes between real people.

A user sends their own Muse invite code, the bot stores it and hands them
somebody else's code that nobody has received yet. The bot records who
redeemed whose code and never invents codes, accounts or numbers: each
side gets whatever Meta's own invite programme gives (1B tokens), nothing
more.

## How it runs

`bot.py` is a long-polling Telegram worker with no third-party dependency
except `cryptography`, used to keep `state.enc` (the code ledger) encrypted
in this public repository. It is started every 5 minutes by
`.github/workflows/bot.yml`, polls for about 4 minutes, then exits; the
workflow commits the updated ledger back to the repo. Secrets live in
repository Actions secrets (`BOT_TOKEN`, `STATE_KEY`).

## Commands

- `/start` – what the bot does and how to send a code
- send a 6-character code – register it after a one-tap confirmation
- `/status` – your code, the code you received, and how many people
  received and redeemed yours

## Tests

    python3 test_bot.py
