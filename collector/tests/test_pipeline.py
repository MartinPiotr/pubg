"""discover et collect, avec un faux client : aucun appel réseau."""

import json
from pathlib import Path

import pytest

from pubg_zones.api import PubgApiError
from pubg_zones.collect import collect
from pubg_zones.db import connect
from pubg_zones.discover import discover

FIXTURE = Path(__file__).parent / "fixtures" / "b16333ec-a06c-44d9-9c8d-1f3858d826d8.json"
EVENTS = json.loads(FIXTURE.read_text())


def match(mid, mode="esports-squad", players=("a", "b"), created="2026-12-12T18:07:27Z", map_name="Tiger_Main"):
    inc = [{"type": "roster", "id": f"r{i}"} for i in range(14)]
    inc += [{"type": "participant", "attributes": {"stats": {"name": p, "playerId": f"account.{p}"}}} for p in players]
    inc += [{"type": "participant", "attributes": {"stats": {"name": "bot", "playerId": "ai.1"}}}]
    inc += [{"type": "asset", "attributes": {"name": "telemetry", "URL": f"https://cdn/{mid}.json"}}]
    return {"data": {"attributes": {"gameMode": mode, "mapName": map_name, "createdAt": created,
                                    "matchType": "custom", "isCustomMatch": True, "duration": 1573}},
            "included": inc}


class FakeClient:
    def __init__(self, matches=None, players=None, tournaments=None, telemetry=None):
        self.matches = matches or {}            # (shard, id) -> json | None | PubgApiError
        self.players = players or {}            # account_id -> [match ids]
        self.tournaments = tournaments or {}    # id -> (createdAt, [(match id, createdAt)])
        self.telemetry = telemetry or {}        # url -> events (défaut : la fixture)
        self.calls = []

    def get_match(self, mid, shard="steam"):
        self.calls.append(("match", mid))
        m = self.matches.get((shard, mid))
        if isinstance(m, PubgApiError):
            raise m
        return m

    def get_players_by_ids(self, ids, shard="steam"):
        self.calls.append(("players", tuple(ids)))
        return [{"id": a, "attributes": {"name": a.split(".")[1]},
                 "relationships": {"matches": {"data": [{"id": m} for m in self.players[a]]}}}
                for a in ids if a in self.players]

    def get_tournaments(self):
        self.calls.append(("tournaments",))
        return [{"id": t, "attributes": {"createdAt": c}} for t, (c, _) in self.tournaments.items()]

    def get_tournament(self, tid):
        self.calls.append(("tournament", tid))
        return {"included": [{"type": "match", "id": m, "attributes": {"createdAt": c}}
                             for m, c in self.tournaments[tid][1]]}

    def get_telemetries(self, urls):
        for u in urls:
            self.calls.append(("telemetry", u))
            yield u, self.telemetry.get(u, EVENTS)


@pytest.fixture
def conn():
    return connect(":memory:")


def statuses(conn):
    return {r["match_id"]: r["status"] for r in conn.execute("SELECT match_id, status FROM matches")}


def test_discover_manuel(conn, tmp_path):
    csv = tmp_path / "m.csv"
    csv.write_text("# commentaire\nmatch_id,shard\nm1,steam\nm2\nt1,tournament\nm1,steam\n")
    found = discover(conn, FakeClient(), manual_file=csv, tournaments=False, max_players=0)
    assert found == {"manuel": 3}
    assert {r["match_id"]: r["shard"] for r in conn.execute("SELECT * FROM matches")} == {
        "m1": "steam", "m2": "steam", "t1": "tournament"}


def test_discover_tournois_filtre_par_date_et_ne_relit_pas_les_anciens(conn):
    fc = FakeClient(tournaments={
        "vieux": ("2025-01-01T00:00:00Z", [("v1", "2025-01-01T00:00:00Z")]),
        "juin": ("2026-06-05T00:00:00Z", [("j-avant", "2026-06-07T00:00:00Z"), ("j-apres", "2026-06-12T00:00:00Z")]),
        "recent": ("2026-12-01T00:00:00Z", [("r1", "2026-12-01T00:00:00Z")]),
    })
    found = discover(conn, fc, since="2026-06-10", max_players=0)
    assert found == {"tournois": 2}
    assert set(statuses(conn)) == {"j-apres", "r1"}
    assert ("tournament", "vieux") not in fc.calls
    assert conn.execute("SELECT source, shard FROM matches WHERE match_id = 'r1'").fetchone()[:] == (
        "tournament:recent", "tournament")
    fc.calls.clear()
    discover(conn, fc, since="2026-06-10", max_players=0)
    # « juin » est ancien et déjà lu : on ne relit que le tournoi récent.
    assert [c for c in fc.calls if c[0] == "tournament"] == [("tournament", "recent")]


def test_discover_joueurs_par_lots_de_10_et_pas_deux_fois_de_suite(conn):
    for i in range(23):
        conn.execute("INSERT INTO tracked_players (account_id, name, shard, scrim_count) VALUES (?, ?, 'steam', ?)",
                     (f"account.p{i}", f"p{i}", i))
    fc = FakeClient(players={f"account.p{i}": [f"m{i}", "commun"] for i in range(23)})
    found = discover(conn, fc, tournaments=False, max_players=15)
    calls = [c[1] for c in fc.calls if c[0] == "players"]
    assert [len(c) for c in calls] == [10, 5]
    assert calls[0][0] == "account.p22"  # les plus présents en scrim d'abord
    assert found == {"joueurs": 16}  # 15 parties propres + « commun » une seule fois
    found = discover(conn, fc, tournaments=False, max_players=100)
    assert found == {"joueurs": 8}  # seuls les 8 joueurs pas encore interrogés


def test_collect_trie_extrait_et_alimente_la_boule_de_neige(conn):
    for mid, shard in [("scrim", "steam"), ("public", "steam"), ("duo", "steam"), ("expiree", "steam"),
                       ("panne", "steam"), ("tournoi", "tournament"), ("fpp", "steam")]:
        conn.execute("INSERT INTO matches (match_id, shard, source, status, discovered_at) "
                     "VALUES (?, ?, 'manual', 'pending', '2026-12-13T00:00:00Z')", (mid, shard))
    fc = FakeClient(matches={
        ("steam", "scrim"): match("scrim", players=("a", "b")),
        ("steam", "public"): match("public", mode="squad"),
        ("steam", "duo"): match("duo", mode="esports-duo"),
        ("steam", "expiree"): None,
        ("steam", "panne"): PubgApiError("HTTP 500", 500),
        ("tournament", "tournoi"): match("tournoi", players=("pro1",)),
        ("steam", "fpp"): match("fpp", mode="esports-squad-fpp", players=("a", "c")),
    })
    res = collect(conn, fc, log=lambda *a: None)
    assert res == {"ok": 3, "rejected": 2, "error": 2}
    assert statuses(conn) == {"scrim": "ok", "public": "rejected", "duo": "rejected", "expiree": "error",
                              "panne": "error", "tournoi": "ok", "fpp": "ok"}

    m = conn.execute("SELECT * FROM matches WHERE match_id = 'scrim'").fetchone()
    assert (m["map_name"], m["competition"], m["perspective"], m["zone_profile"], m["num_teams"]) == (
        "Tiger_Main", "scrim", "TPP", "r1921", 14)
    assert conn.execute("SELECT perspective FROM matches WHERE match_id = 'fpp'").fetchone()[0] == "FPP"
    assert conn.execute("SELECT competition FROM matches WHERE match_id = 'tournoi'").fetchone()[0] == "tournoi"
    assert conn.execute("SELECT count(*) FROM zone_phases WHERE match_id = 'scrim'").fetchone()[0] == 8
    # Pas de télémétrie téléchargée pour les parties rejetées.
    assert sorted(c[1] for c in fc.calls if c[0] == "telemetry") == [
        "https://cdn/fpp.json", "https://cdn/scrim.json", "https://cdn/tournoi.json"]
    # Boule de neige : joueurs des scrims seulement, sans les robots ni les pseudos de tournoi.
    players = {r["account_id"]: r["scrim_count"] for r in conn.execute("SELECT * FROM tracked_players")}
    assert players == {"account.a": 2, "account.b": 1, "account.c": 1}


def test_collect_idempotent(conn):
    conn.execute("INSERT INTO matches (match_id, shard, source, status, discovered_at) "
                 "VALUES ('scrim', 'steam', 'manual', 'pending', '2026-12-13T00:00:00Z')")
    fc = FakeClient(matches={("steam", "scrim"): match("scrim")})
    assert collect(conn, fc, log=lambda *a: None) == {"ok": 1}
    fc.calls.clear()
    before = conn.execute("SELECT count(*) FROM zone_phases").fetchone()[0]
    assert collect(conn, fc, log=lambda *a: None) == {}
    assert fc.calls == []
    assert conn.execute("SELECT count(*) FROM zone_phases").fetchone()[0] == before
    assert conn.execute("SELECT scrim_count FROM tracked_players WHERE account_id = 'account.a'").fetchone()[0] == 1


def test_collect_sans_zone_ou_telemetrie_en_erreur(conn):
    conn.execute("INSERT INTO matches (match_id, shard, source, status, discovered_at) "
                 "VALUES ('vide', 'steam', 'manual', 'pending', '2026-12-13T00:00:00Z')")
    fc = FakeClient(matches={("steam", "vide"): match("vide")}, telemetry={"https://cdn/vide.json": []})
    assert collect(conn, fc, log=lambda *a: None) == {"error": 1}
    assert conn.execute("SELECT error FROM matches").fetchone()[0] == "aucune zone dans la télémétrie"


def test_rejets_anciens_purges(conn):
    conn.execute("INSERT INTO matches (match_id, shard, source, status, discovered_at) "
                 "VALUES ('vieux', 'steam', 'manual', 'rejected', '2026-01-01T00:00:00Z')")
    collect(conn, FakeClient(), log=lambda *a: None)
    assert statuses(conn) == {}
