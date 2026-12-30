"""The AI preferences and the providers' API keys (in the system's keyring).

Nothing is sent anywhere until AI is turned on (ai_enabled) in
Preferences > AI; inline suggestions need their own switch.
"""
import logging
import os

from rinca.ai import providers

log = logging.getLogger(__name__)

KEY_SERVICE = "Rinca Edit AI"

PREF_ENABLED = "ai_enabled"
PREF_PROVIDER = "ai_provider"
PREF_INLINE = "ai_inline_enabled"
PREF_INLINE_DELAY = "ai_inline_delay"
PREF_SEND_FILE = "ai_chat_include_file"
PREF_EFFORT = "ai_effort"

DEFAULTS = {
    PREF_ENABLED: False,
    PREF_PROVIDER: providers.ANTHROPIC,
    PREF_INLINE: False,
    PREF_INLINE_DELAY: 700,
    PREF_SEND_FILE: True,
    PREF_EFFORT: "medium",
}


def _get(prefs, name):
    value = prefs.get(name) if prefs is not None else None
    if value is None:
        value = DEFAULTS.get(name)
    return value


def enabled(prefs):
    return bool(_get(prefs, PREF_ENABLED))


def provider_name(prefs):
    name = _get(prefs, PREF_PROVIDER)
    return name if name in providers.PROVIDERS else providers.ANTHROPIC


def model_pref(name, kind):
    return f"ai_{name}_{kind}_model"


def base_url_pref(name):
    return f"ai_{name}_base_url"


def model(prefs, kind="chat", name=None):
    name = name or provider_name(prefs)
    value = prefs.get(model_pref(name, kind)) if prefs is not None else None
    return value or providers.PROVIDERS[name][f"{kind}_model"]


def base_url(prefs, name=None):
    name = name or provider_name(prefs)
    value = prefs.get(base_url_pref(name)) if prefs is not None else None
    return value or providers.PROVIDERS[name]["base_url"]


def all_prefs():
    names = set(DEFAULTS)
    for name in providers.PROVIDERS:
        names |= {model_pref(name, "chat"), model_pref(name, "inline"), base_url_pref(name)}
    return names


# API keys --------------------------------------------------------------------

def _backend():
    from rinca import server_passwords
    return server_passwords._keyring()


def env_key(name):
    """The key in the provider's environment variable (OPENAI_API_KEY...),
    if one is set; Claude's is read by its SDK itself."""
    variable = providers.info(name).get("key_env")
    if not variable or name == providers.ANTHROPIC:
        return None
    from rinca import environ
    try:
        env = environ.user_environment()
    except Exception:  # noqa: BLE001
        env = os.environ
    return env.get(variable) or None


def api_key(name):
    """The stored key, else the one in the environment."""
    return stored_key(name) or env_key(name)


def stored_key(name):
    backend = _backend()
    if backend is None:
        return None
    try:
        return backend.get_password(KEY_SERVICE, name)
    except Exception as error:  # noqa: BLE001 (locked, dismissed, D-Bus gone)
        log.warning("reading the %s key from the keyring failed: %s", name, error)
        return None


def set_api_key(name, key):
    """Stores (or with an empty key removes) the key; False if that failed."""
    backend = _backend()
    if backend is None:
        return False
    try:
        if key:
            backend.set_password(KEY_SERVICE, name, key)
        else:
            try:
                backend.delete_password(KEY_SERVICE, name)
            except Exception:  # noqa: BLE001 (none stored)
                pass
    except Exception as error:  # noqa: BLE001
        log.warning("storing the %s key in the keyring failed: %s", name, error)
        return False
    return True


def keyring_available():
    return _backend() is not None


def make_provider(prefs, name=None):
    name = name or provider_name(prefs)
    return providers.make(name, api_key=api_key(name), base_url=base_url(prefs, name)
                          if name != providers.ANTHROPIC else (prefs.get(base_url_pref(name)) or None))


def list_models(prefs, name=None, key=None, url=None):
    """The provider's models from its server (raises ProviderError)."""
    name = name or provider_name(prefs)
    return providers.list_models(name, api_key=key if key is not None else api_key(name),
                                 base_url=url or base_url(prefs, name))
