"""Prévision des zones et mesure de sa qualité. Voir docs/SPEC.md, « Méthodes d'analyse ».

Le site refait la même prévision en JavaScript : toute modification ici doit y être reportée.

Règle du jeu : la zone n+1 est tirée à l'intérieur de la zone n (le nouveau cercle y tient entièrement).
On raisonne donc en décalage normalisé : d = (c[n+1] - c[n]) / (r[n] - r[n+1]), toujours dans le disque unité.

Prévision de la phase `target` à partir des phases 1..m connues d'une partie (centres et rayons) :
1. voisins : les k parties dont les centres des phases 1..m sont les plus proches
   (distance = racine de la moyenne des carrés des écarts, coordonnées 0-1) ;
2. transfert : on applique les décalages normalisés de chaque voisin, phase après phase,
   au vrai cercle de la phase m de la partie, avec ses rayons ; on obtient k centres possibles ;
3. densité : noyau gaussien sur ces k centres, grille GRID × GRID ;
   largeur h = max(H_MIN, sigma × k^(-1/6)) (règle de Silverman en 2D).

Qualité, sur les parties de test (les 20 % les plus récentes de la carte, prévues à partir des autres) :
- gain : combien de fois plus de probabilité le modèle met sur le vrai centre que le hasard
  (moyenne géométrique du rapport ; 1 = pas mieux que le hasard) ;
- distance entre le point le plus probable et le vrai centre, en mètres ;
- taux de réussite : le vrai centre tombe dans la région « 50 % les plus probables » ; surface de cette région.
Le hasard (modèle nul) : chaque phase suivante tirée uniformément dans la place disponible,
sans masque terre/eau pour l'instant.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

K = 150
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


def predict(train: list[Match], phases: np.ndarray, known: int, target: int, k: int = K) -> np.ndarray | None:
    nb = nearest(train, phases[:known], target, k)
    return None if len(nb) < min(k, 30) else transfer(nb, phases, known, target)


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


def evaluate(matches: list[Match], size_cm: float, seed: int = 0, k: int = K) -> list[dict]:
    """Scores par (phases connues, phase cible) : modèle et hasard."""
    size_m = size_cm / 100
    ordered = sorted(matches, key=lambda m: m.date)
    cut = int(len(ordered) * (1 - TEST_FRACTION))
    train, test = ordered[:cut], ordered[cut:]
    rng = np.random.default_rng(seed)
    max_phase = max((len(m.phases) for m in matches), default=0)
    out = []
    for known in range(1, MAX_KNOWN + 1):
        for target in range(known + 1, max_phase + 1):
            rows: dict[str, list] = {"model": [], "null": []}
            for t in test:
                if len(t.phases) < target:
                    continue
                pts = predict(train, t.phases, known, target, k)
                if pts is None:
                    continue
                truth = (float(t.phases[target - 1, 0]), float(t.phases[target - 1, 1]))
                rows["model"].append(score(density(pts), truth, size_m))
                rows["null"].append(score(density(null_points(t.phases, known, target, rng)), truth, size_m))
            if not rows["model"]:
                continue
            mo, nu = np.array(rows["model"]), np.array(rows["null"])
            res = {"known": known, "target": target, "n_test": len(mo), "n_train": len(train),
                   "gain": round(float(np.exp(np.mean(np.log(mo[:, 3]) - np.log(nu[:, 3])))), 3)}
            for name, a in (("model", mo), ("null", nu)):
                res[name] = {
                    "dist_m": round(float(np.median(a[:, 0]))),
                    "hit50": round(float(a[:, 1].mean()), 3),
                    "area50_km2": round(float(np.median(a[:, 2])), 3),
                }
            out.append(res)
    return out
