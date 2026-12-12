# Writing Coach

**A self-hosted English writing tutor for one family.** A child writes on a tablet under test conditions. A language model marks the piece against the ten NAPLAN writing criteria, then coaches the child through two or three short exercises, one skill at a time. The child rewrites the whole piece, and a parent gets a nightly report on Telegram.

It runs on a computer you already own, on your home network. There are no accounts, no subscription, and no cloud database holding your child's writing.

[中文说明](README.zh-CN.md)

| Pick a topic | Write against the clock | Feedback that quotes the child |
|---|---|---|
| ![Topic offers](docs/images/offers.png) | ![Timed writing](docs/images/writing.png) | ![Feedback](docs/images/feedback.png) |
| **Thinking exercise: starter, no answer** | **Rule exercise: fix shown, then apply it** | **Rewrite and compare** |
| ![Thinking exercise](docs/images/exercise-thinking.png) | ![Rule exercise](docs/images/exercise-rule.png) | ![Before and after](docs/images/compare.png) |

*Screenshots use an invented essay and real model output.*

## Why a family edition

Most writing-feedback products are built for schools or for millions of users. That means accounts, subscriptions, and a company storing children's writing. For one household, a much smaller design is enough, and it turns out to be cheaper and safer.

### It costs almost nothing

- **No subscription.** You pay the model provider per use. One complete session costs about 11 model calls and roughly 13,000 input and 11,000 output tokens. That covers marking, three exercises, the child's answers, and re-marking the rewrite. At DeepSeek V4 Flash list prices (December 2026) that is **about 1 to 2 US cents per essay**. Five essays a week comes to well under a dollar a month.
- **No hosting bill.** It runs as a small background service on any always-on Linux machine: an old laptop, a mini PC or a home server. It uses about 40 MB of memory.
- **No app store.** The tablet uses a web page, which can be added to the home screen.

### Your child's writing stays at home

- **Home network only.** The server listens on your LAN, and only the tablet's IP address is allowed in. There is no public URL, no port forwarding and no tunnel.
- **Paired devices only.** On top of the IP check, a device must be paired once with a one-time code from the parent's Telegram. After that it uses a long-lived token, and only a hash of the token is stored.
- **Names are removed before anything leaves the house.** Real names you configure (child, siblings, school) are replaced with placeholders in every request to the model, and put back in the reply.
- **The model sees text, nothing else.** The essay is sent as a data field and the model has no tools. Every reply is checked against a schema, and the page shows plain text only.
- **Nothing sensitive in logs.** Logs record events and sizes, never essay text. Request URLs are not logged either, because Telegram's contain the bot token.
- **Your data, your disk.** Everything is one SQLite file, backed up nightly to the same machine (30 days kept), and readable only by the service's user.

### Feedback you can trust

- **Every rating must quote the child.** For each criterion the model must copy the child's own words, mistakes included. The server checks each quote against the essay. A rating whose evidence cannot be found is dropped and marked "could not assess", never shown as if it were real.
- **The server adds up the score,** not the model. If too little could be assessed, no total is shown.
- **It never writes the essay for the child.** Exercises give a sentence starter, a question, a clue, or an example about a different topic. They never give a finished sentence to copy in.
- **No "AI-detection" scores.** Writing-process data (words per minute, paste attempts) is shown to the parent as a gentle hint, never as an accusation.

### Practice that feels like the test

- **Fixed timer.** The default is 42 minutes, as in NAPLAN Year 5. 30 and 15 minute presets are included. The deadline is kept by the server: when time runs out, the last saved copy is handed in.
- **No paste, no autocorrect, no spellcheck** in the writing box.
- **The child picks the topic, the plan picks the genre.** You set how many narrative, persuasive and information pieces to write each week. Each day the child chooses from three topics, drawn only from genres still due.

### The parent stays in the loop

A Telegram bot sends a nightly report for each piece. It covers:

- score before and after the rewrite, criterion by criterion;
- a short summary;
- each exercise, with the child's original sentence and their final answer;
- how long the piece took, and a note if words appeared unusually fast.

The parent sets the plan from the same chat and can read any essay in full on request.

## How a session goes

1. **Choose.** The child picks one of three topics.
2. **Write.** The timer runs. Drafts save every few seconds, so a refresh or a flat battery loses nothing.
3. **Feedback.** About 20 seconds after handing in, the child sees two strengths (quoted), a practice score and two or three things to work on.
4. **Exercises.** One skill at a time:
   - Rule-based errors (spelling, agreement, punctuation) show the fix first, then ask the child to apply the rule somewhere else.
   - Thinking skills (explaining why, detail, structure, word choice) give a starter and up to three hints, ending with an example about a different topic.
   - Skip is offered only after several tries.
5. **Rewrite.** The child improves the whole piece. It is marked again and shown side by side with the first draft.

The whole session takes about an hour. Only the first part is timed.

## Setup

You need:

- an always-on Linux machine with [uv](https://docs.astral.sh/uv/);
- a [DeepSeek API key](https://platform.deepseek.com/) (any OpenAI-compatible endpoint should work, but only DeepSeek is tested);
- a Telegram account;
- a tablet with a browser.

1. Clone the repository to a path without spaces, then run `bash deploy/deploy.sh` once. It creates `.env` and `config/settings.yaml` from the templates.
2. Create a bot with @BotFather and send it /start.
3. Fill in `.env` (`DEEPSEEK_API_KEY`, `TELEGRAM_BOT_TOKEN`) and `config/settings.yaml`. The template explains each field:
   - `timezone`;
   - `ipad_ips`: give the tablet a fixed DHCP lease on your router;
   - `server_url`: the address the tablet uses to reach the server;
   - `telegram_chat_ids`;
   - `redact_names`.
4. Run `bash deploy/deploy.sh` again. It installs a systemd user service and checks that it stays up. Run `sudo loginctl enable-linger $USER` once, so the service starts at boot.
5. If the machine has a firewall, allow the tablet's IP to reach the port (8780 by default).
6. Send `/pair` to the bot. Either open the link in the tablet's browser, or type the 6-digit code into the page.

   A home-screen web app keeps its own storage, separate from Safari, so pair it by typing the code inside the home-screen app.

On an iPad, also turn off **Settings → General → Keyboard → Predictive**. The page already disables autocorrect and spellcheck, but predictive text can only be switched off in Settings.

To update later, push to the server's checkout and run `bash deploy/deploy.sh`. It only fast-forwards, and stops if the checkout has local changes.

## Telegram commands

| Command | Does |
|---|---|
| `/status` | This week's progress and what is happening now |
| `/plan narrative=1 information=1 persuasive=2` | Pieces per genre each week (school term vs holidays) |
| `/timer 42` | Writing time in minutes |
| `/daily 1` | Most pieces per day |
| `/assign persuasive Title \| guiding questions` | Set the next topic yourself |
| `/essay today` | Full text of the day's draft and rewrite |
| `/report` | Today's report now |
| `/pair` | One-time pairing code and link for the tablet |

## Making it yours

- **Topics** live in `server/topics/topics.yaml`. `server/scripts/gen_topics.py` drafts more for you to review.
- **Prompts** live in `server/src/wcoach/prompts/`. Try changes on your own sample essays with `server/scripts/try_flow.py`, which prints what the child would see and stores nothing.
- **Rubric** maximums and the minimum assessable share are in `server/src/wcoach/rubric.py`.
- **Language.** The child's pages are in English. The parent's reports and bot replies are currently in Simplified Chinese. The strings are in `report.py` and `telegram_app.py`, and the parent summary language is set in the assessor prompt.

## Development

- Server: `cd server && uv sync && uv run pytest`
- Run without a model or Telegram, using canned replies: `uv run wcoach run --mock`
- Pairing link without Telegram: `uv run wcoach pair-link`
- Tablet client: `cd web && npm install && npm test && npm run typecheck && npm run build`
  - The built client in `web/dist` is committed, so the server never needs Node.js. Rebuild and commit it after changing the client.

Tests cover the parts where a mistake would mislead a child or a parent:

- scoring;
- quote validation;
- weekly scheduling;
- the timer and hand-in;
- save conflicts;
- exercise state changes;
- name redaction;
- pairing.

## Limits

- Scores are **practice estimates** from a language model, not official results. This project is not affiliated with ACARA or NAPLAN. The rubric maximums follow the published marking guides, but the marking is the model's.
- The model can be wrong. The report is for a parent to read with the child, not a verdict.
- It is built for one household on a trusted home network. It is not a multi-user or internet-facing service.

## License

[MIT](LICENSE)
