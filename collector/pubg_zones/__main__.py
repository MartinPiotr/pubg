"""Ligne de commande : python -m pubg_zones {discover,collect,stats}."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .api import PubgClient, load_api_key
from .collect import collect
from .db import connect
from .discover import DEFAULT_MAX_PLAYERS, DEFAULT_SINCE, discover
from .export import check_table, export, load, score_table, to_predict
from .maps import MAPS
from .masks import water_mask
from .predict import check_rules, evaluate

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO / "data" / "pubg.sqlite"
DEFAULT_MANUAL = REPO / "collector" / "seeds" / "manual_matches.csv"
DEFAULT_OUT = REPO / "web" / "public" / "data"


def stats(conn) -> None:
    def show(title, sql):
        print(title)
        for r in conn.execute(sql):
            print("  " + " | ".join("—" if v is None else str(v) for v in r))

    show("Parties par statut et origine :",
         "SELECT status, CASE WHEN source LIKE 'player:%' THEN 'joueurs' WHEN source LIKE 'tournament:%' THEN 'tournois' "
         "ELSE source END AS src, count(*) FROM matches GROUP BY 1, 2 ORDER BY 1, 2")
    show("Parties retenues (ok) par type, carte et profil de zone :",
         "SELECT competition, map_name, zone_profile, count(*), min(substr(created_at,1,10)), max(substr(created_at,1,10)) "
         "FROM matches WHERE status = 'ok' GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC")
    show("Erreurs :", "SELECT error, count(*) FROM matches WHERE status = 'error' GROUP BY 1 ORDER BY 2 DESC LIMIT 10")
    n = conn.execute("SELECT count(*), sum(last_checked IS NOT NULL) FROM tracked_players").fetchone()
    print(f"Joueurs suivis : {n[0]} (dont {n[1] or 0} déjà interrogés)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pubg_zones", description="Collecteur des zones PUBG")
    ap.add_argument("--db", type=Path, default=Path(os.environ.get("PUBG_DB", DEFAULT_DB)))
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover", help="trouve de nouvelles parties (pending)")
    d.add_argument("--since", default=DEFAULT_SINCE, help="parties de tournoi à partir de cette date")
    d.add_argument("--max-players", type=int, default=DEFAULT_MAX_PLAYERS, help="joueurs interrogés (10 par appel)")
    d.add_argument("--no-tournaments", action="store_true")
    d.add_argument("--manual", type=Path, default=DEFAULT_MANUAL, help="CSV match_id[,shard]")
    c = sub.add_parser("collect", help="traite les parties pending")
    c.add_argument("--limit", type=int)
    sub.add_parser("stats", help="résumé de la base")
    e = sub.add_parser("export", help="écrit le JSON du site, scores compris")
    e.add_argument("--out", type=Path, default=DEFAULT_OUT)
    sub.add_parser("evaluate", help="contrôle des règles et scores de qualité des prévisions")
    sub.add_parser("check", help="contrôle des règles seul ; code de sortie 1 en cas d'alerte")
    args = ap.parse_args(argv)

    conn = connect(args.db)
    if args.cmd == "stats":
        stats(conn)
        return 0
    if args.cmd == "export":
        export(conn, args.out)
        return 0
    if args.cmd in ("evaluate", "check"):
        alerts = []
        for map_name, ms in sorted(load(conn).items()):
            if len(ms) < 30:
                continue
            checks = check_rules(to_predict(ms), water_mask(map_name), MAPS[map_name]["size_cm"])
            print(f"\n{MAPS[map_name]['name']} ({len(ms)} parties) : contrôle des règles")
            print("\n".join(check_table(checks)))
            alerts += [f"{MAPS[map_name]['name']} : {c['rule']} ({c['scope']}, constaté : {c['seen']})" for c in checks if not c["ok"]]
            if args.cmd == "check":
                continue
            print(f"Scores (test sur les 20 % les plus récentes)")
            print("\n".join(score_table(evaluate(to_predict(ms), MAPS[map_name]["size_cm"], mask=water_mask(map_name)))))
        for a in alerts:
            print(f"::warning::Règle de zone à revoir : {a}" if os.environ.get("GITHUB_ACTIONS") else f"ALERTE : {a}")
        return 1 if alerts and args.cmd == "check" else 0
    key = load_api_key()
    if args.cmd == "discover" and not key:
        print("PUBG_API_KEY manquante (.env ou variable d'environnement)", file=sys.stderr)
        return 1
    with PubgClient(key) as client:
        if args.cmd == "discover":
            found = discover(conn, client, since=args.since, manual_file=args.manual,
                             tournaments=not args.no_tournaments, max_players=args.max_players)
            print("Nouvelles parties pending : " + ", ".join(f"{k} {v}" for k, v in found.items()))
        else:
            res = collect(conn, client, limit=args.limit)
            print("Résultat : " + ", ".join(f"{k} {v}" for k, v in sorted(res.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
