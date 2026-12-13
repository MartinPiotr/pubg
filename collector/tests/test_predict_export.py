import json

import numpy as np
import pytest

from pubg_zones import predict as P
from pubg_zones.db import connect
from pubg_zones.export import export, load

RADII = [0.23537, 0.12945, 0.07767, 0.0466, 0.03029, 0.01969, 0.0128, 0.00832, 0.00001]  # profil r1921 (la zone 9 se referme en un point)


def synthetic(n, rng, east: bool) -> list[P.Match]:
    """Parties fabriquées selon les règles du jeu (phase 8 resserrée, phase 9 immobile) ;
    en plus, chaque zone part vers l'est (east) ou au hasard dans la place disponible."""
    out = []
    for i in range(n):
        c = rng.uniform(0.35, 0.65, 2)
        ph = [[*c, RADII[0]]]
        for j in range(1, len(RADII)):
            room = (RADII[j - 1] - RADII[j]) * P.CENTER_SPREAD.get(j + 1, 1.0)
            if east:
                d = np.array([0.8, rng.normal(0, 0.1)])
            else:
                a, r = rng.uniform(0, 2 * np.pi), np.sqrt(rng.uniform())
                d = np.array([np.cos(a) * r, np.sin(a) * r])
            c = c + d * room
            ph.append([*c, RADII[j]])
        out.append(P.Match(f"2026-07-{1 + i // 1440:02d} {i // 60 % 24:02d}:{i % 60:02d}", np.array(ph)))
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


def test_les_tendances_detectent_un_vrai_biais():
    rng = np.random.default_rng(1)
    scores = {(s["known"], s["target"]): s for s in P.evaluate(synthetic(300, rng, east=True), 816_000)}
    assert scores[(1, 2)]["gain_neighbors"] > 3
    assert scores[(1, 7)]["gain_neighbors"] > 3


def test_sans_biais_seules_les_regles_apportent_quelque_chose():
    rng = np.random.default_rng(2)
    scores = {(s["known"], s["target"]): s for s in P.evaluate(synthetic(300, rng, east=False), 816_000)}
    assert 0.7 < scores[(1, 2)]["gain_neighbors"] < 1.3
    assert 0.8 < scores[(1, 2)]["gain_rules"] < 1.2  # sans masque, phase 2 : règles = hasard
    assert scores[(8, 9)]["gain_rules"] > 2  # la phase 9 ne bouge pas
    assert scores[(8, 9)]["rules"]["hit50"] == 1


def test_regles_phase_9_immobile_et_eau_evitee():
    rng = np.random.default_rng(4)
    ph = np.array([[0.5, 0.5, RADII[j]] for j in range(9)])
    assert np.allclose(P.rules_points(ph, 8, 9, rng), [0.5, 0.5])
    pts8 = P.rules_points(ph, 7, 8, rng)
    assert np.hypot(*(pts8 - 0.5).T).max() <= (RADII[6] - RADII[7]) * 0.45 + 1e-9
    water = np.zeros((100, 100), bool)
    water[:, 50:] = True  # moitié est de la carte en eau
    pts = P.rules_points(ph, 1, 2, rng, mask=water)
    assert (pts[:, 0] < 0.5).all()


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
    index = export(db, tmp_path, log=lambda *a: None, assets=False)
    assert [m["map"] for m in index["maps"]] == ["Tiger_Main"]
    doc = json.loads((tmp_path / "Tiger_Main.json").read_text())
    assert doc["count"] == 40 and doc["name"] == "Taego"
    assert doc["scores"] and {"gain_rules", "gain_neighbors", "naive", "rules", "neighbors"} <= set(doc["scores"][0])
    assert (tmp_path / "Tiger_Main.json").stat().st_size / 40 < 1024 + 200  # < 1 Ko par partie, hors en-tête
    assert json.loads((tmp_path / "maps.json").read_text())["maps"][0]["count"] == 40


def test_masque_eau():
    from pubg_zones.masks import erode, in_water, water_from_image, water_mask
    img = np.zeros((4, 4, 3), np.uint8)
    img[:, :2] = (20, 90, 110)  # bleu-vert : eau
    img[:, 2:] = (110, 100, 70)  # brun : terre
    w = water_from_image(img)
    assert w[:, :2].all() and not w[:, 2:].any()
    assert erode(np.ones((5, 5), bool), 1).all()  # le bord de carte compte comme de l'eau
    assert not erode(np.eye(5, dtype=bool), 1).any()
    assert list(in_water(w, np.array([[0.1, 0.5], [0.9, 0.5], [1.2, 0.5]]))) == [True, False, True]
    erangel = water_mask("Baltic_Main")
    assert erangel is not None and 0.4 < erangel.mean() < 0.55


def test_controle_des_regles():
    rng = np.random.default_rng(5)
    ms = synthetic(60, rng, east=False)
    assert all(c["ok"] for c in P.check_rules(ms))

    # Un patch qui fait bouger la phase 9, élargit la phase 8 et change un rayon : tout est signalé.
    for m in ms[:3]:
        m.phases[8, :2] += 0.001
        m.phases[7, :2] = m.phases[6, :2] + 0.9 * (m.phases[6, 2] - m.phases[7, 2])
        m.phases[1, 2] += 0.001
    alerts = {c["rule"] for c in P.check_rules(ms) if not c["ok"]}
    assert alerts == {"phase 9 immobile", "phase 8 resserrée", "rayons fixes"}


def test_controle_eau():
    rng = np.random.default_rng(6)
    ms = synthetic(60, rng, east=False)
    ouest = np.zeros((100, 100), bool)
    ouest[:, :20] = True  # eau loin des parties (centres entre 0,3 et 0,7) : rien à signaler
    assert all(c["ok"] for c in P.check_rules(ms, ouest) if c["rule"] == "centre hors de l'eau")
    milieu = np.zeros((100, 100), bool)
    milieu[:, 50:] = True  # la moitié est en eau : les parties fabriquées y tombent souvent
    assert not all(c["ok"] for c in P.check_rules(ms, milieu) if c["rule"] == "centre hors de l'eau")
