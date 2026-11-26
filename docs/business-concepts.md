# Business concepts

The adapter exposes three read-only APIs for Atlan glossary terms and categories.
They run independently of provisioning and never create or update catalog assets.

| What you need | Endpoint | Identifier |
| --- | --- | --- |
| Display a known concept's label and link | `POST /v1/business-concepts/lookup` | Complete Atlan asset URL |
| Search concepts for a picker | `POST /v1/business-concepts` | Returns Atlan GUIDs |
| Check selected terms are still available | `POST /v1/business-concepts/validate` | Atlan term GUIDs |

Use the [OpenAPI specification](API.yaml) for complete schemas. All examples below
use fictitious tenant names and identifiers; replace them before making a real call.

## Configuration and access

Configure the tenant once in the adapter, not as a separate request field:

```yaml
# tech-adapter/config/application.yaml
base_url: https://tenant.atlan.com
```

`ATLAN_BASE_URL` overrides this value. Supply `ATLAN_OAUTH_CLIENT_ID` and
`ATLAN_OAUTH_CLIENT_SECRET` through environment variables or a local, git-ignored
`.env` file. The OAuth principal needs [read access](required_atlan_permissions.md)
to the glossaries being exposed.

All three APIs use that service principal's visibility, not the calling user's
identity. Restrict access to the service at the network or gateway boundary.
Lookup can additionally require its own API key:

| Variable | Default | Purpose |
| --- | --- | --- |
| `BUSINESS_CONCEPT_API_KEY` | Unset | Require this secret in the lookup request's `X-API-Key` header. An empty configured key is invalid. |
| `BUSINESS_CONCEPT_TIMEOUT_SECONDS` | `4` | Total lookup budget per batch, including OAuth, queued calls and response bodies. |
| `BUSINESS_CONCEPT_CALL_TIMEOUT_SECONDS` | `2` | Timeout for each HTTP connect, read, write and connection-pool operation. |
| `BUSINESS_CONCEPT_CONCURRENCY` | `10` | Maximum simultaneous asset lookups per batch; configurable from 1 to 100. |

Timeout values must be positive and finite. They apply to **lookup only**;
picker search and validation use the existing SDK client and its timeout/retry behavior.

The adapter API key and Atlan OAuth credentials are separate secrets. The API key
does **not** protect provisioning, picker search or selection validation.

## Look up labels and navigation links

Send complete URLs in `identifiers`. Both forms are supported:

```text
https://tenant.atlan.com/assets/<guid>
https://tenant.atlan.com/assets/<guid>/overview
```

The scheme, hostname and effective port must match the configured tenant. If
`base_url` includes a base path, the asset URL must include it too. The adapter
extracts the GUID and calls the configured Atlan API; it never fetches an input URL.

```sh
curl --fail-with-body --request POST \
  http://127.0.0.1:5002/v1/business-concepts/lookup \
  --header 'Content-Type: application/json' \
  --data '{"identifiers":["https://tenant.atlan.com/assets/11111111-2222-4333-8444-555555555555"]}'
```

Example response for an active term named Trade:

```json
{
  "items": [
    {
      "id": "https://tenant.atlan.com/assets/11111111-2222-4333-8444-555555555555",
      "status": "resolved",
      "label": "Trade",
      "url": "https://tenant.atlan.com/assets/11111111-2222-4333-8444-555555555555/overview"
    }
  ]
}
```

When authentication is enabled, also pass
`--header "X-API-Key: ${BUSINESS_CONCEPT_API_KEY}"` using a securely supplied value.

### Results and correlation

There is exactly one result per distinct input URL. Duplicates are looked up once;
two different URLs for the same GUID remain two distinct response items. Response
order is not significant. Always correlate using `id`, which preserves the original
URL exactly, including its spelling, query parameters and fragment.

| Status | Fields | Meaning |
| --- | --- | --- |
| `resolved` | `id`, `status`, `label`, `url` | An active term or category was found. `url` is its canonical overview link. |
| `not_found` | `id`, `status` | A definitive GUID miss, deleted asset or known non-concept asset type. |
| `error` | `id`, `status`, `code` | Temporary failure for this identifier; `code` is `UPSTREAM_UNAVAILABLE`. |

A processed batch returns HTTP 200, including batches containing only definitive
misses or a mix of results and item errors. If every lookup is unavailable, the
adapter returns HTTP 503 instead. Catalog timeouts and authentication failures
are never reported as definitive misses.

### Input rules and HTTP errors

`identifiers` must be a nonempty array of nonempty URL strings. There is no
adapter-side entry-count limit; the caller owns batching. Concurrency and time
budgets still bound catalog work, so use reasonably sized batches.

Embedded credentials, whitespace/control characters, unsupported paths, missing
GUIDs and unsafe decoded GUID segments are invalid. URLs are not trimmed to make
them valid. A single invalid or foreign-tenant URL rejects the whole batch before
catalog authentication. Extra request fields are rejected.

HTTP errors have this shape:

```json
{
  "code": "UPSTREAM_UNAVAILABLE",
  "message": "The external catalog is temporarily unavailable."
}
```

| HTTP | Code | Caller action |
| --- | --- | --- |
| 400 | `INVALID_REQUEST` | Correct the body or URLs; do not retry unchanged. |
| 401 | `UNAUTHENTICATED` | Supply the configured adapter API key. |
| 403 | `FORBIDDEN` | Check any deployment authorization policy. |
| 429 | `RATE_LIMITED` | Apply the caller's retry budget. |
| 500 | `INTERNAL_ERROR` | Apply the caller's retry budget; use `X-Request-ID` for support. |
| 503 | `UPSTREAM_UNAVAILABLE` | Check catalog availability/access and apply the caller's retry budget. |

The adapter has no built-in caller-role policy or rate limiter; 403 and 429 are
reserved for such deployment policies. Catalog 401/403 responses are upstream
failures, not adapter API-key errors.

Lookup performs no automatic retries or redirects, including after an upstream
401. The caller schedules retries and should retry only errored identifiers after
a partial response. Set its timeout above the adapter's batch budget, with margin
for HTTP and serialization overhead.

## Search concepts for a picker

The request body is required; `{}` searches all readable glossaries for active
terms. Use explicit pagination for interactive requests and large catalogs:

```sh
curl --fail-with-body --request POST \
  'http://127.0.0.1:5002/v1/business-concepts?offset=0&limit=20&filter=tra' \
  --header 'Content-Type: application/json' \
  --data '{"glossaryQualifiedName":"example-glossary"}'
```

| Field | Location | Behavior |
| --- | --- | --- |
| `glossaryQualifiedName` | JSON body | Optional exact glossary qualified name; omission searches all readable glossaries. |
| `includeCategories` | JSON body | Defaults to `false`; `true` also lists standalone categories, even categories without terms. |
| `filter` | Query | Optional case-insensitive name prefix. |
| `offset` | Query | Nonnegative starting offset; defaults to SDK offset 0 when pagination is enabled. |
| `limit` | Query | Positive page size; defaults to SDK page size 300 when only `offset` is provided. |

Supplying either `offset` or `limit` enables pagination. **Omitting both collects
all matching SDK pages**, not just the first page. There is no adapter-specific
maximum or silent clamping; Atlan may reject unsupported page sizes or offsets.

The HTTP 200 body is a bare array, suitable for a Witboost Custom URL Picker:

```json
[
  {
    "id": "11111111-2222-4333-8444-555555555555",
    "type": "TERM",
    "name": "Trade",
    "qualifiedName": "example-term@example-glossary",
    "description": null,
    "glossary": {"qualifiedName": "example-glossary"},
    "url": "https://tenant.atlan.com/assets/11111111-2222-4333-8444-555555555555/overview",
    "categories": [],
    "category": ""
  }
]
```

Terms include their direct categories as `{id, name, qualifiedName}` references;
`category` joins those category names with `, `. Uncategorized terms have an empty
array and label. Standalone `CATEGORY` items also have `categories: []` and
`category: ""`; these fields do not describe category children or ancestry.

Pagination is in response headers, not a JSON envelope:

| Header | Meaning |
| --- | --- |
| `X-Total-Count` | Total readable concepts matching the filters and selected types. |
| `X-Offset` | Effective starting offset. |
| `X-Limit` | Effective page size; omitted without explicit pagination. |
| `X-Has-More` | Whether another page exists. |
| `X-Next-Offset` | Next offset; present only when another page exists. |

Use `curl --include` to inspect these headers. Results are ordered by creation time
then GUID. An empty search or page past the end returns `[]`; a page past the end
still reports the matching total. Invalid bodies/parameters return 422 with
`detail`; catalog/mapping failures return 500 with `{"error":"..."}`.

The catalog index is eventually consistent: offset pagination is not a snapshot.
An empty result does not distinguish an absent glossary from one with no readable
matching concepts. Browser clients need the deployment's CORS policy to expose
pagination headers; do not assume a UI proxy forwards them.

## Validate selected terms

Send term **GUIDs**, not lookup URLs. Extra selected-object fields such as picker
display metadata are accepted and ignored:

```sh
curl --fail-with-body --request POST \
  http://127.0.0.1:5002/v1/business-concepts/validate \
  --header 'Content-Type: application/json' \
  --data '{"selectedObjects":[{"id":"11111111-2222-4333-8444-555555555555","name":"Trade"}],"queryParameters":{"glossaryQualifiedName":"example-glossary"}}'
```

An active term is valid when its GUID exists and, if a glossary was specified,
belongs to that glossary. Omit `queryParameters` to check all readable glossaries.
Categories are not valid term selections, even if discovery lists them.

| HTTP | Response |
| --- | --- |
| 200 | `{"valid":true}` when every selected term is available. |
| 400 | `{"errors":[{"error":"..."}]}` with one entry per distinct unavailable term. |
| 422 | Invalid body, including an empty `selectedObjects` array or a missing ID. |
| 500 | `{"error":"..."}` for catalog failures or incomplete/inconsistent search results. |

This validates availability, not descriptor mapping. Discovery GUIDs, URLs and
qualified names are not automatically valid descriptor `tagFQN` values:
provisioning still interprets `tagFQN` as a term name in its configured glossary.

## Connect Witboost and operate the service

For Witboost versions supporting external concept sources, configure a source
whose prefix matches complete Atlan asset URLs:

```yaml
mesh:
  marketplace:
    externalBusinessConcepts:
      sources:
        - id: atlan
          prefix: https://tenant.atlan.com/assets/
          baseUrl: http://atlan-data-catalog-plugin:5002
          timeoutMs: 5000
          apiKey: ${ATLAN_ADAPTER_API_KEY}
```

Set Core's `ATLAN_ADAPTER_API_KEY` to the adapter's `BUSINESS_CONCEPT_API_KEY`, or
omit the key configuration on both sides when disabled. Ensure the caller sends
`{"identifiers":[...]}` to `/v1/business-concepts/lookup` and preserves full URLs;
clients sending `ids` or stripped GUIDs require an integration update.

Use a service address reachable from the backend. `127.0.0.1` applies only when
both processes share a host; Docker Desktop callers can use `host.docker.internal`
to reach a host-run adapter. `0.0.0.0` is a listening address, not a destination.
Restart the caller after changing static source configuration.

`GET /health` checks HTTP process health without credentials or catalog calls.
It does not verify OAuth credentials, permissions or catalog availability. See
[Docker](../tech-adapter/docs/docker.md) and [Helm](deployment.md) for deployment.

Lookup responses and completion logs include a correlation ID through
`X-Request-ID`. Lookup does not log raw bodies, auth headers or upstream error
payloads. Other routes still use the legacy request/response-body logger: do not
send secrets in picker metadata or descriptors, and review log access and retention.

### Known limitations

The generated `/openapi.json` currently includes an automatic 422 response for
lookup, although invalid lookup input returns 400. The published specifications
document the actual 400 response.

An upstream entity with an empty string `typeName` currently follows the
non-concept `not_found` branch rather than producing an availability error.
This malformed-payload edge case needs stricter type validation and a regression test.
