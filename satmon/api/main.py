"""Mission-operations REST API."""
import json
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm

from ..common import auth, config
from ..common.hot import HotStore, connect
from ..common.logging import get_logger
from ..common.models import ID, TelemetryPacket
from ..common.stores import CassandraStore, GraphStore, MongoStore

log = get_logger("api")
app = FastAPI(title="Satellite Health Monitoring API", version="1.0.0")
oauth2 = OAuth2PasswordBearer(tokenUrl="/v1/auth/token")
RATE_LIMIT = int(config.env("RATE_LIMIT_PER_MIN", "300"))
# devices send far more often than people click
INGEST_RATE_LIMIT = int(config.env("INGEST_RATE_LIMIT_PER_MIN", "6000"))


@lru_cache
def get_redis():
    return connect()


def get_hot():
    return HotStore(get_redis())


@lru_cache
def get_mongo():
    return MongoStore()


@lru_cache
def get_timeseries():
    return CassandraStore()


@lru_cache
def get_graph():
    return GraphStore()


def rate_limit(key: str, limit: int):
    r = get_redis()
    bucket = f"rate:{key}:{int(time.time() // 60)}"
    pipe = r.pipeline()
    pipe.incr(bucket)
    pipe.expire(bucket, 120)
    if pipe.execute()[0] > limit:
        raise HTTPException(429, "rate limit exceeded", headers={"Retry-After": "60"})


def audit(event: str, **ctx):
    get_redis().xadd(config.AUDIT_STREAM, {"data": json.dumps({"event": event, **ctx})},
                     maxlen=config.STREAM_MAXLEN, approximate=True)
    log.info(event, extra={"ctx": {"audit": True, **ctx}})


def require(permission: str):
    def check(request: Request, token: str = Depends(oauth2)) -> dict:
        try:
            claims = auth.decode(token)
        except jwt.PyJWTError:
            raise HTTPException(401, "invalid or expired token",
                                headers={"WWW-Authenticate": "Bearer"}) from None
        ingestor = claims.get("role") == "ingestor"
        rate_limit(claims["sub"], INGEST_RATE_LIMIT if ingestor else RATE_LIMIT)
        if permission not in auth.ROLES.get(claims.get("role"), set()):
            audit("access_denied", user=claims["sub"], path=request.url.path)
            raise HTTPException(403, "insufficient role")
        return claims
    return check


Id = Annotated[str, PathParam(pattern=ID)]
Limit = Annotated[int, Query(ge=1, le=1000)]


@app.post("/v1/auth/token")
def token(request: Request, form: OAuth2PasswordRequestForm = Depends()):
    ip = request.client.host if request.client else "unknown"
    rate_limit(f"login:{ip}", 20)
    role = auth.authenticate(form.username, form.password)
    if not role:
        audit("login_failed", user=form.username[:64], ip=ip)
        raise HTTPException(401, "bad credentials")
    audit("login", user=form.username, ip=ip)
    return {"access_token": auth.issue(form.username, role), "token_type": "bearer",
            "expires_in": auth.TTL_S}


@app.post("/v1/telemetry", status_code=202)
def ingest(packet: TelemetryPacket, user=Depends(require("ingest"))):
    r = get_redis()
    r.xadd(config.RAW_STREAM, {"data": packet.model_dump_json()},
           maxlen=config.STREAM_MAXLEN, approximate=True)
    return {"accepted": packet.packet_id}


@app.get("/v1/satellites")
def satellites(user=Depends(require("read")), hot=Depends(get_hot)):
    return hot.satellites()


@app.get("/v1/dashboard/summary")
def summary(user=Depends(require("read")), hot=Depends(get_hot)):
    out = []
    for sat in hot.satellites():
        h = hot.health(sat)
        out.append({"satellite_id": sat, "status": h["status"], "sensors": len(h["sensors"]),
                    "unhealthy": [s for s in h["sensors"] if s["status"] != "ok"]})
    return out


@app.get("/v1/satellites/{sat}/health")
def health(sat: Id, user=Depends(require("read")), hot=Depends(get_hot)):
    result = hot.health(sat)
    if not result["sensors"]:
        raise HTTPException(404, "no recent telemetry for this satellite")
    return result


@app.get("/v1/satellites/{sat}/snapshots")
def snapshots(sat: Id, limit: int = Query(10, ge=1, le=100),
              user=Depends(require("read")), mongo=Depends(get_mongo)):
    return mongo.snapshots(sat, limit)


@app.get("/v1/satellites/{sat}/sensors/{sensor}/history")
def history(sat: Id, sensor: Id, start: datetime | None = None,
            end: datetime | None = None, limit: Limit = 100,
            user=Depends(require("read")), store=Depends(get_timeseries)):
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(hours=1)
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "start and end must include a timezone")
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if not timedelta(0) <= end - start <= timedelta(days=31):
        raise HTTPException(422, "range must be between 0 and 31 days")
    return store.history(sat, sensor, start, end, limit)


@app.get("/v1/satellites/{sat}/sensors/{sensor}/aggregates")
def aggregates(sat: Id, sensor: Id, hours: int = Query(24, ge=1, le=48),
               user=Depends(require("read")), hot=Depends(get_hot)):
    now = datetime.now(timezone.utc)
    keys = [(now - timedelta(hours=i)).strftime("%Y-%m-%dT%H") for i in range(hours)]
    return hot.aggregates(sat, sensor, keys[::-1])


@app.get("/v1/alerts")
def alerts(satellite_id: str | None = Query(None, pattern=ID), limit: Limit = 100,
           user=Depends(require("read")), mongo=Depends(get_mongo)):
    return mongo.alerts(satellite_id, limit)


@app.post("/v1/satellites/{sat}/alerts/{alert_id}/ack")
def ack(alert_id: str, sat: Id, user=Depends(require("ack")), mongo=Depends(get_mongo)):
    if not mongo.ack_alert(sat, alert_id, user["sub"]):
        raise HTTPException(404, "alert not found")
    audit("alert_acknowledged", user=user["sub"], alert_id=alert_id)
    return {"acknowledged": alert_id}


@app.get("/v1/satellites/{sat}/dependencies")
def dependencies(sat: Id, user=Depends(require("read")), graph=Depends(get_graph)):
    return graph.dependencies(sat)


@app.get("/v1/satellites/{sat}/modules/{module}/impact")
def impact(sat: Id, module: Id, user=Depends(require("read")),
           graph=Depends(get_graph)):
    return graph.impact(sat, module)


@app.get("/healthz")
def healthz():
    return {"status": "up"}


@app.get("/readyz")
def readyz():
    checks = {"redis": lambda: get_redis().ping(), "mongo": lambda: get_mongo().ping(),
              "cassandra": lambda: get_timeseries().ping(), "neo4j": lambda: get_graph().ping()}
    result = {}
    for name, check in checks.items():
        try:
            check()
            result[name] = "ok"
        except Exception:
            log.exception("dependency_down", extra={"ctx": {"dependency": name}})
            result[name] = "down"
    if "down" in result.values():
        raise HTTPException(503, result)
    return result


@app.get("/metrics", response_class=PlainTextResponse)
def metrics(user=Depends(require("read"))):
    r = get_redis()
    lines = [f"satmon_stream_length{{stream=\"{s}\"}} {r.xlen(s)}"
             for s in (config.RAW_STREAM, config.ALERT_STREAM, config.DLQ_STREAM)]
    return "\n".join(lines) + "\n"


@app.get("/dashboard", include_in_schema=False)
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "dashboard.html")
