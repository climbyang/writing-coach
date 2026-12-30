# Writing Coach

**A self-hosted English writing tutor for one family.** A child writes on a tablet under test conditions. A language model marks the piece against the ten NAPLAN writing criteria, then has the child correct their own text in place, one skill at a time. It remembers the mistakes that keep coming back, turns them into a short personal checklist, and drops one only after three pieces in a row without it. A parent gets a nightly report on Telegram.

It runs on a computer you already own, on your home network. There are no accounts, no subscription, and no cloud database holding your child's writing.

[中文说明](README.zh-CN.md)

| Pick a topic | Write against the clock | Feedback that quotes the child |
|---|---|---|
| ![Topic offers](docs/images/offers.png) | ![Timed writing](docs/images/writing.png) | ![Feedback](docs/images/feedback.png) |
| **Thinking exercise: starter, no answer** | **Rule exercise: find it in your own writing** | **Check against your own goals before handing in** |
| ![Thinking exercise](docs/images/exercise-thinking.png) | ![Rule exercise](docs/images/exercise-rule.png) | ![Self-check](docs/images/self-check.png) |

*Screenshots use an invented essay and real model output.*

## Why a family edition

Most writing-feedback products are built for schools or for millions of users. That means accounts, subscriptions, and a company storing children's writing. For one household, a much smaller design is enough, and it turns out to be cheaper and safer.

### It costs almost nothing

- **No subscription.** You pay the model provider per use. One complete session makes about 20 model calls and uses roughly 35,000 input and 40,000 output tokens. That covers three markings, five error scans, three exercises, the child's answers, and re-marking the corrected piece. At DeepSeek Flash list prices (December 2026) that is **about 3 US cents per essay**, or 6 in DeepSeek's weekday peak hours. Five essays a week comes to about a dollar a month.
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
- **Three markings, one score.** Each piece is marked three times and each criterion takes the median, because a single marking of the same text can move by several points. The server adds up the score, not the model. If too little could be assessed, no total is shown.
- **It never writes the essay for the child.** Exercises give a sentence starter, a question, a clue, or an example about a different topic. They never give a finished sentence to copy in.
- **No "AI-detection" scores.** Writing-process data (words per minute, paste attempts) is shown to the parent as a gentle hint, never as an accusation.

### Practice that feels like the test

- **Fixed timer.** The default is 42 minutes, as in NAPLAN Year 5. 30 and 15 minute presets are included. The deadline is kept by the server: when time runs out, the last saved copy is handed in.
- **No pasting from elsewhere, no autocorrect, no spellcheck** in the writing box. Words cut or copied from the box can go back in, and if most of the writing disappears the app offers it back.
- **Stuck children get help.** Two misses in a row bring the next hint by themselves, and the app keeps track of what is still wrong even when the child rewords the sentence.
- **Blank pages do not count.** They cannot be handed in early; if time runs out on one, it is closed without marking and the parent is told.
- **Fewer mistakes, not more red ink.** Mechanical errors are sorted into eleven fixed habits (spelling, sentence boundaries, verb agreement and so on), so they can be followed from piece to piece:
  - a habit seen in two of the last three pieces goes on the child's checklist, at most three at a time;
  - the child sees the goals before writing, and checks against them before handing in;
  - three pieces in a row without it, and it comes off. Only first drafts count, because getting an exercise right is not the same as knowing it.
- **The child picks the topic, the plan picks the genre.** You set how many narrative, persuasive and information pieces to write each week. Each day the child chooses from three topics, drawn only from genres still due.

### Better writing, not just fewer mistakes

- **One writer's move at a time.** Each genre has a short ladder of moves, such as "explain why it matters" for persuasive pieces or "slow down the big moment" for stories. The child sees the current move before writing. The marker says whether the draft shows it, and must quote the sentence that does. Three drafts that show it, and the next move starts.
- **A plan before the first sentence.** The timed session opens with four short planning questions for the genre. The plan stays visible while writing.
- **Feedback that remembers.** The marker is told what it praised and what it asked for in recent pieces, so it stops praising the same strength every time and says so when a weakness has come up before.
- **A self-check that catches things.** Before handing in, the child can have the piece read aloud by the tablet, because slips are easier to hear than to see. Slips fixed between the self-check and handing in are counted and celebrated.
- **Their own spelling words.** Words the child has misspelled become word cards. A two-minute look, cover, write, check warm-up is offered before writing. A word is learned after it is spelled right on three different days, and it comes back if it is misspelled in a later piece.
- **Old topics come back.** After about three months a topic can be offered again, marked as written before. When the piece is finished the child sees the earlier one next to it.

### A reason to come back tomorrow

- **Stars for effort and for progress.** Stars are paid for planning, finishing, catching slips in the self-check, keeping a checklist goal, showing the writer's move, the spelling warm-up, learned words and a complete week. They are never paid for the score, and nothing takes them away.
- **Trophies** for each habit that comes off the checklist and each writer's move mastered.
- **Reward cards.** Every 50 stars (you choose the number and the treat) the bot tells you a card is due. The message includes a ready-made prompt for an image generator, so you can make the card and hand it over yourself. The child brings the card to you for the treat.
- **A reader's note.** Send `/fav` with a sentence you liked, and the child finds it waiting on the tablet.

### The parent stays in the loop

A Telegram bot sends a nightly report for each piece. It covers:

- each habit on the checklist: how many last time, how many this time;
- what the self-check before handing in changed, and how many slips the child caught alone;
- the plan, the writer's move and the stars earned;
- score before and after correcting, criterion by criterion;
- a short summary;
- each exercise, with the child's original sentence and their final answer;
- how long the piece took, and a note if words appeared unusually fast.

The parent sets the plan from the same chat and can read any essay in full on request.

## How a session goes

1. **Choose.** The child picks one of three topics and sees their goals for this piece.
2. **Write.** The timer runs. Drafts save every few seconds, so a refresh or a flat battery loses nothing. Before handing in, the child spends at least a minute checking against their goals.
3. **Feedback.** Within about a minute of handing in, the child sees two strengths (quoted), a practice score and two or three things to work on.
4. **Corrections.** One skill at a time, in the child's own text. Accepted changes go straight into the improved version:
   - Rule-based errors (spelling, agreement, punctuation) show the rule on an unrelated sentence and say how many slips are in the passage, not where. Hints narrow it down but never give the answer.
   - Thinking skills (explaining why, detail, structure, word choice) give a starter and up to three hints, ending with an example about a different topic.
   - Skip is offered only after several tries.
5. **Last read.** The child reads the corrected piece once and can keep hunting for what is left. It is marked again and compared with the first draft, which is never changed.

The whole session takes about an hour. Only the first part is timed.

## Setup

You need:

- an always-on Linux machine with [uv](https://docs.astral.sh/uv/);
- a [DeepSeek API key](https://platform.deepseek.com/) (any OpenAI-compatible endpoint should work through plain JSON mode, but only DeepSeek is tested; there, replies use strict tool calls);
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
| `/habits` | The checklist, and each habit's count over recent pieces |
| `/reward` | Stars, cards and trophies so far. `/reward 50 one hour of games` sets the step and the treat, `/reward 0` turns cards off, `/reward restart` starts the count again from one starter star (trophies stay) |
| `/fav sentence \| your comment` | Leave the child a note about a line you liked |
| `/pair` | One-time pairing code and link for the tablet |

## Making it yours

- **Topics** live in `server/topics/topics.yaml`. `server/scripts/gen_topics.py` drafts more for you to review.
- **Habits** (their names, rules, examples and when one counts as learned) are in `server/src/wcoach/habits.py`.
- **Writer's moves** and the planning questions for each genre are in `server/src/wcoach/moves.py`. Star values and the reward card prompt are in `server/src/wcoach/rewards.py`.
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
- finding, choosing and tracking errors;
- writing corrections back into the text;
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
