"""Redis: latest state, hourly aggregates, anomaly windows, alert de-duplication.

Every write is safe to repeat, because the stream delivers at least once.
"""
import json

import redis

from . import config

# Replace a sensor's latest reading only if the new one is not older.
LATEST_LUA = """
local cur = redis.call('HGET', KEYS[1], ARGV[1])
if cur and tonumber(cjson.decode(cur).epoch) > tonumber(ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[3])
redis.call('EXPIRE', KEYS[1], 86400)
return 1
"""

# Add to the hourly bucket once per packet.
AGG_LUA = """
if redis.call('SADD', KEYS[2], ARGV[1]) == 0 then return 0 end
local v = tonumber(ARGV[2])
redis.call('HINCRBY', KEYS[1], 'count', 1)
redis.call('HINCRBYFLOAT', KEYS[1], 'sum', v)
local mn = redis.call('HGET', KEYS[1], 'min')
if not mn or v < tonumber(mn) then redis.call('HSET', KEYS[1], 'min', v) end
local mx = redis.call('HGET', KEYS[1], 'max')
if not mx or v > tonumber(mx) then redis.call('HSET', KEYS[1], 'max', v) end
redis.call('EXPIRE', KEYS[1], 172800)
redis.call('EXPIRE', KEYS[2], 172800)
return 1
"""

# Cooldown check and publish in one step, so a crash cannot lose an alert in between.
ALERT_LUA = """
if not redis.call('SET', KEYS[1], '1', 'NX', 'EX', ARGV[1]) then return 0 end
redis.call('XADD', KEYS[2], 'MAXLEN', '~', ARGV[2], '*', 'data', ARGV[3])
return 1
"""


def connect(url: str | None = None) -> redis.Redis:
    return redis.Redis.from_url(url or config.env("REDIS_URL", "redis://localhost:6379/0"),
                                decode_responses=True)


class HotStore:
    def __init__(self, r: redis.Redis):
        self.r = r
        self._latest = r.register_script(LATEST_LUA)
        self._agg = r.register_script(AGG_LUA)
        self._alert = r.register_script(ALERT_LUA)

    def set_latest(self, sat: str, module: str, reading: dict, epoch: float, status: str):
        field = f"{module}:{reading['sensor_id']}"
        value = json.dumps({**reading, "module_id": module, "epoch": epoch, "status": status})
        self._latest(keys=[f"health:{sat}"], args=[field, epoch, value])
        self.r.sadd("satellites", sat)

    def health(self, sat: str) -> dict:
        sensors = [json.loads(v) for v in self.r.hgetall(f"health:{sat}").values()]
        order = {"ok": 0, "warning": 1, "critical": 2}
        status = max((s["status"] for s in sensors), key=order.get, default="unknown")
        return {"satellite_id": sat, "status": status,
                "sensors": sorted(sensors, key=lambda s: (s["module_id"], s["sensor_id"]))}

    def satellites(self) -> list[str]:
        return sorted(self.r.smembers("satellites"))

    def aggregate(self, sat: str, sensor: str, hour: str, member: str, value: float):
        base = f"agg:{sat}:{sensor}:{hour}"
        self._agg(keys=[base, base + ":seen"], args=[member, value])

    def aggregates(self, sat: str, sensor: str, hours: list[str]) -> list[dict]:
        out = []
        for hour in hours:
            h = self.r.hgetall(f"agg:{sat}:{sensor}:{hour}")
            if h:
                count = int(h["count"])
                out.append({"hour": hour, "count": count, "min": float(h["min"]),
                            "max": float(h["max"]), "avg": round(float(h["sum"]) / count, 4)})
        return out

    def window(self, sat: str, sensor: str, member: str, epoch: float, value: float,
               size: int = 30) -> list[float]:
        """Record a value and return the readings that came before it."""
        key = f"window:{sat}:{sensor}"
        self.r.zadd(key, {f"{member}|{value}": epoch})
        self.r.zremrangebyrank(key, 0, -(size * 2) - 1)
        self.r.expire(key, 86400)
        prior = self.r.zrevrangebyscore(key, f"({epoch}", "-inf", start=0, num=size)
        return [float(m.rsplit("|", 1)[1]) for m in prior]

    def raise_alert(self, alert: dict) -> bool:
        key = "cooldown:{satellite_id}:{sensor_id}:{type}:{severity}".format(**alert)
        return bool(self._alert(keys=[key, config.ALERT_STREAM],
                                args=[config.ALERT_COOLDOWN_S, config.STREAM_MAXLEN,
                                      json.dumps(alert)]))
