import asyncio
import json
import time
from pathlib import Path
from unittest import mock
from urllib.parse import quote, unquote

import httpx
import pytest
import yaml
from loguru import logger
from pydantic import SecretStr, ValidationError
from starlette.exceptions import HTTPException
from starlette.testclient import TestClient

from src.business_concept_routes import get_resolver_http_client
from src.clients.atlan_client_factory import get_atlan_settings
from src.main import app
from src.models.business_concept_resolution import ResolveResponse
from src.services.business_concept_resolution_service import UpstreamUnavailable, lookup_business_concepts
from src.settings.atlan_settings import AtlanSettings
from src.settings.business_concept_settings import BusinessConceptSettings, get_business_concept_settings

SYNTHETIC_SECRET = "synthetic-catalog-secret"
SYNTHETIC_USERINFO = "synthetic-user:synthetic-password"


def concept_url(guid, overview=True):
    return f"https://tenant.atlan.com/assets/{quote(guid, safe='')}" + ("/overview" if overview else "")


def atlan_settings():
    return AtlanSettings(
        base_url="https://tenant.atlan.com/",
        oauth_client_id="synthetic-client-id",
        oauth_client_secret=SYNTHETIC_SECRET,
    )


def entity(concept_id, **updates):
    return {
        "entity": {
            "guid": concept_id,
            "status": "ACTIVE",
            "typeName": "AtlasGlossaryTerm",
            "attributes": {"name": "Trade", "qualifiedName": "vendor-field"},
            **updates,
        }
    }


@pytest.fixture
def resolver():
    previous = app.dependency_overrides.copy()
    settings = BusinessConceptSettings(_env_file=None)
    calls = []
    outcomes = {}

    def handle(request):
        calls.append(request)
        if request.method == "POST":
            assert request.url.path == "/api/service/oauth-clients/token"
            assert json.loads(request.content) == {
                "clientId": "synthetic-client-id",
                "clientSecret": SYNTHETIC_SECRET,
            }
            return httpx.Response(200, json={"accessToken": "synthetic-access-token"})
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer synthetic-access-token"
        concept_id = unquote(request.url.raw_path.decode().split("?", 1)[0].removeprefix("/api/meta/entity/guid/"))
        outcome = outcomes.get(concept_id, entity(concept_id))
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, int):
            if outcome == 404:
                return httpx.Response(404, json={"errorCode": "ATLAS-404-00-005", "errorMessage": SYNTHETIC_SECRET})
            return httpx.Response(outcome, json={"upstreamError": SYNTHETIC_SECRET})
        return httpx.Response(200, json=outcome)

    async def transport():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            yield client

    app.dependency_overrides[get_atlan_settings] = atlan_settings
    app.dependency_overrides[get_business_concept_settings] = lambda: settings
    app.dependency_overrides[get_resolver_http_client] = transport
    with TestClient(app) as client:
        yield client, settings, outcomes, calls
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)


def test_exact_resolution_deduplication_and_repeatability(resolver):
    client, _, _, calls = resolver
    ids = [
        concept_url("MixedCase"),
        concept_url("not-a-uuid"),
        concept_url("MixedCase"),
        concept_url("MixedCase", overview=False),
        concept_url("%2F"),
    ]
    for _ in range(2):
        response = client.post("/v1/business-concepts/lookup", json={"identifiers": ids})
        assert response.status_code == 200
        result = ResolveResponse.model_validate(response.json())
        result.check_ids(ids)
        assert [item.id for item in result.items] == list(dict.fromkeys(ids))
        assert response.json()["items"][0] == {
            "id": concept_url("MixedCase"),
            "status": "resolved",
            "label": "Trade",
            "url": "https://tenant.atlan.com/assets/MixedCase/overview",
        }
        assert response.headers["X-Request-ID"]
    assert len(calls) == 2 * (1 + len(set(ids)))
    assert all(request.method == "GET" or request.url.path.endswith("/token") for request in calls)
    assert any(b"%252F" in request.url.raw_path for request in calls)


@pytest.mark.parametrize("overview", [True, False])
def test_supplied_url_shapes(resolver, overview):
    client, _, _, calls = resolver
    atlan = atlan_settings()
    atlan.base_url = "https://marketplace-partner.atlan.com"
    app.dependency_overrides[get_atlan_settings] = lambda: atlan
    asset_url = f"{atlan.base_url}/assets/2403781c-ffb4-436d-b93b-52388199b9c5"
    identifier = asset_url + ("/overview" if overview else "")
    response = client.post("/v1/business-concepts/lookup", json={"identifiers": [identifier]})
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "id": identifier,
                "status": "resolved",
                "label": "Trade",
                "url": f"{asset_url}/overview",
            }
        ]
    }
    assert calls[1].url.path == "/api/meta/entity/guid/2403781c-ffb4-436d-b93b-52388199b9c5"
    assert all(request.url.host == "marketplace-partner.atlan.com" for request in calls)


@pytest.mark.parametrize(
    "identifier",
    [
        "https://tenant.atlan.com/assets/%78",
        "https://tenant.atlan.com/assets/x/overview?tab=details#section",
        "HTTPS://TENANT.ATLAN.COM:443/assets/x",
    ],
)
def test_original_url_is_preserved_when_extracting_guid(resolver, identifier):
    client, _, _, calls = resolver
    response = client.post("/v1/business-concepts/lookup", json={"identifiers": [identifier]})
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == identifier
    assert response.json()["items"][0]["url"] == concept_url("x")
    assert calls[1].url.path == "/api/meta/entity/guid/x"


@pytest.mark.parametrize(
    "identifier",
    [
        "x",
        "https://other.atlan.com/assets/x/overview",
        "https://tenant.atlan.com.evil.example/assets/x",
        "http://tenant.atlan.com/assets/x",
        "https://tenant.atlan.com:8443/assets/x",
        "https://tenant.atlan.com:0/assets/x",
        "https://tenant.atlan.com:invalid/assets/x",
        "https://synthetic-user@tenant.atlan.com/assets/x",
        f"https://{SYNTHETIC_USERINFO}@tenant.atlan.com/assets/x",
        "https://tenant.atlan.com/assets/",
        "https://tenant.atlan.com/assets//overview",
        "https://tenant.atlan.com/assets/x/details",
        "https://tenant.atlan.com/assets/x/overview/extra",
        "https://tenant.atlan.com/prefix/assets/x",
        "https://tenant.atlan.com/assets/%2F",
        "https://tenant.atlan.com/assets/%5C",
        "https://tenant.atlan.com/assets/%2E%2E",
        "https://tenant.atlan.com/assets/.",
        "https://tenant.atlan.com/assets/%00",
        "https://tenant.atlan.com/assets/%20",
        "https://tenant.atlan.com/assets/%FF",
        "https://tenant.atlan.com/assets/x ",
        "\thttps://tenant.atlan.com/assets/x",
        "https://tenant.atlan.com/assets/x?query=white space",
        "//tenant.atlan.com/assets/x",
        "https://[invalid/assets/x",
    ],
)
def test_invalid_or_untrusted_urls_reject_batch_without_upstream_calls(resolver, identifier):
    client, _, _, calls = resolver
    response = client.post("/v1/business-concepts/lookup", json={"identifiers": [concept_url("valid"), identifier]})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
    assert identifier not in response.json()["message"]
    assert calls == []


def test_old_route_is_removed(resolver):
    client, _, _, calls = resolver
    response = client.post("/v1/business-concepts/resolve", json={"ids": [concept_url("x")]})
    assert response.status_code == 404
    assert calls == []


def test_mixed_results_and_no_vendor_fields(resolver):
    client, _, outcomes, _ = resolver
    outcomes.update({"missing": 404, "slow": httpx.ReadTimeout(SYNTHETIC_SECRET)})
    response = client.post(
        "/v1/business-concepts/lookup",
        json={"identifiers": [concept_url(guid) for guid in ["known", "missing", "slow"]]},
    )
    assert response.status_code == 200
    assert response.json()["items"][1:] == [
        {"id": concept_url("missing"), "status": "not_found"},
        {"id": concept_url("slow"), "status": "error", "code": "UPSTREAM_UNAVAILABLE"},
    ]
    assert set(response.json()["items"][0]) == {"id", "status", "label", "url"}


@pytest.mark.parametrize(
    "guids",
    [["x"], [str(i) for i in range(100)], [str(i) for i in range(101)], [str(i) for i in range(250)], ["same"] * 101],
)
def test_batch_boundaries(resolver, guids):
    client, _, _, calls = resolver
    ids = [concept_url(guid) for guid in guids]
    response = client.post("/v1/business-concepts/lookup", json={"identifiers": ids})
    assert response.status_code == 200
    assert len(response.json()["items"]) == len(set(ids))
    assert len(calls) == 1 + len(set(ids))


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"identifiers": []},
        {"identifiers": [""]},
        {"identifiers": [None]},
        {"identifiers": [1]},
        {"identifiers": [True]},
        {"identifiers": "id"},
        {"identifiers": ["id"], "extra": True},
        {"ids": [concept_url("x")]},
        {"ids": [concept_url("x")], "identifiers": [concept_url("x")]},
        [],
        None,
    ],
)
def test_invalid_requests_use_safe_400(resolver, body):
    client, _, _, calls = resolver
    response = client.post("/v1/business-concepts/lookup", content=json.dumps(body))
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
    assert set(response.json()) == {"code", "message"}
    assert calls == []


@pytest.mark.parametrize("content", ['{"identifiers":[', "not-json", b"\xff"])
def test_invalid_json(resolver, content):
    client, _, _, calls = resolver
    response = client.post(
        "/v1/business-concepts/lookup", content=content, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
    assert calls == []


@pytest.mark.parametrize("key", [None, "", "wrong"])
def test_enabled_auth_rejects_missing_or_invalid_key(resolver, key):
    client, settings, _, calls = resolver
    settings.api_key = SecretStr("synthetic-adapter-key")
    response = client.post(
        "/v1/business-concepts/lookup",
        json={"identifiers": [concept_url("x")]},
        headers={} if key is None else {"X-API-Key": key},
    )
    assert response.status_code == 401
    assert response.json() == {"code": "UNAUTHENTICATED", "message": "Supply a valid adapter API key."}
    assert calls == []


def test_valid_auth_and_key_separation(resolver):
    client, settings, _, calls = resolver
    settings.api_key = SecretStr("synthetic-adapter-key")
    response = client.post(
        "/v1/business-concepts/lookup",
        json={"identifiers": [concept_url("x")]},
        headers={"X-API-Key": "synthetic-adapter-key"},
    )
    assert response.status_code == 200
    assert all("X-API-Key" not in request.headers for request in calls)


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500, 503, 302])
def test_upstream_errors_are_not_misses_or_retried(resolver, status):
    client, _, outcomes, calls = resolver
    outcomes["x"] = status
    response = client.post("/v1/business-concepts/lookup", json={"identifiers": [concept_url("x")]})
    assert response.status_code == 503
    assert response.json()["code"] == "UPSTREAM_UNAVAILABLE"
    assert len(calls) == 2
    assert SYNTHETIC_SECRET not in response.text


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [],
        {"entity": []},
        entity("other"),
        entity("x", attributes={}),
        entity("x", attributes={"name": ""}),
        entity("x", attributes={"name": 1}),
        entity("x", status="UNKNOWN"),
        entity("x", status=[]),
        entity("x", typeName=None),
    ],
)
def test_malformed_catalog_entity_is_unavailable(resolver, payload):
    client, _, outcomes, _ = resolver
    outcomes["x"] = payload
    response = client.post(
        "/v1/business-concepts/lookup", json={"identifiers": [concept_url("x"), concept_url("valid")]}
    )
    assert response.status_code == 200
    assert response.json()["items"][0] == {"id": concept_url("x"), "status": "error", "code": "UPSTREAM_UNAVAILABLE"}


@pytest.mark.parametrize("updates", [{"status": "DELETED"}, {"typeName": "Table"}])
def test_deleted_or_non_concept_asset_is_not_found(resolver, updates):
    client, _, outcomes, _ = resolver
    outcomes["x"] = entity("x", **updates)
    assert client.post("/v1/business-concepts/lookup", json={"identifiers": [concept_url("x")]}).json() == {
        "items": [{"id": concept_url("x"), "status": "not_found"}]
    }


def test_category_resolution_and_case_sensitivity(resolver):
    client, _, outcomes, _ = resolver
    outcomes["Trade"] = entity("Trade", typeName="AtlasGlossaryCategory")
    outcomes["trade"] = 404
    response = client.post(
        "/v1/business-concepts/lookup", json={"identifiers": [concept_url("Trade"), concept_url("trade")]}
    )
    assert [item["status"] for item in response.json()["items"]] == ["resolved", "not_found"]


def test_redaction_including_invalid_input_and_unexpected_failure(resolver):
    client, _, _, _ = resolver
    logs = []
    sink = logger.add(logs.append, format="{message}")
    try:
        response = client.post("/v1/business-concepts/lookup", json={"identifiers": [], "secret": SYNTHETIC_SECRET})
        assert response.status_code == 400
        response = client.post(
            "/v1/business-concepts/lookup",
            json={"identifiers": [f"https://{SYNTHETIC_SECRET}@tenant.atlan.com/assets/x"]},
        )
        assert response.status_code == 400
        with mock.patch(
            "src.business_concept_routes.lookup_business_concepts", side_effect=RuntimeError(SYNTHETIC_SECRET)
        ):
            response = client.post("/v1/business-concepts/lookup", json={"identifiers": [SYNTHETIC_SECRET]})
        assert response.status_code == 500
        assert response.json()["code"] == "INTERNAL_ERROR"
        assert SYNTHETIC_SECRET not in response.text
        assert SYNTHETIC_SECRET not in "".join(logs)
        assert response.headers["X-Request-ID"] in "".join(logs)
    finally:
        logger.remove(sink)


@pytest.mark.parametrize("returned", [["a"], ["a", "a", "b"], ["a", "b", "unknown"]])
def test_correlation_rejects_omitted_duplicate_and_unknown_ids(returned):
    result = ResolveResponse(items=[{"id": item, "status": "not_found"} for item in returned])
    with pytest.raises(ValueError, match="correlation"):
        result.check_ids(["a", "b"])


def test_correlation_accepts_any_response_order():
    ResolveResponse(items=[{"id": item, "status": "not_found"} for item in ["b", "a"]]).check_ids(["a", "b", "a"])


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, [], {"accessToken": ""}, {"accessToken": ["bad"]}])
async def test_malformed_oauth_response(payload):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(UpstreamUnavailable):
            await lookup_business_concepts(
                [concept_url("x")], client, atlan_settings(), BusinessConceptSettings(_env_file=None)
            )
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("token_field", ["accessToken", "access_token"])
async def test_oauth_token_is_used_for_every_asset_request(token_field):
    token = "synthetic-oauth-token"
    calls = []

    def handle(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={token_field: token})
        if request.headers.get("Authorization") != f"Bearer {token}":
            return httpx.Response(401)
        concept_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=entity(concept_id))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await lookup_business_concepts(
            [concept_url("first"), concept_url("second")],
            client,
            atlan_settings(),
            BusinessConceptSettings(_env_file=None),
        )
    assert [item.status for item in result.items] == ["resolved", "resolved"]
    assert len(calls) == 3
    assert all(request.headers["Authorization"] == f"Bearer {token}" for request in calls[1:])
    assert token not in result.model_dump_json()


@pytest.mark.parametrize("trailing_slash", [False, True])
def test_oauth_token_is_not_logged_or_returned(resolver, trailing_slash):
    client, _, outcomes, _ = resolver
    token = "synthetic-access-token"
    logs = []
    sink = logger.add(logs.append, format="{message}")
    try:
        route = "/v1/business-concepts/lookup" + ("/" if trailing_slash else "")
        with mock.patch("src.main.log_info") as raw_logger:
            success = client.post(route, json={"identifiers": [concept_url("valid")]})
            outcomes["rejected"] = 401
            failure = client.post(route, json={"identifiers": [concept_url("rejected")]})
        assert success.status_code == 200
        assert failure.status_code == 503
        assert success.headers["X-Request-ID"]
        assert failure.headers["X-Request-ID"]
        assert token not in success.text
        assert token not in failure.text
        assert token not in "".join(logs)
        assert concept_url("valid") not in "".join(logs)
        assert concept_url("rejected") not in "".join(logs)
        raw_logger.assert_not_called()
    finally:
        logger.remove(sink)


@pytest.mark.asyncio
async def test_batch_deadline_includes_queue_and_cancels_pending_reads():
    cancelled = []
    active = 0
    peak = 0

    async def handle(request):
        nonlocal active, peak
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "synthetic-token"})
        concept_id = request.url.path.rsplit("/", 1)[-1]
        if concept_id == "fast":
            return httpx.Response(200, json=entity("fast"))
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(concept_id)
            raise
        finally:
            active -= 1

    settings = BusinessConceptSettings(_env_file=None, timeout_seconds=0.1, concurrency=2)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        started = time.monotonic()
        result = await lookup_business_concepts(
            [concept_url("fast")] + [concept_url(str(i)) for i in range(99)], client, atlan_settings(), settings
        )
        elapsed = time.monotonic() - started
    assert elapsed < 0.75
    assert result.items[0].status == "resolved"
    assert all(item.status == "error" for item in result.items[1:])
    assert peak == 2
    assert len(cancelled) == 2
    assert active == 0


@pytest.mark.asyncio
async def test_authentication_is_inside_batch_deadline():
    cancelled = []

    async def handle(request):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(UpstreamUnavailable):
            await lookup_business_concepts(
                [concept_url("x")],
                client,
                atlan_settings(),
                BusinessConceptSettings(_env_file=None, timeout_seconds=0.02),
            )
    assert cancelled == [True]


@pytest.mark.asyncio
async def test_caller_cancellation_propagates():
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def handle(request):
        started.set()
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        task = asyncio.create_task(
            lookup_business_concepts(
                [concept_url("x")], client, atlan_settings(), BusinessConceptSettings(_env_file=None)
            )
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set()


def test_empty_api_key_is_configuration_error():
    with pytest.raises(ValidationError):
        BusinessConceptSettings(_env_file=None, api_key="")


@pytest.mark.parametrize("status,code", [(403, "FORBIDDEN"), (429, "RATE_LIMITED"), (418, "INTERNAL_ERROR")])
def test_http_errors_are_sanitized(resolver, status, code):
    client, _, _, _ = resolver
    with mock.patch(
        "src.business_concept_routes.lookup_business_concepts", side_effect=HTTPException(status, SYNTHETIC_SECRET)
    ):
        response = client.post("/v1/business-concepts/lookup", json={"identifiers": [concept_url("x")]})
    assert response.status_code == (500 if status == 418 else status)
    assert response.json()["code"] == code
    assert SYNTHETIC_SECRET not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", [None, "ATLAS-404-00-007"])
async def test_non_definitive_404_is_unavailable(error_code):
    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, json={"accessToken": "synthetic-token"})
        return httpx.Response(404, json={"errorCode": error_code})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(UpstreamUnavailable):
            await lookup_business_concepts(
                [concept_url("x")], client, atlan_settings(), BusinessConceptSettings(_env_file=None)
            )


@pytest.mark.asyncio
async def test_http_client_bounds_calls_disables_retries_and_closes():
    settings = BusinessConceptSettings(_env_file=None, call_timeout_seconds=0.25)
    with mock.patch("src.business_concept_routes.httpx.AsyncHTTPTransport") as transport:
        transport.return_value = httpx.MockTransport(lambda request: httpx.Response(200))
        async for client in get_resolver_http_client(settings):
            assert client.timeout.connect == 0.25
            assert client.timeout.read == 0.25
            assert client.timeout.write == 0.25
            assert client.timeout.pool == 0.25
            assert client.follow_redirects is False
            assert not client.is_closed
        assert client.is_closed
        transport.assert_called_once_with(retries=0)


@pytest.mark.asyncio
async def test_batch_deadline_includes_streaming_body_and_closes_stream():
    closed = []

    class SlowBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"entity":'
            await asyncio.sleep(10)

        async def aclose(self):
            closed.append(True)

    def handle(request):
        if request.method == "POST":
            return httpx.Response(200, json={"accessToken": "synthetic-token"})
        return httpx.Response(200, stream=SlowBody())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(UpstreamUnavailable):
            await lookup_business_concepts(
                [concept_url("x")],
                client,
                atlan_settings(),
                BusinessConceptSettings(_env_file=None, timeout_seconds=0.02),
            )
    assert closed == [True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "base_url",
    [
        "not-a-url",
        "https://synthetic-user@tenant.atlan.com",
        f"https://{SYNTHETIC_USERINFO}@tenant.atlan.com",
        "https://tenant.atlan.com/?x",
    ],
)
async def test_invalid_or_credential_bearing_base_url_is_not_called(base_url):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200)

    atlan = atlan_settings()
    atlan.base_url = base_url
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ValueError):
            await lookup_business_concepts([concept_url("x")], client, atlan, BusinessConceptSettings(_env_file=None))
    assert calls == []


def test_cached_settings_are_read_from_environment(monkeypatch):
    get_business_concept_settings.cache_clear()
    monkeypatch.setenv("BUSINESS_CONCEPT_API_KEY", "synthetic-adapter-key")
    try:
        settings = get_business_concept_settings()
        assert settings.api_key.get_secret_value() == "synthetic-adapter-key"
        assert get_business_concept_settings() is settings
    finally:
        get_business_concept_settings.cache_clear()


def test_health_needs_neither_catalog_nor_auth(resolver):
    client, settings, _, calls = resolver
    settings.api_key = SecretStr("synthetic-adapter-key")
    app.dependency_overrides[get_atlan_settings] = lambda: (_ for _ in ()).throw(RuntimeError("must not be called"))
    assert client.get("/health").json() == {"status": "ok"}
    assert calls == []


def test_resolver_openapi_contract(resolver):
    client, _, _, _ = resolver
    runtime = client.get("/openapi.json").json()
    route = runtime["paths"]["/v1/business-concepts/lookup"]["post"]
    assert route["operationId"] == "resolveExternalBusinessConcepts"
    assert {"200", "400", "401", "403", "429", "500", "503"} <= set(route["responses"])
    assert route["security"] == [{"adapterApiKey": []}, {}]
    schema = runtime["components"]["schemas"]["LookupRequest"]
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["identifiers"]
    assert set(schema["properties"]) == {"identifiers"}
    assert "/v1/business-concepts/resolve" not in runtime["paths"]
    assert "maxItems" not in schema["properties"]["identifiers"]
    assert "maxItems" not in runtime["components"]["schemas"]["ResolveResponse"]["properties"]["items"]
    for spec_path in ["interface-specification.yml", "../docs/API.yaml"]:
        spec = yaml.safe_load(Path(spec_path).read_text())
        documented = spec["paths"]["/v1/business-concepts/lookup"]["post"]
        assert "/v1/business-concepts/resolve" not in spec["paths"]
        assert documented["operationId"] == route["operationId"]
        assert {str(code) for code in documented["responses"]} == {"200", "400", "401", "403", "429", "500", "503"}
        identifiers = [concept_url(guid) for guid in ["a", "b", "a"]]
        response = client.post("/v1/business-concepts/lookup", json={"identifiers": identifiers})
        result = ResolveResponse.model_validate(response.json())
        result.check_ids(identifiers)
        schemas = spec["components"]["schemas"]
        assert schemas["LookupRequest"]["required"] == ["identifiers"]
        assert set(schemas["LookupRequest"]["properties"]) == {"identifiers"}
        assert "maxItems" not in schemas["LookupRequest"]["properties"]["identifiers"]
        assert "maxItems" not in schemas["ResolveResponse"]["properties"]["items"]
        for name in ["ResolvedConcept", "NotFoundConcept", "UnavailableConcept", "RequestError"]:
            assert runtime["components"]["schemas"][name]["additionalProperties"] is False
            assert set(runtime["components"]["schemas"][name]["required"]) == set(schemas[name]["required"])
        assert runtime["components"]["schemas"]["ResolveResponse"]["properties"]["items"]["uniqueItems"] is True
