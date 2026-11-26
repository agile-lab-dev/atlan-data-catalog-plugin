from pathlib import Path
from unittest import mock

import pytest
import yaml
from loguru import logger
from pyatlan.model.assets import AtlasGlossaryCategory, AtlasGlossaryTerm
from starlette.testclient import TestClient

from src.clients.atlan_client_factory import get_atlan_client, get_atlan_settings
from src.main import app
from src.models.api_models import (
    BusinessConcept,
    BusinessConceptCategory,
    BusinessConceptGlossary,
    BusinessConceptPage,
    BusinessConceptPagination,
    BusinessConceptValidationErrorItem,
    BusinessConceptValidationErrors,
    BusinessConceptValidationResult,
    SystemErr,
)


@pytest.fixture
def client():
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_atlan_client] = lambda: mock.MagicMock()
    app.dependency_overrides[get_atlan_settings] = lambda: mock.MagicMock()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous_overrides)


@pytest.mark.parametrize(
    "params,expected",
    [({}, (None, None, 300)), ({"glossaryQualifiedName": "g", "offset": 10001, "limit": 1001}, ("g", 10001, 1001))],
)
def test_success_and_parameter_forwarding(client, params, expected):
    page = BusinessConceptPage(
        items=[],
        pagination=BusinessConceptPagination(
            offset=expected[1] or 0, limit=expected[2], total=0, hasMore=False, nextOffset=None
        ),
    )
    with mock.patch("src.main.list_business_concepts", return_value=page) as service:
        params = dict(params)
        glossary = params.pop("glossaryQualifiedName", None)
        params.setdefault("limit", 300)
        response = client.post("/v1/business-concepts", params=params, json={"glossaryQualifiedName": glossary})
    assert response.status_code == 200
    assert response.json() == []
    assert response.headers["X-Total-Count"] == "0"
    assert service.call_args.args[2:5] == expected


@pytest.mark.parametrize(
    "params",
    [{"offset": -1}, {"offset": "abc"}, {"limit": -1}, {"limit": 0}, {"limit": "abc"}, {"glossaryQualifiedName": ""}],
)
def test_invalid_query(client, params):
    with mock.patch("src.main.list_business_concepts") as service:
        params = dict(params)
        body = (
            {"glossaryQualifiedName": params.pop("glossaryQualifiedName")} if "glossaryQualifiedName" in params else {}
        )
        response = client.post("/v1/business-concepts", params=params, json=body)
    assert response.status_code == 422
    service.assert_not_called()


def test_provider_failure(client):
    with mock.patch("src.main.list_business_concepts", return_value=SystemErr(error="BUSINESS_CONCEPT_LOOKUP_FAILED")):
        response = client.post("/v1/business-concepts", json={})
    assert response.status_code == 500
    assert response.json() == {"error": "BUSINESS_CONCEPT_LOOKUP_FAILED"}


def test_openapi_and_first_party_specs(client):
    runtime = client.get("/openapi.json").json()
    route = runtime["paths"]["/v1/business-concepts"]["post"]
    assert {"200", "422", "500"} <= route["responses"].keys()
    assert "get" not in runtime["paths"]["/v1/business-concepts"]
    for spec_path in ["interface-specification.yml", "../docs/API.yaml"]:
        spec = yaml.safe_load(Path(spec_path).read_text())
        documented = spec["paths"]["/v1/business-concepts"]["post"]
        assert "get" not in spec["paths"]["/v1/business-concepts"]
        assert {str(code) for code in documented["responses"]} == {"200", "422", "500"}
        parameters = {parameter["name"]: parameter for parameter in documented["parameters"]}
        assert "default" not in parameters["limit"]["schema"]
        assert "maximum" not in parameters["limit"]["schema"]
        assert "default" not in parameters["offset"]["schema"]
        for name in [
            "BusinessConceptGlossary",
            "BusinessConceptCategory",
        ]:
            assert spec["components"]["schemas"][name]["required"] == runtime["components"]["schemas"][name]["required"]
        assert spec["components"]["schemas"]["BusinessConceptType"]["enum"] == ["TERM", "CATEGORY"]
        assert runtime["components"]["schemas"]["BusinessConceptType"]["enum"] == ["TERM", "CATEGORY"]
        properties = spec["components"]["schemas"]["BusinessConcept"]["properties"]
        assert (
            spec["components"]["schemas"]["BusinessConcept"]["required"] + ["category"]
            == runtime["components"]["schemas"]["BusinessConceptOption"]["required"]
        )
        assert properties["type"]["$ref"] == "#/components/schemas/BusinessConceptType"
        assert properties["categories"]["items"]["$ref"] == "#/components/schemas/BusinessConceptCategory"


def test_http_mixed_page_and_term_categories(client):
    category = AtlasGlossaryCategory.creator(name="Finance", glossary_qualified_name="g")
    category.guid = "category-guid"
    category.qualified_name = "category-qn"
    term = AtlasGlossaryTerm.creator(name="Customer", glossary_qualified_name="g")
    term.guid = "term-guid"
    term.qualified_name = "term-qn"
    term.categories = [category]
    atlan = mock.MagicMock()
    atlan.asset.search.return_value.current_page.return_value = [term, category]
    atlan.asset.search.return_value.count = 2
    settings = mock.MagicMock(base_url="https://tenant.atlan.com")
    app.dependency_overrides[get_atlan_client] = lambda: atlan
    app.dependency_overrides[get_atlan_settings] = lambda: settings

    response = client.post("/v1/business-concepts", params={"limit": 2}, json={"includeCategories": True})

    assert response.status_code == 200
    body = response.json()
    assert [item["type"] for item in body] == ["TERM", "CATEGORY"]
    assert body[0]["categories"] == [{"id": "category-guid", "name": "Finance", "qualifiedName": "category-qn"}]
    assert body[1]["categories"] == []
    assert body[1]["category"] == ""
    assert response.headers["X-Total-Count"] == "2"
    assert response.headers["X-Offset"] == "0"
    assert response.headers["X-Limit"] == "2"
    assert response.headers["X-Has-More"] == "false"
    assert "X-Next-Offset" not in response.headers
    atlan.asset.search.assert_called_once()


def _page(items):
    return BusinessConceptPage(
        items=items,
        pagination=BusinessConceptPagination(offset=0, limit=5, total=len(items), hasMore=False, nextOffset=None),
    )


def test_picker_retrieval_returns_bare_array_and_forwards_parameters(client):
    term = BusinessConcept(
        id="term-guid",
        type="TERM",
        name="Trade",
        qualifiedName="term-qn",
        glossary=BusinessConceptGlossary(qualifiedName="g"),
        url="https://tenant.atlan.com/assets/term-guid/overview",
        categories=[
            BusinessConceptCategory(id="c1", name="Finance", qualifiedName="c1-qn"),
            BusinessConceptCategory(id="c2", name="Reporting", qualifiedName="c2-qn"),
        ],
    )
    uncategorized = term.model_copy(update={"id": "term-2", "name": "Trading Venue", "categories": []})
    with mock.patch("src.main.list_business_concepts", return_value=_page([term, uncategorized])) as service:
        response = client.post(
            "/v1/business-concepts",
            params={"offset": 10, "limit": 6, "filter": "tra"},
            json={"glossaryQualifiedName": "g"},
        )
    assert response.status_code == 200
    assert response.json() == [
        {**term.model_dump(), "category": "Finance, Reporting"},
        {**uncategorized.model_dump(), "category": ""},
    ]
    assert service.call_args.args[2:] == ("g", 10, 6, "tra")
    assert service.call_args.kwargs == {"terms_only": True}


def test_picker_retrieval_defaults_with_empty_body(client):
    with mock.patch("src.main.list_business_concepts", return_value=_page([])) as service:
        response = client.post("/v1/business-concepts", json={})
    assert response.status_code == 200
    assert response.json() == []
    assert service.call_args.args[2:] == (None, None, None, None)
    assert service.call_args.kwargs == {"terms_only": True}
    assert "X-Limit" not in response.headers
    assert response.headers["X-Has-More"] == "false"


def test_get_is_not_supported(client):
    assert client.get("/v1/business-concepts").status_code == 405


def test_continuation_headers(client):
    page = _page([])
    page.pagination = BusinessConceptPagination(offset=10, limit=5, total=100, hasMore=True, nextOffset=15)
    with mock.patch("src.main.list_business_concepts", return_value=page):
        response = client.post("/v1/business-concepts", params={"offset": 10}, json={})
    assert response.headers["X-Total-Count"] == "100"
    assert response.headers["X-Has-More"] == "true"
    assert response.headers["X-Next-Offset"] == "15"
    assert response.headers["X-Offset"] == "10"
    assert response.headers["X-Limit"] == "5"


@pytest.mark.parametrize(
    "params,body",
    [({"filter": ""}, {}), ({"limit": 0}, {}), ({"offset": -1}, {}), ({}, {"glossaryQualifiedName": ""})],
)
def test_picker_retrieval_invalid_input(client, params, body):
    with mock.patch("src.main.list_business_concepts") as service:
        response = client.post("/v1/business-concepts", params=params, json=body)
    assert response.status_code == 422
    service.assert_not_called()


def test_picker_retrieval_provider_failure(client):
    with mock.patch("src.main.list_business_concepts", return_value=SystemErr(error="BUSINESS_CONCEPT_LOOKUP_FAILED")):
        response = client.post("/v1/business-concepts", json={})
    assert response.status_code == 500


@pytest.mark.parametrize(
    "result,status",
    [
        (BusinessConceptValidationResult(valid=True), 200),
        (BusinessConceptValidationErrors(errors=[BusinessConceptValidationErrorItem(error="gone")]), 400),
        (SystemErr(error="BUSINESS_CONCEPT_VALIDATION_FAILED"), 500),
    ],
)
def test_picker_validation_status_codes(client, result, status):
    payload = {
        "selectedObjects": [{"id": "term-guid", "name": "Trade", "url": "https://x"}],
        "queryParameters": {"glossaryQualifiedName": "g"},
    }
    with mock.patch("src.main.validate_business_concepts", return_value=result) as service:
        response = client.post("/v1/business-concepts/validate", json=payload)
    assert response.status_code == status
    assert response.json() == result.model_dump()
    glossary, selected = service.call_args.args[1:]
    assert glossary == "g"
    assert [(item.id, item.name) for item in selected] == [("term-guid", "Trade")]


@pytest.mark.parametrize("payload", [{"selectedObjects": []}, {"selectedObjects": [{"name": "no id"}]}])
def test_picker_validation_invalid_input(client, payload):
    with mock.patch("src.main.validate_business_concepts") as service:
        response = client.post("/v1/business-concepts/validate", json=payload)
    assert response.status_code == 422
    service.assert_not_called()


def test_picker_routes_are_documented(client):
    runtime = client.get("/openapi.json").json()
    for spec_path in ["interface-specification.yml", "../docs/API.yaml"]:
        spec = yaml.safe_load(Path(spec_path).read_text())
        retrieval = spec["paths"]["/v1/business-concepts"]["post"]
        validation = spec["paths"]["/v1/business-concepts/validate"]["post"]
        assert {str(code) for code in retrieval["responses"]} == {"200", "422", "500"}
        assert {str(code) for code in validation["responses"]} == {"200", "400", "422", "500"}
        assert {p["name"] for p in retrieval["parameters"]} == {"offset", "limit", "filter"}
        for name in ["BusinessConceptValidationRequest", "BusinessConceptValidationErrors"]:
            assert spec["components"]["schemas"][name]["required"] == runtime["components"]["schemas"][name]["required"]
        items = retrieval["responses"][200]["content"]["application/json"]["schema"]["items"]
        assert items["$ref"] == "#/components/schemas/BusinessConceptOption"
        option = spec["components"]["schemas"]["BusinessConceptOption"]
        assert option["allOf"][0]["$ref"] == "#/components/schemas/BusinessConcept"
        assert option["allOf"][1]["required"] == ["category"]
        assert set(retrieval["responses"][200]["headers"]) == set(
            runtime["paths"]["/v1/business-concepts"]["post"]["responses"]["200"]["headers"]
        )
    assert "category" in runtime["components"]["schemas"]["BusinessConceptOption"]["required"]


@pytest.mark.parametrize("route", ["/v1/business-concepts", "/v1/business-concepts/validate"])
@pytest.mark.parametrize("scenario", ["success", "validation_error", "upstream_error"])
@pytest.mark.parametrize("trailing_slash", [False, True])
def test_picker_bodies_are_not_logged(client, route, scenario, trailing_slash):
    marker = "synthetic-sensitive-catalog-data"
    is_search = route == "/v1/business-concepts"
    if is_search:
        body = {"glossaryQualifiedName": marker}
        result = _page(
            [
                BusinessConcept(
                    id=marker,
                    type="TERM",
                    name=marker,
                    qualifiedName=marker,
                    glossary=BusinessConceptGlossary(qualifiedName=marker),
                    url=f"https://tenant.atlan.com/assets/{marker}/overview",
                    categories=[],
                )
            ]
        )
        service_name = "src.main.list_business_concepts"
    else:
        body = {"selectedObjects": [{"id": marker, "name": marker}]}
        result = BusinessConceptValidationErrors(errors=[BusinessConceptValidationErrorItem(error=marker)])
        service_name = "src.main.validate_business_concepts"
    if scenario == "validation_error":
        body = {"glossaryQualifiedName": ""} if is_search else {"selectedObjects": [{"id": 123, "name": marker}]}
    elif scenario == "upstream_error":
        result = SystemErr(error=marker)

    logs = []
    sink = logger.add(logs.append, format="{message}")
    try:
        with mock.patch(service_name, return_value=result) as service, mock.patch("src.main.log_info") as raw_logger:
            response = client.post(route + ("/" if trailing_slash else ""), json=body)
        expected_status = (
            422
            if scenario == "validation_error"
            else 500
            if scenario == "upstream_error"
            else (200 if is_search else 400)
        )
        assert response.status_code == expected_status
        if scenario == "validation_error":
            service.assert_not_called()
        else:
            assert marker in response.text
            service.assert_called_once()
        if is_search and scenario == "success":
            assert response.headers["X-Total-Count"] == "1"
        assert marker not in "".join(logs)
        raw_logger.assert_not_called()
    finally:
        logger.remove(sink)


def test_legacy_logger_remains_enabled_for_other_routes(client):
    with mock.patch("src.main.log_info") as raw_logger:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    raw_logger.assert_called_once()
