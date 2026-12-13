"""Étape 5 : traiter les parties `pending`. Idempotent : une partie déjà traitée n'est jamais relue.

1. Métadonnées (/matches, hors limite) : rejette tout ce qui n'est pas esports-squad(-fpp).
2. Télémétrie des parties retenues (4 en parallèle) : extraction des zones, puis le fichier est jeté.
3. Les joueurs des scrims retenus alimentent tracked_players (boule de neige).
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .api import PubgApiError, PubgClient, telemetry_url
from .db import now_iso
from .extract import extract_zones

ALLOWED_MODES = {"esports-squad", "esports-squad-fpp"}
METADATA_PARALLEL = 16  # /matches est hors limite
TELEMETRY_CHUNK = 8  # borne la mémoire : au plus 8 fichiers (~26 Mo chacun) en cours
REJECTED_KEEP_DAYS = 20  # au-delà, /players ne peut plus les renvoyer (rétention de 14 jours)


def _set_error(conn: sqlite3.Connection, match_id: str, message: str) -> None:
    conn.execute(
        "UPDATE matches SET status = 'error', error = ?, ingested_at = ? WHERE match_id = ?",
        (message, now_iso(), match_id),
    )


def _store_metadata(conn: sqlite3.Connection, match_id: str, shard: str, m: dict) -> str:
    a = m["data"]["attributes"]
    mode = a["gameMode"]
    rosters = sum(1 for x in m.get("included", []) if x["type"] == "roster")
    conn.execute(
        """UPDATE matches SET map_name = ?, game_mode = ?, perspective = ?, competition = ?, match_type = ?,
           is_custom = ?, created_at = ?, duration_s = ?, num_teams = ? WHERE match_id = ?""",
        (
            a["mapName"], mode, "FPP" if mode.endswith("-fpp") else "TPP",
            "tournoi" if shard == "tournament" else "scrim",
            a.get("matchType") or None, int(bool(a.get("isCustomMatch"))), a["createdAt"],
            a.get("duration"), rosters, match_id,
        ),
    )
    return mode


def _track_participants(conn: sqlite3.Connection, m: dict) -> None:
    created = m["data"]["attributes"]["createdAt"]
    for x in m.get("included", []):
        if x["type"] != "participant":
            continue
        s = x["attributes"]["stats"]
        if not s.get("playerId", "").startswith("account."):
            continue  # robots
        conn.execute(
            """INSERT INTO tracked_players (account_id, name, shard, scrim_count, last_seen) VALUES (?, ?, 'steam', 1, ?)
               ON CONFLICT(account_id) DO UPDATE SET scrim_count = scrim_count + 1,
                 name = excluded.name, last_seen = max(coalesce(last_seen, ''), excluded.last_seen)""",
            (s["playerId"], s["name"], created),
        )


def collect(conn: sqlite3.Connection, client: PubgClient, *, limit: int | None = None, log: Callable = print) -> Counter:
    """Traite les parties pending ; renvoie le nombre de parties par statut final."""
    rows = conn.execute(
        "SELECT match_id, shard FROM matches WHERE status = 'pending' ORDER BY discovered_at"
        + (" LIMIT ?" if limit else ""),
        (limit,) if limit else (),
    ).fetchall()
    result: Counter = Counter()
    log(f"collect : {len(rows)} parties en attente")

    # 1. Métadonnées
    def fetch(row):
        try:
            return row, client.get_match(row["match_id"], row["shard"])
        except PubgApiError as e:
            return row, e

    accepted: list[tuple[sqlite3.Row, dict]] = []
    with ThreadPoolExecutor(max_workers=METADATA_PARALLEL) as pool:
        for row, m in pool.map(fetch, rows):
            mid = row["match_id"]
            if isinstance(m, PubgApiError):
                _set_error(conn, mid, str(m)); result["error"] += 1
            elif m is None:
                _set_error(conn, mid, "partie introuvable (plus de 14 jours ?)"); result["error"] += 1
            elif _store_metadata(conn, mid, row["shard"], m) not in ALLOWED_MODES:
                conn.execute("UPDATE matches SET status = 'rejected', ingested_at = ? WHERE match_id = ?", (now_iso(), mid))
                result["rejected"] += 1
            elif not telemetry_url(m):
                _set_error(conn, mid, "pas de télémétrie"); result["error"] += 1
            else:
                accepted.append((row, m))
    conn.commit()
    log(f"  métadonnées : {len(accepted)} retenues, {result['rejected']} rejetées, {result['error']} en erreur")

    # 2. Télémétrie et zones, par paquets
    for start in range(0, len(accepted), TELEMETRY_CHUNK):
        chunk = accepted[start : start + TELEMETRY_CHUNK]
        urls = [telemetry_url(m) for _, m in chunk]
        for (row, m), (_, events) in zip(chunk, client.get_telemetries(urls)):
            mid = row["match_id"]
            if isinstance(events, PubgApiError) or events is None:
                _set_error(conn, mid, f"télémétrie : {events or 'introuvable'}"); result["error"] += 1
                continue
            seq = extract_zones(events)
            del events
            if not seq.phases:
                _set_error(conn, mid, "aucune zone dans la télémétrie"); result["error"] += 1
                continue
            conn.executemany(
                "INSERT OR REPLACE INTO zone_phases VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(mid, p.phase, p.x_cm, p.y_cm, p.radius_cm, p.announced_s, p.alive_teams) for p in seq.phases],
            )
            conn.execute(
                "UPDATE matches SET status = 'ok', zone_profile = ?, error = ?, ingested_at = ? WHERE match_id = ?",
                (f"r{round(seq.phases[0].radius_cm / 100)}", "; ".join(seq.anomalies) or None, now_iso(), mid),
            )
            if row["shard"] == "steam":
                _track_participants(conn, m)
            result["ok"] += 1
        conn.commit()
        log(f"  zones : {min(start + TELEMETRY_CHUNK, len(accepted))}/{len(accepted)}")

    # 3. Les rejets anciens ne servent plus à éviter les doublons.
    cutoff = (datetime.now(timezone.utc) - timedelta(days=REJECTED_KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM matches WHERE status = 'rejected' AND discovered_at < ?", (cutoff,))
    conn.commit()
    return result
