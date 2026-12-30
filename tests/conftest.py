"""Tests use a real Redis server; MongoDB, Cassandra and Neo4j are in-memory fakes."""
import os
import shutil
import socket
import subprocess
import time

import pytest

os.environ["JWT_SECRET"] = "test-only-" + "x" * 40
os.environ["CLIENTS"] = "sim:s1:ingestor,ops:s2:operator,view:s3:viewer"

from satmon.common.hot import HotStore, connect


class FakeMongo:
    def __init__(self):
        self.packets, self.alert_docs = {}, {}

    def save_packet(self, doc):
        self.packets[doc["satellite_id"], doc["packet_id"]] = doc

    def snapshots(self, sat, limit):
        return [d for (s, _), d in self.packets.items() if s == sat][:limit]

    def save_alert(self, alert):
        self.alert_docs.setdefault(alert["alert_id"], {**alert, "acknowledged_by": None})

    def alerts(self, sat, limit):
        return [a for a in self.alert_docs.values() if sat in (None, a["satellite_id"])][:limit]

    def ack_alert(self, sat, alert_id, user):
        alert = self.alert_docs.get(alert_id)
        if not alert or alert["satellite_id"] != sat:
            return False
        alert["acknowledged_by"] = user
        return True


class FakeSeries:
    def __init__(self):
        self.rows, self.fail = {}, False

    def save_reading(self, sat, module, packet_id, ts, r):
        if self.fail:
            raise ConnectionError("cassandra down")
        self.rows[sat, r["sensor_id"], ts, packet_id] = {"ts": ts, **r}

    def history(self, sat, sensor, start, end, limit):
        return [v for (s, n, ts, _), v in self.rows.items()
                if (s, n) == (sat, sensor) and start <= ts <= end][:limit]


class FakeGraph:
    def __init__(self):
        self.failures = []

    def record_failure(self, alert):
        self.failures.append(alert["alert_id"])

    def impact(self, sat, module):
        return [{"module": "comms", "hops": 1}]

    def dependencies(self, sat):
        return []


@pytest.fixture(scope="session")
def redis_url(tmp_path_factory):
    if url := os.getenv("TEST_REDIS_URL"):
        yield url
        return
    if not shutil.which("redis-server"):
        pytest.skip("redis-server not installed and TEST_REDIS_URL not set")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--dir",
                             str(tmp_path_factory.mktemp("redis"))], stdout=subprocess.DEVNULL)
    url = f"redis://127.0.0.1:{port}/15"
    for _ in range(50):
        try:
            connect(url).ping()
            break
        except Exception:
            time.sleep(0.1)
    yield url
    proc.terminate()


@pytest.fixture
def r(redis_url):
    client = connect(redis_url)
    client.flushdb()  # use a throwaway database only
    return client


@pytest.fixture
def hot(r):
    return HotStore(r)
