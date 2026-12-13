"""Étape 6 : export JSON pour le site, avec les scores de qualité des prévisions.

data/<mapName>.json : les parties comparables de la carte, coordonnées 0-1, et les scores ;
data/maps.json      : les cartes exportées (nom, taille, image, nombre de parties).
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import predict
from .db import now_iso
from .maps import MAPS, image_url

CURRENT_PROFILES = ("r1921",)  # réglages de zone depuis le 10 juin 2026
MIN_TEAMS = 12
MIN_PHASES = 6
MIN_MATCHES = 30  # en dessous, la carte n'est pas exportée


def load(conn: sqlite3.Connection, profiles=CURRENT_PROFILES) -> dict[str, list[dict]]:
    """Parties comparables, par carte : profil actuel, partie complète, après la dernière refonte."""
    q = f"""SELECT m.match_id, m.map_name, m.created_at, m.competition, m.perspective, m.shard,
                   z.phase, z.x_cm, z.y_cm, z.radius_cm, z.announced_s, z.alive_teams
            FROM matches m JOIN zone_phases z USING (match_id)
            WHERE m.status = 'ok' AND m.num_teams >= ? AND m.zone_profile IN ({",".join("?" * len(profiles))})
            ORDER BY m.created_at, m.match_id, z.phase"""
    by_match: dict[str, dict] = {}
    for r in conn.execute(q, (MIN_TEAMS, *profiles)):
        info = MAPS.get(r["map_name"])
        if info is None or (info["since"] and r["created_at"] < info["since"]):
            continue
        size = info["size_cm"]
        m = by_match.setdefault(r["match_id"], {
            "id": r["match_id"], "map": r["map_name"], "date": r["created_at"][:16].replace("T", " "),
            "type": "t" if r["competition"] == "tournoi" else "s", "fpp": int(r["perspective"] == "FPP"),
            "shard": r["shard"], "phases": [],
        })
        m["phases"].append([round(r["x_cm"] / size, 4), round(r["y_cm"] / size, 4), round(r["radius_cm"] / size, 4),
                            r["announced_s"], r["alive_teams"]])
    out: dict[str, list[dict]] = defaultdict(list)
    for m in by_match.values():
        if len(m["phases"]) >= MIN_PHASES:
            out[m.pop("map")].append(m)
    return dict(out)


def to_predict(ms: list[dict]) -> list[predict.Match]:
    return [predict.Match(m["date"], np.array([p[:3] for p in m["phases"]], dtype=float)) for m in ms]


def export(conn: sqlite3.Connection, out_dir: Path, log: Callable = print) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    maps_index = []
    for map_name, ms in sorted(load(conn).items()):
        if len(ms) < MIN_MATCHES:
            log(f"{map_name} : {len(ms)} parties, pas exportée (minimum {MIN_MATCHES})")
            continue
        info = MAPS[map_name]
        scores = predict.evaluate(to_predict(ms), info["size_cm"])
        doc = {
            "map": map_name, "name": info["name"], "size_cm": info["size_cm"],
            "profiles": list(CURRENT_PROFILES), "generated_at": now_iso(), "count": len(ms),
            "method": {"model": "décalages normalisés des k voisins, transférés au cercle connu", "k": predict.K, "grid": predict.GRID,
                       "h_min": predict.H_MIN, "test_fraction": predict.TEST_FRACTION},
            "scores": scores,
            "fields": ["x", "y", "r", "t", "alive"],
            "matches": ms,
        }
        path = out_dir / f"{map_name}.json"
        path.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        maps_index.append({
            "map": map_name, "name": info["name"], "size_cm": info["size_cm"], "count": len(ms),
            "scrims": sum(m["type"] == "s" for m in ms), "tournois": sum(m["type"] == "t" for m in ms),
            "latest": ms[-1]["date"], "image": image_url(map_name), "image_hd": image_url(map_name, high_res=True),
            "file": path.name, "bytes": path.stat().st_size,
        })
        log(f"{map_name} : {len(ms)} parties, {path.stat().st_size / 1024:.0f} Ko "
            f"({path.stat().st_size / len(ms):.0f} octets par partie)")
    index = {"generated_at": now_iso(), "maps": maps_index}
    (out_dir / "maps.json").write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    return index


def score_table(scores: list[dict], targets=(9,)) -> list[str]:
    """Lignes lisibles : prévision contre hasard, pour la phase suivante et la zone finale."""
    lines = [f"{'connues':>7} {'cible':>5} {'n':>4} | {'gain':>5} | {'distance (m)':>15} | {'dans la région 50 %':>19} | {'surface 50 % (km²)':>19}",
             f"{'':>7} {'':>5} {'':>4} | {'':>5} | {'prévu':>7} {'hasard':>7} | {'prévu':>9} {'hasard':>9} | {'prévu':>9} {'hasard':>9}"]
    for s in scores:
        if s["target"] not in targets and s["target"] != s["known"] + 1:
            continue
        mo, nu = s["model"], s["null"]
        lines.append(f"{s['known']:>7} {s['target']:>5} {s['n_test']:>4} | x{s['gain']:<4.2f} | {mo['dist_m']:>7} {nu['dist_m']:>7} | "
                     f"{mo['hit50']:>9.0%} {nu['hit50']:>9.0%} | {mo['area50_km2']:>9.2f} {nu['area50_km2']:>9.2f}")
    return lines
