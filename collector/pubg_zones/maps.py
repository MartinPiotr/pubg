"""Cartes : nom affiché, taille, image, date de la dernière refonte du terrain.

Noms : pubg/api-assets, dictionaries/telemetry/mapName.json.
Tailles : documentation de l'API ; pour les cartes de compétition, confirmées par les données
(aucune coordonnée de zone au-delà de 816 000 cm sur 2 500 parties).
Refontes : docs/SPEC.md, « Cartes et réglages comparables ».
"""

ASSETS = "https://raw.githubusercontent.com/pubg/api-assets/master/Assets/Maps"

MAPS: dict[str, dict] = {
    "Baltic_Main": {"name": "Erangel", "size_cm": 816_000, "image": "Erangel_Main", "since": "2023-10-11"},
    "Desert_Main": {"name": "Miramar", "size_cm": 816_000, "image": "Miramar_Main", "since": None},
    "Tiger_Main": {"name": "Taego", "size_cm": 816_000, "image": "Taego_Main", "since": None},
    "Neon_Main": {"name": "Rondo", "size_cm": 816_000, "image": "Rondo_Main", "since": "2025-11-05"},
    "DihorOtok_Main": {"name": "Vikendi", "size_cm": 816_000, "image": "Vikendi_Main", "since": None},
    "Kiki_Main": {"name": "Deston", "size_cm": 816_000, "image": "Deston_Main", "since": None},
    "Savage_Main": {"name": "Sanhok", "size_cm": 408_000, "image": "Sanhok_Main", "since": None},
    "Chimera_Main": {"name": "Paramo", "size_cm": 306_000, "image": "Paramo_Main", "since": None},
    "Summerland_Main": {"name": "Karakin", "size_cm": 204_000, "image": "Karakin_Main", "since": None},
}


def image_url(map_name: str, high_res: bool = False, text: bool = True) -> str:
    m = MAPS[map_name]["image"]
    return f"{ASSETS}/{m}{'' if text else '_No_Text'}_{'High' if high_res else 'Low'}_Res.png"
