"""LLM access behind one small interface, so no other code knows which provider is in use.

Groq and Gemini both offer an OpenAI-compatible endpoint, so one class covers both. API keys are read
from the environment and are never written to the cache, a trace or an error message.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, TypeVar, cast

import httpx
from pydantic import BaseModel, ValidationError

Tier = Literal["main", "fast"]
Message = dict[str, str]
SchemaT = TypeVar("SchemaT", bound=BaseModel)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_CACHE_DIR = Path(".llm_cache")
CACHE_DIR_VARIABLE = "INSIGHTPILOT_LLM_CACHE"  # the container points this at its writable var/ folder
LOGGER = logging.getLogger(__name__)
REQUEST_TIMEOUT_SECONDS = 30.0
# Groq's free tier allows 8K tokens a minute and counts max_tokens up front, so one root-cause run can hit
# the limit several times. Each wait is short, and a refused request uses no tokens.
MAX_ATTEMPTS = 6
RETRY_MARGIN_SECONDS = 0.5
DEFAULT_RETRY_WAIT_SECONDS = 2.0
# A per-minute limit clears within a minute. A longer wait means a daily limit, so give up and fall back.
MAX_RETRY_WAIT_SECONDS = 65.0
MAX_ERROR_CHARS = 200
# Groq refuses with HTTP 400 when JSON mode cannot parse the model's output. The prompt still asks for JSON, and
# parse_json_object tolerates text around it, so one retry without JSON mode often succeeds.
# gpt-oss can also try a native function call when a prompt lists tools, which Groq refuses the same way.
NATIVE_TOOL_REJECTION = "but model called a tool"
JSON_MODE_FAILURES = ("Failed to generate JSON", "Failed to validate JSON", NATIVE_TOOL_REJECTION)


class LLMError(Exception):
    """Base class for expected LLM failures."""


class LLMConfigError(LLMError):
    """The environment names a provider but does not fully configure it."""


class LLMUnavailableError(LLMError):
    """No provider could answer: timeouts, rate limits, or a refused request."""


class LLMOutputError(LLMError):
    """A provider answered, but not with JSON that fits the expected schema, even after a repair attempt."""


@dataclass(frozen=True)
class LLMReply:
    text: str
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached: bool = False


class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...

    def model_for(self, tier: Tier) -> str: ...

    def complete(self, messages: Sequence[Message], tier: Tier, max_tokens: int) -> LLMReply: ...


@dataclass
class OpenAICompatibleProvider:
    """Calls any endpoint with the OpenAI chat-completions shape."""

    name: str
    base_url: str
    api_key: str = field(repr=False)
    models: Mapping[Tier, str]
    json_mode: bool = True
    transport: httpx.BaseTransport | None = field(default=None, repr=False)
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def model_for(self, tier: Tier) -> str:
        return self.models[tier]

    def complete(self, messages: Sequence[Message], tier: Tier, max_tokens: int) -> LLMReply:
        body: dict[str, object] = {
            "model": self.models[tier],
            "messages": list(messages),
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS, transport=self.transport) as client:
            return self._post_with_retries(client, body)

    def _post_with_retries(self, client: httpx.Client, body: dict[str, object]) -> LLMReply:
        failure = "no attempt made"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            wait, failure, reply = self._attempt(client, body)
            if reply is not None:
                return reply
            json_failed = any(text in failure for text in JSON_MODE_FAILURES)
            native_retry = (
                NATIVE_TOOL_REJECTION in failure
                and self.name == "groq"
                and str(body["model"]).startswith("openai/gpt-oss-")
                and body.get("reasoning_effort") != "low"
            )
            if attempt < MAX_ATTEMPTS and (native_retry or (json_failed and "response_format" in body)):
                body = {key: value for key, value in body.items() if key != "response_format"}
                if native_retry:
                    body["reasoning_effort"] = "low"
                    body["messages"] = [
                        *cast(list[Message], body["messages"]),
                        {
                            "role": "user",
                            "content": "Return only the requested JSON object without invoking tools.",
                        },
                    ]
                continue
            if wait is None or wait > MAX_RETRY_WAIT_SECONDS or attempt == MAX_ATTEMPTS:
                break
            self.sleep(wait)
        raise LLMUnavailableError(f"{self.name}: {failure}")

    def _attempt(self, client: httpx.Client, body: dict[str, object]) -> tuple[float | None, str, LLMReply | None]:
        """Return (seconds to wait before retrying or None, failure text, reply if it worked)."""
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            response = client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as error:
            return DEFAULT_RETRY_WAIT_SECONDS, type(error).__name__, None
        if response.status_code == httpx.codes.OK:
            return None, "", self._parse_reply(response, str(body["model"]))
        failure = f"HTTP {response.status_code}: {self._error_text(response)}"
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS or response.status_code >= 500:
            return _retry_after_seconds(response), failure, None
        return None, failure, None

    def _parse_reply(self, response: httpx.Response, model: str) -> LLMReply:
        try:
            payload = response.json()
            text = payload["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LLMUnavailableError(f"{self.name}: the reply had an unexpected shape") from error
        usage = payload.get("usage") or {}
        return LLMReply(
            text=text,
            provider=self.name,
            model=model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )

    def _error_text(self, response: httpx.Response) -> str:
        try:
            message = str(response.json()["error"]["message"])
        except (ValueError, KeyError, TypeError):
            message = "no error message"
        # Traces may be committed for evaluation, so drop the account's organisation ID as well as the key.
        message = _ORGANISATION.sub("org_[redacted]", message.replace(self.api_key, "[redacted]"))
        return message[:MAX_ERROR_CHARS]


_DURATION = re.compile(r"(?:(\d+)m)?(\d+(?:\.\d+)?)s\b")
_TRY_AGAIN = re.compile(r"try again in ((?:\d+m)?\d+(?:\.\d+)?s)", re.I)
_ORGANISATION = re.compile(r"\borg_[A-Za-z0-9]+")


def _seconds(text: str) -> float | None:
    """Read '7.66s' or '1m2.5s', the format Groq uses."""
    match = _DURATION.fullmatch(text.strip())
    if match is None:
        return None
    return int(match[1] or 0) * 60 + float(match[2])


def _retry_after_seconds(response: httpx.Response) -> float:
    """The longest wait any of Groq's hints asks for: the Retry-After header, the token reset, or the message."""
    waits = [DEFAULT_RETRY_WAIT_SECONDS]
    try:
        waits.append(float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        pass
    reset = _seconds(response.headers.get("x-ratelimit-reset-tokens", ""))
    if reset is not None:
        waits.append(reset)
    try:
        hint = _TRY_AGAIN.search(str(response.json()["error"]["message"]))
    except (ValueError, KeyError, TypeError):
        hint = None
    if hint is not None:
        waits.append(_seconds(hint[1]) or 0.0)
    return max(waits) + RETRY_MARGIN_SECONDS


@dataclass
class CachedProvider:
    """Answers repeated prompts from disk, so prompt debugging and re-runs do not spend free-tier quota."""

    inner: LLMProvider
    cache_dir: Path = DEFAULT_CACHE_DIR

    @property
    def name(self) -> str:
        return self.inner.name

    def model_for(self, tier: Tier) -> str:
        return self.inner.model_for(tier)

    def _path(self, messages: Sequence[Message], tier: Tier, max_tokens: int) -> Path:
        key = {"model": self.model_for(tier), "messages": list(messages), "max_tokens": max_tokens}
        digest = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def complete(self, messages: Sequence[Message], tier: Tier, max_tokens: int) -> LLMReply:
        path = self._path(messages, tier, max_tokens)
        if path.is_file():
            saved = json.loads(path.read_text(encoding="utf-8"))
            return LLMReply(cached=True, **saved)
        reply = self.inner.complete(messages, tier, max_tokens)
        saved = {
            "text": reply.text,
            "provider": reply.provider,
            "model": reply.model,
            "prompt_tokens": reply.prompt_tokens,
            "completion_tokens": reply.completion_tokens,
        }
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        except OSError as error:  # the cache only saves tokens; an unwritable folder must not fail the answer
            LOGGER.warning("LLM cache not written to %s: %s", self.cache_dir, type(error).__name__)
        return reply


@dataclass
class FallbackProvider:
    """Tries each provider in order, and only fails when all of them have."""

    providers: Sequence[LLMProvider]
    name: str = "fallback"

    def model_for(self, tier: Tier) -> str:
        return self.providers[0].model_for(tier)

    def complete(self, messages: Sequence[Message], tier: Tier, max_tokens: int) -> LLMReply:
        failures: list[str] = []
        for provider in self.providers:
            try:
                return provider.complete(messages, tier, max_tokens)
            except LLMUnavailableError as error:
                failures.append(str(error))
        raise LLMUnavailableError("; ".join(failures) or "no provider is configured")


def _provider_models(env: Mapping[str, str], prefix: str) -> dict[Tier, str]:
    """Read the two model names. They come from the environment because free-tier model lists change."""
    main, fast = env.get(f"{prefix}_MODEL_MAIN"), env.get(f"{prefix}_MODEL_FAST")
    if not main or not fast:
        raise LLMConfigError(f"{prefix}_API_KEY is set, but {prefix}_MODEL_MAIN or {prefix}_MODEL_FAST is missing.")
    return {"main": main, "fast": fast}


def provider_from_env(
    env: Mapping[str, str] | None = None, cache_dir: Path | None = DEFAULT_CACHE_DIR
) -> LLMProvider | None:
    """Build the configured providers, Groq first. Returns None when no key is set."""
    source = os.environ if env is None else env
    providers: list[LLMProvider] = []
    if source.get("GROQ_API_KEY"):
        models = _provider_models(source, "GROQ")
        providers.append(OpenAICompatibleProvider("groq", GROQ_BASE_URL, source["GROQ_API_KEY"], models))
    if source.get("GEMINI_API_KEY"):
        models = _provider_models(source, "GEMINI")
        # Gemini's OpenAI-compatibility page does not document json_object mode, so rely on the prompt and parser.
        providers.append(
            OpenAICompatibleProvider("gemini", GEMINI_BASE_URL, source["GEMINI_API_KEY"], models, json_mode=False)
        )
    if not providers:
        return None
    if cache_dir is DEFAULT_CACHE_DIR and source.get(CACHE_DIR_VARIABLE):
        cache_dir = Path(source[CACHE_DIR_VARIABLE])
    if cache_dir is not None:
        providers = [CachedProvider(provider, cache_dir) for provider in providers]
    return providers[0] if len(providers) == 1 else FallbackProvider(providers)


def parse_json_object(text: str) -> dict[str, object]:
    """Read one JSON object from a reply, tolerating code fences or text around it."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("the reply contains no JSON object")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("the reply is not a JSON object")
    return parsed


def _short_error(error: Exception) -> str:
    return re.sub(r"\s+", " ", str(error))[: MAX_ERROR_CHARS * 2]


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    cached_calls: int = 0

    def add(self, reply: LLMReply) -> None:
        self.calls += 1
        self.cached_calls += int(reply.cached)
        self.prompt_tokens += reply.prompt_tokens
        self.completion_tokens += reply.completion_tokens


def ask_json(
    provider: LLMProvider,
    system: str,
    user: str,
    schema: type[SchemaT],
    tier: Tier,
    max_tokens: int,
    usage: TokenUsage | None = None,
) -> SchemaT:
    """Ask for JSON that fits ``schema``. An invalid reply gets one repair attempt, then raises LLMOutputError."""
    tally = usage if usage is not None else TokenUsage()
    messages: list[Message] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    reply = provider.complete(messages, tier, max_tokens)
    tally.add(reply)
    try:
        return schema.model_validate(parse_json_object(reply.text))
    except (ValueError, ValidationError) as error:
        repair = f"That reply was invalid: {_short_error(error)}. Return only the corrected JSON object."
    messages = [*messages, {"role": "assistant", "content": reply.text}, {"role": "user", "content": repair}]
    retry = provider.complete(messages, tier, max_tokens)
    tally.add(retry)
    try:
        return schema.model_validate(parse_json_object(retry.text))
    except (ValueError, ValidationError) as error:
        raise LLMOutputError(f"{schema.__name__}: {_short_error(error)}") from error


def describe_provider(provider: LLMProvider) -> str:
    return f"{provider.name} (main={provider.model_for('main')}, fast={provider.model_for('fast')})"
