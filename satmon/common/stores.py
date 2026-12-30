"""Durable stores: MongoDB (documents), Cassandra (time series), Neo4j (graph)."""
from datetime import datetime, timedelta, timezone

from . import config


def days_between(start: datetime, end: datetime) -> list:
    d, out = end.date(), []
    while d >= start.date():
        out.append(d)
        d -= timedelta(days=1)
    return out


class MongoStore:
    def __init__(self, db=None):
        if db is None:
            from pymongo import MongoClient
            client = MongoClient(config.env("MONGO_URI", "mongodb://localhost:27017"),
                                 tz_aware=True, serverSelectionTimeoutMS=5000)
            db = client[config.env("MONGO_DB", "satmon")]
        self.db = db

    def init(self):
        # satellite_id leads every index because it is also the shard key
        self.db.telemetry.create_index([("satellite_id", 1), ("ts", -1)])
        self.db.alerts.create_index([("satellite_id", 1), ("ts", -1)])
        self.db.alerts.create_index([("ts", -1)])

    def save_packet(self, doc: dict):
        key = {"_id": f"{doc['satellite_id']}:{doc['packet_id']}",
               "satellite_id": doc["satellite_id"]}
        self.db.telemetry.replace_one(key, {**doc, **key}, upsert=True)

    def snapshots(self, sat: str, limit: int) -> list[dict]:
        cur = self.db.telemetry.find({"satellite_id": sat}, {"_id": 0}).sort("ts", -1).limit(limit)
        return list(cur)

    def save_alert(self, alert: dict):
        key = {"_id": alert["alert_id"], "satellite_id": alert["satellite_id"]}
        # $setOnInsert keeps an acknowledgement if the alert is delivered twice
        self.db.alerts.update_one(key, {"$setOnInsert": {**alert, "acknowledged_by": None}},
                                  upsert=True)

    def alerts(self, sat: str | None, limit: int) -> list[dict]:
        query = {"satellite_id": sat} if sat else {}
        rows = self.db.alerts.find(query).sort("ts", -1).limit(limit)
        return [{k: v for k, v in r.items() if k != "_id"} for r in rows]

    def ack_alert(self, sat: str, alert_id: str, user: str) -> bool:
        res = self.db.alerts.update_one({"_id": alert_id, "satellite_id": sat},
                                        {"$set": {"acknowledged_by": user}})
        return res.matched_count == 1

    def ping(self):
        self.db.command("ping")


class CassandraStore:
    INSERT = ("INSERT INTO telemetry_by_sensor (satellite_id, sensor_id, day, ts, packet_id,"
              " module_id, metric, value, unit) VALUES (?,?,?,?,?,?,?,?,?)")
    SELECT = ("SELECT ts, metric, value, unit FROM telemetry_by_sensor WHERE satellite_id=?"
              " AND sensor_id=? AND day=? AND ts>=? AND ts<=? LIMIT ?")

    def __init__(self):
        self.keyspace = config.env("CASSANDRA_KEYSPACE", "satmon")
        self._session = None
        self._stmts = {}

    def session(self, use_keyspace: bool = True):
        if self._session is None:
            import ssl

            from cassandra import ConsistencyLevel
            from cassandra.auth import PlainTextAuthProvider
            from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile

            kwargs = {"port": int(config.env("CASSANDRA_PORT", "9042")),
                      "execution_profiles": {EXEC_PROFILE_DEFAULT: ExecutionProfile(
                          consistency_level=ConsistencyLevel.LOCAL_QUORUM)}}
            user = config.env("CASSANDRA_USER")
            if user:
                kwargs["auth_provider"] = PlainTextAuthProvider(
                    user, config.secret("CASSANDRA_PASSWORD"))
            hosts = config.env("CASSANDRA_HOSTS", "localhost").split(",")
            if config.env("CASSANDRA_TLS") == "true":
                kwargs["ssl_context"] = ssl.create_default_context()
                kwargs["ssl_options"] = {"server_hostname": hosts[0]}
            session = Cluster(hosts, **kwargs).connect()
            if use_keyspace:
                session.set_keyspace(self.keyspace)
            self._session = session
        return self._session

    def _prepare(self, cql: str):
        if cql not in self._stmts:
            self._stmts[cql] = self.session().prepare(cql)
        return self._stmts[cql]

    def save_reading(self, sat, module, packet_id, ts: datetime, r: dict):
        self.session().execute(self._prepare(self.INSERT), (
            sat, r["sensor_id"], ts.date(), ts, packet_id, module,
            r["metric"], r["value"], r["unit"]))

    def history(self, sat, sensor, start: datetime, end: datetime, limit: int) -> list[dict]:
        out = []
        for day in days_between(start, end):
            rows = self.session().execute(self._prepare(self.SELECT),
                                          (sat, sensor, day, start, end, limit - len(out)))
            out += [{"ts": r.ts.replace(tzinfo=timezone.utc), "metric": r.metric,
                     "value": r.value, "unit": r.unit} for r in rows]
            if len(out) >= limit:
                break
        return out

    def ping(self):
        self.session().execute("SELECT release_version FROM system.local")


class GraphStore:
    def __init__(self):
        from neo4j import GraphDatabase
        self.driver = GraphDatabase.driver(
            config.env("NEO4J_URI", "bolt://localhost:7687"),
            auth=(config.env("NEO4J_USER", "neo4j"), config.secret("NEO4J_PASSWORD")))

    def run(self, cypher: str, **params) -> list[dict]:
        records, _, _ = self.driver.execute_query(cypher, **params)
        return [r.data() for r in records]

    def record_failure(self, alert: dict):
        self.run("""
            MATCH (m:Module {key: $key})
            MERGE (f:FailureEvent {id: $id})
              SET f.ts = $ts, f.type = $type, f.sensor_id = $sensor
            MERGE (f)-[:AFFECTS]->(m)""",
                 key=f"{alert['satellite_id']}/{alert['module_id']}", id=alert["alert_id"],
                 ts=alert["ts"], type=alert["type"], sensor=alert["sensor_id"])

    def dependencies(self, sat: str) -> list[dict]:
        return self.run("""
            MATCH (:Satellite {id: $sat})-[:HAS_MODULE]->(m:Module)
            OPTIONAL MATCH (m)-[:DEPENDS_ON]->(d:Module)
            RETURN m.id AS module, collect(d.id) AS depends_on ORDER BY module""", sat=sat)

    def impact(self, sat: str, module: str) -> list[dict]:
        """Modules that directly or indirectly depend on the failed module."""
        return self.run("""
            MATCH (failed:Module {key: $key})
            MATCH p = (m:Module)-[:DEPENDS_ON*1..6]->(failed)
            WHERE m <> failed
            RETURN m.id AS module, min(length(p)) AS hops ORDER BY hops, module""",
                        key=f"{sat}/{module}")

    def ping(self):
        self.driver.verify_connectivity()
