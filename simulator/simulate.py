"""Send fake telemetry to the API. Uses only the standard library.

  python simulator/simulate.py --fault-every 20
"""
import argparse
import json
import os
import random
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

SENSORS = {  # module -> [(sensor, metric, unit, normal value, noise)]
    "power": [("bat-1", "battery", "%", 80, 1), ("bus-v", "voltage", "V", 28, 0.2)],
    "thermal": [("temp-1", "temperature", "C", 30, 1)],
    "comms": [("rssi-1", "signal", "dBm", -85, 2)],
    "payload": [("rad-1", "radiation", "uSv/h", 100, 5)],
}
FAULTS = {"temp-1": 95, "bat-1": 10, "bus-v": 20, "rssi-1": -120, "rad-1": 1500}


def build(sat, module, seq, fault=False):
    readings = []
    for i, (sensor, metric, unit, base, noise) in enumerate(SENSORS[module]):
        value = FAULTS[sensor] if fault and i == 0 else random.gauss(base, noise)
        readings.append({"sensor_id": sensor, "metric": metric, "unit": unit,
                         "value": round(value, 3)})
    return {"packet_id": uuid.uuid4().hex, "satellite_id": sat, "module_id": module,
            "ts": datetime.now(timezone.utc).isoformat(), "seq": seq, "readings": readings}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--satellites", type=int, default=3)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--fault-every", type=int, default=0, help="inject a fault every N rounds")
    ap.add_argument("--rounds", type=int, default=0, help="0 = run until stopped")
    args = ap.parse_args()
    creds = {"username": os.environ.get("SIM_CLIENT_ID", "simulator"),
             "password": os.environ["SIM_CLIENT_SECRET"]}

    def login():
        data = urllib.parse.urlencode(creds).encode()
        with urllib.request.urlopen(f"{args.url}/v1/auth/token", data, timeout=10) as resp:
            return json.load(resp)["access_token"], time.time() + 3000

    token, expires = login()
    seq = 0
    while not args.rounds or seq < args.rounds:
        seq += 1
        if time.time() > expires:
            token, expires = login()
        fault = args.fault_every and seq % args.fault_every == 0
        victim = (random.randint(1, args.satellites), random.choice(list(SENSORS)))
        for n in range(1, args.satellites + 1):
            for module in SENSORS:
                pkt = build(f"SAT-{n}", module, seq, bool(fault) and victim == (n, module))
                req = urllib.request.Request(
                    f"{args.url}/v1/telemetry", json.dumps(pkt).encode(),
                    {"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
                urllib.request.urlopen(req, timeout=10).close()
        print(f"round {seq} sent" + (f", fault in SAT-{victim[0]}/{victim[1]}" if fault else ""))
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
