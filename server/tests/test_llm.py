import json

import httpx
import pytest

from wcoach import llm, schemas
from wcoach.llm import DeepSeekProvider, LLMBadReply, LLMError


def provider_for(*replies, base="https://api.deepseek.com"):
    """replies: (status, message, finish_reason); the last one repeats."""
    sent: list[tuple[str, dict]] = []
    queue = list(replies)

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append((str(request.url), json.loads(request.content)))
        status, message, finish = queue.pop(0) if len(queue) > 1 else queue[0]
        return httpx.Response(status, json={
            "choices": [{"finish_reason": finish, "message": message}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return DeepSeekProvider("k", base, client), sent


def text(content, finish="stop"):
    return 200, {"content": content}, finish


def call(arguments):
    return 200, {"content": "", "tool_calls": [{"function": {
        "name": "submit", "arguments": arguments}}]}, "tool_calls"


async def ask(provider, **kw):
    return await provider.complete_json("s", "u", model="m", timeout=5, **kw)


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(llm, "RETRY_WAIT_S", 0)


async def test_json_mode_without_a_schema():
    provider, sent = provider_for(text('{"a": 1}'))
    assert await ask(provider) == {"a": 1}
    url, body = sent[0]
    assert url.endswith(".com/chat/completions") and "tools" not in body
    assert body["response_format"] == {"type": "json_object"}


async def test_schema_becomes_a_strict_call_forced_only_without_thinking():
    provider, sent = provider_for(call('{"errors": []}'))
    assert await ask(provider, schema=schemas.SCAN, think=False) == {"errors": []}
    await ask(provider, schema=schemas.SCAN)
    (url, plain), (_, thinking) = sent
    assert url.endswith("/beta/chat/completions")
    assert plain["tools"][0]["function"]["strict"] is True
    assert plain["thinking"] == {"type": "disabled"} and "tool_choice" in plain
    assert thinking["thinking"] == {"type": "enabled"} and "tool_choice" not in thinking


async def test_other_endpoints_get_plain_json_mode():
    provider, sent = provider_for(text("{}"), base="https://llm.example/v1")
    await ask(provider, schema=schemas.SCAN, think=False)
    url, body = sent[0]
    assert url == "https://llm.example/v1/chat/completions"
    assert "tools" not in body and "thinking" not in body


@pytest.mark.parametrize("content", ["", '{"a": "cut o'])
async def test_truncated_reply_is_retryable_and_named(content):
    provider, _ = provider_for(text(content, "length"))
    with pytest.raises(LLMBadReply, match="token limit"):
        await ask(provider)


async def test_busy_server_is_asked_again_once():
    provider, sent = provider_for((503, {}, None), text('{"a": 1}'))
    assert await ask(provider) == {"a": 1} and len(sent) == 2
    provider, sent = provider_for((503, {}, None))
    with pytest.raises(LLMError, match="HTTP 503"):
        await ask(provider)
    assert len(sent) == 2


async def test_refused_request_is_not_repeated():
    provider, sent = provider_for((402, {}, None))
    with pytest.raises(LLMError, match="HTTP 402") as err:
        await ask(provider)
    assert not isinstance(err.value, LLMBadReply) and len(sent) == 1


def test_schemas_follow_the_strict_rules():
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            assert not {"minItems", "maxItems", "minLength", "maxLength"} & set(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    for s in (schemas.assessment("narrative"), schemas.SCAN, schemas.OPENING, schemas.VERDICT):
        walk(s)
