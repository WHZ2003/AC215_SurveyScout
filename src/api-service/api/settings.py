"""Settings of the API service, read from the environment (docker-compose.yml sets them).

Providers are chosen automatically from the keys that are present, and can be forced:

    LLM_PROVIDER        auto | openai | deepseek | offline
                        auto: openai when OPENAI_API_KEY is set, else deepseek when
                        DEEPSEEK_API_KEY is set, else offline
    RELEVANCE_PROVIDER  auto | jev | llm | offline
                        auto: jev when TYPESAFE_API_KEY is set, else the LLM when there is one
"""

import os
from dataclasses import dataclass

from api.harness.llm import DEEPSEEK_URL


@dataclass(frozen=True)
class Settings:
    """Where the library is and which models to use."""

    mcp_url: str
    llm_provider: str
    relevance_provider: str
    openai_model: str
    jev_model: str
    allowed_origins: list[str]
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = DEEPSEEK_URL

    @classmethod
    def from_env(cls) -> "Settings":
        """Read the settings and resolve 'auto' from the keys that are set."""
        has_openai = bool(os.environ.get("OPENAI_API_KEY"))
        has_deepseek = bool(os.environ.get("DEEPSEEK_API_KEY"))
        has_jev = bool(os.environ.get("TYPESAFE_API_KEY"))
        llm = os.environ.get("LLM_PROVIDER", "auto")
        if llm == "auto":
            llm = "openai" if has_openai else ("deepseek" if has_deepseek else "offline")
        relevance = os.environ.get("RELEVANCE_PROVIDER", "auto")
        if relevance == "auto":
            relevance = "jev" if has_jev else ("llm" if llm != "offline" else "offline")
        origins = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
        return cls(
            mcp_url=os.environ.get("MCP_URL", "http://mcp-service:8080/mcp"),
            llm_provider=llm,
            relevance_provider=relevance,
            openai_model=os.environ.get("OPENAI_MODEL", "gpt-5.6-luna"),
            jev_model=os.environ.get("JEV_MODEL", "jev-latest"),
            allowed_origins=[o.strip() for o in origins.split(",") if o.strip()],
            deepseek_model=os.environ.get("DEEPSEEK_MODEL") or "deepseek-chat",
            deepseek_base_url=os.environ.get("DEEPSEEK_BASE_URL") or DEEPSEEK_URL,
        )
