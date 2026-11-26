from __future__ import annotations

from loguru import logger
from pyatlan.client.atlan import AtlanClient
from pyatlan.errors import AtlanError
from pyatlan.model.assets import Asset, AtlasGlossaryCategory, AtlasGlossaryTerm
from pyatlan.model.enums import SortOrder
from pyatlan.model.fluent_search import CompoundQuery, FluentSearch

from src.models.api_models import (
    BusinessConcept,
    BusinessConceptCategory,
    BusinessConceptGlossary,
    BusinessConceptPage,
    BusinessConceptPagination,
    BusinessConceptSelection,
    BusinessConceptType,
    BusinessConceptValidationErrorItem,
    BusinessConceptValidationErrors,
    BusinessConceptValidationResult,
    SystemErr,
)
from src.settings.atlan_settings import AtlanSettings


def _active_concepts(glossary_qualified_name: str | None, terms_only: bool = False) -> FluentSearch:
    type_names = ["AtlasGlossaryTerm"] if terms_only else ["AtlasGlossaryTerm", "AtlasGlossaryCategory"]
    search = FluentSearch().where(CompoundQuery.active_assets()).where(Asset.TYPE_NAME.within(type_names))
    if glossary_qualified_name is not None:
        search = search.where(AtlasGlossaryTerm.ANCHOR.eq(glossary_qualified_name))
    return search


def list_business_concepts(
    client: AtlanClient,
    settings: AtlanSettings,
    glossary_qualified_name: str | None,
    offset: int | None,
    limit: int | None,
    name_prefix: str | None = None,
    terms_only: bool = False,
) -> BusinessConceptPage | SystemErr:
    try:
        search = (
            _active_concepts(glossary_qualified_name, terms_only)
            .include_on_results(AtlasGlossaryTerm.ANCHOR)
            .include_on_results(AtlasGlossaryTerm.DESCRIPTION)
            .include_on_results(AtlasGlossaryTerm.CATEGORIES)
            .include_on_relations(Asset.NAME)
            .include_on_relations(Asset.QUALIFIED_NAME)
            # Timestamp-first ordering prevents the SDK changing order for large result sets.
            .sort(Asset.CREATE_TIME.order(SortOrder.ASCENDING))
            .sort(Asset.GUID.order(SortOrder.ASCENDING))
        )
        if name_prefix is not None:
            search = search.where(Asset.NAME.startswith(name_prefix, case_insensitive=True))

        request = search.to_request()
        paginated = offset is not None or limit is not None
        if offset is not None:
            request.dsl.from_ = offset
        if limit is not None:
            request.dsl.size = limit
        effective_offset = request.dsl.from_
        effective_limit = request.dsl.size
        request.dsl.track_total_hits = True
        results = client.asset.search(request)
        items = []
        # Without explicit pagination, the SDK lazily fetches all provider pages.
        assets = results.current_page() if paginated else results
        for asset in assets:
            if not isinstance(asset, (AtlasGlossaryTerm, AtlasGlossaryCategory)):
                raise ValueError("Atlan returned an unsupported business concept asset")
            anchor = asset.anchor
            if not asset.guid or not asset.name or not asset.qualified_name or not anchor or not anchor.qualified_name:
                raise ValueError("Atlan returned a business concept with missing identity fields")
            categories = []
            if isinstance(asset, AtlasGlossaryTerm):
                for category in asset.categories or []:
                    if not category.guid or not category.name or not category.qualified_name:
                        raise ValueError("Atlan returned an associated category with missing identity fields")
                    categories.append(
                        BusinessConceptCategory(
                            id=category.guid, name=category.name, qualifiedName=category.qualified_name
                        )
                    )
            items.append(
                BusinessConcept(
                    id=asset.guid,
                    type=(
                        BusinessConceptType.TERM
                        if isinstance(asset, AtlasGlossaryTerm)
                        else BusinessConceptType.CATEGORY
                    ),
                    name=asset.name,
                    qualifiedName=asset.qualified_name,
                    description=asset.description,
                    glossary=BusinessConceptGlossary(qualifiedName=anchor.qualified_name),
                    url=f"{settings.base_url.rstrip('/')}/assets/{asset.guid}/overview",
                    categories=categories,
                )
            )
        next_offset = effective_offset + len(items)
        has_more = paginated and next_offset < results.count
        if not paginated and len(items) < results.count:
            raise ValueError("Atlan returned fewer concepts than the reported total")
        if has_more and not items:
            raise ValueError("Atlan returned an empty page before the reported end of results")
        return BusinessConceptPage(
            items=items,
            pagination=BusinessConceptPagination(
                offset=effective_offset,
                limit=effective_limit,
                total=results.count,
                hasMore=has_more,
                nextOffset=next_offset if has_more else None,
            ),
        )
    except (AtlanError, ValueError):
        logger.error("BUSINESS_CONCEPT_LOOKUP_FAILED")
        return SystemErr(error="BUSINESS_CONCEPT_LOOKUP_FAILED: Unable to retrieve business concepts from Atlan.")


def validate_business_concepts(
    client: AtlanClient,
    glossary_qualified_name: str | None,
    selected: list[BusinessConceptSelection],
) -> BusinessConceptValidationResult | BusinessConceptValidationErrors | SystemErr:
    selections = {item.id: item for item in selected}
    try:
        request = (
            _active_concepts(glossary_qualified_name, terms_only=True)
            .where(Asset.GUID.within(list(selections)))
            .page_size(len(selections))
            .to_request()
        )
        request.dsl.track_total_hits = True
        results = client.asset.search(request)
        assets = list(results.current_page())
        found = set()
        for asset in assets:
            if not isinstance(asset, AtlasGlossaryTerm) or asset.guid not in selections or asset.guid in found:
                raise ValueError("Invalid concept identity in validation response")
            found.add(asset.guid)
        if len(assets) != results.count:
            raise ValueError("Incomplete concept validation response")
        scope = f"glossary '{glossary_qualified_name}'" if glossary_qualified_name is not None else "Atlan"
        errors = [
            BusinessConceptValidationErrorItem(error=f"'{item.name or item.id}' is not an active term in {scope}.")
            for item in selections.values()
            if item.id not in found
        ]
        return BusinessConceptValidationErrors(errors=errors) if errors else BusinessConceptValidationResult(valid=True)
    except (AtlanError, ValueError):
        logger.error("BUSINESS_CONCEPT_VALIDATION_FAILED")
        return SystemErr(error="BUSINESS_CONCEPT_VALIDATION_FAILED: Unable to validate business concepts in Atlan.")
