"""Model providers behind one small interface.

    provider.available()                         -> bool
    provider.generate(system, user, schema)      -> (dict, meta)

`schema` is a Pydantic model; the returned dict has been validated against it.
Add a provider by subclassing Provider and registering it in get_provider().
When no provider is configured the platform still runs: stages produce their
structured checks and say plainly that no model analysis was generated.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from ..config import settings


class ProviderError(Exception):
    """`transient` says whether trying again in a moment could help (a timeout, an overloaded service) or not
    (credentials rejected, the plan's usage limit reached, a malformed request)."""

    def __init__(self, message, transient=False):
        super().__init__(message)
        self.transient = transient


# Words in an error from the Claude tool that mean "not now, and not in the next minute either".
_NOT_NOW = ("limit", "quota", "credit", "billing", "authenticate", "login", "log in", "unauthorized", "forbidden", "invalid api key",
            "oauth", "permission")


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
            raise ProviderError("Claude rate limit reached after retries. Try again shortly.", transient=True) from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError("Claude rejected the request: %s" % exc.message) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError("Claude API error %s: %s" % (exc.status_code, exc.message), transient=exc.status_code >= 500) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Could not reach the Claude API. Check the network connection.", transient=True) from exc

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


class ClaudeCodeProvider(Provider):
    """Claude through the Claude Code command-line tool, signed in with a Claude subscription. No API key.

    Locally the tool uses its own sign-in (`claude`, then /login). In automation it reads a long-lived
    token from CLAUDE_CODE_OAUTH_TOKEN, created once with `claude setup-token`.

    The tool is an agent, so it is locked down for this use: every built-in tool is disabled, no MCP
    servers, skills or settings are loaded, nothing is saved, and it runs in an empty directory. It can
    only read the prompt and return text.
    """
    name = "claude_code"

    def __init__(self, binary=None):
        self.binary = binary or os.environ.get("CHI_CLAUDE_CODE_BIN", "claude")
        self._ready = None

    def _env(self):
        # Start from a clean environment so a parent Claude Code session's settings are not inherited.
        keep = ("HOME", "PATH", "USER", "LANG", "LC_ALL", "TMPDIR", "CLAUDE_CODE_OAUTH_TOKEN", "HTTPS_PROXY", "NO_PROXY",
                "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS")
        return {k: os.environ[k] for k in keep if os.environ.get(k)}

    def available(self):
        if self._ready is None:
            self._ready = False
            if shutil.which(self.binary):
                if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
                    self._ready = True
                else:
                    try:
                        out = subprocess.run([self.binary, "auth", "status"], capture_output=True, text=True, timeout=30, env=self._env())
                        self._ready = bool(json.loads(out.stdout or "{}").get("loggedIn"))
                    except Exception:
                        self._ready = False
        return self._ready

    def describe(self):
        return "Claude via Claude Code sign-in (%s, effort %s)" % (settings.claude_code_model, settings.llm_effort)

    def generate(self, system, user, schema):
        """One answer, trying again after a short wait when the failure is the kind that passes by itself."""
        attempts = max(1, int(os.environ.get("CHI_LLM_ATTEMPTS", "3")))
        wait = float(os.environ.get("CHI_LLM_RETRY_WAIT", "20"))
        for attempt in range(1, attempts + 1):
            try:
                return self._generate_once(system, user, schema)
            except ProviderError as exc:
                if not exc.transient or attempt == attempts:
                    raise
                time.sleep(wait * attempt)

    def _generate_once(self, system, user, schema):
        redactions = 0
        if settings.llm_redact_identifiers:
            user, redactions = redact(user)
        cmd = [self.binary, "-p", "--output-format", "json", "--json-schema", json.dumps(schema.model_json_schema()),
               "--system-prompt", system, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
               "--disable-slash-commands", "--no-session-persistence",
               "--model", settings.claude_code_model, "--effort", settings.llm_effort]
        with tempfile.TemporaryDirectory(prefix="chi-claude-") as empty:
            try:
                proc = subprocess.run(cmd, input=user, capture_output=True, text=True, cwd=empty, env=self._env(),
                                      timeout=settings.claude_code_timeout)
            except subprocess.TimeoutExpired as exc:
                raise ProviderError("Claude Code did not answer within %d seconds." % settings.claude_code_timeout, transient=True) from exc
            except OSError as exc:
                raise ProviderError("Could not run the Claude Code tool: %s" % exc) from exc
        start, end = proc.stdout.find("{"), proc.stdout.rfind("}")
        try:
            result = json.loads(proc.stdout[start:end + 1])
        except ValueError as exc:
            detail = (proc.stderr or proc.stdout)[:300]
            raise ProviderError("Claude Code returned no readable result: %s" % detail,
                                transient=not any(w in detail.lower() for w in _NOT_NOW)) from exc
        if result.get("is_error"):
            message = str(result.get("result") or result.get("terminal_reason") or "unknown error")
            not_now = any(w in message.lower() for w in _NOT_NOW)
            if "authenticate" in message.lower() or "login" in message.lower():
                message += " Sign in with `claude` then /login, or set CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`."
            raise ProviderError("Claude Code reported an error: %s" % message[:400], transient=not not_now)
        data = result.get("structured_output")
        if not isinstance(data, dict):
            text = str(result.get("result") or "").strip()
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)      # tolerate a fenced JSON answer
            try:
                data = json.loads(text)
            except ValueError as exc:
                raise ProviderError("Claude Code did not return structured output.", transient=True) from exc
        try:
            parsed = schema.model_validate(data)
        except Exception as exc:
            raise ProviderError("The model's output did not match the expected structure: %s" % str(exc)[:300], transient=True) from exc
        models = list((result.get("modelUsage") or {}).keys())
        usage = result.get("usage") or {}
        return parsed.model_dump(), {
            "provider": self.name, "model": ", ".join(models) or settings.claude_code_model, "redactions": redactions,
            "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
        }


_provider = None


def get_provider():
    global _provider
    if _provider is None:
        choice = settings.llm_provider
        if choice == "auto":
            # An API key if there is one; otherwise the Claude Code sign-in; otherwise structured checks only.
            api, cli = AnthropicProvider(), ClaudeCodeProvider()
            _provider = api if api.available() else (cli if cli.available() else Provider())
        elif choice == "anthropic":
            _provider = AnthropicProvider()
        elif choice == "claude_code":
            _provider = ClaudeCodeProvider()
        else:
            _provider = Provider()
    return _provider


def set_provider(provider):
    """Swap the provider (tests, or wiring a different vendor)."""
    global _provider
    _provider = provider
