"""Alert engine: persist, link to the fault graph, publish and notify."""
import json
import socket
import urllib.request

from ..common import config
from ..common.hot import connect
from ..common.logging import get_logger
from ..common.stores import GraphStore, MongoStore
from ..common.stream import Consumer

log = get_logger("alert")


class AlertHandler:
    def __init__(self, r, mongo, graph, webhook: str = ""):
        self.r, self.mongo, self.graph, self.webhook = r, mongo, graph, webhook

    def handle(self, raw: str):
        alert = json.loads(raw)
        self.mongo.save_alert(alert)
        if alert["severity"] == "critical":
            self.graph.record_failure(alert)
            affected = self.graph.impact(alert["satellite_id"], alert["module_id"])
            alert["affected_modules"] = [a["module"] for a in affected]
        self.r.publish(config.ALERT_CHANNEL, json.dumps(alert))
        log.warning("alert_raised", extra={"ctx": alert})
        if self.webhook:
            body = json.dumps({"text": f"{alert['severity'].upper()} {alert['satellite_id']}/"
                               f"{alert['sensor_id']} {alert['metric']}={alert['value']}"
                               f"{alert['unit']} ({alert['type']})"}).encode()
            req = urllib.request.Request(self.webhook, body,
                                         {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).close()


def main():
    r = connect()
    handler = AlertHandler(r, MongoStore(), GraphStore(), config.env("ALERT_WEBHOOK_URL"))
    log.info("alert_engine_started")
    Consumer(r, config.ALERT_STREAM, "alerting", socket.gethostname(),
             handler.handle).run_forever()


if __name__ == "__main__":
    main()
