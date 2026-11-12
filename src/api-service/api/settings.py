"""Settings of the API service, read from the environment (docker-compose.yml sets them).

Providers are chosen automatically from the keys that are present, and can be forced:

    LLM_PROVIDER        auto | deepseek | gemini | openai | offline
                        auto prefers DeepSeek, then Gemini, then OpenAI
    RELEVANCE_PROVIDER  auto | trained | jev | llm | offline
                        auto: trained when RELEVANCE_MODEL_URL is set, then jev/llm/offline
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Where the library is and which models to use."""

    mcp_url: str
    llm_provider: str
    relevance_provider: str
    openai_model: str
    jev_model: str
    allowed_origins: list[str]
    gemini_model: str = "gemini-3.5-flash"
    deepseek_model: str = "deepseek-flash"
    database_url: str = "sqlite://"
    relevance_model_url: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        """Read the settings and resolve 'auto' from the keys that are set."""
        has_openai = bool(os.environ.get("OPENAI_API_KEY"))
        has_gemini = bool(os.environ.get("GEMINI_API_KEY"))
        has_deepseek = bool(os.environ.get("DEEPSEEK_API_KEY"))
        has_jev = bool(os.environ.get("TYPESAFE_API_KEY"))
        relevance_model_url = os.environ.get("RELEVANCE_MODEL_URL", "").rstrip("/")
        llm = os.environ.get("LLM_PROVIDER", "auto")
        if llm == "auto":
            llm = (
                "deepseek"
                if has_deepseek
                else ("gemini" if has_gemini else ("openai" if has_openai else "offline"))
            )
        relevance = os.environ.get("RELEVANCE_PROVIDER", "auto")
        if relevance == "auto":
            relevance = (
                "trained"
                if relevance_model_url
                else (
                    "jev"
                    if has_jev
                    else ("llm" if llm in {"openai", "gemini", "deepseek"} else "offline")
                )
            )
        origins = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
        return cls(
            mcp_url=os.environ.get("MCP_URL", "http://mcp-service:8080/mcp"),
            llm_provider=llm,
            relevance_provider=relevance,
            openai_model=os.environ.get("OPENAI_MODEL", "gpt-5.6-luna"),
            jev_model=os.environ.get("JEV_MODEL", "jev-latest"),
            allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"),
            deepseek_model=os.environ.get("DEEPSEEK_MODEL", "deepseek-flash"),
            database_url=os.environ.get(
                "MEMORY_DATABASE_URL",
                os.environ.get("DATABASE_URL", "sqlite:///surveyscout-memory.sqlite"),
            ),
            relevance_model_url=relevance_model_url,
        )
