"""All settings come from environment variables (Key Vault injects them in Azure)."""
import os


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def secret(name: str) -> str:
    """A required secret: no built-in default, so a misconfigured service refuses to start."""
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"environment variable {name} is required")
    return value


RAW_STREAM = "telemetry.raw"
DLQ_STREAM = "telemetry.dlq"
ALERT_STREAM = "alerts.stream"
ALERT_CHANNEL = "alerts.live"
AUDIT_STREAM = "audit.log"
STREAM_MAXLEN = int(env("STREAM_MAXLEN", "100000"))
MAX_DELIVERIES = int(env("MAX_DELIVERIES", "5"))
ALERT_COOLDOWN_S = int(env("ALERT_COOLDOWN_S", "300"))
