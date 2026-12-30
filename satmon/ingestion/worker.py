"""Telemetry ingestion: validate -> normalise -> detect -> route to the stores."""
import socket
import time
from datetime import datetime, timezone

from ..common import config, rules
from ..common.hot import HotStore, connect
from ..common.logging import get_logger
from ..common.models import TelemetryPacket
from ..common.stores import CassandraStore, MongoStore
from ..common.stream import Consumer

log = get_logger("ingestion")


class Pipeline:
    def __init__(self, hot: HotStore, mongo, timeseries):
        self.hot, self.mongo, self.ts = hot, mongo, timeseries

    def process(self, raw: str):
        p = TelemetryPacket.model_validate_json(raw)  # raises ValueError when invalid
        epoch = p.ts.timestamp()
        hour = p.ts.strftime("%Y-%m-%dT%H")
        readings = [r.model_dump() for r in p.readings]

        # durable writes first
        self.mongo.save_packet({**p.model_dump(exclude={"readings"}), "readings": readings,
                                "ingested_at": datetime.now(timezone.utc)})
        for r in readings:
            self.ts.save_reading(p.satellite_id, p.module_id, p.packet_id, p.ts, r)

        for r in readings:
            sat, sensor = p.satellite_id, r["sensor_id"]
            severity = rules.threshold(r["metric"], r["value"])
            history = self.hot.window(sat, sensor, p.packet_id, epoch, r["value"])
            z = rules.zscore(r["metric"], r["value"], history)
            self.hot.set_latest(sat, p.module_id, r, epoch, severity or ("warning" if z else "ok"))
            self.hot.aggregate(sat, sensor, hour, p.packet_id, r["value"])
            if severity:
                self._alert(p, r, "threshold", severity)
            if z:
                self._alert(p, r, "anomaly", "warning", zscore=z)

        lag_ms = round((time.time() - epoch) * 1000)
        log.info("packet_processed", extra={"ctx": {"packet_id": p.packet_id,
                 "satellite_id": p.satellite_id, "lag_ms": lag_ms}})

    def _alert(self, p: TelemetryPacket, r: dict, kind: str, severity: str, **extra):
        self.hot.raise_alert({
            "alert_id": f"{p.satellite_id}:{p.packet_id}:{r['sensor_id']}:{kind}",
            "type": kind, "severity": severity, "satellite_id": p.satellite_id,
            "module_id": p.module_id, "sensor_id": r["sensor_id"], "metric": r["metric"],
            "value": r["value"], "unit": r["unit"], "ts": p.ts.isoformat(), **extra})


def main():
    r = connect()
    pipeline = Pipeline(HotStore(r), MongoStore(), CassandraStore())
    log.info("ingestion_started")
    Consumer(r, config.RAW_STREAM, "ingestion", socket.gethostname(),
             pipeline.process).run_forever()


if __name__ == "__main__":
    main()
