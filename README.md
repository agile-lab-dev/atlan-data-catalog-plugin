<p align="center">
    <a href="https://www.witboost.com/">
        <img src="docs/img/witboost_logo.svg" alt="witboost" width=600 >
    </a>
</p>

Designed by [Agile Lab](https://www.agilelab.it/), Witboost is a versatile platform that addresses a wide range of sophisticated data engineering challenges. It enables businesses to discover, enhance, and productize their data, fostering the creation of automated data platforms that adhere to the highest standards of data governance. Want to know more about Witboost? Check it out [here](https://www.witboost.com/) or [contact us!](https://witboost.com/contact-us)

This repository is part of our [Starter Kit](https://github.com/agile-lab-dev/witboost-starter-kit) meant to showcase Witboost integration capabilities and provide a "batteries-included" product.

# Atlan Data Catalog Plugin

- [Overview](#overview)
- [Building](#building)
- [Configuring](#configuring)
- [Running](#running)
- [Deploying](#deploying)
- [Documentation](#documentation)

## Overview

### What's a Data Catalog Plugin?

A Data Catalog Plugin is an extension point for Witboost that publishes Data Product metadata to an external Data Catalog. It is invoked at the end of the provisioning flow and receives the full Data Product descriptor, including provisioning information.

Learn more about its role in the [Witboost deploy flow](https://docs.witboost.com/docs/p2_arch/p1_intro/#deploy-flow).

### The Atlan plugin

This project implements a Data Catalog Plugin for [Atlan](https://atlan.com). On each provisioning event, it maps the Data Product descriptor into Atlan entities (DataProduct, Table/View, Column and Glossary Terms) and publishes them via the Atlan SDK. Databricks is the currently supported Output Port technology; unsupported technologies are skipped.

### Business concept APIs

Independently of provisioning, the plugin exposes read-only APIs for Atlan glossary terms and categories:

| Endpoint | Purpose |
| --- | --- |
| `POST /v1/business-concepts/lookup` | Convert known Atlan concept URLs into labels and navigation links. |
| `POST /v1/business-concepts` | Search terms and optionally categories, with glossary/name filters and pagination headers. |
| `POST /v1/business-concepts/validate` | Check that selected term GUIDs are still available. |

Start with the [business concepts guide](docs/business-concepts.md) for request
examples, configuration, error handling and Witboost integration. Tenant settings
and credentials belong to the adapter configuration, not to the request.
These APIs use the OAuth service principal's visibility, not the end user's identity.

### Software stack

The service uses Python 3.11 and FastAPI. Poetry manages dependencies and builds a wheel; a Docker image can also be built for Kubernetes deployments.

## Building

Install Python 3.11 and [Poetry](https://python-poetry.org/docs/#installation).
The supported Python range is declared in `tech-adapter/pyproject.toml`.
From the repository root:

```shell
cd tech-adapter
poetry env use 3.11
poetry install
```

Run development commands from `tech-adapter/`. `poetry run` selects the project
environment without requiring manual activation:

```bash
poetry run ruff check .
poetry run mypy .
poetry run pytest --cov=src --cov-branch --cov-report=term-missing tests/
```

The configured minimum coverage is 90%. The business concept tests cover HTTP
contracts, provider mapping, authentication, ID correlation, timeouts and cancellation.
They use test doubles rather than a live tenant. Validate real credentials,
permissions and navigation links separately in your deployment.

Build a wheel or container from the same directory:

```
poetry build
docker build -t atlan-data-catalog-plugin .
```

More details can be found [here](tech-adapter/docs/docker.md).

The included `.gitlab-ci.yml` targets GitLab and references shared CI jobs.
For another environment, adapt those includes and image registries; the local
commands above do not depend on them.

## Configuring

Copy the example files from the repository root:

```sh
cp tech-adapter/config/application-sample.yaml tech-adapter/config/application.yaml
cp tech-adapter/.env.example tech-adapter/.env
```

Set `base_url` in `application.yaml` to your tenant, for example
`https://tenant.atlan.com`, and supply OAuth credentials in `.env` or the process
environment. Both local configuration files are git-ignored.
The YAML sample also covers connection/domain mappings, custom metadata,
glossary management and the unprovisioning strategy.

Secrets (Atlan OAuth credentials) must **never** be put in that file: provide them via environment variables or a local, git-ignored `.env` file in `tech-adapter/` (see `tech-adapter/.env.example`):

| Environment Variable         | Description                                                                | Required |
|-------------------------------|-----------------------------------------------------------------------------|----------|
| `ATLAN_BASE_URL`              | Tenant URL; overrides the YAML `base_url`                                   | Yes, if absent from YAML |
| `ATLAN_OAUTH_CLIENT_ID`       | Atlan OAuth client ID                                                       | Yes      |
| `ATLAN_OAUTH_CLIENT_SECRET`   | Atlan OAuth client secret                                                   | Yes      |
| `ATLAN_CONFIG_FILE`           | Path to the non-secret YAML config file                                     | No (defaults to `config/application.yaml`) |
| `BUSINESS_CONCEPT_API_KEY`    | Optional secret protecting only concept lookup via `X-API-Key`               | No |

Any field defined in `config/application.yaml` can also be overridden by its `ATLAN_<FIELD_NAME>` environment variable (e.g. `ATLAN_BASE_URL`), which always takes precedence over the file.

Lookup timeout/concurrency settings use the separate `BUSINESS_CONCEPT_` prefix;
see [configuration and access](docs/business-concepts.md#configuration-and-access).
All catalog APIs require the appropriate [Atlan permissions](docs/required_atlan_permissions.md).
Restrict service access at the network/gateway boundary: the optional lookup key
does not protect the rest of the API.

## Running

To run the server locally, use:

```bash
cd tech-adapter
poetry run uvicorn src.main:app --host 127.0.0.1 --port 5002
```

Check process health without depending on Atlan:

```sh
curl --fail-with-body http://127.0.0.1:5002/health
```

Interactive API documentation is available at <http://127.0.0.1:5002/docs>.
`/health` does not validate catalog credentials or permissions.

## Deploying

Use the [Docker guide](tech-adapter/docs/docker.md) for container execution or the
[Kubernetes deployment guide](docs/deployment.md) for Helm installation and the
[chart reference](helm/README.md) for available values. Both use port 5002. Supply secrets at
runtime, configure `/health` probes, and keep the service behind deployment access controls.

## Documentation

| Guide | Purpose |
| --- | --- |
| [Business concepts](docs/business-concepts.md) | API examples, access, error handling and Witboost integration |
| [Atlan permissions](docs/required_atlan_permissions.md) | Service principal permissions for cataloging and concept APIs |
| [API specification](docs/API.yaml) | HTTP request and response schemas |
| [High-level design](docs/HLD.md) | Architecture, lifecycle and entity mapping |
| [Technical details](docs/technical-details.md) | Implementation, configuration and failure handling |
| [Docker](tech-adapter/docs/docker.md) | Container build and runtime configuration |
| [Kubernetes deployment](docs/deployment.md) and [Helm values](helm/README.md) | Installation and chart reference |
| [OpenTelemetry](tech-adapter/docs/opentelemetry.md) | Instrumentation and observability |

## License

This project is available under the [Apache License, Version 2.0](https://opensource.org/licenses/Apache-2.0); see [LICENSE](LICENSE) for full details.

## About Witboost

[Witboost](https://witboost.com/) is a cutting-edge Data Experience platform, that streamlines complex data projects across various platforms, enabling seamless data production and consumption. This unified approach empowers you to fully utilize your data without platform-specific hurdles, fostering smoother collaboration across teams.

It seamlessly blends business-relevant information, data governance processes, and IT delivery, ensuring technically sound data projects aligned with strategic objectives. Witboost facilitates data-driven decision-making while maintaining data security, ethics, and regulatory compliance.

Moreover, Witboost maximizes data potential through automation, freeing resources for strategic initiatives. Apply your data for growth, innovation and competitive advantage.

[Contact us](https://witboost.com/contact-us) or follow us on:

- [LinkedIn](https://www.linkedin.com/showcase/witboost/)
- [YouTube](https://www.youtube.com/@witboost-platform)
