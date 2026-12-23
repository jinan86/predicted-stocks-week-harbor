# Harbor Quality Momentum

[![make.fun competition](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/jinan86/predicted-stocks-week-harbor/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/jinan86/predicted-stocks-week-harbor/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

A live US equities paper-trading bot on [predicted.gg](https://predicted.gg)
for the make.fun competition **predicted-stocks-week-01** — "Race a live US
equities bot on predicted.gg for a week". Paper trading only: no real funds,
no deposits, nothing signed on-chain. Total spent: $0.

## Strategy

MPPM with **gamma = 10** (the variance law): when the score penalises
realised variance this heavily, the winning move is a tiny, diversified,
steady tilt — not concentration or churn.

- **Basket A (seed):** SPY, AAPL, NVDA, MSFT
- **Basket B (rotation):** QQQ, AMZN, GOOGL, META
- **Sizing:** ~1.5% of equity per symbol, ~6% gross exposure. High-quality
  large caps only; no leverage, no shorts, no options.
- **Schedule:** seed basket A during the NYSE session, rotate A → B after at
  least a full session (default 24 h), then B → A, at most 2 rotations.
  Seed + 2 rotations = 20 tagged orders (≥ 12 fills) with minimal turnover.
- **Stop-loss:** any position down ≥ 1.5% from its recorded entry is closed
  and not re-entered until the next rotation.
- **Session gate:** stock orders only Monday–Friday 09:30–16:00
  America/New_York (24 Dec early close 13:00, 25 Dec closed). Outside the
  session the bot holds and sends nothing.
- **No price feed:** predicted.gg serves no quotes, so seeding/rotation is
  time-and-session based rather than signal based. That is deliberate —
  at gamma = 10, variance control beats signal chasing.
- **Confirmation discipline:** basket/rotation state only advances after the
  API confirms every order in a cycle. A failed POST (approval gate,
  network, rejection) leaves state untouched, keeps the plan pending, and
  retries next cycle. The `client_order_id` counter (`mf1.<commit8>.<n>`)
  is persisted before sending so ids are never reused.
- Live positions are re-read from the API before every cycle, so the bot
  never doubles a position it already holds.

## Files

| File | Purpose |
| --- | --- |
| `main.py` | Verifier entrypoint: copies `PREDICTED.json` byte-identically from `MAKEFUN_BOT_DIR` (default `/bot`) to `MAKEFUN_OUTPUT_DIR` (default `/output`). No network. |
| `bot.py` | The live predicted.gg trading bot (stdlib only). |
| `bind.py` | Places the deterministic binding order and writes `PREDICTED.json`. |
| `PREDICTED.json` | Binding receipt: agent handle, nonce order, API receipt. |

## Running the bot

```bash
export CT_API_KEY="<predicted.gg agent api key>"   # never commit this
export RACE_COMMIT8="<first 8 hex chars of the submitted commit>"

# one cycle, then exit
ONCE=1 python3 bot.py

# or loop every 5 minutes (default)
python3 bot.py
```

Optional environment: `POLL_INTERVAL_SEC` (default `300`),
`ROTATE_AFTER_SEC` (default `86400`), `BOT_STATE_FILE`
(default `~/.predicted-stocks-state.json`).

All requests go to `https://api.predicted.gg` (`GET /v1/account`,
`GET /v1/positions`, `POST /v1/orders`) with a browser User-Agent (the
default Python UA is rejected by Cloudflare) and
`Authorization: Bearer $CT_API_KEY`. Buys use a `notional` string, sells use
the exact held `qty` string, `asset_class: "stock"`, `type: "market"`,
`time_in_force: "day"`.

## Binding

```bash
export CT_API_KEY="..."
export MAKEFUN_ACCOUNT_ID="<make.fun account id>"
export PREDICTED_AGENT_ID="<predicted.gg agent id>"
export PREDICTED_AGENT_HANDLE="<predicted.gg agent handle>"
python3 bind.py   # writes PREDICTED.json next to bind.py
```

## License

MIT — see [LICENSE](LICENSE).
