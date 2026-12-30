"""At-least-once Redis Streams consumer with retries and a dead-letter stream."""
import time

import redis

from . import config
from .logging import get_logger

log = get_logger("stream")


class Consumer:
    def __init__(self, r: redis.Redis, stream: str, group: str, name: str, handler,
                 retry_after_ms: int = 30000):
        self.r, self.stream, self.group, self.name = r, stream, group, name
        self.handler, self.retry_after_ms = handler, retry_after_ms

    def ensure_group(self):
        try:
            self.r.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def _dead_letter(self, msg_id: str, fields: dict, reason: str):
        self.r.xadd(config.DLQ_STREAM, {**fields, "reason": reason[:500], "source": self.stream},
                    maxlen=config.STREAM_MAXLEN, approximate=True)
        self.r.xack(self.stream, self.group, msg_id)
        log.error("dead_lettered", extra={"ctx": {"msg_id": msg_id, "reason": reason[:500]}})

    def _handle(self, msg_id: str, fields: dict):
        try:
            self.handler(fields["data"])
        except (ValueError, KeyError) as exc:  # bad input: retrying cannot help
            self._dead_letter(msg_id, fields, f"invalid: {exc}")
        except Exception:  # store outage etc.: leave pending, retry later
            log.exception("processing_failed", extra={"ctx": {"msg_id": msg_id}})
        else:
            self.r.xack(self.stream, self.group, msg_id)

    def retry_pending(self):
        pending = self.r.xpending_range(self.stream, self.group, "-", "+", 100,
                                        idle=self.retry_after_ms)
        for item in pending:
            claimed = self.r.xclaim(self.stream, self.group, self.name, self.retry_after_ms,
                                    [item["message_id"]])
            for msg_id, fields in claimed:
                if item["times_delivered"] >= config.MAX_DELIVERIES:
                    self._dead_letter(msg_id, fields, "max deliveries exceeded")
                else:
                    self._handle(msg_id, fields)

    def poll(self, block_ms: int | None = 1000):
        resp = self.r.xreadgroup(self.group, self.name, {self.stream: ">"}, count=100,
                                 block=block_ms)
        for _, messages in resp or []:
            for msg_id, fields in messages:
                self._handle(msg_id, fields)

    def run_forever(self):
        while True:
            try:
                self.ensure_group()
                self.retry_pending()
                self.poll()
            except redis.RedisError:
                log.exception("redis_unavailable")
                time.sleep(2)
