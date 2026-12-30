# Redis key design

| Key | Type | TTL | Purpose |
|---|---|---|---|
| `satellites` | set | none | known satellite IDs |
| `health:{sat}` | hash (`module:sensor` -> JSON) | 24 h | latest reading and status |
| `window:{sat}:{sensor}` | sorted set (score = epoch) | 24 h | rolling window for anomaly detection |
| `agg:{sat}:{sensor}:{hour}` | hash count/sum/min/max | 48 h | dashboard aggregates |
| `agg:{sat}:{sensor}:{hour}:seen` | set | 48 h | makes aggregation idempotent |
| `cooldown:{sat}:{sensor}:{type}:{severity}` | string | 5 min | alert de-duplication |
| `rate:{subject}:{minute}` | counter | 2 min | API rate limiting |
| `telemetry.raw`, `alerts.stream`, `telemetry.dlq`, `audit.log` | stream | capped by length | messaging, dead letters, audit |
| `alerts.live` | pub/sub channel | n/a | live alert fan-out |

Lua scripts touch two keys at once, so use a non-clustered Redis
(Azure Managed Redis `NoCluster`), or add hash tags before enabling clustering.
