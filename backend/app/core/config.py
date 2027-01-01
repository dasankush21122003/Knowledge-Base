from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_name: str = "KnowledgeBase AI"
    database_path: str = "./data/knowledgebase.db"
    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 25
    chunk_size: int = 1100
    chunk_overlap: int = 150
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    groq_api_key: str = ""
    llm_model: str = "openai/gpt-oss-20b"
    cors_origins: str = "http://localhost:3000"
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    qdrant_path: str = "./data/qdrant"
    qdrant_collection: str = "knowledge_chunks"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_size: int = 384
    embedding_batch_size: int = 32
    embedding_threads: int = 4
    semantic_min_score: float = 0.36
    tavily_api_key: str = ""
    brave_search_api_key: str = ""
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_redirect_uri: str = "http://localhost:8000/api/v1/connectors/gmail/callback"
    gmail_frontend_url: str = "http://localhost:3000"
    gmail_token_encryption_key: str = ""
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    linkedin_redirect_uri: str = "http://localhost:8000/api/v1/connectors/linkedin/callback"
    linkedin_frontend_url: str = "http://localhost:3000"
    auth_mode: Literal["demo", "oidc"] = "demo"
    oidc_client_id: str = ""
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    oidc_tenant_claim: str = "org_id"


settings = Settings()
