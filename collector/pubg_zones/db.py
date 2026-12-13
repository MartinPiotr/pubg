"""Base SQLite de référence. Voir docs/SPEC.md, « Modèle de données »."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
  match_id      TEXT PRIMARY KEY,   -- UUID PUBG
  shard         TEXT NOT NULL,      -- steam | tournament
  source        TEXT NOT NULL,      -- manual | player:<account_id> | tournament:<id>
  status        TEXT NOT NULL,      -- pending | ok | rejected | error
  discovered_at TEXT NOT NULL,
  -- Rempli par collect :
  map_name      TEXT,               -- Tiger_Main, Baltic_Main...
  game_mode     TEXT,               -- esports-squad | esports-squad-fpp
  perspective   TEXT,               -- TPP | FPP
  competition   TEXT,               -- scrim | tournoi
  match_type    TEXT,               -- custom, official...
  is_custom     INTEGER,
  created_at    TEXT,               -- ISO 8601
  duration_s    INTEGER,
  num_teams     INTEGER,
  zone_profile  TEXT,               -- rayon de la phase 1 en m, ex. r1921 (réglages depuis juin 2026)
  error         TEXT,
  ingested_at   TEXT
);
CREATE INDEX IF NOT EXISTS matches_status ON matches(status);

CREATE TABLE IF NOT EXISTS zone_phases (
  match_id      TEXT REFERENCES matches(match_id),
  phase         INTEGER NOT NULL,   -- 1 = première zone blanche
  x_cm          REAL NOT NULL,
  y_cm          REAL NOT NULL,
  radius_cm     REAL NOT NULL,
  announced_s   INTEGER,            -- elapsedTime à l'annonce
  alive_teams   INTEGER,
  PRIMARY KEY (match_id, phase)
);

-- Joueurs de scrims, pour la boule de neige. Clé = identifiant de compte (le pseudo peut changer).
CREATE TABLE IF NOT EXISTS tracked_players (
  account_id    TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  shard         TEXT NOT NULL,
  scrim_count   INTEGER NOT NULL DEFAULT 0,  -- scrims collectés où il apparaît
  last_seen     TEXT,                        -- date du dernier de ces scrims
  last_checked  TEXT                         -- dernier appel /players pour lui
);

CREATE TABLE IF NOT EXISTS tournaments (
  tournament_id TEXT PRIMARY KEY,
  created_at    TEXT NOT NULL,
  num_matches   INTEGER,
  last_checked  TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def add_pending(conn: sqlite3.Connection, match_id: str, shard: str, source: str) -> bool:
    """Ajoute une partie à traiter ; False si elle est déjà connue (quel que soit son statut)."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO matches (match_id, shard, source, status, discovered_at) VALUES (?, ?, ?, 'pending', ?)",
        (match_id, shard, source, now_iso()),
    )
    return cur.rowcount == 1
