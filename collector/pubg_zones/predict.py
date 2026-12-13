"""Prévision des zones et mesure de sa qualité. Voir docs/SPEC.md, « Méthodes d'analyse ».

Le site refait la même prévision en JavaScript : toute modification ici doit y être reportée.

Règle du jeu : la zone n+1 est tirée à l'intérieur de la zone n (le nouveau cercle y tient entièrement).
On raisonne donc en décalage normalisé : d = (c[n+1] - c[n]) / (r[n] - r[n+1]), toujours dans le disque unité.

Règles mesurées sur les parties depuis juin 2026 (docs/SPEC.md, « Règles de placement de la zone ») :
- le centre d'une zone n'est jamais dans l'eau (masque d'eau de la carte, voir masks.py) ;
- phase 8 : le centre se décale d'au plus 45 % de la place disponible (recentrage de fin de partie) ;
- phase 9 : même centre que la phase 8 (la zone rétrécit sur place) ;
- phases 2 à 7 : décalage à peu près uniforme dans toute la place disponible.

Trois niveaux de prévision, chacun mesuré contre le précédent :
- hasard naïf : chaque zone tirée uniformément dans la place disponible ;
- règles du jeu : le hasard, avec les règles ci-dessus ;
- tendances (voisins) : ce qui suit, appliqué en plus des règles.

Prévision par tendances de la phase `target` à partir des phases 1..m connues (centres et rayons) :
1. voisins : les k parties dont les centres des phases 1..m sont les plus proches
   (distance = racine de la moyenne des carrés des écarts, coordonnées 0-1) ;
2. transfert : on applique les décalages normalisés de chaque voisin, phase après phase,
   au vrai cercle de la phase m de la partie, avec ses rayons ; on obtient k centres possibles ;
3. densité : noyau gaussien sur ces k centres, grille GRID × GRID ;
   largeur h = max(H_MIN, sigma × k^(-1/6)) (règle de Silverman en 2D).

Qualité, sur les parties de test (les 20 % les plus récentes de la carte, prévues à partir des autres) :
- gain : combien de fois plus de probabilité un niveau met sur le vrai centre que le niveau précédent
  (moyenne géométrique du rapport ; 1 = pas mieux) ;
- distance entre le point le plus probable et le vrai centre, en mètres ;
- taux de réussite : le vrai centre tombe dans la région « 50 % les plus probables » ; surface de cette région.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .masks import in_water

K = 150
CENTER_SPREAD = {8: 0.45, 9: 0.0}  # décalage maximal, en part de la place disponible (1 si absent)
GRID = 256
H_MIN = 0.004  # environ 33 m sur une carte de 8 km
NULL_SAMPLES = 1000
TEST_FRACTION = 0.2
MAX_KNOWN = 5


@dataclass
class Match:
    date: str
    phases: np.ndarray  # (n, 3) : x, y, r en coordonnées 0-1


def nearest(train: list[Match], known: np.ndarray, target: int, k: int = K) -> list[Match]:
    """Les k parties de `train` qui ont la phase `target` et dont le début ressemble le plus à `known`."""
    m = len(known)
    pool = [t for t in train if len(t.phases) >= target]
    if not pool:
        return []
    starts = np.stack([t.phases[:m, :2] for t in pool])  # (N, m, 2)
    d = np.sqrt(((starts - known[None, :, :2]) ** 2).sum(axis=2).mean(axis=1))
    return [pool[i] for i in np.argsort(d, kind="stable")[:k]]


def offsets(m: Match, known: int, target: int) -> np.ndarray:
    """Décalages normalisés de la partie m, de la phase `known` à la phase `target` : (target - known, 2)."""
    prev, nxt = m.phases[known - 1 : target - 1], m.phases[known:target]
    room = (prev[:, 2] - nxt[:, 2])[:, None]
    return np.divide(nxt[:, :2] - prev[:, :2], room, out=np.zeros((len(nxt), 2)), where=room > 0)


def transfer(neighbors: list[Match], phases: np.ndarray, known: int, target: int) -> np.ndarray:
    """Centres possibles de la phase `target` : décalages des voisins appliqués au vrai cercle `known`."""
    rooms = (phases[known - 1 : target - 1, 2] - phases[known:target, 2])[:, None]  # (steps, 1)
    moves = np.stack([offsets(m, known, target) for m in neighbors]) * rooms[None]  # (k, steps, 2)
    return phases[known - 1, :2][None] + moves.sum(axis=1)


def predict(train: list[Match], phases: np.ndarray, known: int, target: int, k: int = K,
            mask: np.ndarray | None = None) -> np.ndarray | None:
    """Centres possibles d'après les tendances (voisins), hors de l'eau ; None si trop peu de voisins."""
    nb = nearest(train, phases[:known], target, k)
    if len(nb) < min(k, 30):
        return None
    pts = transfer(nb, phases, known, target)
    pts = pts[~in_water(mask, pts)]
    return pts if len(pts) >= 10 else None


def density(points: np.ndarray, grid: int = GRID) -> np.ndarray:
    """Densité normalisée (somme 1) sur une grille grid × grid ; indice [y, x]."""
    n = len(points)
    sigma = np.sqrt((points[:, 0].var() + points[:, 1].var()) / 2) if n > 1 else 0.0
    h = max(H_MIN, sigma * n ** (-1 / 6))
    centers = (np.arange(grid) + 0.5) / grid
    ex = np.exp(-((centers[None, :] - points[:, 0:1]) ** 2) / (2 * h * h))  # (n, grid)
    ey = np.exp(-((centers[None, :] - points[:, 1:2]) ** 2) / (2 * h * h))
    g = ey.T @ ex  # (grid y, grid x)
    total = g.sum()
    return g / total if total > 0 else np.full((grid, grid), 1 / grid**2)


def _cell(g: np.ndarray, p: tuple[float, float]) -> tuple[int, int]:
    n = g.shape[0]
    return min(max(int(p[1] * n), 0), n - 1), min(max(int(p[0] * n), 0), n - 1)


def score(g: np.ndarray, truth: tuple[float, float], size_m: float) -> tuple[float, bool, float, float]:
    """(distance du point le plus probable au vrai centre en m, vrai centre dans la région 50 %,
    surface de la région 50 % en km², probabilité de la case du vrai centre)."""
    grid = g.shape[0]
    iy, ix = np.unravel_index(np.argmax(g), g.shape)
    dist = float(np.hypot((ix + 0.5) / grid - truth[0], (iy + 0.5) / grid - truth[1]) * size_m)
    flat = np.sort(g.ravel())[::-1]
    cells = int(np.searchsorted(np.cumsum(flat), 0.5) + 1)
    p = float(g[_cell(g, truth)])
    return dist, p >= flat[cells - 1], cells / grid**2 * (size_m / 1000) ** 2, max(p, 1e-12)


def null_points(phases: np.ndarray, known: int, target: int, rng: np.random.Generator, n: int = NULL_SAMPLES) -> np.ndarray:
    """Centres de la phase `target` tirés au hasard, en partant de la phase `known` réelle et des vrais rayons."""
    c = np.repeat(phases[known - 1 : known, :2], n, axis=0)
    for j in range(known, target):
        room = max(phases[j - 1, 2] - phases[j, 2], 0.0)
        a = rng.uniform(0, 2 * np.pi, n)
        rad = room * np.sqrt(rng.uniform(0, 1, n))
        c = c + np.stack([np.cos(a) * rad, np.sin(a) * rad], axis=1)
    return c


def rules_points(phases: np.ndarray, known: int, target: int, rng: np.random.Generator,
                 mask: np.ndarray | None = None, n: int = NULL_SAMPLES) -> np.ndarray:
    """Centres de la phase `target` tirés selon les règles du jeu, à partir de la phase `known` réelle."""
    c = np.repeat(phases[known - 1 : known, :2], n, axis=0)
    for j in range(known, target):
        room = max(phases[j - 1, 2] - phases[j, 2], 0.0) * CENTER_SPREAD.get(j + 1, 1.0)
        if room == 0:
            continue
        new, todo = c.copy(), np.ones(n, bool)
        for _ in range(60):  # tirages rejetés tant que le centre tombe dans l'eau
            idx = np.flatnonzero(todo)
            if not len(idx):
                break
            a = rng.uniform(0, 2 * np.pi, len(idx))
            rad = room * np.sqrt(rng.uniform(0, 1, len(idx)))
            cand = c[idx] + np.stack([np.cos(a) * rad, np.sin(a) * rad], axis=1)
            ok = ~in_water(mask, cand)
            new[idx[ok]] = cand[ok]
            todo[idx[ok]] = False
        c = new  # un point sans terre trouvée reste au centre précédent
    return c


def _summary(a: np.ndarray) -> dict:
    return {"dist_m": round(float(np.median(a[:, 0]))), "hit50": round(float(a[:, 1].mean()), 3),
            "area50_km2": round(float(np.median(a[:, 2])), 4)}


def _gain(a: np.ndarray, b: np.ndarray) -> float:
    return round(float(np.exp(np.mean(np.log(a[:, 3]) - np.log(b[:, 3])))), 3)


def evaluate(matches: list[Match], size_cm: float, seed: int = 0, k: int = K,
             mask: np.ndarray | None = None) -> list[dict]:
    """Scores par (phases connues, phase cible) : hasard naïf, règles du jeu, tendances."""
    size_m = size_cm / 100
    ordered = sorted(matches, key=lambda m: m.date)
    cut = int(len(ordered) * (1 - TEST_FRACTION))
    train, test = ordered[:cut], ordered[cut:]
    rng = np.random.default_rng(seed)
    max_phase = max((len(m.phases) for m in matches), default=0)
    out = []
    for known in range(1, max_phase):
        for target in range(known + 1, max_phase + 1):
            rows: dict[str, list] = {"naive": [], "rules": [], "neighbors": []}
            for t in test:
                if len(t.phases) < target:
                    continue
                truth = (float(t.phases[target - 1, 0]), float(t.phases[target - 1, 1]))
                g_rules = density(rules_points(t.phases, known, target, rng, mask))
                pts = predict(train, t.phases, known, target, k, mask) if known <= MAX_KNOWN else None
                rows["naive"].append(score(density(null_points(t.phases, known, target, rng)), truth, size_m))
                rows["rules"].append(score(g_rules, truth, size_m))
                rows["neighbors"].append(score(density(pts) if pts is not None else g_rules, truth, size_m))
            if not rows["naive"]:
                continue
            a = {name: np.array(r) for name, r in rows.items()}
            out.append({"known": known, "target": target, "n_test": len(a["naive"]), "n_train": len(train),
                        "gain_rules": _gain(a["rules"], a["naive"]),
                        "gain_neighbors": _gain(a["neighbors"], a["rules"]),
                        **{name: _summary(v) for name, v in a.items()}})
    return out


# --- Contrôle des règles ------------------------------------------------------------------
# Les règles ci-dessus viennent des données, pas d'une source officielle (sauf le recentrage) :
# un patch peut les changer sans annonce. Ce contrôle le signale.

WATER_ALERT_RATIO = 0.2  # alerte si les centres dans l'eau dépassent 20 % de ce qu'aurait donné le hasard
WATER_ALERT_MIN = 5  # … et au moins 5 centres
OFFSET_TOLERANCE = 0.02  # tolérance sur le décalage maximal de la phase 8
RECENT_DAYS = 14
RECENT_MIN = 30  # parties récentes minimales pour juger la période récente


def check_rules(matches: list[Match], mask: np.ndarray | None = None, size_cm: float = 816_000,
                seed: int = 0) -> list[dict]:
    """Vérifie les règles sur toutes les parties et sur les RECENT_DAYS derniers jours.
    Chaque ligne : règle, période, nombre de parties, constaté, attendu, ok."""
    rng = np.random.default_rng(seed)
    out: list[dict] = []
    if not matches:
        return out
    try:
        cutoff = str(np.datetime64(max(m.date for m in matches)[:10]) - np.timedelta64(RECENT_DAYS, "D"))
        recent = [m for m in matches if m.date >= cutoff]
    except ValueError:  # dates mal formées : pas de période récente
        recent = []
    scopes = [("toutes", matches)] + ([(f"{RECENT_DAYS} derniers jours", recent)] if len(recent) >= RECENT_MIN else [])
    for scope, ms in scopes:
        # 1. Centre jamais dans l'eau (phases 2 et suivantes).
        if mask is not None:
            seen = expected = 0.0
            for m in ms:
                for t in range(2, len(m.phases) + 1):
                    seen += bool(in_water(mask, m.phases[t - 1 : t, :2])[0])
                    expected += in_water(mask, null_points(m.phases, t - 1, t, rng, 50)).mean()
            ok = seen < WATER_ALERT_MIN or seen <= WATER_ALERT_RATIO * expected
            out.append({"rule": "centre hors de l'eau", "scope": scope, "n": len(ms),
                        "seen": int(seen), "expected": f"≤ {WATER_ALERT_RATIO:.0%} de {expected:.0f} (hasard)", "ok": bool(ok)})
        # 2. Phase 8 : décalage normalisé ≤ CENTER_SPREAD[8].
        with8 = [m for m in ms if len(m.phases) >= 8]
        if with8:
            offs = np.array([np.hypot(*offsets(m, 7, 8)[0]) for m in with8])
            limit = CENTER_SPREAD[8] + OFFSET_TOLERANCE
            out.append({"rule": "phase 8 resserrée", "scope": scope, "n": len(with8),
                        "seen": f"max {offs.max():.2f}", "expected": f"≤ {limit:.2f}", "ok": bool(offs.max() <= limit)})
        # 3. Phase 9 : même centre que la phase 8 (à 1 m près).
        with9 = [m for m in ms if len(m.phases) >= 9]
        if with9:
            moved = int(sum(np.hypot(*(m.phases[8, :2] - m.phases[7, :2])) * size_cm / 100 > 1 for m in with9))
            out.append({"rule": "phase 9 immobile", "scope": scope, "n": len(with9),
                        "seen": f"{moved} déplacées", "expected": "0", "ok": bool(moved == 0)})
        # 4. Rayons fixes par phase (au mètre près).
        radii: dict[int, set] = {}
        for m in ms:
            for i, r in enumerate(m.phases[:, 2]):
                radii.setdefault(i + 1, set()).add(round(r * size_cm / 100))
        varying = [p for p, rs in sorted(radii.items()) if len(rs) > 1]
        out.append({"rule": "rayons fixes", "scope": scope, "n": len(ms),
                    "seen": "variables aux phases " + ", ".join(map(str, varying)) if varying else "fixes",
                    "expected": "fixes", "ok": not varying})
    return out
