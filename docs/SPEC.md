# Cahier des charges – Analyse des zones PUBG

2026-12-13 · @Martin

## Objectif du projet

Le site prévoit où ira la zone (le cercle blanc) à partir de l'endroit où tombent les premières zones. On clique où tombe la phase 1, et le site montre où les zones suivantes peuvent aller, jusqu'à la zone finale : d'abord d'après les règles du jeu mesurées (voir « Règles de placement de la zone »), puis d'après les parties passées qui ont commencé au même endroit. La prévision s'affine à chaque phase connue. C'est une probabilité, jamais une certitude : le site affiche toujours à quel point elle fait mieux que le hasard.

Ce document sert de cahier des charges pour Claude Code. Il contient tout ce qu'il faut savoir sur les données (vérifié le 13 décembre 2026 sur une vraie partie), l'architecture visée et un plan de développement par étapes.

**Dans le périmètre :**

- collecter automatiquement les scrims et les parties pro PUBG via l'API officielle et en extraire la séquence des zones ;
- stocker cet historique, car PUBG ne garde les parties que 14 jours ;
- un site qui affiche les zones sur la carte, filtre les parties selon la position de la première zone et agrège les phases suivantes.

**Hors périmètre pour la première version :** comptes utilisateurs, analyse des joueurs ou des équipes, rotations, prédiction en direct pendant une partie.

**Parties prises en compte : uniquement les scrims et les parties pro (tournois).** Les parties publiques sont exclues : leurs réglages de zone sont ceux des parties « amateur », et elles fausseraient les tendances. Public visé : joueurs et équipes compétitives.

## Source de données : l'API officielle PUBG

Toutes les données viennent de l'API officielle PUBG ([documentation](https://documentation.pubg.com/en/introduction.html)). Twire n'a pas d'API publique : on n'utilise pas ses endpoints internes.

| Élément | Valeur |
| --- | --- |
| Clé API | Gratuite sur [developer.pubg.com](https://developer.pubg.com) |
| URL de base | `https://api.pubg.com/shards/{platform}/...` |
| Shards utiles | `steam` (PC), `tournament` (tournois officiels), `kakao`, `psn`, `xbox`, `console` |
| En-têtes | `Accept: application/vnd.api+json`, `Authorization: Bearer <clé>` |
| Limite par défaut | 10 requêtes/minute (erreur 429 au-delà, en-têtes `X-RateLimit-*`) |
| `/matches/{id}` | Hors limite, et répond même sans clé (testé) |
| Fichier de télémétrie | Sur `telemetry-cdn.pubg.com`, hors limite, sans clé, en gzip (`Accept-Encoding: gzip`) |
| Rétention | **14 jours** sur `steam` (scrims) : une partie plus ancienne n'est plus disponible. Les parties du shard `tournament` restent disponibles (testé jusqu'à juin 2018) |

**Récupérer la télémétrie d'une partie :**

1. `GET /shards/steam/matches/{matchId}`.
2. Dans `included`, prendre l'objet de type `asset` dont le `name` vaut `telemetry`.
3. Télécharger son `attributes.URL` : un tableau JSON d'événements, environ 26 Mo décompressé pour une partie de 26 minutes.

**Vérifié sur une vraie partie :** le scrim `b16333ec-a06c-44d9-9c8d-1f3858d826d8` (EU TPP Live Scrims, 12 décembre 2026, Taego) répond avec `matchType: custom`, `isCustomMatch: true` et `gameMode: esports-squad`. Les parties custom sont donc accessibles quand on connaît leur identifiant, même si la documentation laisse penser le contraire.

## Les zones dans la télémétrie

La séquence des zones se lit entièrement dans les événements `LogGameStatePeriodic`, émis environ toutes les 10 secondes (157 dans la partie de test). Aucun autre événement n'est nécessaire.

| Champ de `gameState` | Signification |
| --- | --- |
| `poisonGasWarningPosition` (x, y) + `poisonGasWarningRadius` | **Prochaine zone blanche**, dès qu'elle est annoncée. C'est la donnée clé. Vaut 0 avant la première annonce. |
| `safetyZonePosition` + `safetyZoneRadius` | Zone bleue actuelle, celle qui fait des dégâts. Au début : centre de la carte, rayon couvrant toute la carte. |
| `elapsedTime` | Secondes depuis le début de la partie |
| `numAliveTeams`, `numAlivePlayers` | Équipes et joueurs encore en vie |
| `redZone*`, `blackZone*` | Zones rouges et noires, à ignorer pour ce projet |

`LogPhaseChange` donne le numéro de phase et l'heure, mais pas de position : il ne sert qu'à vérifier. `LogMatchStart.mapName` donne la carte.

**Algorithme d'extraction :**

1. Trier les `LogGameStatePeriodic` par `_D` (horodatage).
2. Suivre le triplet (x, y, rayon) de `poisonGasWarning*`.
3. Chaque fois que le rayon est supérieur à 0 et que le triplet change (tolérance d'environ 1 m), enregistrer une nouvelle phase : numéro, centre, rayon, `elapsedTime` de l'annonce et `numAliveTeams`.
4. Contrôle : une fois le rétrécissement terminé, la zone bleue doit coïncider avec la zone blanche de la phase précédente.

Comme les événements arrivent toutes les 10 s environ, l'heure d'annonce est précise à ± 10 s près.

**Coordonnées :** en centimètres, origine en haut à gauche de la carte, x vers la droite, y vers le bas. On les divise par la taille de la carte pour obtenir des valeurs entre 0 et 1. Taego, Erangel, Miramar, Vikendi, Rondo et Deston font 816 000 cm (8,16 km) de côté. Sanhok fait 408 000, Paramo 306 000 et Karakin 204 000. Ces tailles sont à confirmer avec le dépôt [pubg/api-assets](https://github.com/pubg/api-assets), qui fournit aussi les images des cartes et la correspondance entre `mapName` et nom affiché (`Tiger_Main` = Taego, `Baltic_Main` = Erangel, etc.).

**Exemple réel** (scrim du 12 décembre 2026 sur Taego, 14 équipes) :

| Phase | Annonce (s) | Centre x (m) | Centre y (m) | Rayon (m) | Équipes en vie |
| --- | --- | --- | --- | --- | --- |
| 1 | 99 | 1 818 | 5 203 | 1 921 | 14 |
| 2 | 514 | 2 172 | 4 741 | 1 056 | 14 |
| 3 | 691 | 2 219 | 4 978 | 634 | 14 |
| 4 | 868 | 2 227 | 4 864 | 380 | 12 |
| 5 | 1 046 | 2 331 | 4 898 | 247 | 12 |
| 6 | 1 223 | 2 278 | 4 874 | 161 | 7 |
| 7 | 1 400 | 2 271 | 4 915 | 104 | 6 |
| 8 | 1 549 | 2 270 | 4 916 | 68 | 2 |

## Trouver les identifiants de parties

Le vrai goulot d'étranglement n'est pas de lire une partie, mais de connaître son identifiant. Il n'existe pas d'endpoint qui liste toutes les parties. Le collecteur doit donc combiner plusieurs sources, chacune repérée par un champ `source` en base.

| Source | Ce qu'elle donne | Limite | Résultat (testé le 13 décembre 2026) |
| --- | --- | --- | --- |
| `GET /tournaments` (sans shard), puis `GET /tournaments/{id}` ; chaque partie se lit sur le shard `tournament` | Les parties des tournois officiels | 10 req/min | 1 233 tournois depuis 2018. Parties et télémétrie disponibles, y compris en 2018. `/shards/tournament/tournaments` répond 404 |
| `GET /shards/steam/players?filter[playerNames]=a,b,…` (10 noms maximum par appel) | Les parties des 14 derniers jours de chaque joueur, scrims compris | 10 req/min | Fonctionne : le scrim de référence figure chez les 10 joueurs testés |
| Saisie manuelle (formulaire ou fichier CSV d'identifiants) | Les scrims fournis par des organisateurs | Aucune | Toujours possible |

**Scrims : la boule de neige.** On part des scrims connus. Leurs participants se lisent dans `/matches` (hors limite). On demande à `/players` les parties de ces joueurs, on garde les nouveaux scrims, et on recommence avec leurs participants. Les joueurs trouvés remplissent `tracked_players`, en priorité ceux qui apparaissent dans le plus de scrims récents. Test du 13 décembre 2026 : 94 scrims connus donnent 628 joueurs ; 100 de ces joueurs suffisent pour trouver 346 nouveaux scrims, en 3 minutes. Total : 440 scrims sur 14 jours.

**Sources écartées :**

- **Classements** (`/shards/pc-eu/leaderboards/{saison}/squad`, 500 joueurs par région) : ce sont des joueurs de parties classées. Les 20 premiers EU ont joué 1 673 parties, dont 1 scrim.
- **Pseudos de tournoi** (par exemple `4AM_WINDah`) : ce sont des comptes propres aux tournois. Sur `steam`, ces noms ne mènent à aucun scrim (0 sur 731 parties).
- **`/samples`** : il ne renvoie que des parties publiques.

**Filtre obligatoire à l'ingestion :** ne garder que les parties dont `gameMode` vaut `esports-squad` ou `esports-squad-fpp`. Toute autre partie passe en statut `rejected` et n'est jamais exportée : publique, classée, custom « fun » (`tdm`, `normal-solo-fpp`), mais aussi `esports-duo` et `esports-solo`, qui existent en scrim comme en tournoi. Validé sur 440 scrims et 149 parties de tournoi.

On enregistre aussi le type de partie (scrim ou tournoi) et la perspective (TPP ou FPP). Elles ne sont jamais mélangées par défaut dans les analyses.

## Cartes et réglages comparables

Par défaut, on n'analyse que les parties jouées avec les réglages de zone actuels, sur une carte dans son état actuel. Mesuré le 13 décembre 2026 sur 149 parties de tournoi réparties de 2021 à 2026, puis sur 27 tournois autour du changement.

**Profil de zone.** Les réglages de zone en compétition ont changé entre le 7 et le 10 juin 2026, sur toutes les cartes en même temps. Le dernier tournoi avec les anciens réglages est as-pgs6gf (7 juin), le premier avec les nouveaux cn-cnpni26 (10 juin). Tous les tournois suivants, PNC 2026 compris, et tous les scrims de décembre 2026 utilisent les nouveaux.

| Profil | Période | Rayon phase 1 | Rayons phases 2 à 5 | Annonce phase 2 |
| --- | --- | --- | --- | --- |
| `r1921` (actuel) | Depuis le 10 juin 2026 | 1 921 m | 1 056, 634, 380, 247 m | ≈ 515 s |
| `r2037` | Jusqu'au 7 juin 2026 | 2 037 m | 1 120, 672, 403, 262 m | ≈ 600 s |
| `r2029` | Erangel seulement, jusqu'à mars 2025 environ | 2 029 m | 1 116, 670, 402, 261 m | ≈ 600 s |

Le collecteur ne se fie pas à la date. Il calcule le profil de chaque partie à partir du rayon de sa phase 1, arrondi au mètre, et l'enregistre dans `zone_profile`. L'export ne garde par défaut que le profil actuel. Les autres profils restent en base : une analyse normalisée (le décalage d, voir « Méthodes d'analyse ») pourra montrer plus tard s'ils sont comparables.

**Cartes.** Depuis 2024, les tournois échantillonnés se jouent sur Erangel, Miramar, Taego et Rondo, plus Vikendi jusqu'en février 2025. Les 440 scrims de décembre 2026 sont sur ces quatre cartes, sauf 2 sur Vikendi. Dernières refontes du terrain :

| Carte | `mapName` | Dernière refonte du terrain | Coupure |
| --- | --- | --- | --- |
| Erangel | `Baltic_Main` | [Update 26.1](https://pubg.com/en/news/6717), 11 octobre 2023 : centre refait (Stalber, Ruins, Mylta, Georgopol, Boatyard) | 11 octobre 2023. Avant 2020, la carte s'appelait `Erangel_Main` |
| Miramar | `Desert_Main` | [Update 12.1](https://press.krafton.com/PUBG-UPDATE-121-BRINGS-MIRAMAR-REMASTERED-AND-EL-SOLITARIO-THEMED-ITEM), juin 2021 : refonte surtout visuelle | Aucune dans la période utile |
| Taego | `Tiger_Main` | [Update 35.2](https://pubg.com/news/8616), 14 mai 2025 : terrain destructible et zone rouge, sans changement de relief | Aucune |
| Rondo | `Neon_Main` | [Update 38.2](https://pubg.com/en/news/9356), 5 novembre 2025 : relief abaissé à Lo Hua Xing, île ajoutée au lac, nouveau pont, reliefs lissés | 5 novembre 2025 |

Toutes ces refontes sont antérieures au 10 juin 2026. En pratique, la seule coupure qui compte aujourd'hui est donc le profil de zone : les tournois depuis le 10 juin 2026 et les scrims. Il faudra surveiller les prochaines notes de patch : une nouvelle refonte ou un nouveau profil crée une nouvelle coupure.

## Règles de placement de la zone

La zone suit des règles fixes, mesurées le 13 décembre 2026 sur les 2 020 parties comparables (depuis le 10 juin 2026) et recoupées avec les sources officielles.

| Règle | Mesure | Source officielle |
| --- | --- | --- |
| Le centre d'une zone n'est jamais dans l'eau | 0 à 0,2 % des centres sur l'eau, contre 3 à 15 % au hasard en phase 2 | Aucune. La priorité à la terre (« Land Ratio », phases 4 et 8) a été supprimée en juin 2026 ([PNC 2026](https://pubgesports.com/en/news/10175), [Update 42.1](https://pubg.com/news/10179)) : depuis, le cercle contient autant d'eau qu'au hasard, mais son centre reste sur terre |
| Phases 2 à 7 : centre tiré à peu près uniformément dans la place disponible | Décalage normalisé moyen 0,61 à 0,65 (uniforme : 0,67) | Aucune description publiée |
| Phase 8 : centre décalé d'au plus 45 % de la place disponible | Maximum 0,44 dans toutes les parties | Recentrage des dernières zones conservé mais affaibli ([Dev Letter, 16 juin 2026](https://pubg.com/news/10280)) |
| Phase 9 : même centre que la phase 8, la zone se referme en un point | 100 % des parties | Idem |
| Rayons fixes : 1 921, 1 056, 634, 380, 247, 161, 104 et 68 m, puis 0 | Identiques dans toutes les parties | Zones réduites pour la PNC 2026 et en Ranked/Esports, sans chiffres publiés |

Avant juin 2026, le [règlement esport SUPER v6.0.0](https://wstatic-prod.pubgesports.com/web/live/static/download/UPDATED-SUPERv6.0.0.pdf) (février 2026) donnait les réglages par phase, dont le Land Ratio. Aucune version plus récente n'est publiée. Le masque d'eau de chaque carte est tiré de son image dans pubg/api-assets (`collector/pubg_zones/masks/`).

**Contrôle quotidien.** Ces règles viennent des données, et un patch peut les changer sans annonce. La commande `python -m pubg_zones check` les vérifie sur toutes les parties et sur les 14 derniers jours. Une alerte se déclenche si les centres dans l'eau dépassent 20 % de ce qu'aurait donné le hasard, si la phase 8 dépasse 47 % de la place disponible, si la phase 9 bouge ou si un rayon change. Elle tourne à la fin de chaque collecte quotidienne : en cas d'alerte, le passage échoue et GitHub envoie un e-mail. Le résultat figure aussi dans `evaluate` et dans l'export (`rules_check`).

**Ce que ça change pour la prévision.** On mesure trois niveaux, chacun contre le précédent : le hasard naïf, les règles du jeu, puis les tendances des parties qui ont commencé au même endroit. Résultats sur les 4 cartes de compétition (prévision de la zone finale, 20 % des parties les plus récentes en test) :

| Phases connues | Règles / hasard | Tendances / règles | Zone finale dans la région 50 % des règles |
| --- | --- | --- | --- |
| 1 | ×1,02 à ×1,14 | ×0,89 à ×0,96 | 46 à 63 % |
| 3 | ×1,01 à ×1,11 | ×0,95 à ×1,10 | 54 à 67 % |
| 5 | ×1,13 à ×1,17 | ×0,96 à ×1,06 | 55 à 71 % |
| 6 | ×1,43 à ×1,50 | ×1,00 | 76 à 80 % |
| 7 | ×2,3 | ×1,00 | 100 % |
| 8 | ×2,3 (zone finale connue exactement) | – | 100 % |

Les gains des phases 7 et 8 sont limités par la finesse de la grille de calcul (32 m). Pour l'instant, la position de départ n'apporte rien de mesurable au-delà des règles. Le site affiche donc la prévision des règles du jeu, et les tendances seulement quand leur score montre qu'elles font mieux. Le score est recalculé à chaque export, à mesure que les données s'accumulent.

## Architecture



Chaque jour, le collecteur trouve de nouveaux identifiants, extrait les zones de chaque partie et les ajoute à SQLite. Il exporte ensuite le JSON que le site lit directement, sans serveur.

## Modèle de données

On ne conserve que les zones et les métadonnées, jamais la télémétrie brute (environ 26 Mo par partie). Une partie pèse ainsi moins de 1 Ko en base. La base de référence est SQLite, et le site lit des fichiers JSON statiques qu'on en exporte.

```sql
CREATE TABLE IF NOT EXISTS matches (
  match_id      TEXT PRIMARY KEY,   -- UUID PUBG
  shard         TEXT NOT NULL,      -- steam | tournament
  source        TEXT NOT NULL,      -- manual | player:<account_id> | tournament:<id>
  status        TEXT NOT NULL,      -- pending | ok | rejected | error
  discovered_at TEXT NOT NULL,
  -- Rempli par collect :
  map_name      TEXT,               -- Tiger_Main, Baltic_Main...
  game_mode     TEXT,               -- esports-squad | esports-squad-fpp
  perspective   TEXT,               -- TPP | FPP
  competition   TEXT,               -- scrim | tournoi
  match_type    TEXT,               -- custom, official...
  is_custom     INTEGER,
  created_at    TEXT,               -- ISO 8601
  duration_s    INTEGER,
  num_teams     INTEGER,
  zone_profile  TEXT,               -- rayon de la phase 1 en m, ex. r1921 (réglages depuis juin 2026)
  error         TEXT,
  ingested_at   TEXT
);
CREATE INDEX IF NOT EXISTS matches_status ON matches(status);

CREATE TABLE IF NOT EXISTS zone_phases (
  match_id      TEXT REFERENCES matches(match_id),
  phase         INTEGER NOT NULL,   -- 1 = première zone blanche
  x_cm          REAL NOT NULL,
  y_cm          REAL NOT NULL,
  radius_cm     REAL NOT NULL,
  announced_s   INTEGER,            -- elapsedTime à l'annonce
  alive_teams   INTEGER,
  PRIMARY KEY (match_id, phase)
);

-- Joueurs de scrims, pour la boule de neige. Clé = identifiant de compte (le pseudo peut changer).
CREATE TABLE IF NOT EXISTS tracked_players (
  account_id    TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  shard         TEXT NOT NULL,
  scrim_count   INTEGER NOT NULL DEFAULT 0,  -- scrims collectés où il apparaît
  last_seen     TEXT,                        -- date du dernier de ces scrims
  last_checked  TEXT                         -- dernier appel /players pour lui
);

CREATE TABLE IF NOT EXISTS tournaments (
  tournament_id TEXT PRIMARY KEY,
  created_at    TEXT NOT NULL,
  num_matches   INTEGER,
  last_checked  TEXT
);
```

**Export pour le site :** un fichier par carte, par exemple `data/Tiger_Main``.json`. Chaque partie y est réduite à son identifiant, sa date, son type (scrim ou tournoi), sa perspective et ses phases en coordonnées normalisées (0 à 1) : `[[x, y, r, t, alive], …]`. Pour 5 000 parties, cela fait environ 2 Mo par carte, que le navigateur peut tout filtrer sans serveur.

## Fonctionnalités du site

Le cœur de la première version est la prévision : on clique où tombe la phase 1, et on voit où iront probablement les zones suivantes, avec la fiabilité de cette prévision.

**Première version (MVP) :**

1. **Filtres** : carte, type de partie (scrim ou tournoi), perspective (TPP ou FPP), période. Le nombre de parties retenues est toujours affiché.
2. **Carte des premières zones** : l'image de la carte avec un point par centre de phase 1, ou une carte de densité quand il y a beaucoup de points.
3. **Prévision** : on clique le centre de la phase 1. Le site affiche, pour chaque phase suivante jusqu'à la zone finale, une carte de probabilité de son centre, calculée d'après les règles du jeu. Il y ajoute les tendances des k parties dont le début est le plus proche (k = 150) quand leur score montre qu'elles font mieux. Un curseur choisit la phase affichée (2 à 9), avec les cercles des parties retenues en transparence.
4. **Affinage** : on peut ensuite cliquer le centre de la phase 2, puis de la 3, et ainsi de suite. Le site ne garde que les parties dont le début est proche de toutes les phases connues, et la prévision se resserre.
5. **Fiabilité** : le nombre de parties utilisées est toujours affiché, avec un message « prévision peu fiable » sous 30 parties. Le score de qualité de la carte est affiché à côté (voir « Mesure de la qualité des prévisions »).
6. **Détail d'une partie** : un clic sur une partie affiche ses cercles imbriqués, le tableau de ses phases et un lien vers la partie.
7. **URL partageable** : l'état des filtres et des phases cliquées est enregistré dans l'URL.

**Évolutions ensuite :**

- **Comparaison au hasard** : pour chaque case de départ, l'écart entre la distribution observée et ce que donnerait une zone tirée au hasard (voir la section sur les méthodes d'analyse).
- **Champ de vecteurs** : une flèche par case de départ, qui montre le déplacement moyen de la zone finale.
- **Filtre par patch ou par saison**, et une pondération qui favorise les parties récentes.
- **Export CSV** des parties filtrées.

## Méthodes d'analyse des tendances

Une tendance ne vaut que si elle s'écarte du hasard. En effet, le centre de la zone suivante est tiré à l'intérieur de la zone actuelle, de sorte que le nouveau cercle y tienne entièrement. Une partie des « tendances » vient donc mécaniquement de la géométrie : bords de carte, eau exclue, réglages esport. Le site doit mesurer l'écart à ce hasard, pas seulement afficher des moyennes.

**1. Voisinage plutôt que grille fixe.** Pour un point de départ choisi, on prend les k parties dont le centre de phase 1 est le plus proche (k = 50 par défaut). Une grille 8 × 8 demanderait plus de 2 000 parties par carte pour avoir 30 parties par case.

**2. Décalage normalisé entre deux phases.** Pour passer de la phase n à la phase n+1, on calcule :

```latex
\vec{d}_n = \frac{\vec{c}_{n+1} - \vec{c}_n}{r_n - r_{n+1}}
```

Ici c est le centre et r le rayon. Ce vecteur tombe toujours dans le disque unité. Si le tirage était uniforme, on aurait P(|d| < u) = u², et la direction serait uniforme. Tracer la distribution réelle de |d| et de l'angle (mesuré par rapport au centre de la carte ou à la terre la plus proche) révèle les biais du jeu.

**3. Modèle nul par simulation (Monte-Carlo).** On part des phases 1 réelles et des rayons réels. On tire chaque phase suivante uniformément dans le disque autorisé, en rejetant les tirages dans l'eau grâce à un masque terre/eau de la carte. On recommence 1 000 fois. La tendance affichée est alors la densité observée moins la densité simulée.

**4. Significativité.** Un intervalle de confiance par bootstrap sur la position moyenne de la zone finale, et un test de Kolmogorov-Smirnov entre |d| observé et la loi u². Le site affiche n et l'intervalle, jamais une moyenne seule.

**5. Calculs côté navigateur.** Les voisinages et les densités se calculent en JavaScript sur le JSON exporté. Les simulations du modèle nul sont plus lourdes : on les précalcule à l'export, par carte et par phase.

**6. Mesure de la qualité des prévisions.** Une prévision ne vaut que si l'on mesure sa fiabilité. On la teste sur des parties que le modèle n'a pas vues : les 20 % les plus récentes de chaque carte, prévues à partir des 80 % plus anciennes. Pour chaque partie de test et chaque nombre de phases connues (1, puis 2, puis 3…), on mesure :

- **Distance** : l'écart, en mètres, entre le centre réel de la zone finale et le centre le plus probable prévu.
- **Taux de réussite** : la part des parties dont la zone finale réelle tombe dans la région « 50 % les plus probables » de la prévision. Une prévision bien calibrée y met environ 50 % des parties, et cette région doit être nettement plus petite que celle d'une prévision au hasard.
- **Gain** : les mêmes mesures pour le niveau précédent. Trois niveaux sont comparés : le hasard naïf, les règles du jeu, puis les tendances (voir « Règles de placement de la zone »). C'est le chiffre clé.

Les scores se calculent à l'export et sont écrits dans le JSON de chaque carte. Le site les affiche, par exemple : « avec la phase 1 connue, la zone finale tombe dans la région prévue 52 % du temps, pour une région 3 fois plus petite qu'au hasard ».

## Plan de développement pour Claude Code

Stack recommandée : un collecteur en Python 3.12 (`httpx`, SQLite, `pytest`) et un site statique en Vite + TypeScript avec Canvas 2D (`d3-contour` pour les densités). Le site est déployé sur GitHub Pages, et la collecte tourne chaque jour via GitHub Actions. Chaque étape se termine par son critère de validation, avant de passer à la suivante.

1. **Squelette du dépôt** : dossiers `collector/`, `web/`, `data/`, un README et un `.env.example` avec `PUBG_API_KEY`. Le fichier `.env` est dans `.gitignore`.
   - Validation : `pytest` et `npm run build` passent, même à vide.
2. **Extraction des zones** : une fonction pure qui prend la liste d'événements et renvoie la carte et les phases, en suivant l'algorithme décrit plus haut. La fixture de test est la partie `b16333ec-a06c-44d9-9c8d-1f3858d826d8`, réduite à ses événements `LogGameStatePeriodic` et `LogMatchStart`.
   - Validation : le test retrouve les 8 phases du tableau d'exemple, à 1 m près.
3. **Client API** : limiteur à 10 req/min pour les endpoints limités, aucune limite pour `/matches` et la télémétrie (mais 4 téléchargements en parallèle au plus), nouvelles tentatives en cas de 429 ou 5xx, gzip.
   - Validation : un test simule les erreurs HTTP sans appeler l'API réelle.
4. **Sources d'identifiants** : la boule de neige pour les scrims (en premier, car ils expirent en 14 jours), les tournois depuis le 10 juin 2026, puis la saisie manuelle (CSV). L'historique complet des tournois se récupère plus tard, sans urgence.
   - Validation : une commande `discover` ajoute des parties `pending` et indique leur nombre par source.
5. **Ingestion** : une commande `collect` idempotente qui traite les parties `pending`, saute celles déjà traitées, rejette celles qui ne sont pas en `esports-squad` ou `esports-squad-fpp`, calcule `zone_profile` et note les erreurs dans la base.
   - Validation : la relancer deux fois de suite n'ajoute rien.
6. **Export** : une commande `export` qui écrit le JSON par carte, plus un `maps.json` (taille de la carte, image, nom affiché). Par défaut, seulement le profil de zone actuel et les parties postérieures à la dernière refonte de chaque carte. Une commande `evaluate` calcule les scores de qualité des prévisions et les ajoute à l'export.
   - Validation : le JSON d'exemple fait moins de 1 Ko par partie, et chaque carte a ses scores, comparés au hasard.
7. **Site, écran carte** : image de la carte, conversion de coordonnées, filtres, points des premières zones.
   - Validation : les cercles de la partie de référence tombent bien à l'ouest de Taego, un peu au sud du centre (x ≈ 0,22, y ≈ 0,64).
8. **Prévision** : on clique le centre de la zone actuelle, puis de chaque nouvelle zone. Le site affiche la carte de probabilité de la phase choisie (la zone finale par défaut), calculée dans le navigateur d'après les règles du jeu (`web/src/predict.ts`, même modèle que `rules_points` en Python) : régions à 50 % et 90 %, distance maximale possible, fiabilité mesurée. Un clic hors de la place disponible est ramené au bord, un clic dans l'eau est signalé. Les tendances ne s'ajoutent que si leur score dépasse celui des règles.
   - Validation : sur la partie de référence, les phases 1 à 7 connues placent la zone finale à moins de 17 m, et le vrai centre final est dans la région prévue.
9. **Détail d'une partie et URL partageable.**
10. **Automatisation** (à faire juste après l'étape 5, pour ne plus perdre de scrims) : un workflow GitHub Actions quotidien (`discover`, `collect`, `export`, déploiement). La base SQLite est conservée dans le dépôt privé `pubg-data`, remplacée à chaque passage (le dépôt du code est public, la base contient des pseudos de joueurs). En place depuis le 13 décembre 2026 avec `discover` et `collect` ; `export` et le déploiement s'y ajouteront.
    - Validation : deux exécutions à 24 h d'écart ajoutent des parties.
11. **Analyses avancées** : modèle nul avec masque terre/eau, comparaison au hasard affichée sur la carte, champ de vecteurs.

## Pièges et points d'attention

Le risque principal est de perdre des données : chaque jour sans collecte efface définitivement des parties, puisque PUBG ne les garde que 14 jours.

- **Collecter tôt** : lancer le collecteur et l'automatisation avant de soigner le site. L'historique des scrims ne se rattrape pas (celui des tournois, si).
- **Ne pas mélanger les réglages** : TPP et FPP, scrims et tournois si besoin, mais surtout les profils de zone et les refontes de cartes (voir « Cartes et réglages comparables »). Filtrer par `game_mode`, `zone_profile` et date.
- **Écarter les parties anormales** : scrims d'entraînement avec zone modifiée, parties arrêtées tôt. Règle de départ : au moins 12 équipes et au moins 6 phases ; à ajuster après observation.
- **Biais d'échantillon** : les parties trouvées via des joueurs suivis surreprésentent leur région et leurs serveurs. Garder `source` et l'afficher.
- **Unités** : centimètres, y vers le bas, taille différente selon la carte. Ne jamais supposer 8 km partout.
- **Télémétrie lourde** (environ 26 Mo) : la lire, en extraire les zones, puis la jeter.
- **Clé API** : seulement dans `.env` et dans les secrets GitHub Actions, jamais dans le code du site.
- **Droits** : vérifier les conditions de l'API PUBG et la licence des images de [pubg/api-assets](https://github.com/pubg/api-assets) avant de mettre le site en ligne. Les masques d'eau sont dérivés de ces images. Ajouter la mention « non affilié à PUBG / KRAFTON ».
- **Twire** : ne pas utiliser ses endpoints internes (GraphQL AppSync, fichiers S3). Ils ne sont pas publics et peuvent changer à tout moment.

## Prompt de démarrage pour Claude Code

Exporter ce document en Markdown et l'enregistrer dans le nouveau dépôt sous `docs/SPEC.md`. Ouvrir ensuite Claude Code dans ce dossier et coller le prompt ci-dessous.

```text
Tu construis un site d'analyse de l'évolution des zones PUBG, à partir du cahier des charges docs/SPEC.md. Lis-le en entier avant de commencer.

Règles :
- Suis le « Plan de développement » étape par étape. Ne passe à l'étape suivante qu'une fois le critère de validation atteint, et montre-moi le résultat.
- Commence par les étapes 1 et 2 seulement. L'extraction des zones doit retrouver exactement les 8 phases du tableau « Exemple réel » pour la partie b16333ec-a06c-44d9-9c8d-1f3858d826d8 (shard steam). /matches et la télémétrie répondent sans clé API.
- Ne collecte que des scrims et des parties pro (gameMode esports-squad ou esports-squad-fpp). Aucune partie publique, pas d'endpoint /samples : leurs réglages de zone sont différents.
- Utilise uniquement l'API officielle PUBG, jamais les endpoints internes de Twire.
- La clé API se lit dans la variable PUBG_API_KEY (.env). Ne la commite jamais.
- Ne stocke jamais la télémétrie brute : extrais les zones, puis jette le fichier.
- Si un point du cahier des charges est marqué « à confirmer » (tailles de cartes), vérifie-le sur l'API réelle et dis-moi ce que tu as trouvé avant de construire dessus.
```
