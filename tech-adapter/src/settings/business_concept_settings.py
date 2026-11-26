from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BusinessConceptSettings(BaseSettings):
    api_key: SecretStr | None = None
    timeout_seconds: float = Field(default=4.0, gt=0, allow_inf_nan=False)
    call_timeout_seconds: float = Field(default=2.0, gt=0, allow_inf_nan=False)
    concurrency: int = Field(default=10, ge=1, le=100)

    model_config = SettingsConfigDict(env_prefix="BUSINESS_CONCEPT_", env_file=".env", extra="ignore")

    @field_validator("api_key")
    @classmethod
    def nonempty_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value():
            raise ValueError("Omit the API key to disable authentication; an empty key is not valid")
        return value


@lru_cache
def get_business_concept_settings() -> BusinessConceptSettings:
    return BusinessConceptSettings()
