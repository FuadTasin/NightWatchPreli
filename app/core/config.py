import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip().strip("\"'")


@dataclass(frozen=True)
class Settings:
    llm_base_url: str = _env("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    llm_api_key: str = _env("LLM_API_KEY")
    llm_model: str = _env("LLM_MODEL", "openai/gpt-oss-120b")
    llm_timeout_seconds: float = float(_env("LLM_TIMEOUT_SECONDS", "5.0"))

    fallback_llm_base_url: str = _env("FALLBACK_LLM_BASE_URL").rstrip("/")
    fallback_llm_api_key: str = _env("FALLBACK_LLM_API_KEY")
    fallback_llm_model: str = _env("FALLBACK_LLM_MODEL")


settings = Settings()