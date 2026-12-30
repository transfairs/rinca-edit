"""The AI providers: Anthropic (Claude, through the official SDK), OpenAI,
Azure OpenAI, Google Gemini, Mistral, DeepSeek, xAI, Groq and OpenRouter
(all through OpenAI's chat completions API, which each of them offers),
any other OpenAI-compatible server, and LM Studio and Ollama for local
models.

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
AZURE = "azure"
GEMINI = "gemini"
MISTRAL = "mistral"
DEEPSEEK = "deepseek"
XAI = "xai"
GROQ = "groq"
OPENROUTER = "openrouter"
COMPATIBLE = "compatible"
LMSTUDIO = "lmstudio"
OLLAMA = "ollama"

# kind: which API the provider speaks. key_env: where a key comes from when
# none is stored. local: runs on this computer (no key, models listed at
# once). own_limits: OpenAI's own servers, whose reasoning models want
# max_completion_tokens and take no temperature.
PROVIDERS = {
    ANTHROPIC: {"label": "Anthropic (Claude)", "kind": ANTHROPIC, "base_url": "", "key_env": "ANTHROPIC_API_KEY",
                "chat_model": "claude-opus-5-6", "inline_model": "claude-haiku-5-5",
                "models": ["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-fable-5-2",
                           "claude-opus-5-5"]},
    OPENAI: {"label": "OpenAI", "kind": OPENAI, "base_url": "https://api.openai.com/v1",
             "key_env": "OPENAI_API_KEY", "own_limits": True, "chat_model": "", "inline_model": "", "models": []},
    AZURE: {"label": "Azure OpenAI", "kind": OPENAI, "base_url": "", "key_env": "AZURE_OPENAI_API_KEY",
            "key_header": "api-key", "own_limits": True,
            "url_hint": "https://<resource>.openai.azure.com/openai/v1",
            "chat_model": "", "inline_model": "", "models": []},
    GEMINI: {"label": "Google Gemini", "kind": OPENAI,
             "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "key_env": "GEMINI_API_KEY",
             "chat_model": "", "inline_model": "", "models": []},
    MISTRAL: {"label": "Mistral", "kind": OPENAI, "base_url": "https://api.mistral.ai/v1",
              "key_env": "MISTRAL_API_KEY", "chat_model": "mistral-large-latest", "inline_model": "codestral-latest",
              "models": ["mistral-large-latest", "mistral-medium-latest", "codestral-latest",
                         "mistral-small-latest"]},
    DEEPSEEK: {"label": "DeepSeek", "kind": OPENAI, "base_url": "https://api.deepseek.com/v1",
               "key_env": "DEEPSEEK_API_KEY", "chat_model": "deepseek-chat", "inline_model": "deepseek-chat",
               "models": ["deepseek-chat", "deepseek-reasoner"]},
    XAI: {"label": "xAI (Grok)", "kind": OPENAI, "base_url": "https://api.x.ai/v1", "key_env": "XAI_API_KEY",
          "chat_model": "", "inline_model": "", "models": []},
    GROQ: {"label": "Groq", "kind": OPENAI, "base_url": "https://api.groq.com/openai/v1",
           "key_env": "GROQ_API_KEY", "chat_model": "", "inline_model": "", "models": []},
    OPENROUTER: {"label": "OpenRouter", "kind": OPENAI, "base_url": "https://openrouter.ai/api/v1",
                 "key_env": "OPENROUTER_API_KEY", "chat_model": "", "inline_model": "", "models": []},
    COMPATIBLE: {"label": "Other OpenAI-compatible server", "kind": OPENAI, "base_url": "",
                 "url_hint": "http://localhost:8000/v1", "chat_model": "", "inline_model": "", "models": []},
    LMSTUDIO: {"label": "LM Studio (local models)", "kind": OPENAI, "base_url": "http://localhost:1234/v1",
               "local": True, "chat_model": "", "inline_model": "", "models": []},
    OLLAMA: {"label": "Ollama (local models)", "kind": OLLAMA, "base_url": "http://localhost:11434", "local": True,
             "chat_model": "qwen2.5-coder:7b", "inline_model": "qwen2.5-coder:1.5b", "models": []},
}

# Longer answers than this go without a limit to OpenAI-compatible servers:
# their models' output limits differ, and a request above one fails.
OPENAI_LIMIT_UP_TO = 4096


def info(name):
    return PROVIDERS.get(name) or PROVIDERS[ANTHROPIC]


def kind(name):
    return info(name)["kind"]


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


def _auth_headers(api_key, key_header=None):
    if not api_key:
        return {}
    if key_header:
        return {key_header: api_key}
    return {"Authorization": f"Bearer {api_key}"}


class OpenAIProvider:
    """A server speaking OpenAI's chat completions (with streaming): OpenAI
    itself, and the others that offer the same API."""

    def __init__(self, api_key=None, base_url=None, name=COMPATIBLE):
        self.name = name
        self.info = info(name)
        self.api_key = api_key or ""
        self.base_url = (base_url or self.info["base_url"]).rstrip("/")

    def body(self, request):
        messages = ([{"role": "system", "content": request.system}] if request.system else []) + request.messages
        body = {"model": request.model, "messages": messages, "stream": True}
        own = self.info.get("own_limits")
        if request.max_tokens and request.max_tokens <= OPENAI_LIMIT_UP_TO:
            body["max_completion_tokens" if own else "max_tokens"] = request.max_tokens
        if request.temperature is not None and not own:
            body["temperature"] = request.temperature
        if request.stop:
            body["stop"] = list(request.stop)
        if own:
            body["stream_options"] = {"include_usage": True}
        return body

    def stream(self, request, on_text, cancelled):
        label = self.info["label"]
        if not self.base_url:
            raise ProviderError(f"{label}: enter the server's address in Preferences > AI.")
        if not request.model:
            raise ProviderError(f"{label}: choose a model in Preferences > AI.")
        headers = _auth_headers(self.api_key, self.info.get("key_header"))
        if self.name == OPENROUTER:
            headers["X-Title"] = "Rinca Edit"
        result = Result(model=request.model)
        for line in _post_lines(self.base_url + "/chat/completions", self.body(request), headers, cancelled):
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
            usage = chunk.get("usage")
            if usage:
                result.input_tokens = usage.get("prompt_tokens") or 0
                result.output_tokens = usage.get("completion_tokens") or 0
            if chunk.get("model"):
                result.model = chunk["model"]
        if cancelled():
            result.stop_reason = "cancelled"
        return result


class OllamaProvider:
    name = OLLAMA

    def __init__(self, api_key=None, base_url=None, name=OLLAMA):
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


def openai_models(base_url, api_key=None, key_header=None, timeout=5):
    """GET {base_url}/models (the OpenAI API's model list); raises
    ProviderError."""
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, headers=_auth_headers(api_key, key_header))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"{url}: HTTP {exc.code}") from exc
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ProviderError(f"No connection to {url}: {getattr(exc, 'reason', exc)}") from exc
    entries = data.get("data") if isinstance(data, dict) else data
    names = []
    for entry in entries or ():
        model_id = entry.get("id") if isinstance(entry, dict) else entry
        if isinstance(model_id, str) and model_id:
            names.append(model_id[len("models/"):] if model_id.startswith("models/") else model_id)
    return sorted(set(names), key=str.lower)


def list_models(name, api_key=None, base_url=None):
    """The models a provider offers, asked from its server; raises
    ProviderError. Claude's come from the list above."""
    provider_info = info(name)
    base_url = base_url or provider_info["base_url"]
    if provider_info["kind"] == ANTHROPIC:
        return list(provider_info["models"])
    if provider_info["kind"] == OLLAMA:
        return ollama_models(base_url)
    if not base_url:
        raise ProviderError(f"{provider_info['label']}: enter the server's address first.")
    return openai_models(base_url, api_key, provider_info.get("key_header"))


def make(name, api_key=None, base_url=None):
    provider_kind = PROVIDERS.get(name, {}).get("kind")
    if provider_kind == ANTHROPIC:
        return AnthropicProvider(api_key=api_key, base_url=base_url)
    if provider_kind == OPENAI:
        return OpenAIProvider(api_key=api_key, base_url=base_url, name=name)
    if provider_kind == OLLAMA:
        return OllamaProvider(base_url=base_url)
    raise ProviderError(f"Unknown AI provider {name!r}")
