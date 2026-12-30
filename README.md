# satmon: satellite health monitoring

Telemetry goes in through a REST API, is queued on Redis Streams, validated and checked for faults,
then written to four stores: MongoDB (packets), Cassandra (time series), Redis (live state) and
Neo4j (module dependencies). An alert engine handles threshold breaches and anomalies.

```
simulator -> API -> telemetry.raw -> ingestion -> MongoDB, Cassandra, Redis
                                         |
                                    alerts.stream -> alert engine -> MongoDB, Neo4j, webhook
API <- all four stores          /dashboard <- API
```

## Run it locally
Needs Docker, Python 3.11+ and make.

```bash
make up          # creates .env with random secrets, then starts everything
make simulate    # three satellites, with a fault every 15 rounds
```
Open http://localhost:8000/dashboard and sign in as `ops` (the secret is in `.env`, under `CLIENTS`).
API docs are at http://localhost:8000/docs. Cassandra can take a few minutes on first start.

## Test
```bash
pip install -r requirements-dev.txt
make test        # needs redis-server, or TEST_REDIS_URL pointing at a throwaway database
```

## Deploy to Azure
See `infra/terraform` and `.github/workflows/deploy.yml`. Before the first run:

1. Create a Neo4j Aura instance and a storage account with a `tfstate` container.
2. Create an Entra app with GitHub OIDC federation. It needs Contributor and
   User Access Administrator (for role assignments), plus Storage Blob Data Contributor on the state account.
3. Set the GitHub secrets and variables named in `deploy.yml`.
4. Run the **deploy** workflow. If the first run fails reading Key Vault, wait a few minutes for
   the role assignment to take effect and run it again.

## Status
| Area | State |
|---|---|
| Ingestion, rules, alerts, API, auth, rate limits | Tested against real Redis; other stores faked |
| MongoDB, Cassandra and Neo4j queries | **Not yet run against real databases** |
| Docker image and Compose stack | **Not yet built or run** |
| Azure deployment | **Never applied** |
| GitHub Actions | **Never run** |

Start with `make up`: it is the first real test of the three database layers.

## Known limits
- API clients are a static list with shared secrets. Use Microsoft Entra ID for real users.
- Tokens cannot be revoked before they expire (1 hour).
- Behind the Azure ingress, the login rate limit sees the proxy address, so all clients share it.
- The graph is seeded for SAT-1 to SAT-3 only (`db/neo4j/seed.cypher`).
- Redis is unclustered; see `db/redis/keys.md` before scaling out.
- REST only (no gRPC). `ALERT_WEBHOOK_URL` is not set by Terraform.
