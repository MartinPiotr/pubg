import json

import numpy as np
import pytest

from pubg_zones import predict as P
from pubg_zones.db import connect
from pubg_zones.export import export, load

RADII = [0.2354, 0.1294, 0.0777, 0.0466, 0.0303, 0.0197, 0.0127, 0.0083, 0.0050]  # profil r1921, carte de 8,16 km


def synthetic(n, rng, east: bool) -> list[P.Match]:
    """Parties fabriquées : chaque zone part vers l'est (east) ou au hasard dans la précédente."""
    out = []
    for i in range(n):
        c = rng.uniform(0.35, 0.65, 2)
        ph = [[*c, RADII[0]]]
        for j in range(1, len(RADII)):
            room = RADII[j - 1] - RADII[j]
            if east:
                d = np.array([0.8, rng.normal(0, 0.1)])
            else:
                a, r = rng.uniform(0, 2 * np.pi), np.sqrt(rng.uniform())
                d = np.array([np.cos(a) * r, np.sin(a) * r])
            c = c + d * room
            ph.append([*c, RADII[j]])
        out.append(P.Match(f"2026-07-{i:04d}", np.array(ph)))
    return out


def test_densite_normalisee_et_score_au_pic():
    g = P.density(np.array([[0.3, 0.7]] * 10))
    assert g.sum() == pytest.approx(1)
    dist, hit, area, p = P.score(g, (0.3, 0.7), 8160)
    assert dist < 40 and hit and area < 0.5


def test_transfert_des_decalages():
    voisin = P.Match("d", np.array([[0.5, 0.5, 0.2], [0.6, 0.5, 0.1]]))  # décalage normalisé (1, 0)
    partie = np.array([[0.2, 0.3, 0.3], [0, 0, 0.1]])  # place disponible : 0,2
    assert P.transfer([voisin], partie, 1, 2) == pytest.approx(np.array([[0.4, 0.3]]))


def test_le_modele_detecte_un_vrai_biais():
    rng = np.random.default_rng(1)
    scores = {(s["known"], s["target"]): s for s in P.evaluate(synthetic(300, rng, east=True), 816_000)}
    assert scores[(1, 2)]["gain"] > 3
    assert scores[(1, 9)]["gain"] > 3


def test_sans_biais_le_modele_ne_fait_pas_mieux_que_le_hasard():
    rng = np.random.default_rng(2)
    scores = {(s["known"], s["target"]): s for s in P.evaluate(synthetic(300, rng, east=False), 816_000)}
    assert 0.7 < scores[(1, 2)]["gain"] < 1.3
    assert 0.7 < scores[(1, 9)]["gain"] < 1.3


@pytest.fixture
def db():
    conn = connect(":memory:")
    rng = np.random.default_rng(3)

    def add(mid, profile="r1921", teams=16, n_phases=9, map_name="Tiger_Main", date="2026-12-01T10:00:00Z"):
        conn.execute(
            "INSERT INTO matches (match_id, shard, source, status, discovered_at, map_name, game_mode, perspective, "
            "competition, created_at, num_teams, zone_profile) VALUES (?, 'steam', 'manual', 'ok', ?, ?, "
            "'esports-squad', 'TPP', 'scrim', ?, ?, ?)", (mid, date, map_name, date, teams, profile))
        for j in range(n_phases):
            conn.execute("INSERT INTO zone_phases VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (mid, j + 1, *rng.uniform(100_000, 700_000, 2), RADII[j] * 816_000, 99 + 100 * j, 16))

    for i in range(40):
        add(f"ok{i}", date=f"2026-12-01T10:{i:02d}:00Z")
    add("ancien_profil", profile="r2037")
    add("peu_d_equipes", teams=2)
    add("arretee", n_phases=3)
    add("rondo_avant_refonte", map_name="Neon_Main", date="2025-10-01T00:00:00Z")
    add("carte_inconnue", map_name="Range_Main")
    return conn


def test_load_ne_garde_que_les_parties_comparables(db):
    data = load(db)
    assert list(data) == ["Tiger_Main"]
    assert len(data["Tiger_Main"]) == 40
    m = data["Tiger_Main"][0]
    assert m["type"] == "s" and m["fpp"] == 0 and len(m["phases"]) == 9
    assert all(0 <= v <= 1 for p in m["phases"] for v in p[:3])


def test_export_ecrit_les_fichiers_et_reste_compact(db, tmp_path):
    index = export(db, tmp_path, log=lambda *a: None)
    assert [m["map"] for m in index["maps"]] == ["Tiger_Main"]
    doc = json.loads((tmp_path / "Tiger_Main.json").read_text())
    assert doc["count"] == 40 and doc["name"] == "Taego"
    assert doc["scores"] and {"gain", "model", "null"} <= set(doc["scores"][0])
    assert (tmp_path / "Tiger_Main.json").stat().st_size / 40 < 1024 + 200  # < 1 Ko par partie, hors en-tête
    assert json.loads((tmp_path / "maps.json").read_text())["maps"][0]["count"] == 40
