from unittest import mock

import pytest
from pyatlan.client.atlan import AtlanClient
from pyatlan.errors import ErrorCode
from pyatlan.model.assets import AtlasGlossaryCategory, AtlasGlossaryTerm, Table
from pyatlan.model.search import DSL

from src.models.api_models import (
    BusinessConceptPage,
    BusinessConceptSelection,
    BusinessConceptValidationErrors,
    BusinessConceptValidationResult,
    SystemErr,
)
from src.services.business_concept_service import list_business_concepts, validate_business_concepts
from src.settings.atlan_settings import AtlanSettings


def _term(guid="term-1", glossary="glossary-qn"):
    term = AtlasGlossaryTerm.creator(name="Customer", glossary_qualified_name=glossary)
    term.guid = guid
    term.qualified_name = f"{guid}@{glossary}"
    term.description = "A customer"
    return term


def _settings():
    return AtlanSettings(
        base_url="https://tenant.atlan.com/",
        oauth_client_id="id",
        oauth_client_secret="secret",
    )


def _client(terms, count):
    client = mock.MagicMock()
    client.asset.search.return_value.current_page.return_value = terms
    client.asset.search.return_value.count = count
    return client


@pytest.mark.parametrize("glossary", [None, "glossary-qn"])
def test_search_filters_attributes_and_single_page(glossary):
    client = _client([_term()], 51)

    result = list_business_concepts(client, _settings(), glossary, 50, 1)

    assert isinstance(result, BusinessConceptPage)
    assert result.model_dump() == {
        "items": [
            {
                "id": "term-1",
                "type": "TERM",
                "name": "Customer",
                "qualifiedName": "term-1@glossary-qn",
                "description": "A customer",
                "glossary": {"qualifiedName": "glossary-qn"},
                "url": "https://tenant.atlan.com/assets/term-1/overview",
                "categories": [],
            }
        ],
        "pagination": {"offset": 50, "limit": 1, "total": 51, "hasMore": False, "nextOffset": None},
    }
    request = client.asset.search.call_args.args[0]
    query = request.dsl.query.to_dict()
    assert "AtlasGlossaryTerm" in str(query)
    assert "AtlasGlossaryCategory" in str(query)
    assert "ACTIVE" in str(query)
    assert ("__glossary" in str(query)) == (glossary is not None)
    if glossary:
        assert glossary in str(query)
    assert {"anchor", "description", "categories"} <= set(request.attributes)
    assert {"name", "qualifiedName"} <= set(request.relation_attributes)
    assert request.dsl.from_ == 50
    assert request.dsl.size == 1
    assert request.dsl.track_total_hits is True
    assert [sort.field for sort in request.dsl.sort] == ["__timestamp", "__guid"]
    client.asset.search.return_value.__iter__.assert_not_called()
    client.save.assert_not_called()
    client.asset.save.assert_not_called()
    client.asset.search.assert_called_once()


def test_duplicate_names_in_different_glossaries_and_continuation():
    client = _client([_term(), _term("term-2", "other-glossary")], 5)
    result = list_business_concepts(client, _settings(), None, 1, 2)
    assert isinstance(result, BusinessConceptPage)
    assert [item.name for item in result.items] == ["Customer", "Customer"]
    assert result.items[0].glossary != result.items[1].glossary
    assert result.pagination.hasMore is True
    assert result.pagination.nextOffset == 3
    assert result.pagination.total == 5


@pytest.mark.parametrize("offset,count", [(0, 0), (100, 5)])
def test_empty_page(offset, count):
    result = list_business_concepts(_client([], count), _settings(), None, offset, 300)
    assert isinstance(result, BusinessConceptPage)
    assert result.items == []
    assert result.pagination.hasMore is False
    assert result.pagination.nextOffset is None
    assert result.pagination.total == count


@pytest.mark.parametrize("offset,limit,expected", [(None, 2, (0, 2)), (4, None, (4, 300))])
def test_single_pagination_parameter_uses_sdk_counterpart(offset, limit, expected):
    client = _client([], 0)
    result = list_business_concepts(client, _settings(), None, offset, limit)
    assert isinstance(result, BusinessConceptPage)
    request = client.asset.search.call_args.args[0]
    assert (request.dsl.from_, request.dsl.size) == expected


def test_no_pagination_collects_all_sdk_pages():
    client = _client([_term()], 2)
    client.asset.search.return_value.__iter__.return_value = iter([_term(), _term("term-2")])
    result = list_business_concepts(client, _settings(), "glossary-qn", None, None)
    assert isinstance(result, BusinessConceptPage)
    assert [item.id for item in result.items] == ["term-1", "term-2"]
    assert result.pagination.total == 2
    assert result.pagination.hasMore is False
    assert result.pagination.nextOffset is None
    client.asset.search.return_value.current_page.assert_not_called()


def test_later_page_failure_is_not_partial_success():
    def pages():
        yield _term()
        raise ErrorCode.API_TOKEN_NOT_FOUND_BY_NAME.exception_with_parameters("later-page")

    client = _client([], 2)
    client.asset.search.return_value.__iter__.side_effect = pages
    result = list_business_concepts(client, _settings(), None, None, None)
    assert isinstance(result, SystemErr)


def test_incomplete_unpaginated_response_is_error():
    client = _client([], 2)
    client.asset.search.return_value.__iter__.return_value = iter([_term()])
    result = list_business_concepts(client, _settings(), None, None, None)
    assert isinstance(result, SystemErr)


def test_large_limit_and_offset_are_forwarded_without_clamping():
    client = _client([], 0)
    result = list_business_concepts(client, _settings(), None, 10001, 1001)
    assert isinstance(result, BusinessConceptPage)
    request = client.asset.search.call_args.args[0]
    assert (request.dsl.from_, request.dsl.size) == (10001, 1001)
    assert DSL.__fields__["size"].default == 300


def test_nullable_description():
    term = _term()
    term.description = None
    result = list_business_concepts(_client([term], 1), _settings(), None, 0, 300)
    assert isinstance(result, BusinessConceptPage)
    assert result.items[0].description is None


def _category(guid="category-1", name="Finance", glossary="glossary-qn"):
    category = AtlasGlossaryCategory.creator(name=name, glossary_qualified_name=glossary)
    category.guid = guid
    category.qualified_name = f"{guid}@{glossary}"
    return category


def test_mixed_page_includes_category_and_direct_term_memberships():
    category = _category()
    term = _term()
    term.categories = [category, _category("category-2", "Reporting")]
    client = _client([category, term], 3)

    result = list_business_concepts(client, _settings(), None, 0, 2)

    assert isinstance(result, BusinessConceptPage)
    assert [item.type for item in result.items] == ["CATEGORY", "TERM"]
    assert result.items[0].categories == []
    assert result.items[0].description is None
    assert result.items[0].url == "https://tenant.atlan.com/assets/category-1/overview"
    assert [category.model_dump() for category in result.items[1].categories] == [
        {"id": "category-1", "name": "Finance", "qualifiedName": "category-1@glossary-qn"},
        {"id": "category-2", "name": "Reporting", "qualifiedName": "category-2@glossary-qn"},
    ]
    assert result.pagination.hasMore is True
    assert result.pagination.nextOffset == 2
    assert result.pagination.total == 3
    client.asset.search.assert_called_once()


def test_category_without_terms_is_listed():
    result = list_business_concepts(_client([_category()], 1), _settings(), "glossary-qn", 0, 300)
    assert isinstance(result, BusinessConceptPage)
    assert len(result.items) == 1
    assert result.items[0].type == "CATEGORY"
    assert result.items[0].categories == []


@pytest.mark.parametrize("missing", ["guid", "name", "qualified_name"])
def test_invalid_associated_category_is_an_error(missing):
    category = _category()
    setattr(category, missing, None)
    term = _term()
    term.categories = [category]
    result = list_business_concepts(_client([term], 1), _settings(), None, 0, 300)
    assert isinstance(result, SystemErr)
    assert "BUSINESS_CONCEPT_LOOKUP_FAILED" in result.error


@pytest.mark.parametrize("invalid", ["type", "guid", "anchor", "qualified_name", "name"])
def test_invalid_provider_assets_are_not_silently_skipped(invalid):
    term = _term()
    if invalid == "type":
        term = Table()
    elif invalid == "anchor":
        term.anchor = None
    else:
        setattr(term, invalid, None)
    result = list_business_concepts(_client([term], 1), _settings(), None, 0, 300)
    assert isinstance(result, SystemErr)
    assert "BUSINESS_CONCEPT_LOOKUP_FAILED" in result.error


def test_inconsistent_empty_page_is_error():
    result = list_business_concepts(_client([], 1), _settings(), None, 0, 300)
    assert isinstance(result, SystemErr)


def test_name_prefix_is_case_insensitive_and_absent_by_default():
    client = _client([], 0)
    list_business_concepts(client, _settings(), None, 0, 5, "Cle")
    with_prefix = str(client.asset.search.call_args.args[0].dsl.query.to_dict())
    list_business_concepts(client, _settings(), None, 0, 5)
    without_prefix = str(client.asset.search.call_args.args[0].dsl.query.to_dict())
    assert "{'prefix': {'name.keyword': {'value': 'Cle', 'case_insensitive': True}}}" in with_prefix
    assert "prefix" not in without_prefix


def test_terms_only_excludes_categories_from_search():
    client = _client([], 0)
    list_business_concepts(client, _settings(), "glossary-qn", 0, 5, terms_only=True)
    query = str(client.asset.search.call_args.args[0].dsl.query.to_dict())
    assert "AtlasGlossaryTerm" in query
    assert "AtlasGlossaryCategory" not in query


def _selection(guid, name=None):
    return BusinessConceptSelection(id=guid, name=name)


def test_validation_accepts_found_terms_with_scoped_search():
    client = _client([_term("term-1"), _term("term-2")], 2)
    result = validate_business_concepts(
        client, "glossary-qn", [_selection("term-1"), _selection("term-2"), _selection("term-1")]
    )
    assert result == BusinessConceptValidationResult(valid=True)
    request = client.asset.search.call_args.args[0]
    query = str(request.dsl.query.to_dict())
    assert all(value in query for value in ["ACTIVE", "__glossary", "glossary-qn", "term-1", "term-2"])
    assert "AtlasGlossaryCategory" not in query
    assert (request.dsl.from_, request.dsl.size) == (0, 2)


@pytest.mark.parametrize("glossary,scope", [("glossary-qn", "glossary 'glossary-qn'"), (None, "Atlan")])
def test_validation_reports_each_missing_concept_once(glossary, scope):
    client = _client([_term("term-1")], 1)
    selected = [_selection("term-1"), _selection("gone", "Trade"), _selection("gone", "Trade"), _selection("x")]
    result = validate_business_concepts(client, glossary, selected)
    assert isinstance(result, BusinessConceptValidationErrors)
    assert [item.error.split(" is ")[0] for item in result.errors] == ["'Trade'", "'x'"]
    assert scope in result.errors[0].error
    assert ("__glossary" in str(client.asset.search.call_args.args[0].dsl.query.to_dict())) == (glossary is not None)


def test_validation_provider_failure():
    client = _client([], 0)
    client.asset.search.side_effect = ErrorCode.API_TOKEN_NOT_FOUND_BY_NAME.exception_with_parameters("secret")
    result = validate_business_concepts(client, "glossary-qn", [_selection("term-1")])
    assert isinstance(result, SystemErr)
    assert "BUSINESS_CONCEPT_VALIDATION_FAILED" in result.error
    assert "secret" not in result.error


@pytest.mark.parametrize("guids,count", [(["term-1"], 2), (["unknown"], 1), (["term-1", "term-1"], 2)])
def test_validation_incomplete_or_uncorrelated_results_are_errors(guids, count):
    client = _client([_term(guid) for guid in guids], count)
    result = validate_business_concepts(client, None, [_selection("term-1"), _selection("term-2")])
    assert isinstance(result, SystemErr)
    assert "BUSINESS_CONCEPT_VALIDATION_FAILED" in result.error


def test_provider_failure_is_not_empty_success():
    client = _client([], 0)
    client.asset.search.side_effect = ErrorCode.API_TOKEN_NOT_FOUND_BY_NAME.exception_with_parameters("secret")
    result = list_business_concepts(client, _settings(), None, 0, 300)
    assert isinstance(result, SystemErr)
    assert "BUSINESS_CONCEPT_LOOKUP_FAILED" in result.error
    assert "secret" not in result.error


@pytest.mark.parametrize("count", [2, 100001])
def test_real_sdk_response_mapping_and_large_result_order(count):
    client = AtlanClient(
        base_url="https://tenant.atlan.com", api_key="test-key", oauth_client_id="", oauth_client_secret=""
    )
    raw_response = {
        "approximateCount": count,
        "entities": [
            {
                "typeName": "AtlasGlossaryTerm",
                "guid": "term-guid",
                "attributes": {
                    "name": "Customer",
                    "qualifiedName": "term-qn",
                    "description": "A customer",
                    "anchor": {
                        "typeName": "AtlasGlossary",
                        "guid": "glossary-guid",
                        "uniqueAttributes": {"qualifiedName": "glossary-qn"},
                    },
                },
            }
        ],
    }
    with mock.patch.object(AtlanClient, "_call_api", return_value=raw_response) as transport:
        result = list_business_concepts(client, _settings(), None, 0, 1)
    assert isinstance(result, BusinessConceptPage)
    assert result.items[0].glossary.qualifiedName == "glossary-qn"
    assert result.items[0].id == "term-guid"
    assert result.pagination.hasMore is True
    assert result.pagination.nextOffset == 1
    assert result.pagination.total == count
    transport.assert_called_once()


def test_real_sdk_mixed_payload_with_category_references():
    client = AtlanClient(
        base_url="https://tenant.atlan.com", api_key="test-key", oauth_client_id="", oauth_client_secret=""
    )
    anchor = {
        "typeName": "AtlasGlossary",
        "guid": "glossary-guid",
        "uniqueAttributes": {"qualifiedName": "glossary-qn"},
    }
    categories = [
        {
            "typeName": "AtlasGlossaryCategory",
            "guid": "category-guid",
            "attributes": {"name": "Finance", "qualifiedName": "category-qn"},
        },
        {
            "typeName": "AtlasGlossaryCategory",
            "guid": "other-category-guid",
            "attributes": {"name": "Reporting"},
            "uniqueAttributes": {"qualifiedName": "other-category-qn"},
        },
    ]
    term = {
        "typeName": "AtlasGlossaryTerm",
        "guid": "term-guid",
        "attributes": {"name": "Customer", "qualifiedName": "term-qn", "anchor": anchor, "categories": categories},
    }
    raw_response = {
        "approximateCount": 3,
        "entities": [
            term,
            {
                "typeName": "AtlasGlossaryCategory",
                "guid": "category-guid",
                "attributes": {"name": "Finance", "qualifiedName": "category-qn", "anchor": anchor},
            },
        ],
    }
    with mock.patch.object(AtlanClient, "_call_api", return_value=raw_response) as transport:
        result = list_business_concepts(client, _settings(), "glossary-qn", 0, 2)
    assert isinstance(result, BusinessConceptPage)
    assert [item.type for item in result.items] == ["TERM", "CATEGORY"]
    assert [category.model_dump() for category in result.items[0].categories] == [
        {"id": "category-guid", "name": "Finance", "qualifiedName": "category-qn"},
        {"id": "other-category-guid", "name": "Reporting", "qualifiedName": "other-category-qn"},
    ]
    assert result.items[1].categories == []
    assert result.items[1].glossary.qualifiedName == "glossary-qn"
    assert result.pagination.hasMore is True
    assert result.pagination.nextOffset == 2
    transport.assert_called_once()
