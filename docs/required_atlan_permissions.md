# Required Atlan Permissions — Service Principal

This document lists the permissions to grant, in Atlan, to the service
principal used by the Witboost Data Catalog Plugin for Atlan.

## Authentication

The data catalog plugin connects to Atlan as a single service principal, authenticated
via **OAuth 2.0 Client Credentials** (client ID + client secret). All
permissions below must be granted to that service principal, scoped to:

- the **connections** where cataloged data assets (databases, schemas,
  tables/views, columns) live;
- the **glossaries** used for Business Terms;
- the **domains** used for Data Products.

Connections and domains must already exist in Atlan. Glossaries can be
pre-provisioned or created by the plugin when `glossary.create-if-missing` is
enabled and the service principal has the required permission.

## Permissions to assign

The [business concept APIs](business-concepts.md) (`POST /v1/business-concepts`,
`POST /v1/business-concepts/validate` and `POST /v1/business-concepts/lookup`)
require only **View/Read assets** on the glossaries
to expose (row 1 below), using the existing OAuth service principal. No term
creation, update, or custom-metadata permissions are needed for this read path.
Without `glossaryQualifiedName`, all active terms (and, with `includeCategories: true`,
categories) readable by that principal are
eligible, regardless of the plugin's glossary mappings. The endpoint does not
impersonate the calling user; restrict access to the plugin accordingly.

Lookup also requires access to `GET /api/meta/entity/guid/{guid}` for terms
and categories and the existing OAuth token endpoint. Catalog access failures
produce explicit unavailability, never a definitive miss. The optional lookup
API key is a separate adapter credential: it does not grant catalog permissions
or protect discovery and selection validation.

| #  | What the data catalog plugin needs to do | Permission to grant | Scope | Why |
|----|---|---|---|---|
| 1  | Search and view assets, glossaries, terms, categories, domains and data products | **View/Read assets** | Connections, glossaries, domains in scope | Before creating or changing anything, the adapter always checks whether the item already exists |
| 2  | Create and update databases, schemas, tables/views and columns | **Create assets**, **Update assets** | Connections in scope | Cataloging a data product creates/updates its metadata structure in Atlan |
| 3  | Archive assets during reconciliation or de-provisioning | **Delete assets** (archive) | Connections and domains in scope | Removed columns and de-provisioned technical assets and DataProducts can be archived |
| 4  | Permanently remove catalog assets on de-provisioning | **Purge assets** (permanent delete) | Connections and domains in scope | Purge can remove technical assets, columns and the DataProduct; `removeData: true` selects it for the request |
| 5  | Restore a previously archived asset | **Restore assets** | Connections and domains in scope | Re-provisioning a component whose asset was archived restores it instead of duplicating it |
| 6  | Create glossaries and business terms | **Create/manage glossaries and terms** | Glossaries in scope | When needed, the adapter creates glossary terms referenced by descriptor tags and can create a missing glossary if configured |
| 7  | Link business terms to data assets | **Update assets** (manage related terms) | Connections and glossaries in scope | Associates the created business term with the corresponding data asset |
| 8  | Create a custom metadata structure to store Witboost-specific attributes | **Manage custom metadata (typedefs)** | Tenant-wide (admin-level capability, not connection-scoped) | The first time it runs, the adapter creates a small custom metadata structure to store Witboost identifiers (component id, domain, environment, etc.), if not already present |
| 9  | Set custom metadata values on assets | **Update custom metadata** | Connections in scope | Writes the Witboost identifiers into the custom metadata fields on the assets it manages |
| 10 | Read the target domain for each Data Product | **Read domains** | Domains in scope | Domains are not created by the adapter; it only needs to find and validate the configured one |
| 11 | Create and update Data Products, including their linked assets | **Create Data Products**, **Update Data Products** | Domains in scope | Materializes each Witboost Data Product as an Atlan Data Product |


## Nice to have (optional) permissions

| # | What the data catalog plugin needs to do | Permission to grant | Scope | Why                                                                                           |
|---|---|---|---|-----------------------------------------------------------------------------------------------|
| 1 | Look up Atlan groups by name | **Read groups** | Tenant-wide (admin-level capability) | Resolves DataProduct group ownership during provisioning |
| 2 | Look up Atlan users by email | **Read users** | Tenant-wide (admin-level capability) | Resolves DataProduct user ownership during provisioning |
