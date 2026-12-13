# Zones PUBG

Analyse de l'évolution de la zone PUBG selon la position de la première zone, sur les scrims et les parties pro.
Le cahier des charges complet est dans [docs/SPEC.md](docs/SPEC.md).

## Organisation

| Dossier | Contenu |
| --- | --- |
| `collector/` | Collecteur Python 3.12 : API PUBG, extraction des zones, base SQLite, export JSON |
| `web/` | Site statique Vite + TypeScript, qui lit les JSON exportés |
| `data/` | JSON exportés pour le site |
| `docs/` | Cahier des charges |

## Démarrer

```sh
cp .env.example .env          # puis renseigner PUBG_API_KEY

cd collector
uv sync
uv run pytest

cd ../web
npm install
npm run build                 # ou npm run dev
```

## Fixture de test

`collector/tests/fixtures/b16333ec-a06c-44d9-9c8d-1f3858d826d8.json` est le scrim du 12 décembre 2026 sur Taego
(EU TPP Live Scrims), réduit à ses événements `LogGameStatePeriodic` et `LogMatchStart`
(sans la liste des joueurs). Le test d'extraction doit y retrouver les 8 phases du tableau « Exemple réel » du cahier des charges.

Site non affilié à PUBG / KRAFTON.
