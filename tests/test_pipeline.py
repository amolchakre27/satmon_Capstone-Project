import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from satmon.alert.worker import AlertHandler
from satmon.api import main as api
from satmon.common import config, rules
from satmon.common.models import TelemetryPacket
from satmon.common.stream import Consumer
from satmon.ingestion.worker import Pipeline
from tests.conftest import FakeGraph, FakeMongo, FakeSeries

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "simulator"))
from simulate import build


@pytest.fixture
def env(r, hot, monkeypatch):
    mongo, series, graph = FakeMongo(), FakeSeries(), FakeGraph()
    ingest = Consumer(r, config.RAW_STREAM, "ingestion", "t", Pipeline(hot, mongo, series).process,
                      retry_after_ms=0)
    alert = Consumer(r, config.ALERT_STREAM, "alerting", "t", AlertHandler(r, mongo, graph).handle)
    ingest.ensure_group()
    alert.ensure_group()
    monkeypatch.setattr(api, "get_redis", lambda: r)
    api.app.dependency_overrides.update({
        api.get_mongo: lambda: mongo, api.get_timeseries: lambda: series,
        api.get_graph: lambda: graph})
    client = TestClient(api.app)

    def auth(user, secret):
        res = client.post("/v1/auth/token", data={"username": user, "password": secret})
        return {"Authorization": "Bearer " + res.json()["access_token"]}

    def drain():
        ingest.poll(block_ms=None)
        alert.poll(block_ms=None)

    yield type("Env", (), dict(r=r, hot=hot, mongo=mongo, series=series, graph=graph, c=client,
                               auth=staticmethod(auth), drain=staticmethod(drain),
                               ingest=ingest))
    api.app.dependency_overrides.clear()


def test_units_are_normalised():
    pkt = build("SAT-1", "thermal", 1)
    pkt["readings"][0].update(value=373.15, unit="K")
    reading = TelemetryPacket.model_validate(pkt).readings[0]
    assert (reading.value, reading.unit) == (100.0, "C")


@pytest.mark.parametrize("change", [
    {"ts": "2026-01-01T00:00:00"}, {"ts": "2999-01-01T00:00:00Z"}, {"satellite_id": "a b"},
    {"readings": []}, {"extra": 1},
    {"readings": [{"sensor_id": "t", "metric": "temperature", "value": "NaN", "unit": "C"}]},
    {"readings": [{"sensor_id": "t", "metric": "temperature", "value": 1, "unit": "V"}]},
])
def test_invalid_packets_are_rejected(change):
    with pytest.raises(ValueError):
        TelemetryPacket.model_validate({**build("SAT-1", "thermal", 1), **change})


def test_rules():
    assert rules.threshold("temperature", 90) == "critical"
    assert rules.threshold("temperature", 75) == "warning"
    assert rules.threshold("temperature", 20) is None
    assert rules.zscore("temperature", 45, [30.0] * 20) == 30.0
    assert rules.zscore("temperature", 31, [30.0] * 20) is None
    assert rules.zscore("temperature", 99, [30.0] * 3) is None


def test_fault_flows_end_to_end(env):
    ingestor, ops = env.auth("sim", "s1"), env.auth("ops", "s2")
    pkt = build("SAT-1", "thermal", 1, fault=True)
    assert env.c.post("/v1/telemetry", json=pkt, headers=ingestor).status_code == 202
    env.drain()
    health = env.c.get("/v1/satellites/SAT-1/health", headers=ops).json()
    assert health["status"] == "critical"
    base = "/v1/satellites/SAT-1/sensors/temp-1"
    assert len(env.c.get(base + "/history", headers=ops).json()) == 1
    assert env.c.get(base + "/aggregates", headers=ops).json()[0]["max"] == 95
    alerts = env.c.get("/v1/alerts", headers=ops).json()
    assert [a["severity"] for a in alerts] == ["critical"]
    assert env.graph.failures == [alerts[0]["alert_id"]]
    ack = f"/v1/satellites/SAT-1/alerts/{alerts[0]['alert_id']}/ack"
    assert env.c.post(ack, headers=ops).status_code == 200
    assert env.mongo.alert_docs[alerts[0]["alert_id"]]["acknowledged_by"] == "ops"


def test_redelivery_does_not_double_count(env):
    raw = json.dumps(build("SAT-1", "thermal", 1, fault=True))
    for _ in range(2):
        env.r.xadd(config.RAW_STREAM, {"data": raw})
    env.drain()
    assert env.hot.r.xlen(config.ALERT_STREAM) == 1
    key = [k for k in env.r.keys("agg:*") if not k.endswith(":seen")][0]
    assert env.r.hget(key, "count") == "1"


def test_bad_message_goes_to_dead_letter(env):
    env.r.xadd(config.RAW_STREAM, {"data": "not json"})
    env.drain()
    assert env.r.xlen(config.DLQ_STREAM) == 1
    assert env.r.xpending(config.RAW_STREAM, "ingestion")["pending"] == 0


def test_store_outage_is_retried(env):
    env.series.fail = True
    env.r.xadd(config.RAW_STREAM, {"data": json.dumps(build("SAT-1", "thermal", 1))})
    env.drain()
    assert env.r.xpending(config.RAW_STREAM, "ingestion")["pending"] == 1
    env.series.fail = False
    env.ingest.retry_pending()
    assert env.r.xpending(config.RAW_STREAM, "ingestion")["pending"] == 0
    assert env.series.rows and env.r.xlen(config.DLQ_STREAM) == 0


def test_security(env):
    pkt = build("SAT-1", "thermal", 1)
    assert env.c.get("/v1/satellites").status_code == 401
    bad = env.c.post("/v1/auth/token", data={"username": "sim", "password": "no"})
    assert bad.status_code == 401
    viewer = env.auth("view", "s3")
    assert env.c.post("/v1/telemetry", json=pkt, headers=viewer).status_code == 403
    assert env.c.get("/v1/satellites", headers=env.auth("sim", "s1")).status_code == 403


def test_rate_limit(env, monkeypatch):
    viewer = env.auth("view", "s3")
    monkeypatch.setattr(api, "RATE_LIMIT", 3)
    codes = [env.c.get("/v1/satellites", headers=viewer).status_code for _ in range(8)]
    assert 429 in codes


def test_ingestor_has_its_own_rate_limit(env, monkeypatch):
    ingestor = env.auth("sim", "s1")
    monkeypatch.setattr(api, "RATE_LIMIT", 1)
    for seq in range(5):
        pkt = build("SAT-1", "thermal", seq)
        assert env.c.post("/v1/telemetry", json=pkt, headers=ingestor).status_code == 202
