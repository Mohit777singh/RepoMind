import secrets
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./repomind.db"
    JWT_SECRET_KEY: str = Field(default_factory=secrets.token_urlsafe)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    GITHUB_TOKEN: str | None = None
    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]

    # LLM Providers (Ollama Primary + Gemini Fallback)
    LLM_PRIMARY_PROVIDER: str = "ollama"
    LLM_FALLBACK_PROVIDER: str = "gemini"
    LLM_EXTERNAL_FALLBACK_ENABLED: bool = True

    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.2"

    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"

    # Embeddings & Vector Storage
    EMBEDDING_PROVIDER: str = "local"  # "local", "hybrid", "ollama", "gemini"
    EMBEDDING_MODEL: str = "all-MiniLM-L6-v2"

    # Recursive Chunking
    CHUNK_SIZE: int = 1000
    CHUNK_OVERLAP: int = 150

    # RAG Retrieval
    RAG_TOP_K: int = 5
    RAG_SIMILARITY_THRESHOLD: float = 0.20

    # Resilience & Timeouts
    LLM_TIMEOUT_SECONDS: int = 180
    LLM_MAX_RETRIES: int = 1

    # Legacy & Optional settings preserved for backwards compatibility
    OPENAI_API_KEY: str | None = None
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_CHAT_MODEL: str = "gpt-4o-mini"
    MAX_INDEXED_FILES_PER_REPO: int = 150
    MAX_FILE_SIZE_BYTES: int = 250000
    CODE_CHUNK_SIZE_LINES: int = 60
    CODE_CHUNK_OVERLAP_LINES: int = 10

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
