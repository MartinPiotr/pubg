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

## Collecte

```sh
cd collector
uv run python -m pubg_zones discover   # trouve de nouvelles parties (pending)
uv run python -m pubg_zones collect    # extrait les zones des parties pending
uv run python -m pubg_zones stats      # résumé de la base
```

La base est `data/pubg.sqlite` (ou `PUBG_DB`). `discover` lit trois sources :

- `collector/seeds/manual_matches.csv` : parties ajoutées à la main, dont la partie de référence qui amorce la boule de neige ;
- les joueurs des scrims déjà collectés (`--max-players`, 300 par défaut, soit 3 minutes) ;
- les tournois officiels depuis le 10 juin 2026 (`--since`, `--no-tournaments`).

`collect` ne garde que `esports-squad` et `esports-squad-fpp`, extrait les zones puis jette la télémétrie.
Le relancer ne refait rien : une partie déjà traitée n'est jamais relue.

## Fixture de test

`collector/tests/fixtures/b16333ec-a06c-44d9-9c8d-1f3858d826d8.json` est le scrim du 12 décembre 2026 sur Taego
(EU TPP Live Scrims), réduit à ses événements `LogGameStatePeriodic` et `LogMatchStart`
(sans la liste des joueurs). Le test d'extraction doit y retrouver les 8 phases du tableau « Exemple réel » du cahier des charges.

Site non affilié à PUBG / KRAFTON.
