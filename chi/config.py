"""Environment-based configuration. No secrets live in code; see .env.example."""
import os
from dataclasses import dataclass
from pathlib import Path

_SOURCE_ROOT = Path(__file__).resolve().parent.parent
# Home for data/ and var/: CHI_HOME if set, else the source checkout, else (installed as a package) the working directory.
ROOT = Path(os.environ["CHI_HOME"]) if os.environ.get("CHI_HOME") else (
    _SOURCE_ROOT if (_SOURCE_ROOT / "pyproject.toml").exists() else Path.cwd())


def _load_dotenv(path):
    """Minimal .env reader so local runs need no extra dependency. Real environment wins."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _flag(name, default):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    database_url: str
    reference_dir: Path
    index_path: Path
    country: str
    llm_provider: str          # "auto" | "anthropic" | "claude_code" | "none"
    claude_code_model: str
    claude_code_timeout: int
    llm_model: str
    llm_effort: str
    llm_max_tokens: int
    llm_refusal_fallback: bool
    llm_redact_identifiers: bool
    run_inline: bool           # run stages in the request thread (tests) instead of a worker thread
    max_upload_bytes: int


def load_settings():
    _load_dotenv(ROOT / ".env")
    var = ROOT / "var"
    var.mkdir(exist_ok=True)
    return Settings(
        database_url=os.environ.get("CHI_DATABASE_URL", "sqlite:///%s" % (var / "chi.sqlite")),
        reference_dir=Path(os.environ.get("CHI_REFERENCE_DIR", ROOT / "data" / "reference")),
        index_path=Path(os.environ.get("CHI_INDEX_PATH", var / "reference_index.sqlite")),
        country=os.environ.get("CHI_COUNTRY", "NPL"),
        llm_provider=os.environ.get("CHI_LLM_PROVIDER", "auto").lower(),
        claude_code_model=os.environ.get("CHI_CLAUDE_CODE_MODEL", "opus"),
        claude_code_timeout=int(os.environ.get("CHI_CLAUDE_CODE_TIMEOUT", "900")),
        llm_model=os.environ.get("CHI_LLM_MODEL", "claude-opus-5-5"),
        llm_effort=os.environ.get("CHI_LLM_EFFORT", "high"),
        llm_max_tokens=int(os.environ.get("CHI_LLM_MAX_TOKENS", "32000")),
        llm_refusal_fallback=_flag("CHI_LLM_REFUSAL_FALLBACK", True),
        llm_redact_identifiers=_flag("CHI_LLM_REDACT_IDENTIFIERS", True),
        run_inline=_flag("CHI_RUN_INLINE", False),
        max_upload_bytes=int(os.environ.get("CHI_MAX_UPLOAD_BYTES", str(2 * 1024 * 1024))),
    )


settings = load_settings()
