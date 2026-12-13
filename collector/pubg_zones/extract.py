"""Extraction de la séquence des zones à partir des événements de télémétrie.

Fonction pure : aucune entrée/sortie. Voir docs/SPEC.md, « Les zones dans la télémétrie ».
Toutes les distances sont en centimètres, origine en haut à gauche, y vers le bas.
"""

from dataclasses import dataclass, field

# Deux annonces dont le centre et le rayon diffèrent de moins de ~1 m sont la même zone.
TOLERANCE_CM = 100.0


@dataclass(frozen=True)
class Phase:
    phase: int  # 1 = première zone blanche
    x_cm: float
    y_cm: float
    radius_cm: float
    announced_s: int  # elapsedTime du premier événement qui montre la zone (± 10 s)
    alive_teams: int


@dataclass
class ZoneSequence:
    map_name: str | None
    phases: list[Phase]
    # Contrôle : la zone bleue doit finir sur la zone blanche de la phase précédente.
    anomalies: list[str] = field(default_factory=list)


def _differs(a: tuple[float, float, float], b: tuple[float, float, float]) -> bool:
    return any(abs(u - v) > TOLERANCE_CM for u, v in zip(a, b))


def extract_zones(events: list[dict]) -> ZoneSequence:
    map_name = next((e.get("mapName") for e in events if e.get("_T") == "LogMatchStart"), None)

    states = sorted(
        (e for e in events if e.get("_T") == "LogGameStatePeriodic"),
        key=lambda e: e["_D"],
    )

    phases: list[Phase] = []
    last: tuple[float, float, float] | None = None
    for e in states:
        gs = e["gameState"]
        pos, r = gs["poisonGasWarningPosition"], gs["poisonGasWarningRadius"]
        if r <= 0:
            continue
        cur = (pos["x"], pos["y"], r)
        if last is None or _differs(cur, last):
            phases.append(
                Phase(
                    phase=len(phases) + 1,
                    x_cm=pos["x"],
                    y_cm=pos["y"],
                    radius_cm=r,
                    announced_s=int(gs["elapsedTime"]),
                    alive_teams=int(gs["numAliveTeams"]),
                )
            )
            last = cur

    return ZoneSequence(map_name=map_name, phases=phases, anomalies=_check_blue_zone(states, phases))


def _check_blue_zone(states: list[dict], phases: list[Phase]) -> list[str]:
    """Pour chaque phase n, la zone bleue doit atteindre (centre, rayon) de la zone blanche n."""
    anomalies = []
    for p in phases:
        reached = False
        for e in states:
            gs = e["gameState"]
            pos, r = gs["safetyZonePosition"], gs["safetyZoneRadius"]
            if not _differs((pos["x"], pos["y"], r), (p.x_cm, p.y_cm, p.radius_cm)):
                reached = True
                break
        # La dernière zone peut ne pas être atteinte si la partie se termine avant.
        if not reached and p is not phases[-1]:
            anomalies.append(f"phase {p.phase} : la zone bleue n'atteint jamais la zone blanche")
    return anomalies
