from __future__ import annotations

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "dev-only-change-me-at-least-32-chars"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    # App basics
    app_name: str = "AI Recruiter Assistant"
    environment: str = "development"
    log_level: str = "INFO"
    database_url: str = "sqlite+aiosqlite:///./app.db"
    api_prefix: str = "/api/v1"

    # Embedding provider chain: hash (fast/dev), sentence-transformers, or ollama
    embedding_provider: str = "hash"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    multilingual_embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_dimension: int = 384
    # paraphrase-multilingual-MiniLM-L12-v2 outputs 384 dims; change with the model.
    multilingual_embedding_dimension: int = 384
    use_multilingual_embedding: bool = False
    auto_detect_lang: bool = True
    # Download missing HuggingFace models (embeddings, faster-whisper) on first use.
    # Unset = only in production; elsewhere a missing model fails fast and the caller
    # falls back (pre-fetch with scripts/download_models.py).
    allow_model_download: bool | None = None

    # Timeouts and retries for AI/LLM calls
    ai_request_timeout_seconds: float = 45.0
    ai_max_retries: int = 2
    matching_rerank_timeout_seconds: float = 20.0
    redis_url: str = "redis://localhost:6379/0"
    run_cv_worker_in_api: bool = True

    # CV queue worker. Concurrency is per worker process: asyncio consumers overlap
    # I/O (DB, LLM, Redis) but share one GIL, so CPU-bound parsing only runs in
    # parallel across processes (CV_WORKER_PROCESSES or more worker replicas).
    cv_worker_concurrency: int = 2
    cv_worker_processes: int = 1
    cv_task_max_attempts: int = 3
    cv_task_retry_base_seconds: float = 5.0
    cv_task_retry_max_seconds: float = 300.0
    # A claimed task whose lease is not renewed (worker crashed) is re-queued.
    cv_task_lease_seconds: float = 60.0
    cv_task_poll_interval_seconds: float = 1.0
    cv_worker_shutdown_grace_seconds: float = 30.0
    # Queued uploads live in the database until processed; orphans are purged after this.
    cv_upload_retention_hours: float = 24.0
    keep_alive_enabled: bool = True
    keep_alive_interval_seconds: float = 270.0
    keep_alive_url: str | None = None
    # Pings stop overnight, which keeps one service at about 600 of Render's 750
    # monthly free hours. Only runs where a public URL exists. Weekdays: Monday is 0.
    # Defaults: every day, 05:00 to midnight in Riyadh (UTC+3, no daylight saving).
    keep_alive_weekdays: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
    keep_alive_start_hour: int = 5
    keep_alive_end_hour: int = 24
    keep_alive_utc_offset_hours: int = 3

    # LLM provider: ollama (local) or openai
    llm_provider: str = "ollama"
    esco_api_enabled: bool = False
    esco_data_path: str = "backend/data/esco_skills.json"
    extra_skills_path: str = "backend/data/extra_skills.json"

    # RAG skill enrichment: partial credit for umbrella skills proven by indicators
    rag_enrichment_enabled: bool = True
    rag_auto_seed: bool = True
    skill_knowledge_path: str = "backend/data/skill_knowledge.json"
    rag_seed_multilingual: bool = False
    rag_min_indicators: int = 2
    # Calibrated on the tuning split of tests/fixtures/rag_skill_cases.jsonl with
    # all-MiniLM-L6-v2 (max F0.5, ties -> stricter). Only single-indicator cases
    # depend on it; re-run scripts/benchmark_rag_enrichment.py --sweep before
    # changing it or the embedding model.
    rag_chunk_similarity_threshold: float = 0.34
    rag_match_confidence: float = 0.60
    rag_max_chunks: int = 120

    # Auth / JWT
    jwt_secret_key: str = DEFAULT_JWT_SECRET
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    first_user_owner_enabled: bool = False
    allow_unowned_resources: bool = False
    initial_owner_email: str | None = None
    initial_owner_password: str | None = None
    initial_owner_full_name: str = "Initial Owner"

    # OpenAI (used when provider=openai, or for voice STT/TTS)
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    ollama_base_url: str = "http://localhost:11434"

    # SMTP settings for interview invitations
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_tls: bool = True
    app_base_url: str = "http://localhost:5173"

    # CORS and security
    cors_origins_str: str = "http://localhost:5173,http://localhost:5174,http://localhost:3000"
    trusted_hosts_str: str = "localhost,127.0.0.1,testserver"
    # Accept any ngrok / localhost.run origin and host outside production (opt-in).
    cors_allow_tunnels: bool = False
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 1200
    rate_limit_window_seconds: int = 60

    # File upload limits
    max_upload_bytes: int = 15 * 1024 * 1024
    max_audio_upload_bytes: int = 10 * 1024 * 1024
    voice_request_timeout_seconds: float = 20.0
    security_headers_enabled: bool = True

    # Skill status (HAS/WEAK/LEARNING/NONE): rules at upload, then a background
    # LLM pass over the sentences no rule resolved.
    skill_status_llm_enabled: bool = True
    skill_status_llm_timeout_seconds: float = 60.0
    skill_status_llm_batch_size: int = 20
    skill_status_llm_max_items: int = 40

    # Model names for different Ollama tasks
    ollama_model: str = "llama3.2"
    ollama_interview_model: str = "gemma3:4b"
    ollama_parsing_model: str = "llama3.2"
    ollama_embedding_model: str = "llama3.2"
    cv_storage_path: str = "./uploads/cvs"

    # Voice / speech settings
    voice_provider: str = "openai"
    voice_stt_model: str = "whisper-1"
    voice_tts_model: str = "tts-1"
    voice_tts_voice: str = "alloy"
    voice_temp_dir: str = "./temp_audio"

    @field_validator("environment", "embedding_provider", "llm_provider", mode="before")
    @classmethod
    def _lowercase(cls, value: str) -> str:
        """
        Normalizes selected setting values to lowercase.
        """
        return value.lower().strip()

    @field_validator("api_prefix", mode="before")
    @classmethod
    def _normalize_api_prefix(cls, value: str) -> str:
        """
        Ensures the API prefix starts with a slash.
        """
        normalized = value.strip()
        return normalized if normalized.startswith("/") else f"/{normalized}"

    @property
    def is_production(self) -> bool:
        """
        Checks whether the app is running in production mode.
        """
        return self.environment == "production"

    @property
    def cors_origins(self) -> list[str]:
        """
        Splits configured CORS origins into a list.
        """
        return [origin.strip() for origin in self.cors_origins_str.split(",") if origin.strip()]

    @property
    def trusted_hosts(self) -> list[str]:
        """
        Splits configured trusted hosts into a list.
        """
        hosts = [host.strip() for host in self.trusted_hosts_str.split(",") if host.strip()]
        import os
        render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
        if render_host and render_host not in hosts:
            hosts.append(render_host)
        return hosts

    def validate_runtime(self) -> None:
        """Fail fast on unsafe production settings."""
        if not self.is_production:
            return

        if self.jwt_secret_key == DEFAULT_JWT_SECRET or len(self.jwt_secret_key) < 32:
            raise RuntimeError("JWT_SECRET_KEY must be a strong unique value in production")
        if str(self.database_url).startswith("sqlite"):
            raise RuntimeError("Production deployments must use PostgreSQL or another server database")
        if "*" in self.cors_origins:
            raise RuntimeError("Wildcard CORS origins are not allowed in production")
        if not self.trusted_hosts or "*" in self.trusted_hosts:
            raise RuntimeError("TRUSTED_HOSTS_STR must list explicit hostnames in production")
        if self.allow_unowned_resources:
            raise RuntimeError("ALLOW_UNOWNED_RESOURCES must be disabled in production")


settings = Settings()
