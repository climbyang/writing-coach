"""LAN HTTP API and static client.

Access control: source IP on the allowlist, then a paired device's bearer token. Errors
are JSON {"error": code, ...}. Request bodies are size-limited and type-checked here;
business rules live in the services.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from wcoach.auth import Auth
from wcoach.flow import Flow
from wcoach.writing import Conflict, NotFound, WritingError, WritingService

log = logging.getLogger(__name__)
MAX_BODY = 200_000

PAIR_OK = """<!doctype html><meta charset="utf-8"><title>Paired</title>
<script>localStorage.setItem("wc_token", %s); location.replace("/");</script>
<p>Paired. Opening…</p>"""
PAIR_FAIL = """<!doctype html><meta charset="utf-8"><title>Pairing failed</title>
<p>This pairing link is invalid or has expired. Ask for a new one.</p>"""


class BadRequest(Exception):
    pass


def error(status: int, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, **extra}, status_code=status)


async def json_body(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise BadRequest("body too large")
    try:
        data = json.loads(raw or b"{}")
    except ValueError as exc:
        raise BadRequest("invalid json") from exc
    if not isinstance(data, dict):
        raise BadRequest("body must be an object")
    return data


def field(body: dict, key: str, kind: type) -> Any:
    v = body.get(key)
    if kind is int and (isinstance(v, bool) or not isinstance(v, int)):
        raise BadRequest(f"{key} must be an integer")
    if kind is str and not isinstance(v, str):
        raise BadRequest(f"{key} must be a string")
    return v


Handler = Callable[[Request], Awaitable[Any]]


def build_app(auth: Auth, writing: WritingService, flow: Flow | None, *,
              web_dir: Path | None, clock: Callable[[], datetime],
              on_submitted: Callable[[int], None] | None = None) -> Starlette:
    if on_submitted is None:
        on_submitted = flow.schedule_assessment if flow else (lambda _id: None)

    def guard(handler: Handler) -> Callable[[Request], Awaitable[Response]]:
        async def endpoint(request: Request) -> Response:
            ip = request.client.host if request.client else ""
            if not auth.ip_allowed(ip):
                log.warning("denied ip %s %s", ip, request.url.path)
                return error(403, "forbidden")
            header = request.headers.get("authorization", "")
            token = header[7:] if header.lower().startswith("bearer ") else ""
            if not auth.token_ok(token):
                return error(403, "forbidden")
            try:
                result = await handler(request)
            except BadRequest as exc:
                return error(422, "invalid", message=str(exc))
            except Conflict as exc:
                return error(409, "conflict", server_text=exc.server_text,
                             server_rev=exc.server_rev)
            except NotFound:
                return error(404, "not_found")
            except WritingError as exc:
                status = {"closed": 409, "not_allowed": 409, "teacher_busy": 503}
                return error(status.get(exc.code, 422), exc.code, message=str(exc))
            if isinstance(result, Response):
                return result
            return JSONResponse(result)
        return endpoint

    def essay_id(request: Request) -> int:
        try:
            return int(request.path_params["essay_id"])
        except (KeyError, ValueError) as exc:
            raise BadRequest("bad essay id") from exc

    async def pair(request: Request) -> Response:
        ip = request.client.host if request.client else ""
        if not auth.ip_allowed(ip):
            return HTMLResponse(PAIR_FAIL, status_code=403)
        token = auth.redeem(request.query_params.get("code", ""), clock())
        if token is None:
            return HTMLResponse(PAIR_FAIL, status_code=403)
        return HTMLResponse(PAIR_OK % json.dumps(token))

    async def pair_api(request: Request) -> Response:
        # For the home-screen app, which has its own storage and cannot open the link.
        ip = request.client.host if request.client else ""
        if not auth.ip_allowed(ip):
            return error(403, "forbidden")
        try:
            code = str((await json_body(request)).get("code", "")).strip()
        except BadRequest:
            return error(422, "invalid")
        token = auth.redeem(code, clock())
        if token is None:
            return error(403, "bad_code")
        return JSONResponse({"token": token})

    async def today(request: Request) -> Any:
        out = writing.today()
        if flow is None:
            return out
        if out["mode"] == "offers":
            for o in out["offers"]:
                o["checklist"] = flow.habits.checklist(o["genre"])
                o["goal"] = flow.moves.goal(o["genre"])
            out["warmup"] = flow.words.warmup()
        out["stars"] = flow.rewards.total()
        out["next_card_at"] = flow.rewards.next_card_at()
        out["notes"] = [dict(r) for r in flow.store.all(
            "SELECT id, quote, comment FROM reader_notes WHERE seen_at IS NULL ORDER BY id")]
        return out

    async def progress(request: Request) -> Any:
        return need_flow().rewards.summary()

    async def warmup(request: Request) -> Any:
        f = need_flow()
        answers = (await json_body(request)).get("answers")
        if not isinstance(answers, list) or len(answers) > 20 or not all(
                isinstance(a, dict) and isinstance(a.get("word"), str)
                and isinstance(a.get("typed"), str) for a in answers):
            raise BadRequest("answers must be a list of {word, typed}")
        result = f.words.record([(a["word"][:60], a["typed"][:60]) for a in answers])
        if result["results"]:
            f.rewards.warmup(result["learned"])
            await f.rewards.issue_cards()
        return {**result, "stars": f.rewards.total()}

    async def note_seen(request: Request) -> Any:
        need_flow().store.exec(
            "UPDATE reader_notes SET seen_at = ? WHERE id = ? AND seen_at IS NULL",
            (clock().isoformat(timespec="seconds"), int(request.path_params["note_id"])))
        return {"ok": True}

    async def save_plan(request: Request) -> Any:
        body = await json_body(request)
        return {"answers": writing.save_plan(essay_id(request), body.get("fields"))}

    async def start(request: Request) -> Any:
        body = await json_body(request)
        return public_essay(writing.start(field(body, "topic_id", str)))

    async def get_essay(request: Request) -> Any:
        eid = essay_id(request)
        if flow is None:
            return {"essay": public_essay(writing.essay(eid))}
        view = flow.child_view(eid)
        view["essay"] = public_essay(view["essay"])
        return view

    def ex_id(request: Request) -> int:
        try:
            return int(request.path_params["ex_id"])
        except (KeyError, ValueError) as exc:
            raise BadRequest("bad exercise id") from exc

    def need_flow() -> Flow:
        if flow is None:
            raise BadRequest("coaching unavailable")
        return flow

    async def attempt(request: Request) -> Any:
        body = await json_body(request)
        return await need_flow().attempt(ex_id(request), field(body, "text", str),
                                         field(body, "n", int))

    async def hint(request: Request) -> Any:
        return need_flow().hint(ex_id(request))

    async def skip(request: Request) -> Any:
        return need_flow().skip(ex_id(request))

    async def open_ex(request: Request) -> Any:
        f = need_flow()
        try:
            await f.open_exercise(ex_id(request))
        except Exception as exc:  # model trouble: let the tablet show "teacher busy"
            log.warning("exercise open failed: %s", type(exc).__name__)
            return error(503, "teacher_busy")
        return f.exercise_view(ex_id(request))

    async def optional_rev(request: Request) -> int | None:
        if not await request.body():
            return None
        body = await json_body(request)
        return field(body, "rev", int) if "rev" in body else None

    async def save_revision(request: Request) -> Any:
        body = await json_body(request)
        rev = need_flow().save_revision(essay_id(request), field(body, "text", str),
                                        field(body, "rev", int))
        return {"rev": rev}

    async def submit_revision(request: Request) -> Any:
        eid = essay_id(request)
        if need_flow().submit_revision(eid, await optional_rev(request)):
            on_submitted(eid)
        return JSONResponse({"status": writing.essay(eid)["status"]}, status_code=202)

    async def retry(request: Request) -> Any:
        eid = essay_id(request)
        if need_flow().retry(eid):
            on_submitted(eid)
        return JSONResponse({"status": writing.essay(eid)["status"]}, status_code=202)

    async def save_draft(request: Request) -> Any:
        body = await json_body(request)
        rev = writing.save_draft(essay_id(request), field(body, "text", str),
                                 field(body, "rev", int))
        return {"rev": rev}

    async def minutes(request: Request) -> Any:
        body = await json_body(request)
        writing.record_minute(essay_id(request), str(body.get("phase", "draft")),
                              field(body, "minute", int), field(body, "words", int),
                              field(body, "paste_attempts", int),
                              field(body, "paste_chars", int))
        return {"ok": True}

    async def self_check(request: Request) -> Any:
        writing.open_self_check(essay_id(request))
        return {"ok": True}

    async def submit(request: Request) -> Any:
        eid = essay_id(request)
        short_ok = bool(await request.body()) and \
            (await json_body(request)).get("short_ok") is True
        if writing.submit(eid, "manual", rev=await optional_rev(request), short_ok=short_ok):
            on_submitted(eid)
        return JSONResponse({"status": writing.essay(eid)["status"]}, status_code=202)

    routes = [
        Route("/pair", pair),
        Route("/api/pair", pair_api, methods=["POST"]),
        Route("/api/today", guard(today)),
        Route("/api/essays", guard(start), methods=["POST"]),
        Route("/api/essays/{essay_id:int}", guard(get_essay)),
        Route("/api/progress", guard(progress)),
        Route("/api/warmup", guard(warmup), methods=["POST"]),
        Route("/api/notes/{note_id:int}/seen", guard(note_seen), methods=["POST"]),
        Route("/api/essays/{essay_id:int}/draft", guard(save_draft), methods=["PUT"]),
        Route("/api/essays/{essay_id:int}/plan", guard(save_plan), methods=["PUT"]),
        Route("/api/essays/{essay_id:int}/minutes", guard(minutes), methods=["POST"]),
        Route("/api/essays/{essay_id:int}/self-check", guard(self_check), methods=["POST"]),
        Route("/api/essays/{essay_id:int}/submit", guard(submit), methods=["POST"]),
        Route("/api/essays/{essay_id:int}/revision", guard(save_revision), methods=["PUT"]),
        Route("/api/essays/{essay_id:int}/revision/submit", guard(submit_revision),
              methods=["POST"]),
        Route("/api/essays/{essay_id:int}/retry-assess", guard(retry), methods=["POST"]),
        Route("/api/exercises/{ex_id:int}/open", guard(open_ex), methods=["POST"]),
        Route("/api/exercises/{ex_id:int}/attempt", guard(attempt), methods=["POST"]),
        Route("/api/exercises/{ex_id:int}/hint", guard(hint), methods=["POST"]),
        Route("/api/exercises/{ex_id:int}/skip", guard(skip), methods=["POST"]),
    ]
    if web_dir is not None and web_dir.is_dir():
        routes.append(Mount("/", StaticFiles(directory=web_dir, html=True)))
    return Starlette(routes=routes)


def public_essay(e: dict) -> dict:
    keys = ("id", "topic_id", "genre", "title", "prompt", "local_date", "timer_min",
            "started_at", "deadline_at", "submitted_at", "submit_kind", "status",
            "draft_text", "draft_kept", "draft_rev", "revision_text", "revision_rev",
            "revision_kept", "error")
    return {k: e.get(k) for k in keys}
