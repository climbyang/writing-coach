# Writing Coach

A home writing tutor for one primary-school child, run on a computer on the home network.

- The child writes on a tablet browser against a test-style timer (NAPLAN 42 minutes by default), with paste turned off.
- A language model assesses the draft against the ten NAPLAN writing criteria. Every rating must quote the child's own words, and the server checks each quote against the essay. Totals are computed by the server, never by the model.
- The child then works through two or three short exercises, one skill at a time. Rule-based errors are shown corrected first; thinking skills get a sentence starter and hints, never the answer.
- The child rewrites the whole piece, which is reassessed and compared with the first draft.
- A parent gets a nightly report and manages the plan through a Telegram bot.

Nothing is hosted publicly: the service listens on the LAN, and only allowlisted, paired devices can use it.

## Layout

| Path | What |
|---|---|
| `server/` | Python service (Starlette + SQLite): API, model calls, Telegram, backups |
| `server/topics/topics.yaml` | Topic bank |
| `server/src/wcoach/prompts/` | Assessor and coach prompts |
| `web/` | Tablet client (TypeScript, no framework); `web/dist` is the committed build |
| `config/settings.example.yaml` | Household settings template |
| `deploy/` | systemd user unit and deploy script |

## Setup on the server (Linux)

1. Install [uv](https://docs.astral.sh/uv/). Clone the repository to a path with no spaces.
2. Create a Telegram bot with @BotFather and note its token. Send the bot a message, then find your chat id.
3. Run `bash deploy/deploy.sh` once. It creates `.env` and `config/settings.yaml` from the templates.
4. Fill in `.env` (`DEEPSEEK_API_KEY`, `TELEGRAM_BOT_TOKEN`) and `config/settings.yaml`:
   - `timezone`
   - `ipad_ips`: give the tablet a fixed DHCP lease on the router
   - `server_url`: the address the tablet uses to reach this server
   - `telegram_chat_ids`
   - `redact_names`: real names replaced before any text goes to the model
5. Run `bash deploy/deploy.sh` again. Run `sudo loginctl enable-linger $USER` once, so the service starts at boot.
6. In Telegram send `/pair`. Within 10 minutes, either open the link in the tablet's Safari or type the 6-digit code into the page. A home-screen web app keeps its own storage, separate from Safari, so pair it by typing the code inside the home-screen app.

### Tablet settings

The page turns off spellcheck and autocorrect in its text boxes, but iPadOS predictive text can only be turned off in Settings → General → Keyboard → Predictive. Turn it off for test-like conditions.

## Telegram commands

| Command | Does |
|---|---|
| `/status` | Week progress and current state |
| `/plan narrative=1 information=1 persuasive=2` | Pieces per genre each week |
| `/timer 42` | Writing time in minutes |
| `/daily 1` | Maximum pieces per day |
| `/assign persuasive Title \| guiding questions` | Set the next topic |
| `/essay today` | Full text of the day's draft and revision |
| `/report` | Today's report now |
| `/pair` | One-time pairing link for the tablet |

## Development

- Server: `cd server && uv sync && uv run pytest`
- Offline run with canned model replies: `uv run wcoach run --mock`
- Pairing link without Telegram: `uv run wcoach pair-link`
- Client: `cd web && npm install && npm test && npm run typecheck && npm run build`. Commit `web/dist` after changing the client.
- Manual model checks on local samples (prints only, stores nothing): `uv run python scripts/try_assess.py <file>`, `uv run python scripts/try_flow.py <file>`.

Scores are practice estimates, not official NAPLAN results. The model can be wrong; the report is for a parent to read, not a verdict.
