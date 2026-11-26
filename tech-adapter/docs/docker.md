# Running with Docker

Run these commands from `tech-adapter/`, which is the Docker build context.

## Build

```sh
docker build -t atlan-data-catalog-plugin .
```

Poetry and the application use separate virtual environments inside the image.
Local `.env` files, `config/application.yaml` and Python caches are excluded from
the build context. Tenant configuration and secrets must be supplied at runtime.
Rebuilding a tag does not update an existing container; recreate it separately
with the intended environment, mounts and port bindings.

## Configure and run

Copy `.env.example` to a local, git-ignored `.env` file. Set:

- `ATLAN_BASE_URL` to the tenant URL, for example `https://tenant.atlan.com`
  (uncomment the example line).
- `ATLAN_OAUTH_CLIENT_ID` and `ATLAN_OAUTH_CLIENT_SECRET` to the service credentials.
- Optionally, `BUSINESS_CONCEPT_API_KEY` to protect concept lookup via `X-API-Key`.
  This does not protect the rest of the API.

Protect the file and do not commit real credentials. Avoid literal secrets in
shell commands or Docker build arguments.

```sh
docker run --detach --name atlan-data-catalog-plugin \
  --env-file .env \
  --publish 127.0.0.1:5002:5002 \
  atlan-data-catalog-plugin
```

Once the server has started, check it from the host:

```sh
curl --fail-with-body http://127.0.0.1:5002/health
```

This checks HTTP process health only; it does not contact Atlan or validate
credentials. Interactive API documentation is at <http://127.0.0.1:5002/docs>.
The port binding above accepts host-local traffic only. For other containers,
use a shared Docker network and the container's service name, with appropriate
network/gateway access controls.

### Optional YAML configuration

For provisioning mappings or other non-secret settings, prepare
`config/application.yaml` from `config/application-sample.yaml` and mount it
read-only. Use this alternative run command:

```sh
docker run --detach --name atlan-data-catalog-plugin \
  --env-file .env \
  --env ATLAN_CONFIG_FILE=/app/config/application.yaml \
  --mount "type=bind,source=$(pwd)/config/application.yaml,target=/app/config/application.yaml,readonly" \
  --publish 127.0.0.1:5002:5002 \
  atlan-data-catalog-plugin
```

The source file must already exist. Environment variables override YAML values.
Never put OAuth credentials or the lookup API key in the mounted YAML.

## OpenTelemetry

Pass `open_telemetry_activation` after the image name to enable automatic
instrumentation. For a collector running on the Docker Desktop host:

```sh
docker run --detach --name atlan-data-catalog-plugin \
  --env-file .env \
  --env OTEL_METRICS_EXPORTER=none \
  --env OTEL_RESOURCE_ATTRIBUTES=service.name=AtlanDataCatalogPlugin \
  --env OTEL_EXPORTER_OTLP_PROTOCOL=grpc \
  --env OTEL_EXPORTER_OTLP_ENDPOINT=http://host.docker.internal:4317 \
  --publish 127.0.0.1:5002:5002 \
  atlan-data-catalog-plugin open_telemetry_activation
```

Replace the collector address for your deployment. `localhost` inside a container
refers to that container, not the host. See [OpenTelemetry setup](opentelemetry.md)
for instrumentation details and the [business concepts guide](../../docs/business-concepts.md)
for catalog smoke calls and Witboost registration.
