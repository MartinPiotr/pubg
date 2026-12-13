"""Étape 6 : export JSON pour le site, avec les scores de qualité des prévisions.

Écrit dans le dossier du site (par défaut web/public/data) :
<mapName>.json    : les parties comparables de la carte, coordonnées 0-1, scores et contrôle des règles ;
maps.json         : les cartes exportées (nom, taille, image, nombre de parties) ;
maps/<map>.png    : l'image de la carte (pubg/api-assets, basse résolution, avec les noms de lieux) ;
masks/<map>.png   : le masque d'eau (blanc = eau), pour la prévision côté navigateur.
Aucun pseudo ni identifiant de joueur n'est exporté.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import predict
from .db import now_iso
from .maps import MAPS, image_url
from .masks import MASK_DIR, water_mask

import httpx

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


def _copy_assets(map_name: str, out_dir: Path) -> None:
    """Image de la carte (téléchargée une fois) et masque d'eau, à côté des JSON."""
    img = out_dir / "maps" / f"{map_name}.png"
    if not img.exists():
        img.parent.mkdir(parents=True, exist_ok=True)
        r = httpx.get(image_url(map_name), timeout=120)
        r.raise_for_status()
        img.write_bytes(r.content)
    mask = MASK_DIR / f"{map_name}.png"
    if mask.exists():
        (out_dir / "masks").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mask, out_dir / "masks" / f"{map_name}.png")


def export(conn: sqlite3.Connection, out_dir: Path, log: Callable = print, assets: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    maps_index = []
    for map_name, ms in sorted(load(conn).items()):
        if len(ms) < MIN_MATCHES:
            log(f"{map_name} : {len(ms)} parties, pas exportée (minimum {MIN_MATCHES})")
            continue
        info = MAPS[map_name]
        scores = predict.evaluate(to_predict(ms), info["size_cm"], mask=water_mask(map_name))
        checks = predict.check_rules(to_predict(ms), water_mask(map_name), info["size_cm"])
        doc = {
            "map": map_name, "name": info["name"], "size_cm": info["size_cm"],
            "profiles": list(CURRENT_PROFILES), "generated_at": now_iso(), "count": len(ms),
            "method": {"rules": {"center_spread": predict.CENTER_SPREAD, "water_mask": f"masks/{map_name}.png"},
                       "neighbors": {"k": predict.K}, "grid": predict.GRID, "h_min": predict.H_MIN,
                       "test_fraction": predict.TEST_FRACTION},
            "scores": scores,
            "rules_check": checks,
            "fields": ["x", "y", "r", "t", "alive"],
            "matches": ms,
        }
        if assets:
            _copy_assets(map_name, out_dir)
        path = out_dir / f"{map_name}.json"
        path.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        maps_index.append({
            "map": map_name, "name": info["name"], "size_cm": info["size_cm"], "count": len(ms),
            "scrims": sum(m["type"] == "s" for m in ms), "tournois": sum(m["type"] == "t" for m in ms),
            "latest": ms[-1]["date"], "image": f"maps/{map_name}.png", "mask": f"masks/{map_name}.png",
            "file": path.name, "bytes": path.stat().st_size,
        })
        log(f"{map_name} : {len(ms)} parties, {path.stat().st_size / 1024:.0f} Ko "
            f"({path.stat().st_size / len(ms):.0f} octets par partie)")
    index = {"generated_at": now_iso(), "maps": maps_index}
    (out_dir / "maps.json").write_text(json.dumps(index, indent=1, ensure_ascii=False), encoding="utf-8")
    return index


def score_table(scores: list[dict], pairs=((1, 2), (1, 9), (3, 9), (5, 9), (6, 9), (7, 9), (8, 9))) -> list[str]:
    """Lignes lisibles : gain des règles sur le hasard, puis des tendances sur les règles."""
    lines = [f"{'connues':>7} {'cible':>5} {'n':>4} | {'règles/hasard':>13} {'tendances/règles':>16} | "
             f"{'dans la région 50 % (règles)':>28} | {'surface 50 % : règles / hasard':>30}"]
    for s in scores:
        if (s["known"], s["target"]) not in pairs:
            continue
        ru, na = s["rules"], s["naive"]
        lines.append(f"{s['known']:>7} {s['target']:>5} {s['n_test']:>4} | {'x%.2f' % s['gain_rules']:>13} "
                     f"{'x%.2f' % s['gain_neighbors']:>16} | {ru['hit50']:>28.0%} | "
                     f"{ru['area50_km2'] * 1e6:>13,.0f} m² / {na['area50_km2'] * 1e6:>9,.0f} m²")
    return lines


def check_table(checks: list[dict]) -> list[str]:
    return [f"  {'OK    ' if c['ok'] else 'ALERTE'} {c['rule']:<22} {c['scope']:<18} n={c['n']:<5} "
            f"constaté : {c['seen']} (attendu : {c['expected']})" for c in checks]
