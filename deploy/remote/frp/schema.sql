-- /opt/provision-api/schema.sql
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS devices (
  id              TEXT PRIMARY KEY,
  serial          TEXT NOT NULL UNIQUE,
  claim_code_hash TEXT NOT NULL,
  owner_id        TEXT,
  local_port      INTEGER NOT NULL DEFAULT 80,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS names (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL,
  device_id   TEXT NOT NULL REFERENCES devices(id),
  owner_id    TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'active'
              CHECK (status IN ('active', 'released')),
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  released_at TEXT
);

-- 同一时刻一个名字只能属于一台设备
CREATE UNIQUE INDEX IF NOT EXISTS names_active_name_unique
  ON names(name) WHERE status = 'active';

-- 一台设备同一时刻只能有一个在用名字
CREATE UNIQUE INDEX IF NOT EXISTS names_one_active_per_device
  ON names(device_id) WHERE status = 'active';

-- A manual/demo devices row alone never grants tunnel access.
CREATE TABLE IF NOT EXISTS device_access (
  device_id TEXT PRIMARY KEY REFERENCES devices(id),
  tunnel_hash TEXT UNIQUE NOT NULL,
  gateway_token TEXT UNIQUE NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1))
);
CREATE INDEX IF NOT EXISTS devices_claim ON devices(claim_code_hash);
CREATE INDEX IF NOT EXISTS names_history ON names(name, device_id);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS activation_codes (
  code_hash TEXT PRIMARY KEY,
  serial TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK(kind IN ('factory','self')),
  issued_at TEXT NOT NULL DEFAULT (datetime('now')),
  device_id TEXT UNIQUE REFERENCES devices(id),
  revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1))
);
