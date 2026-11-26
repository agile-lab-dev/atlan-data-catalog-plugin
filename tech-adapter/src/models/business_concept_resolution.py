from typing import Annotated, Literal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator

ConceptId = Annotated[str, StringConstraints(strict=True, min_length=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LookupRequest(StrictModel):
    identifiers: list[ConceptId] = Field(
        min_length=1,
        description="Complete Atlan asset URLs, with or without /overview, preserved exactly in response IDs.",
    )


class ResolvedConcept(StrictModel):
    id: ConceptId
    status: Literal["resolved"]
    label: Annotated[str, StringConstraints(min_length=1)]
    url: Annotated[str, StringConstraints(pattern=r"^https?://")]

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        TypeAdapter(AnyHttpUrl).validate_python(value)
        return value


class NotFoundConcept(StrictModel):
    id: ConceptId
    status: Literal["not_found"]


class UnavailableConcept(StrictModel):
    id: ConceptId
    status: Literal["error"]
    code: Literal["UPSTREAM_UNAVAILABLE"]


ConceptResult = Annotated[ResolvedConcept | NotFoundConcept | UnavailableConcept, Field(discriminator="status")]


class ResolveResponse(StrictModel):
    items: list[ConceptResult] = Field(min_length=1, json_schema_extra={"uniqueItems": True})

    def check_ids(self, requested: list[str]) -> None:
        returned = [item.id for item in self.items]
        if len(returned) != len(set(returned)) or set(returned) != set(requested):
            raise ValueError("Invalid resolver response correlation")


class RequestError(StrictModel):
    code: Literal[
        "INVALID_REQUEST",
        "UNAUTHENTICATED",
        "FORBIDDEN",
        "RATE_LIMITED",
        "INTERNAL_ERROR",
        "UPSTREAM_UNAVAILABLE",
    ]
    message: Annotated[str, StringConstraints(min_length=1)]
