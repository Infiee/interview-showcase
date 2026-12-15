from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "AdNexus 智联商务通"
    APP_ENV: str = "development"
    JWT_SECRET: str = "adnexus-dev-jwt-secret-change-in-prod-2026"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7

    POSTGRES_HOST: str = "host.docker.internal"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "manga"
    POSTGRES_PASSWORD: str = "manga"
    POSTGRES_DB: str = "ad_alliance_saas"

    REDIS_HOST: str = "host.docker.internal"
    REDIS_PORT: int = 6379
    REDIS_APP_DB: int = 2
    REDIS_CELERY_DB: int = 3

    MILVUS_URI: str = "http://standalone:19530"
    MILVUS_COLLECTION: str = "ad_knowledge_base"

    ELASTICSEARCH_URL: str = "http://elasticsearch:9200"
    ELASTICSEARCH_ENABLED: bool = True
    ES_KNOWLEDGE_INDEX: str = "adnexus_knowledge_chunks"
    ES_CHAT_INDEX: str = "adnexus_chat_messages"

    LLM_PRIMARY_BASE_URL: str = "https://api.deepseek.com/v1"
    LLM_PRIMARY_API_KEY: str = ""
    LLM_PRIMARY_MODEL: str = "deepseek-chat"

    LLM_FALLBACK_BASE_URL: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    LLM_FALLBACK_API_KEY: str = ""
    LLM_FALLBACK_MODEL: str = "qwen-plus"

    SILICONFLOW_BASE_URL: str = "https://api.siliconflow.cn/v1"
    SILICONFLOW_API_KEY: str = ""
    EMBEDDING_MODEL: str = "BAAI/bge-m3"
    RERANK_MODEL: str = "BAAI/bge-reranker-v2-m3"

    FEISHU_WEBHOOK_URL: str = ""

    # Langfuse v3 LLMOps 全链路追踪与可观测性
    LANGFUSE_ENABLED: bool = True
    LANGFUSE_BASE_URL: str = "http://langfuse-web:3000"
    LANGFUSE_PUBLIC_BASE_URL: str = "http://localhost:3001"
    LANGFUSE_PROJECT_ID: str = "adnexus-prod"
    LANGFUSE_PUBLIC_KEY: str = "pk-lf-adnexus-local-2026"
    LANGFUSE_SECRET_KEY: str = "sk-lf-adnexus-local-secret-2026"

    @property
    def raw_pg_dsn(self) -> str:
        return (
            f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def async_pg_dsn(self) -> str:
        return (
            f"postgresql+psycopg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def sync_pg_dsn(self) -> str:
        return self.async_pg_dsn

    @property
    def redis_app_url(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_APP_DB}"

    @property
    def redis_celery_url(self) -> str:
        return f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/{self.REDIS_CELERY_DB}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
