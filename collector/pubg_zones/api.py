"""Client de l'API officielle PUBG. Voir docs/SPEC.md, « Source de données ».

- Endpoints limités (/players, /tournaments, /seasons, /leaderboards…) : 10 requêtes par minute
  par défaut, sur une fenêtre glissante partagée entre tous les threads.
- /matches et la télémétrie : hors limite ; au plus 4 téléchargements de télémétrie en parallèle.
- Nouvelles tentatives sur 429 (en attendant la remise à zéro annoncée), 5xx et erreurs réseau.
- La télémétrie est demandée en gzip.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

API_BASE = "https://api.pubg.com"
JSON_API = "application/vnd.api+json"
MAX_PLAYERS_PER_CALL = 10
TELEMETRY_PARALLEL = 4


class PubgApiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def load_api_key(env_file: Path | None = None) -> str | None:
    """PUBG_API_KEY depuis l'environnement, sinon depuis le .env à la racine du dépôt."""
    key = os.environ.get("PUBG_API_KEY", "").strip()
    if key:
        return key
    env_file = env_file or Path(__file__).resolve().parents[2] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "PUBG_API_KEY" and value.strip():
                return value.strip()
    return None


class RateLimiter:
    """Au plus `limit` appels sur toute fenêtre de `period` secondes."""

    def __init__(
        self,
        limit: int = 10,
        period: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.limit, self.period = limit, period
        self._clock, self._sleep = clock, sleep
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            while True:
                now = self._clock()
                while self._calls and now - self._calls[0] >= self.period:
                    self._calls.popleft()
                if len(self._calls) < self.limit:
                    self._calls.append(now)
                    return
                self._sleep(self.period - (now - self._calls[0]))

    def pause_until(self, wall_seconds: float) -> None:
        """Après un 429 : considère la fenêtre pleine pendant `wall_seconds`."""
        with self._lock:
            now = self._clock()
            self._calls = deque([now - self.period + wall_seconds] * self.limit)


def _is_limited(path: str) -> bool:
    # /shards/{shard}/matches/{id} est hors limite ; tout le reste de api.pubg.com est limité.
    return "/matches/" not in path


class PubgClient:
    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
        wall_clock: Callable[[], float] = time.time,
        max_attempts: int = 5,
        backoff: float = 2.0,
        timeout: float = 120.0,
    ):
        headers = {"Accept": JSON_API}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._api = httpx.Client(base_url=API_BASE, headers=headers, transport=transport, timeout=timeout)
        # Le CDN de télémétrie ne reçoit jamais la clé.
        self._cdn = httpx.Client(headers={"Accept-Encoding": "gzip"}, transport=transport, timeout=timeout)
        self.limiter = limiter or RateLimiter(sleep=sleep)
        self._sleep, self._wall_clock = sleep, wall_clock
        self.max_attempts, self.backoff = max_attempts, backoff

    def close(self) -> None:
        self._api.close()
        self._cdn.close()

    def __enter__(self) -> PubgClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- Requêtes de base -------------------------------------------------------------

    def _request(self, client: httpx.Client, url: str, params: dict | None, limited: bool) -> httpx.Response | None:
        """Renvoie la réponse 200, None sur 404, lève PubgApiError sinon."""
        for attempt in range(1, self.max_attempts + 1):
            if limited:
                self.limiter.acquire()
            try:
                r = client.get(url, params=params)
            except httpx.TransportError as e:
                if attempt == self.max_attempts:
                    raise PubgApiError(f"{url} : erreur réseau ({e})") from e
                self._sleep(self.backoff * 2 ** (attempt - 1))
                continue
            if r.status_code == 200:
                return r
            if r.status_code == 404:
                return None
            if r.status_code == 429 and attempt < self.max_attempts:
                wait = self._retry_after(r)
                if limited:
                    self.limiter.pause_until(wait)
                else:
                    self._sleep(wait)
                continue
            if r.status_code >= 500 and attempt < self.max_attempts:
                self._sleep(self.backoff * 2 ** (attempt - 1))
                continue
            raise PubgApiError(f"{url} : HTTP {r.status_code} {r.text[:200]}", r.status_code)
        raise AssertionError("inaccessible")

    def _retry_after(self, r: httpx.Response) -> float:
        if "Retry-After" in r.headers:
            try:
                return max(1.0, float(r.headers["Retry-After"]))
            except ValueError:
                pass
        reset = r.headers.get("X-RateLimit-Reset")
        if reset:
            try:
                return max(1.0, float(reset) - self._wall_clock() + 1)
            except ValueError:
                pass
        return 60.0

    def get_json(self, path: str, params: dict | None = None) -> dict | None:
        r = self._request(self._api, path, params, limited=_is_limited(path))
        return None if r is None else r.json()

    # --- Endpoints --------------------------------------------------------------------

    def get_match(self, match_id: str, shard: str = "steam") -> dict | None:
        """La partie (JSON:API), ou None si elle n'est plus disponible."""
        return self.get_json(f"/shards/{shard}/matches/{match_id}")

    def get_players(self, names: list[str], shard: str = "steam") -> list[dict]:
        """Les joueurs trouvés parmi `names` (10 au plus). Un lot sans aucun joueur connu renvoie []."""
        if len(names) > MAX_PLAYERS_PER_CALL:
            raise ValueError(f"au plus {MAX_PLAYERS_PER_CALL} noms par appel")
        d = self.get_json(f"/shards/{shard}/players", {"filter[playerNames]": ",".join(names)})
        return [] if d is None else d["data"]

    def get_players_by_ids(self, account_ids: list[str], shard: str = "steam") -> list[dict]:
        """Comme get_players, par identifiant de compte (stable, contrairement au pseudo)."""
        if len(account_ids) > MAX_PLAYERS_PER_CALL:
            raise ValueError(f"au plus {MAX_PLAYERS_PER_CALL} identifiants par appel")
        d = self.get_json(f"/shards/{shard}/players", {"filter[playerIds]": ",".join(account_ids)})
        return [] if d is None else d["data"]

    def get_tournaments(self) -> list[dict]:
        d = self.get_json("/tournaments")
        return [] if d is None else d["data"]

    def get_tournament(self, tournament_id: str) -> dict | None:
        return self.get_json(f"/tournaments/{tournament_id}")

    def get_telemetry(self, url: str) -> list[dict] | None:
        r = self._request(self._cdn, url, None, limited=False)
        return None if r is None else r.json()

    def get_telemetries(self, urls: Iterable[str]) -> Iterator[tuple[str, list[dict] | None | PubgApiError]]:
        """Télécharge en parallèle (4 au plus) ; renvoie (url, événements | None | erreur) dans l'ordre."""
        def one(url: str):
            try:
                return url, self.get_telemetry(url)
            except PubgApiError as e:
                return url, e

        with ThreadPoolExecutor(max_workers=TELEMETRY_PARALLEL) as pool:
            yield from pool.map(one, urls)


def telemetry_url(match: dict) -> str | None:
    """L'URL du fichier de télémétrie, dans la partie `included` d'une réponse /matches."""
    for item in match.get("included", []):
        if item.get("type") == "asset" and item.get("attributes", {}).get("name") == "telemetry":
            return item["attributes"]["URL"]
    return None
