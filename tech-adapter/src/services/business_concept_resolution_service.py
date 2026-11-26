import asyncio
from urllib.parse import quote, unquote, urlsplit

import httpx
from loguru import logger
from pydantic import AnyHttpUrl, TypeAdapter

from src.models.business_concept_resolution import (
    ConceptResult,
    NotFoundConcept,
    ResolvedConcept,
    ResolveResponse,
    UnavailableConcept,
)
from src.settings.atlan_settings import AtlanSettings
from src.settings.business_concept_settings import BusinessConceptSettings


class UpstreamUnavailable(Exception):
    pass


class InvalidIdentifiers(Exception):
    pass


def _guid_from_identifier(identifier: str, base_url: str) -> str:
    try:
        if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in identifier):
            raise ValueError("Invalid URL characters")
        url = urlsplit(identifier)
        base = urlsplit(base_url)
        url_port = url.port if url.port is not None else (443 if url.scheme == "https" else 80)
        base_port = base.port if base.port is not None else (443 if base.scheme == "https" else 80)
        if (
            url.scheme not in ("http", "https")
            or url.username is not None
            or url.password is not None
            or (url.scheme, url.hostname, url_port) != (base.scheme, base.hostname, base_port)
        ):
            raise ValueError("URL is not on the configured Atlan origin")
        prefix = f"{base.path.rstrip('/')}/assets/"
        if not url.path.startswith(prefix):
            raise ValueError("Unsupported Atlan URL path")
        parts = url.path[len(prefix) :].split("/")
        if len(parts) != 1 and not (len(parts) == 2 and parts[1] == "overview"):
            raise ValueError("Unsupported Atlan URL path")
        guid = unquote(parts[0], errors="strict")
        if (
            not guid
            or guid in (".", "..")
            or "/" in guid
            or "\\" in guid
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in guid)
        ):
            raise ValueError("Invalid asset GUID segment")
        return guid
    except ValueError:
        raise InvalidIdentifiers from None


async def lookup_business_concepts(
    identifiers: list[str],
    client: httpx.AsyncClient,
    atlan: AtlanSettings,
    settings: BusinessConceptSettings,
) -> ResolveResponse:
    TypeAdapter(AnyHttpUrl).validate_python(atlan.base_url)
    parsed = urlsplit(atlan.base_url)
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Atlan base URL must not contain credentials, query or fragment")
    base_url = atlan.base_url.rstrip("/")
    deadline = asyncio.get_running_loop().time() + settings.timeout_seconds
    concept_guids = {identifier: _guid_from_identifier(identifier, base_url) for identifier in identifiers}
    try:
        async with asyncio.timeout_at(deadline):
            auth = await client.post(
                f"{base_url}/api/service/oauth-clients/token",
                json={"clientId": atlan.oauth_client_id, "clientSecret": atlan.oauth_client_secret},
            )
            auth.raise_for_status()
            payload = auth.json()
            token = (payload.get("accessToken") or payload.get("access_token")) if isinstance(payload, dict) else None
            if not isinstance(token, str) or not token or any(ord(char) < 33 or ord(char) > 126 for char in token):
                raise ValueError("Invalid catalog token")
    except (httpx.HTTPError, TimeoutError, ValueError):
        logger.warning("BUSINESS_CONCEPT_RESOLVE_AUTH_UNAVAILABLE")
        raise UpstreamUnavailable from None

    semaphore = asyncio.Semaphore(settings.concurrency)

    async def lookup(identifier: str, concept_id: str) -> ConceptResult:
        try:
            async with asyncio.timeout_at(deadline):
                async with semaphore:
                    # The decoded GUID is internal; the response ID remains the exact original URL.
                    encoded_id = quote(concept_id, safe="").replace(".", "%2E")
                    response = await client.get(
                        f"{base_url}/api/meta/entity/guid/{encoded_id}",
                        params={"minExtInfo": "true", "ignoreRelationships": "true"},
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    if response.status_code == 404:
                        missing = response.json()
                        if isinstance(missing, dict) and missing.get("errorCode") == "ATLAS-404-00-005":
                            return NotFoundConcept(id=identifier, status="not_found")
                        raise ValueError("Catalog did not establish a definitive GUID miss")
                    response.raise_for_status()
                    data = response.json()
                    entity = data.get("entity") if isinstance(data, dict) else None
                    if not isinstance(entity, dict) or entity.get("guid") != concept_id:
                        raise ValueError("Invalid catalog identity")
                    asset_type, status = entity.get("typeName"), entity.get("status")
                    if not isinstance(asset_type, str) or status not in ("ACTIVE", "DELETED"):
                        raise ValueError("Invalid catalog asset")
                    if asset_type not in {"AtlasGlossaryTerm", "AtlasGlossaryCategory"} or status == "DELETED":
                        return NotFoundConcept(id=identifier, status="not_found")
                    attributes = entity.get("attributes")
                    if not isinstance(attributes, dict):
                        raise ValueError("Invalid catalog attributes")
                    label = attributes.get("name")
                    if not isinstance(label, str) or not label:
                        raise ValueError("Invalid catalog name")
                    return ResolvedConcept(
                        id=identifier,
                        status="resolved",
                        label=label,
                        url=f"{base_url}/assets/{encoded_id}/overview",
                    )
        except (httpx.HTTPError, TimeoutError, ValueError):
            logger.warning("BUSINESS_CONCEPT_RESOLVE_ITEM_UNAVAILABLE")
            return UnavailableConcept(id=identifier, status="error", code="UPSTREAM_UNAVAILABLE")

    results = await asyncio.gather(*(lookup(identifier, guid) for identifier, guid in concept_guids.items()))
    if all(isinstance(item, UnavailableConcept) for item in results):
        raise UpstreamUnavailable
    result = ResolveResponse(items=results)
    result.check_ids(identifiers)
    return result
