from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    environment: str = "development"
    mongo_url: str = "mongodb://localhost:27017"
    redis_url: str = "redis://localhost:6379/0"
    db_name: str = "technova_core"
    jwt_secret: str = "dev-secret-change-me"
    jwt_expire_minutes: int = 60 * 24
    cors_origins: str = "http://localhost:3000"
    founder_only: bool = True
    upload_dir: str = "/data/uploads"
    max_upload_mb: int = 50

    # Model gateway: keys + fallback model per provider (an agent's own model overrides these)
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    google_api_key: str = ""
    gemini_api_key: str = ""  # accepted as another name for GOOGLE_API_KEY
    openai_model: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    google_model: str = "gemini-3.5-flash-lite"
    max_qa_retries: int = 1
    secrets_key: str = ""  # Fernet key(s), comma-separated: first encrypts, all decrypt (rotation)
    daily_token_cap: int = 0  # input+output tokens per UTC day across all agents; 0 = unlimited

    # GitHub adapter (fine-grained PAT; Contents, Pull requests, Administration if creating repos)
    github_token: str = ""
    github_org: str = ""

    # QA runner (blank URL = skip automated tests)
    runner_url: str = ""
    runner_key: str = ""

    # Deployments (blank URL = deployments disabled)
    deployer_url: str = ""
    deployer_key: str = ""
    apps_base_domain: str = "localhost"
    apps_http_port: int = 8081  # host port Traefik listens on for deployed apps (local mode)
    apps_tls: bool = False  # true on the VPS: deployed apps are served over HTTPS
    monitor_interval: int = 60
    incident_webhook_url: str = ""  # optional Slack/Discord-style webhook for incidents

    @model_validator(mode="after")
    def _gemini_alias(self):
        self.google_api_key = (self.google_api_key or self.gemini_api_key).strip()
        return self


settings = Settings()
