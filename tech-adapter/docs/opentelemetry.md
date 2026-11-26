# OpenTelemetry instrumentation

[OpenTelemetry](https://opentelemetry.io/docs/concepts/) collects application
telemetry such as metrics, logs and traces. The service can use automatic Python
instrumentation and export telemetry to an OTLP-compatible backend.

## Automatic instrumentation

The necessary Python packages are included in `pyproject.toml`. From
`tech-adapter/`, after completing the [setup](../../README.md#building), run:

```sh
OTEL_SERVICE_NAME=your-service-name \
OTEL_TRACES_EXPORTER=console,otlp \
OTEL_METRICS_EXPORTER=console \
OTEL_EXPORTER_OTLP_PROTOCOL=grpc \
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 \
poetry run opentelemetry-instrument \
uvicorn src.main:app --host localhost --port 5002
```

`OTEL_SERVICE_NAME` identifies the service, `OTEL_TRACES_EXPORTER` and
`OTEL_METRICS_EXPORTER` select exporters, and `OTEL_EXPORTER_OTLP_ENDPOINT`
points to the collector. Set the endpoint and protocol to match your backend;
the example assumes a local gRPC collector.

See the [OpenTelemetry agent configuration](https://opentelemetry.io/docs/instrumentation/python/automatic/agent-config/)
for other settings. For container instrumentation, including access to a host
collector, see the [Docker guide](docker.md#opentelemetry).

## SigNoz backend

[SigNoz](https://signoz.io/) is one possible backend for metrics and traces.
Follow its [Docker installation guide](https://signoz.io/docs/install/docker/)
and use the OTLP collector endpoint exposed by your installation.

Check the service at <http://localhost:5002/health>, then use the SigNoz
dashboard to inspect telemetry. The health endpoint does not verify that
telemetry reaches the backend.
