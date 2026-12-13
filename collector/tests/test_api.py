"""Tests du client API, sans aucun appel réseau (httpx.MockTransport)."""

import gzip
import json
import threading
import time

import httpx
import pytest

from pubg_zones.api import PubgApiError, PubgClient, RateLimiter, load_api_key, telemetry_url

CDN = "https://telemetry-cdn.pubg.com/bluehole-pubg/steam/x-telemetry.json"


class FakeTime:
    """Horloge et sommeil simulés : sleep() avance l'horloge."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


def make_client(handler, t: FakeTime | None = None, key: str | None = "cle-test", **kw) -> PubgClient:
    t = t or FakeTime()
    return PubgClient(
        key,
        transport=httpx.MockTransport(handler),
        limiter=RateLimiter(clock=t.clock, sleep=t.sleep),
        sleep=t.sleep,
        wall_clock=t.clock,
        **kw,
    )


def ok(data) -> httpx.Response:
    return httpx.Response(200, json=data)


# --- Limiteur ---------------------------------------------------------------------------


def test_limiteur_10_par_minute():
    t = FakeTime()
    lim = RateLimiter(clock=t.clock, sleep=t.sleep)
    for _ in range(10):
        lim.acquire()
    assert t.sleeps == []
    lim.acquire()  # la 11e attend que la 1re sorte de la fenêtre
    assert t.sleeps == [60.0]


def test_endpoints_limites_et_hors_limite():
    t = FakeTime()
    c = make_client(lambda req: ok({"data": []}), t)
    for _ in range(25):
        c.get_match("abc")  # /matches : hors limite
    assert t.sleeps == []
    for _ in range(11):
        c.get_tournaments()  # limité
    assert t.sleeps == [60.0]


# --- Nouvelles tentatives ---------------------------------------------------------------


def test_429_attend_la_remise_a_zero_puis_reussit():
    t = FakeTime()
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if len(calls) == 1:
            return httpx.Response(429, headers={"X-RateLimit-Reset": str(int(t.now) + 30)})
        return ok({"data": [{"id": "t1"}]})

    c = make_client(handler, t)
    assert c.get_tournaments() == [{"id": "t1"}]
    assert len(calls) == 2
    assert sum(t.sleeps) >= 30  # a attendu la remise à zéro annoncée


def test_429_avec_retry_after():
    t = FakeTime()
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(429, headers={"Retry-After": "7"}) if len(n) == 1 else ok({"data": {}})

    make_client(handler, t).get_match("abc")
    assert t.sleeps == [7.0]


def test_5xx_puis_succes_avec_attente_croissante():
    t = FakeTime()
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(503) if len(n) <= 2 else ok({"data": {"id": "m"}})

    assert make_client(handler, t).get_match("m") == {"data": {"id": "m"}}
    assert t.sleeps == [2.0, 4.0]


def test_5xx_persistant_leve_une_erreur():
    t = FakeTime()
    c = make_client(lambda req: httpx.Response(502), t, max_attempts=3)
    with pytest.raises(PubgApiError) as e:
        c.get_match("m")
    assert e.value.status == 502
    assert t.sleeps == [2.0, 4.0]


def test_erreur_reseau_puis_succes():
    n = []

    def handler(req):
        n.append(1)
        if len(n) == 1:
            raise httpx.ConnectError("coupure")
        return ok({"data": {}})

    assert make_client(handler).get_match("m") == {"data": {}}


def test_4xx_autre_que_404_et_429_sans_nouvelle_tentative():
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(401, text="Unauthorized")

    with pytest.raises(PubgApiError) as e:
        make_client(handler).get_tournaments()
    assert e.value.status == 401 and len(n) == 1


def test_404_renvoie_none():
    c = make_client(lambda req: httpx.Response(404))
    assert c.get_match("expiree") is None
    assert c.get_telemetry(CDN) is None
    assert c.get_players(["inconnu"]) == []


# --- En-têtes, gzip, endpoints ----------------------------------------------------------


def test_cle_envoyee_a_l_api_mais_jamais_au_cdn():
    seen = {}

    def handler(req):
        seen[req.url.host] = req.headers
        return ok([] if "cdn" in req.url.host else {"data": []})

    c = make_client(handler)
    c.get_tournaments()
    c.get_telemetry(CDN)
    assert seen["api.pubg.com"]["Authorization"] == "Bearer cle-test"
    assert seen["api.pubg.com"]["Accept"] == "application/vnd.api+json"
    assert "Authorization" not in seen["telemetry-cdn.pubg.com"]
    assert "gzip" in seen["telemetry-cdn.pubg.com"]["Accept-Encoding"]


def test_sans_cle_pas_d_en_tete_authorization():
    seen = []
    make_client(lambda req: seen.append(req.headers) or ok({}), key=None).get_match("m")
    assert "Authorization" not in seen[0]


def test_telemetrie_gzip_decompressee():
    events = [{"_T": "LogMatchStart", "mapName": "Tiger_Main"}]
    body = gzip.compress(json.dumps(events).encode())
    c = make_client(lambda req: httpx.Response(200, content=body, headers={"Content-Encoding": "gzip"}))
    assert c.get_telemetry(CDN) == events


def test_players_filtre_et_limite_de_10():
    seen = []

    def handler(req):
        seen.append(req.url)
        return ok({"data": [{"type": "player", "attributes": {"name": "a"}}]})

    c = make_client(handler)
    assert len(c.get_players(["a", "b"])) == 1
    assert seen[0].path == "/shards/steam/players"
    assert seen[0].params["filter[playerNames]"] == "a,b"
    with pytest.raises(ValueError):
        c.get_players([str(i) for i in range(11)])


def test_tournoi_et_partie_de_tournoi():
    seen = []
    make_client(lambda req: seen.append(req.url.path) or ok({"data": {}})).get_tournament("as-pgc26gf")
    make_client(lambda req: seen.append(req.url.path) or ok({"data": {}})).get_match("m1", shard="tournament")
    assert seen == ["/tournaments/as-pgc26gf", "/shards/tournament/matches/m1"]


def test_telemetry_url():
    match = {"included": [
        {"type": "participant", "attributes": {}},
        {"type": "asset", "attributes": {"name": "telemetry", "URL": CDN}},
    ]}
    assert telemetry_url(match) == CDN
    assert telemetry_url({"included": []}) is None


# --- Téléchargements en parallèle -------------------------------------------------------


def test_au_plus_4_telechargements_en_parallele():
    lock = threading.Lock()
    current = peak = 0

    def handler(req):
        nonlocal current, peak
        with lock:
            current += 1
            peak = max(peak, current)
        time.sleep(0.02)
        with lock:
            current -= 1
        if req.url.path.endswith("bad.json"):
            return httpx.Response(400, text="mauvaise requête")
        return ok([{"url": str(req.url)}])

    urls = [f"https://telemetry-cdn.pubg.com/{i}.json" for i in range(12)] + [
        "https://telemetry-cdn.pubg.com/bad.json"
    ]
    c = PubgClient(transport=httpx.MockTransport(handler))
    results = list(c.get_telemetries(urls))
    assert peak == 4
    assert [u for u, _ in results] == urls  # ordre conservé
    assert isinstance(results[-1][1], PubgApiError)  # une erreur n'interrompt pas les autres
    assert results[0][1] == [{"url": urls[0]}]


# --- Clé API ----------------------------------------------------------------------------


def test_load_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("PUBG_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("# commentaire\nPUBG_API_KEY= abc123 \n")
    assert load_api_key(env) == "abc123"
    assert load_api_key(tmp_path / "absent") is None
    monkeypatch.setenv("PUBG_API_KEY", "depuis-env")
    assert load_api_key(env) == "depuis-env"
