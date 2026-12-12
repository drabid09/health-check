"""Model providers behind one small interface.

    provider.available()                         -> bool
    provider.generate(system, user, schema)      -> (dict, meta)

`schema` is a Pydantic model; the returned dict has been validated against it.
Add a provider by subclassing Provider and registering it in get_provider().
When no provider is configured the platform still runs: stages produce their
structured checks and say plainly that no model analysis was generated.
"""
import os
import re
from pathlib import Path

from ..config import settings


class ProviderError(Exception):
    pass


# A screen, not a guarantee: catches common direct identifiers before text leaves the machine.
_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[redacted-email]"),
    (re.compile(r"(?<!\d)(?:\+?977[\s-]?)?9[678]\d{8}(?!\d)"), "[redacted-phone]"),
    (re.compile(r"\+\d{1,3}[\s-]?\d{6,12}(?!\d)"), "[redacted-phone]"),
    (re.compile(r"(?<![\d.])\d{9,}(?!\d|\.\d)"), "[redacted-number]"),
]


def redact(text):
    """Remove emails, phone numbers and long identifier-like numbers. Returns (text, count)."""
    total = 0
    for pattern, label in _PATTERNS:
        text, n = pattern.subn(label, text)
        total += n
    return text, total


class Provider:
    name = "none"

    def available(self):
        return False

    def describe(self):
        return "No analytical model configured"

    def generate(self, system, user, schema):
        raise ProviderError("No analytical model is configured.")


class AnthropicProvider(Provider):
    name = "anthropic"
    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, client=None):
        self._client = client

    def available(self):
        if self._client is not None:
            return True
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return True
        # `ant auth login` stores a profile the SDK picks up with no environment variable.
        profile_dir = Path.home() / ".config" / "anthropic"
        return profile_dir.is_dir() and any(profile_dir.iterdir())

    def describe(self):
        return "Claude (%s, effort %s)" % (settings.llm_model, settings.llm_effort)

    def client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()
        return self._client

    def generate(self, system, user, schema):
        import anthropic

        redactions = 0
        if settings.llm_redact_identifiers:
            user, redactions = redact(user)
        kwargs = dict(
            model=settings.llm_model,
            max_tokens=settings.llm_max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
            output_config={"effort": settings.llm_effort},
        )
        client = self.client()
        try:
            # Streaming keeps long analytical responses clear of HTTP timeouts.
            if settings.llm_refusal_fallback:
                # If a safety classifier declines the request, the API re-runs it on a fallback model.
                ctx = client.beta.messages.stream(betas=[self.FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                ctx = client.messages.stream(**kwargs)
            with ctx as stream:
                message = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Claude credentials were rejected. Run `ant auth login` or set ANTHROPIC_API_KEY.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError("These Claude credentials are not permitted to use %s." % settings.llm_model) from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError("Model %s was not found. Check CHI_LLM_MODEL." % settings.llm_model) from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Claude rate limit reached after retries. Try again shortly.") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError("Claude rejected the request: %s" % exc.message) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError("Claude API error %s: %s" % (exc.status_code, exc.message)) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Could not reach the Claude API. Check the network connection.") from exc

        if message.stop_reason == "refusal":
            raise ProviderError("The model declined this request; no analysis was generated.")
        if message.stop_reason == "max_tokens":
            raise ProviderError("The analysis was cut off at the output limit. Raise CHI_LLM_MAX_TOKENS and re-run.")
        text = "".join(b.text for b in message.content if b.type == "text")
        try:
            parsed = schema.model_validate_json(text)
        except Exception as exc:
            raise ProviderError("The model's output did not match the expected structure: %s" % str(exc)[:300]) from exc
        usage = getattr(message, "usage", None)
        meta = {
            "provider": self.name, "model": getattr(message, "model", settings.llm_model),
            "request_id": getattr(message, "_request_id", None), "redactions": redactions,
            "input_tokens": getattr(usage, "input_tokens", None), "output_tokens": getattr(usage, "output_tokens", None),
        }
        return parsed.model_dump(), meta


_provider = None


def get_provider():
    global _provider
    if _provider is None:
        _provider = AnthropicProvider() if settings.llm_provider == "anthropic" else Provider()
    return _provider


def set_provider(provider):
    """Swap the provider (tests, or wiring a different vendor)."""
    global _provider
    _provider = provider
