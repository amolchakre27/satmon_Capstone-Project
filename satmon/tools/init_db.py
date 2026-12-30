"""Create indexes, the Cassandra table and the graph seed. Safe to run again."""
import time
from pathlib import Path

from ..common import config
from ..common.logging import get_logger
from ..common.stores import CassandraStore, GraphStore, MongoStore

DB = Path(__file__).resolve().parents[2] / "db"
log = get_logger("init")


def statements(path: Path) -> list[str]:
    lines = [l for l in path.read_text().splitlines() if not l.strip().startswith(("--", "//"))]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def mongo():
    # In Azure, Terraform creates the collections and indexes (MANAGED_SCHEMA=true)
    if config.env("MANAGED_SCHEMA") != "true":
        MongoStore().init()


def cassandra():
    if config.env("MANAGED_SCHEMA") == "true":
        return
    store = CassandraStore()
    session = store.session(use_keyspace=False)
    session.execute(f"CREATE KEYSPACE IF NOT EXISTS {store.keyspace} WITH replication = "
                    "{'class': 'SimpleStrategy', 'replication_factor': 1}")
    session.set_keyspace(store.keyspace)
    for stmt in statements(DB / "cassandra" / "schema.cql"):
        session.execute(stmt)


def neo4j():
    graph = GraphStore()
    for stmt in statements(DB / "neo4j" / "seed.cypher"):
        graph.run(stmt)


def main():
    for step in (mongo, cassandra, neo4j):
        for attempt in range(1, 31):
            try:
                step()
                log.info(f"{step.__name__}_ready")
                break
            except Exception as exc:
                if attempt == 30:
                    raise
                log.info("waiting", extra={"ctx": {"step": step.__name__, "error": str(exc)}})
                time.sleep(5)


if __name__ == "__main__":
    main()
