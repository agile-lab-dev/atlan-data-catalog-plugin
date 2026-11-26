import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.security import APIKeyHeader
from loguru import logger
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response

from src.clients.atlan_client_factory import get_atlan_settings
from src.models.business_concept_resolution import LookupRequest, RequestError, ResolveResponse
from src.services.business_concept_resolution_service import (
    InvalidIdentifiers,
    UpstreamUnavailable,
    lookup_business_concepts,
)
from src.settings.atlan_settings import AtlanSettings
from src.settings.business_concept_settings import BusinessConceptSettings, get_business_concept_settings


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message})


class ResolverRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request) -> Response:
            request_id = str(uuid.uuid4())
            try:
                response = await handler(request)
            except RequestValidationError:
                response = error_response(
                    400, "INVALID_REQUEST", "Send an identifiers array containing at least one Atlan concept URL."
                )
            except InvalidIdentifiers:
                response = error_response(
                    400,
                    "INVALID_REQUEST",
                    "Use concept URLs on the configured Atlan tenant: /assets/<guid>[/overview].",
                )
            except HTTPException as exc:
                if exc.status_code == 400:
                    response = error_response(
                        400, "INVALID_REQUEST", "Send an identifiers array containing at least one Atlan concept URL."
                    )
                elif exc.status_code == 401:
                    response = error_response(401, "UNAUTHENTICATED", "Supply a valid adapter API key.")
                elif exc.status_code == 403:
                    response = error_response(403, "FORBIDDEN", "The caller is not authorized to resolve concepts.")
                elif exc.status_code == 429:
                    response = error_response(429, "RATE_LIMITED", "Concept resolution is temporarily rate-limited.")
                else:
                    logger.error("BUSINESS_CONCEPT_RESOLVE_HTTP_ERROR request_id={}", request_id)
                    response = error_response(500, "INTERNAL_ERROR", "Concept resolution could not be completed.")
            except UpstreamUnavailable:
                response = error_response(
                    503, "UPSTREAM_UNAVAILABLE", "The external catalog is temporarily unavailable."
                )
            except Exception:
                # This boundary deliberately logs no exception text, traceback or upstream payload.
                logger.error("BUSINESS_CONCEPT_RESOLVE_INTERNAL_ERROR request_id={}", request_id)
                response = error_response(500, "INTERNAL_ERROR", "Concept resolution could not be completed.")
            response.headers["X-Request-ID"] = request_id
            logger.info("BUSINESS_CONCEPT_RESOLVE request_id={} status={}", request_id, response.status_code)
            return response

        return safe_handler


SettingsDep = Annotated[BusinessConceptSettings, Depends(get_business_concept_settings)]
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, scheme_name="adapterApiKey")


def authenticate(settings: SettingsDep, api_key: Annotated[str | None, Security(api_key_header)] = None) -> None:
    if settings.api_key is not None and (
        api_key is None
        or not secrets.compare_digest(api_key.encode("utf-8"), settings.api_key.get_secret_value().encode("utf-8"))
    ):
        raise HTTPException(status_code=401)


async def get_resolver_http_client(settings: SettingsDep) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        timeout=settings.call_timeout_seconds,
        transport=httpx.AsyncHTTPTransport(retries=0),
        follow_redirects=False,
    ) as client:
        yield client


router = APIRouter(route_class=ResolverRoute)


@router.post(
    "/v1/business-concepts/lookup",
    operation_id="resolveExternalBusinessConcepts",
    response_model=ResolveResponse,
    responses={status: {"model": RequestError} for status in (400, 401, 403, 429, 500, 503)},
    dependencies=[Depends(authenticate)],
    openapi_extra={"security": [{}]},
    tags=["DataCatalogPlugin"],
)
async def lookup_external_business_concepts(
    body: LookupRequest,
    client: Annotated[httpx.AsyncClient, Depends(get_resolver_http_client)],
    atlan: Annotated[AtlanSettings, Depends(get_atlan_settings)],
    settings: SettingsDep,
) -> ResolveResponse:
    return await lookup_business_concepts(body.identifiers, client, atlan, settings)
