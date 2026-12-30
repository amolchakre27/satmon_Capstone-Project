-- One partition per satellite + sensor + day keeps partitions bounded.
CREATE TABLE IF NOT EXISTS telemetry_by_sensor (
    satellite_id text,
    sensor_id    text,
    day          date,
    ts           timestamp,
    packet_id    text,
    module_id    text,
    metric       text,
    value        double,
    unit         text,
    PRIMARY KEY ((satellite_id, sensor_id, day), ts, packet_id)
) WITH CLUSTERING ORDER BY (ts DESC, packet_id ASC)
  AND default_time_to_live = 31536000;
