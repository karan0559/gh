"""LLM layer tests. No network: every HTTP call goes to an in-process mock transport."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel

from agent.llm import (
    CachedProvider,
    FallbackProvider,
    LLMConfigError,
    LLMOutputError,
    LLMReply,
    LLMUnavailableError,
    OpenAICompatibleProvider,
    TokenUsage,
    ask_json,
    parse_json_object,
    provider_from_env,
)

SECRET = "test-key-do-not-leak"
MESSAGES = [{"role": "user", "content": "hello"}]
MODELS = {"main": "big-model", "fast": "small-model"}


def ok_reply(text: str = '{"a": 1}') -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
    )


def make_provider(handler, json_mode: bool = True, sleeps: list[float] | None = None) -> OpenAICompatibleProvider:
    log = sleeps if sleeps is not None else []
    return OpenAICompatibleProvider(
        "mock", "https://llm.test/v1", SECRET, MODELS, json_mode, httpx.MockTransport(handler), log.append
    )


def test_request_shape_uses_the_tier_model_and_bearer_key():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        seen["url"] = str(request.url)
        return ok_reply()

    reply = make_provider(handler).complete(MESSAGES, "fast", 50)
    assert seen["auth"] == f"Bearer {SECRET}"
    assert seen["url"] == "https://llm.test/v1/chat/completions"
    assert seen["body"]["model"] == "small-model"
    assert seen["body"]["temperature"] == 0
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert (reply.text, reply.prompt_tokens, reply.completion_tokens) == ('{"a": 1}', 7, 3)


def test_json_mode_can_be_turned_off():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return ok_reply()

    make_provider(handler, json_mode=False).complete(MESSAGES, "main", 50)
    assert "response_format" not in seen["body"]


def test_rate_limit_waits_for_retry_after_then_succeeds():
    limited = httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"message": "slow down"}})
    responses = [limited, ok_reply()]
    sleeps: list[float] = []
    reply = make_provider(lambda request: responses.pop(0), sleeps=sleeps).complete(MESSAGES, "main", 50)
    assert reply.text == '{"a": 1}'
    assert sleeps == [7.5]


def test_groq_try_again_hint_sets_the_wait():
    message = "Rate limit reached on tokens per minute (TPM): Limit 8000, Used 6112. Please try again in 1.234s."
    limited = httpx.Response(429, headers={"retry-after": "1"}, json={"error": {"message": message}})
    sleeps: list[float] = []
    make_provider(lambda request, queue=[limited, ok_reply()]: queue.pop(0), sleeps=sleeps).complete(
        MESSAGES, "main", 9
    )
    assert sleeps == [2.5]  # the 2 s floor plus margin beats the 1.234 s hint and the 1 s header


def test_token_reset_header_in_minutes_is_honoured():
    limited = httpx.Response(429, headers={"x-ratelimit-reset-tokens": "1m2.5s"}, json={"error": {"message": "slow"}})
    sleeps: list[float] = []
    make_provider(lambda request, queue=[limited, ok_reply()]: queue.pop(0), sleeps=sleeps).complete(
        MESSAGES, "main", 9
    )
    assert sleeps == [63.0]


def test_repeated_minute_limits_are_waited_out():
    limited = httpx.Response(429, headers={"retry-after": "3"}, json={"error": {"message": "slow"}})
    queue = [limited] * 4 + [ok_reply()]
    sleeps: list[float] = []
    reply = make_provider(lambda request: queue.pop(0), sleeps=sleeps).complete(MESSAGES, "main", 9)
    assert reply.text == '{"a": 1}'
    assert sleeps == [3.5] * 4


def test_the_organisation_id_is_removed_from_errors():
    message = "Rate limit reached for model in organization `org_01abcDEF` on requests per day"
    response = httpx.Response(400, json={"error": {"message": message}})
    with pytest.raises(LLMUnavailableError) as caught:
        make_provider(lambda request: response).complete(MESSAGES, "main", 9)
    assert "org_01abcDEF" not in str(caught.value)
    assert "org_[redacted]" in str(caught.value)


def test_a_daily_limit_wait_gives_up_instead_of_sleeping():
    sleeps: list[float] = []
    response = httpx.Response(429, headers={"retry-after": "3600"}, json={"error": {"message": "daily limit"}})
    with pytest.raises(LLMUnavailableError, match="HTTP 429"):
        make_provider(lambda request: response, sleeps=sleeps).complete(MESSAGES, "main", 50)
    assert sleeps == []


@pytest.mark.parametrize(
    "message",
    ["Failed to generate JSON. Please adjust your prompt.", "Tool choice is none, but model called a tool"],
)
def test_a_json_mode_failure_retries_once_without_json_mode(message):
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(400, json={"error": {"message": message}})
        return ok_reply('Here: {"a": 1}')

    sleeps: list[float] = []
    reply = make_provider(handler, sleeps=sleeps).complete(MESSAGES, "main", 50)
    assert reply.text == 'Here: {"a": 1}'
    assert "response_format" in bodies[0]
    assert "response_format" not in bodies[1]
    assert sleeps == []


@pytest.mark.parametrize("json_mode", [True, False])
def test_groq_native_tool_rejection_retries_with_json_instructions_and_low_reasoning(json_mode):
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            return httpx.Response(400, json={"error": {"message": "Tool choice is none, but model called a tool"}})
        return ok_reply()

    provider = OpenAICompatibleProvider(
        "groq", "https://llm.test/v1", SECRET, {"main": "openai/gpt-oss-20b"}, json_mode, httpx.MockTransport(handler)
    )
    assert provider.complete(MESSAGES, "main", 50).text == '{"a": 1}'
    assert len(bodies) == 2
    assert "reasoning_effort" not in bodies[0] and bodies[1]["reasoning_effort"] == "low"
    assert "without invoking tools" in bodies[1]["messages"][-1]["content"]
    assert all("tools" not in body for body in bodies)
    assert "response_format" not in bodies[1]


def test_a_refused_request_is_not_retried():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": "model decommissioned"}})

    with pytest.raises(LLMUnavailableError, match="model decommissioned"):
        make_provider(handler).complete(MESSAGES, "main", 50)
    assert len(calls) == 1


def test_network_errors_retry_then_raise_a_typed_error():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectTimeout("timed out", request=request)

    with pytest.raises(LLMUnavailableError, match="ConnectTimeout"):
        make_provider(handler).complete(MESSAGES, "main", 50)
    assert len(calls) == 6


def test_the_key_never_appears_in_repr_or_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": f"Bad key {SECRET}"}})

    provider = make_provider(handler)
    assert SECRET not in repr(provider)
    with pytest.raises(LLMUnavailableError) as caught:
        provider.complete(MESSAGES, "main", 50)
    assert SECRET not in str(caught.value)


def test_cache_answers_a_repeat_without_calling_the_provider_and_holds_no_key(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return ok_reply()

    cached = CachedProvider(make_provider(handler), tmp_path)
    first = cached.complete(MESSAGES, "main", 50)
    second = cached.complete(MESSAGES, "main", 50)
    assert len(calls) == 1
    assert (first.cached, second.cached) == (False, True)
    assert second.text == first.text
    for path in tmp_path.iterdir():
        assert SECRET not in path.read_text(encoding="utf-8")


def test_an_unwritable_cache_still_returns_the_answer(tmp_path):
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the cache folder should be", encoding="utf-8")
    cached = CachedProvider(make_provider(lambda request: ok_reply()), blocked)
    reply = cached.complete(MESSAGES, "main", 50)  # the container raised PermissionError here before the fix
    assert (reply.text, reply.cached) == ('{"a": 1}', False)


def test_the_cache_folder_can_be_set_by_environment(tmp_path):
    env = {"GROQ_API_KEY": SECRET, "GROQ_MODEL_MAIN": "m", "GROQ_MODEL_FAST": "f"}
    env["INSIGHTPILOT_LLM_CACHE"] = str(tmp_path / "var" / "llm_cache")
    assert provider_from_env(env).cache_dir == tmp_path / "var" / "llm_cache"
    assert provider_from_env(env, cache_dir=tmp_path).cache_dir == tmp_path  # an explicit folder wins


def test_cache_key_changes_with_prompt_and_model(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return ok_reply()

    cached = CachedProvider(make_provider(handler), tmp_path)
    cached.complete(MESSAGES, "main", 50)
    cached.complete([{"role": "user", "content": "other"}], "main", 50)
    cached.complete(MESSAGES, "fast", 50)
    assert len(calls) == 3


def test_failures_are_not_cached(tmp_path):
    responses = [httpx.Response(400, json={"error": {"message": "no"}}), ok_reply()]
    cached = CachedProvider(make_provider(lambda request: responses.pop(0)), tmp_path)
    with pytest.raises(LLMUnavailableError):
        cached.complete(MESSAGES, "main", 50)
    assert cached.complete(MESSAGES, "main", 50).cached is False


def test_fallback_uses_the_second_provider_when_the_first_fails():
    down = make_provider(lambda request: httpx.Response(400, json={"error": {"message": "down"}}))
    up = make_provider(lambda request: ok_reply('{"from": "second"}'))
    assert FallbackProvider([down, up]).complete(MESSAGES, "main", 50).text == '{"from": "second"}'


def test_fallback_reports_every_failure_when_all_fail():
    down = make_provider(lambda request: httpx.Response(400, json={"error": {"message": "down"}}))
    with pytest.raises(LLMUnavailableError, match="down.*down"):
        FallbackProvider([down, down]).complete(MESSAGES, "main", 50)


def test_no_key_means_no_provider():
    assert provider_from_env({}, cache_dir=None) is None


def test_a_key_without_model_names_is_a_clear_config_error():
    with pytest.raises(LLMConfigError, match="GROQ_MODEL_MAIN"):
        provider_from_env({"GROQ_API_KEY": SECRET}, cache_dir=None)


def test_env_builds_groq_then_gemini_with_json_mode_only_on_groq():
    env = {
        "GROQ_API_KEY": SECRET,
        "GROQ_MODEL_MAIN": "g-main",
        "GROQ_MODEL_FAST": "g-fast",
        "GEMINI_API_KEY": SECRET,
        "GEMINI_MODEL_MAIN": "m-main",
        "GEMINI_MODEL_FAST": "m-fast",
    }
    provider = provider_from_env(env, cache_dir=None)
    assert isinstance(provider, FallbackProvider)
    groq, gemini = provider.providers
    assert (groq.name, groq.json_mode, groq.model_for("main")) == ("groq", True, "g-main")
    assert (gemini.name, gemini.json_mode, gemini.model_for("fast")) == ("gemini", False, "m-fast")


@pytest.mark.parametrize(
    "text",
    ['{"a": 1}', '```json\n{"a": 1}\n```', 'Here it is:\n{"a": 1}\nDone.'],
)
def test_parse_json_object_tolerates_wrapping(text):
    assert parse_json_object(text) == {"a": 1}


@pytest.mark.parametrize("text", ["", "no json", "[1, 2]", "{broken"])
def test_parse_json_object_rejects_non_objects(text):
    with pytest.raises(ValueError):
        parse_json_object(text)


class Answer(BaseModel):
    a: int


class Scripted:
    """Replies with the given texts in order."""

    name = "scripted"

    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.seen: list[list[dict[str, str]]] = []

    def model_for(self, tier: str) -> str:
        return "scripted-model"

    def complete(self, messages, tier, max_tokens) -> LLMReply:
        self.seen.append(list(messages))
        return LLMReply(text=self.texts.pop(0), provider=self.name, model="scripted-model", prompt_tokens=2)


def test_ask_json_validates_against_the_schema_and_counts_tokens():
    usage = TokenUsage()
    assert ask_json(Scripted('{"a": 5}'), "s", "u", Answer, "main", 10, usage) == Answer(a=5)
    assert (usage.calls, usage.prompt_tokens) == (1, 2)


def test_ask_json_repairs_once_and_tells_the_model_what_was_wrong():
    provider = Scripted('{"a": "not a number"}', '{"a": 6}')
    assert ask_json(provider, "s", "u", Answer, "main", 10) == Answer(a=6)
    assert "invalid" in provider.seen[1][-1]["content"]


def test_ask_json_raises_after_a_failed_repair():
    with pytest.raises(LLMOutputError, match="Answer"):
        ask_json(Scripted("nope", "still nope"), "s", "u", Answer, "main", 10)
