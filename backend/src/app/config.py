from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Variant = Literal["a", "b"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "inference-server"
    # Which model this replica serves. The Deployment for each A/B arm sets it.
    model_variant: Variant = "a"


settings = Settings()
