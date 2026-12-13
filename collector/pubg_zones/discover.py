"""Étape 4 : trouver des identifiants de parties. Voir docs/SPEC.md, « Trouver les identifiants de parties ».

Sources, chacune notée dans matches.source :
- manual            : fichier CSV d'identifiants (match_id[,shard]) ;
- player:<compte>   : la boule de neige, via /players sur les joueurs de scrims suivis ;
- tournament:<id>   : les parties des tournois officiels.
"""

from __future__ import annotations

import csv
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .api import MAX_PLAYERS_PER_CALL, PubgClient
from .db import add_pending, now_iso

# Début du profil de zone actuel (r1921) : les parties antérieures ne sont pas comparables.
DEFAULT_SINCE = "2026-06-10"
# Un tournoi récent peut encore recevoir des parties : on le relit pendant ce délai.
TOURNAMENT_RECHECK_DAYS = 21
# Un joueur n'est pas redemandé avant ce délai (sa liste couvre 14 jours).
PLAYER_RECHECK_HOURS = 20
DEFAULT_MAX_PLAYERS = 300  # 30 appels /players, soit 3 minutes


def _ago(**kw) -> str:
    return (datetime.now(timezone.utc) - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


def discover_manual(conn: sqlite3.Connection, path: Path) -> int:
    added = 0
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if not row or row[0].startswith("#") or row[0] == "match_id":
                continue
            shard = row[1].strip() if len(row) > 1 and row[1].strip() else "steam"
            added += add_pending(conn, row[0].strip(), shard, "manual")
    conn.commit()
    return added


def discover_tournaments(conn: sqlite3.Connection, client: PubgClient, since: str, log: Callable = print) -> int:
    added = 0
    recheck_after = _ago(days=TOURNAMENT_RECHECK_DAYS)
    # Un tournoi créé un peu avant `since` peut avoir des parties après.
    window = (datetime.fromisoformat(since) - timedelta(days=30)).strftime("%Y-%m-%d")
    candidates = [t for t in client.get_tournaments() if t["attributes"]["createdAt"] >= window]
    todo = []
    for t in sorted(candidates, key=lambda t: t["attributes"]["createdAt"]):
        row = conn.execute("SELECT last_checked FROM tournaments WHERE tournament_id = ?", (t["id"],)).fetchone()
        if row and row["last_checked"] and t["attributes"]["createdAt"] < recheck_after:
            continue  # ancien et déjà lu
        todo.append(t)
    log(f"tournois : {len(todo)} à lire sur {len(candidates)} depuis le {window}")
    for i, t in enumerate(todo, 1):
        detail = client.get_tournament(t["id"])
        matches = [] if detail is None else [x for x in detail.get("included", []) if x["type"] == "match"]
        for m in matches:
            if m["attributes"]["createdAt"] >= since:
                added += add_pending(conn, m["id"], "tournament", f"tournament:{t['id']}")
        conn.execute(
            "INSERT INTO tournaments (tournament_id, created_at, num_matches, last_checked) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(tournament_id) DO UPDATE SET num_matches = excluded.num_matches, last_checked = excluded.last_checked",
            (t["id"], t["attributes"]["createdAt"], len(matches), now_iso()),
        )
        conn.commit()
        if i % 20 == 0:
            log(f"  {i}/{len(todo)} tournois lus, {added} parties nouvelles")
    return added


def discover_players(conn: sqlite3.Connection, client: PubgClient, max_players: int, log: Callable = print) -> int:
    rows = conn.execute(
        "SELECT account_id FROM tracked_players WHERE last_checked IS NULL OR last_checked < ? "
        "ORDER BY scrim_count DESC, last_seen DESC LIMIT ?",
        (_ago(hours=PLAYER_RECHECK_HOURS), max_players),
    ).fetchall()
    ids = [r["account_id"] for r in rows]
    log(f"joueurs : {len(ids)} à interroger")
    added = 0
    for i in range(0, len(ids), MAX_PLAYERS_PER_CALL):
        batch = ids[i : i + MAX_PLAYERS_PER_CALL]
        for p in client.get_players_by_ids(batch):
            for m in p["relationships"]["matches"]["data"]:
                added += add_pending(conn, m["id"], "steam", f"player:{p['id']}")
            conn.execute("UPDATE tracked_players SET name = ? WHERE account_id = ?", (p["attributes"]["name"], p["id"]))
        conn.executemany(
            "UPDATE tracked_players SET last_checked = ? WHERE account_id = ?", [(now_iso(), a) for a in batch]
        )
        conn.commit()
    return added


def discover(
    conn: sqlite3.Connection,
    client: PubgClient,
    *,
    since: str = DEFAULT_SINCE,
    manual_file: Path | None = None,
    tournaments: bool = True,
    max_players: int = DEFAULT_MAX_PLAYERS,
    log: Callable = print,
) -> Counter:
    """Ajoute des parties `pending` et renvoie leur nombre par source."""
    found: Counter = Counter()
    if manual_file and manual_file.exists():
        found["manuel"] = discover_manual(conn, manual_file)
    if max_players > 0:
        found["joueurs"] = discover_players(conn, client, max_players, log)
    if tournaments:
        found["tournois"] = discover_tournaments(conn, client, since, log)
    return found
