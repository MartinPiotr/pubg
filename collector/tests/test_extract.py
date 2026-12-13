import json
from pathlib import Path

import pytest

from pubg_zones.extract import extract_zones

FIXTURE = Path(__file__).parent / "fixtures" / "b16333ec-a06c-44d9-9c8d-1f3858d826d8.json"

# Tableau « Exemple réel » de docs/SPEC.md : (annonce s, x m, y m, rayon m, équipes en vie)
EXPECTED = [
    (99, 1818, 5203, 1921, 14),
    (514, 2172, 4741, 1056, 14),
    (691, 2219, 4978, 634, 14),
    (868, 2227, 4864, 380, 12),
    (1046, 2331, 4898, 247, 12),
    (1223, 2278, 4874, 161, 7),
    (1400, 2271, 4915, 104, 6),
    (1549, 2270, 4916, 68, 2),
]


@pytest.fixture(scope="module")
def seq():
    return extract_zones(json.loads(FIXTURE.read_text()))


def test_map(seq):
    assert seq.map_name == "Tiger_Main"


def test_huit_phases_a_1_m_pres(seq):
    assert len(seq.phases) == len(EXPECTED)
    for p, (t, x, y, r, alive) in zip(seq.phases, EXPECTED):
        # Le tableau est arrondi au mètre : on tolère 1 m.
        assert abs(p.x_cm / 100 - x) <= 1, p
        assert abs(p.y_cm / 100 - y) <= 1, p
        assert abs(p.radius_cm / 100 - r) <= 1, p
        assert p.announced_s == t
        assert p.alive_teams == alive


def test_zone_bleue_coherente(seq):
    assert seq.anomalies == []


def test_ordre_des_evenements_indifferent():
    events = json.loads(FIXTURE.read_text())
    assert extract_zones(events[::-1]).phases == extract_zones(events).phases


def test_sans_annonce():
    assert extract_zones([]).phases == []
