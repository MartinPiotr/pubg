"""Masques d'eau des cartes, tirés des images de pubg/api-assets (sans texte, basse résolution, 819 px).

Mesuré le 13 décembre 2026 sur 2 020 parties : le centre des zones n'est jamais dans la mer ni dans les grands lacs,
alors que le cercle, lui, peut contenir de l'eau (la priorité à la terre a été supprimée en juin 2026).
Le masque est légèrement rétréci (EROSION pixels) pour tolérer l'imprécision des côtes.

Régénérer : python -m pubg_zones masks
"""

from __future__ import annotations

import io
from functools import cache
from pathlib import Path

import httpx
import numpy as np
from PIL import Image

from .maps import MAPS, image_url

MASK_DIR = Path(__file__).parent / "masks"
EROSION = 2  # pixels (environ 20 m)
COMPETITIVE = ("Baltic_Main", "Desert_Main", "Tiger_Main", "Neon_Main")


def water_from_image(rgb: np.ndarray) -> np.ndarray:
    """Eau = teinte bleu-vert, plus bleue que rouge, assez saturée ou très sombre."""
    a = rgb.astype(float) / 255
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx, mn = a.max(-1), a.min(-1)
    c = mx - mn + 1e-9
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    hue = np.where(mx == r, ((g - b) / c) % 6, np.where(mx == g, (b - r) / c + 2, (r - g) / c + 4)) * 60
    return (hue > 160) & (hue < 240) & (b > r + 0.03) & ((sat > 0.22) | (mx < 0.22))


def erode(mask: np.ndarray, steps: int) -> np.ndarray:
    m = mask.copy()
    for _ in range(steps):
        p = np.pad(m, 1, constant_values=True)
        m = m & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return m


def build(map_name: str) -> Path:
    img = Image.open(io.BytesIO(httpx.get(image_url(map_name, text=False), timeout=60).content)).convert("RGB")
    water = erode(water_from_image(np.asarray(img)), EROSION)
    MASK_DIR.mkdir(exist_ok=True)
    path = MASK_DIR / f"{map_name}.png"
    Image.fromarray(water).convert("1").save(path, optimize=True)
    return path


@cache
def water_mask(map_name: str) -> np.ndarray | None:
    """Masque booléen [y, x] (True = eau), ou None si la carte n'en a pas."""
    path = MASK_DIR / f"{map_name}.png"
    return np.asarray(Image.open(path).convert("1"), dtype=bool) if path.exists() else None


def in_water(mask: np.ndarray | None, pts: np.ndarray) -> np.ndarray:
    """Pour des points (n, 2) en coordonnées 0-1 : dans l'eau ou hors de la carte."""
    out = (pts[:, 0] < 0) | (pts[:, 0] > 1) | (pts[:, 1] < 0) | (pts[:, 1] > 1)
    if mask is None:
        return out
    n = mask.shape[0]
    xi = np.clip((pts[:, 0] * n).astype(int), 0, n - 1)
    yi = np.clip((pts[:, 1] * n).astype(int), 0, n - 1)
    return out | mask[yi, xi]


if __name__ == "__main__":
    for m in COMPETITIVE:
        p = build(m)
        print(m, p.stat().st_size, "octets", f"eau {water_mask.__wrapped__(m).mean():.1%}")
