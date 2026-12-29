"""The AI providers: Anthropic (Claude, through the official SDK), any
OpenAI-compatible server (chat completions), and Ollama for local models.

A provider streams one answer: stream(request, on_text, cancelled) calls
on_text with each piece of text as it comes, returns a Result and raises
ProviderError. It runs on a worker thread (worker.py); cancelled() is
polled between pieces.
"""
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field

ANTHROPIC = "anthropic"
OPENAI = "openai"
OLLAMA = "ollama"

PROVIDERS = {
    ANTHROPIC: {"label": "Anthropic (Claude)", "base_url": "",
                "chat_model": "claude-opus-5-6", "inline_model": "claude-haiku-5-5",
                "models": ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2",
                           "claude-opus-5-5"]},
    OPENAI: {"label": "OpenAI-compatible server", "base_url": "https://api.openai.com/v1",
             "chat_model": "", "inline_model": "", "models": []},
    OLLAMA: {"label": "Ollama (local models)", "base_url": "http://localhost:11434",
             "chat_model": "qwen2.5-coder:7b", "inline_model": "qwen2.5-coder:1.5b", "models": []},
}

# Claude models that take server-side refusal fallbacks (fallbacks: "default").
FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-6", "claude-opus-5-5", "claude-opus-5",
                   "claude-sonnet-5-6", "claude-sonnet-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ProviderError(Exception):
    pass


@dataclass
class Request:
    """messages: [{"role": "user"|"assistant", "content": str}]."""
    messages: list
    system: str = ""
    model: str = ""
    max_tokens: int = 16000
    effort: str = "medium"  # Claude's output_config.effort
    fast: bool = False  # latency first: no thinking where the model allows that (Claude Haiku 5.5)
    temperature: float = None  # other providers only
    stop: list = field(default_factory=list)


@dataclass
class Result:
    text: str = ""
    stop_reason: str = ""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    note: str = ""  # e.g. that a fallback model answered


class AnthropicProvider:
    """Claude through the anthropic SDK. Credentials: the key given (from
    the keyring), else what the SDK finds itself (ANTHROPIC_API_KEY, an
    `ant auth login` profile)."""

    name = ANTHROPIC

    def __init__(self, api_key=None, base_url=None, client_factory=None):
        self.api_key = api_key or None
        self.base_url = base_url or None
        self._client_factory = client_factory
        self._client = None

    def client(self):
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                try:
                    import anthropic
                except ImportError as exc:
                    raise ProviderError("The anthropic package is not installed (pip install anthropic).") from exc
                kwargs = {}
                if self.api_key:
                    kwargs["api_key"] = self.api_key
                if self.base_url:
                    kwargs["base_url"] = self.base_url
                self._client = anthropic.Anthropic(**kwargs)
        return self._client

    def params(self, request):
        params = {"model": request.model, "max_tokens": request.max_tokens, "messages": request.messages}
        if request.system:
            # The stable part first, cached across a conversation's turns.
            params["system"] = [{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}]
        if request.effort:
            params["output_config"] = {"effort": request.effort}
        if request.stop:
            params["stop_sequences"] = list(request.stop)
        if request.fast and request.model.startswith("claude-haiku-5") and request.effort in ("low", "medium", "high"):
            params["thinking"] = {"type": "disabled"}
        if request.model in FALLBACK_MODELS:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def stream(self, request, on_text, cancelled):
        try:
            import anthropic
        except ImportError as exc:
            raise ProviderError("The anthropic package is not installed (pip install anthropic).") from exc
        client = self.client()
        params = self.params(request)
        try:
            with client.beta.messages.stream(**params) as stream:
                for text in stream.text_stream:
                    if cancelled():
                        return Result(stop_reason="cancelled")
                    on_text(text)
                message = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Claude: the API key was not accepted. Set one in Preferences > AI, or sign in "
                                "with `ant auth login`.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError(f"Claude: permission denied ({exc.message}).") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(f"Claude: unknown model {request.model!r}.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Claude: rate limited, try again in a moment.") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Claude: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Claude: server error {exc.status_code}.") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Claude: no connection to the API.") from exc
        except anthropic.AnthropicError as exc:
            # Also no credentials at all (the client can't find any).
            raise ProviderError(f"Claude: {exc}") from exc
        result = Result(stop_reason=message.stop_reason or "", model=getattr(message, "model", request.model),
                        input_tokens=getattr(message.usage, "input_tokens", 0) or 0,
                        output_tokens=getattr(message.usage, "output_tokens", 0) or 0)
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            explanation = getattr(details, "explanation", None) if details else None
            result.note = "Claude declined this request." + (f" {explanation}" if explanation else "")
        elif result.model and result.model != request.model:
            result.note = f"Answered by {result.model}."
        return result


def _post_lines(url, body, headers, cancelled, timeout=600):
    """POST JSON; yields the response's lines as they arrive."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        response = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        try:
            detail = json.loads(detail).get("error", detail)
            if isinstance(detail, dict):
                detail = detail.get("message", str(detail))
        except (ValueError, AttributeError):
            pass
        raise ProviderError(f"{url}: HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ProviderError(f"No connection to {url}: {getattr(exc, 'reason', exc)}") from exc
    with response:
        for raw in response:
            if cancelled():
                return
            yield raw.decode("utf-8", "replace").rstrip("\r\n")


class OpenAIProvider:
    """Any server speaking OpenAI's chat completions (with streaming)."""

    name = OPENAI

    def __init__(self, api_key=None, base_url=None):
        self.api_key = api_key or ""
        self.base_url = (base_url or PROVIDERS[OPENAI]["base_url"]).rstrip("/")

    def stream(self, request, on_text, cancelled):
        if not request.model:
            raise ProviderError("Choose a model for the OpenAI-compatible server in Preferences > AI.")
        messages = ([{"role": "system", "content": request.system}] if request.system else []) + request.messages
        body = {"model": request.model, "messages": messages, "stream": True, "max_tokens": request.max_tokens}
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.stop:
            body["stop"] = list(request.stop)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        result = Result(model=request.model)
        for line in _post_lines(self.base_url + "/chat/completions", body, headers, cancelled):
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                continue
            for choice in chunk.get("choices") or ():
                text = (choice.get("delta") or {}).get("content")
                if text:
                    on_text(text)
                if choice.get("finish_reason"):
                    result.stop_reason = choice["finish_reason"]
        if cancelled():
            result.stop_reason = "cancelled"
        return result


class OllamaProvider:
    name = OLLAMA

    def __init__(self, api_key=None, base_url=None):
        self.base_url = (base_url or PROVIDERS[OLLAMA]["base_url"]).rstrip("/")

    def stream(self, request, on_text, cancelled):
        if not request.model:
            raise ProviderError("Choose an Ollama model in Preferences > AI.")
        messages = ([{"role": "system", "content": request.system}] if request.system else []) + request.messages
        options = {"num_predict": request.max_tokens}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.stop:
            options["stop"] = list(request.stop)
        body = {"model": request.model, "messages": messages, "stream": True, "options": options}
        result = Result(model=request.model)
        for line in _post_lines(self.base_url + "/api/chat", body, {}, cancelled):
            if not line.strip():
                continue
            try:
                chunk = json.loads(line)
            except ValueError:
                continue
            if chunk.get("error"):
                raise ProviderError(f"Ollama: {chunk['error']}")
            text = (chunk.get("message") or {}).get("content")
            if text:
                on_text(text)
            if chunk.get("done"):
                result.stop_reason = chunk.get("done_reason") or "stop"
                result.input_tokens = chunk.get("prompt_eval_count") or 0
                result.output_tokens = chunk.get("eval_count") or 0
                break
        if cancelled():
            result.stop_reason = "cancelled"
        return result


def ollama_models(base_url=None, timeout=3):
    """The models an Ollama server has (for the preferences)."""
    url = (base_url or PROVIDERS[OLLAMA]["base_url"]).rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return [m.get("name") for m in json.load(response).get("models") or () if m.get("name")]
    except (OSError, ValueError, urllib.error.URLError):
        return []


def make(name, api_key=None, base_url=None):
    cls = {ANTHROPIC: AnthropicProvider, OPENAI: OpenAIProvider, OLLAMA: OllamaProvider}.get(name)
    if cls is None:
        raise ProviderError(f"Unknown AI provider {name!r}")
    return cls(api_key=api_key, base_url=base_url)
