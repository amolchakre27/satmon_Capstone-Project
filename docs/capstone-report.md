# Satellite health monitoring: capstone report (draft)

## 1. Use cases
| Use case | Access pattern | Store |
|---|---|---|
| Keep every packet as received and normalised | write by packet; read latest N per satellite | MongoDB |
| Show current health | point read per satellite, constantly overwritten | Redis |
| Trend a sensor over days | append; range read by sensor and time | Cassandra |
| Find what a failure affects | traverse dependencies to any depth | Neo4j |
| Notify on threshold breach | queue, de-duplicate, fan out | Redis Streams, pub/sub |

## 2. Why each model
- **Document:** a packet is read and written whole, and sensor sets differ between modules.
  Shard key `satellite_id` keeps one satellite's queries on one shard.
- **Key-value:** health reads must be fast and only the latest value matters. TTLs expire silent satellites.
- **Wide column:** partition `(satellite_id, sensor_id, day)`, clustered by time descending. Daily buckets
  bound partition size. TTL is one year.
- **Graph:** "which modules depend on power, directly or not?" is one variable-length match.

Schemas: `db/mongo/telemetry.schema.json`, `db/redis/keys.md`, `db/cassandra/schema.cql`, `db/neo4j/seed.cypher`.

```mermaid
graph LR
  Satellite -->|HAS_MODULE| Module
  Module -->|HAS_SENSOR| Sensor
  Module -->|DEPENDS_ON| Module
  FailureEvent -->|AFFECTS| Module
```

## 3. Architecture
### Logical
```mermaid
flowchart LR
  S[Satellites / simulator] -->|HTTPS + JWT| API
  API -->|XADD| Q[(telemetry.raw)]
  Q --> I[Ingestion]
  I --> M[(MongoDB)]
  I --> C[(Cassandra)]
  I --> R[(Redis state)]
  I --> A[(alerts.stream)]
  A --> E[Alert engine]
  E --> M
  E --> N[(Neo4j)]
  Ops[Mission ops] --> API
  API --> R & M & C & N
```
### Deployment
```mermaid
flowchart TB
  Internet -->|TLS| ACA
  subgraph VNet
    subgraph apps subnet
      ACA[Container Apps: api, ingestion, alert]
    end
    subgraph data subnet
      PE[Private endpoints]
    end
  end
  ACA --> PE --> D[Cosmos DB Mongo and Cassandra, Managed Redis]
  ACA -->|TLS| Aura[Neo4j Aura]
  ACA --> KV[Key Vault]
  ACA --> LA[Log Analytics, alerts, workbook]
```
Scaling: the API scales on HTTP load and ingestion on stream lag. Cosmos containers autoscale.
Resilience: Redis runs with replicas and append-only persistence; `secondary_location` adds a Cosmos replica.

## 4. Ingestion pipeline
1. The API validates the packet and appends it to the stream.
2. Ingestion validates again, converts units to canonical ones and rejects bad values.
3. It writes MongoDB and Cassandra, then updates live state and hourly aggregates.
4. Fixed thresholds raise warning or critical; a z-score of 4 or more over the last 30 readings raises an anomaly.

Delivery is at least once. Writes are keyed so repeats do no harm. Invalid messages go straight to
`telemetry.dlq`; other failures are retried and dead-lettered after five deliveries. The stream is capped
at 100,000 entries, so a long outage drops the oldest ones.

## 5. API and security
| Method and path | Role |
|---|---|
| POST /v1/auth/token | any client |
| POST /v1/telemetry | ingestor |
| GET /v1/satellites, /v1/dashboard/summary | viewer |
| GET /v1/satellites/{sat}/health, /snapshots | viewer |
| GET .../sensors/{sensor}/history, /aggregates | viewer |
| GET /v1/satellites/{sat}/dependencies, .../modules/{module}/impact | viewer |
| GET /v1/alerts, /metrics | viewer |
| POST .../alerts/{id}/ack | operator |

Full definition: `docs/openapi.json`. Controls: OAuth2 client-credential style login (password form), JWT with expiry,
role-based permissions, rate limits, input validation, audit stream and logs, Key Vault secrets via managed
identity, TLS, private endpoints for Azure data stores.

## 6. IaC, CI/CD and monitoring
Terraform provisions networking, data stores, Key Vault, registry, apps, logs, three log alerts
(failures, lag over 5 s, critical telemetry), a workbook and a budget. CI runs lint, tests, image build and
`terraform validate`. Deployment is a manual workflow using OIDC.

## 7. Cost forecast
Rough monthly USD for a dev environment. These are planning assumptions, not a quote: confirm them in the
Azure Pricing Calculator for your region. Only the Redis rate was checked (East US list price,
[source](https://acemq.com/blogs/azure-managed-redis-pricing/)).

| Item | Mostly idle | Busy | Assumption |
|---|---|---|---|
| Managed Redis B0, two nodes | 23 | 23 | $0.016 per node-hour |
| Cosmos DB, 3 autoscale containers, max 1000 RU/s | 26 | 263 | $0.012 per 100 RU/s-hour |
| Container Apps, 4 replicas | 48 | 155 | before free grant; no scale-out |
| 3 private endpoints | 22 | 22 | $0.01 per hour each |
| Logs, registry, Key Vault | 12 | 85 | 1 GB per day log cap |
| Neo4j Aura Free | 0 | 0 | Professional is from $0.09 per GB-hour ([source](https://neo4j.com/pricing.md)) |
| **Total** | **about 130** | **about 550** | |

The default budget of 150 covers the idle case only. To save: run one API replica, sample the
per-packet log line, and destroy the environment between demos. A second region roughly doubles Cosmos cost.

## 8. Results and testing
To complete after running the full stack: throughput, latency (p95 `lag_ms`), screenshots of alerts and
dashboards, and actual cost. Current test status is in the README.
