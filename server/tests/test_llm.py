import json

import httpx
import pytest

from wcoach.llm import DeepSeekProvider, LLMBadReply, LLMError


def provider_for(status: int = 200, content: str = "{}", finish: str = "stop"):
    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(status, json={
            "choices": [{"finish_reason": finish, "message": {"content": content}}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return DeepSeekProvider("k", "https://llm.example", client), sent


async def ask(provider):
    return await provider.complete_json("s", "u", model="m", timeout=5)


async def test_good_reply_is_parsed_and_budget_leaves_room_for_reasoning():
    provider, sent = provider_for(content='{"a": 1}')
    assert await ask(provider) == {"a": 1}
    assert sent[0]["max_tokens"] >= 16000


@pytest.mark.parametrize("content", ["", '{"a": "cut o'])
async def test_truncated_reply_is_retryable_and_named(content):
    provider, _ = provider_for(content=content, finish="length")
    with pytest.raises(LLMBadReply, match="token limit"):
        await ask(provider)


async def test_http_error_is_not_a_bad_reply():
    provider, _ = provider_for(status=402)
    with pytest.raises(LLMError, match="HTTP 402") as err:
        await ask(provider)
    assert not isinstance(err.value, LLMBadReply)
