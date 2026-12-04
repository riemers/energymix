"""Exacte planning van de accu: laden, bewaren en terugleveren in één rekenmodel.

De gewone planner kiest stap voor stap (eerst de beste losse actie, dan de volgende). Dat mist
soms combinaties, zoals "tussen de middag het huis van het net, zodat er om 16:45 nog genoeg boven
de reserve zit om voor €1,02 terug te leveren". Dit model rekent alle kwartieren tegelijk door
(gemengd-geheeltallig lineair programmeren met HiGHS) en vindt zo de goedkoopste planning binnen
dezelfde regels: laadvermogen, terugleververmogen, reserve, minimum, doel en wat er aan het eind
nog in de accu zit.

Per kwartier t (energie in kWh):
  g  van het net de accu in          s  zon de accu in
  d  accu naar het huis              x  accu naar het net (bewust terugleveren)
  e  inhoud na het kwartier          z  1 = mag terugleveren (dan inhoud ≥ reserve)
  u  tekort onder de marge (zacht: kost geld, geen harde grens)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class Slot:
    price: float  # inkoop €/kWh
    sell: float  # bewust terugleveren €/kWh
    spill: float  # zon die over loopt €/kWh (niet gebruikt in de afweging)
    need: float  # huis dat niet door de zon gedekt wordt (kWh)
    surplus: float  # zon over na het huis (kWh)
    car_import: float  # auto van het net (kWh, ligt vast)
    charge_cap: float  # max de accu in (kWh, net + zon samen)
    solar_cap: float  # max zon de accu in (kWh)
    export_cap: float  # max terugleveren (kWh)
    max_e: float  # bovengrens inhoud (kWh)
    grid_ok: bool  # mag hier van het net laden
    margin: bool = False  # duur kwartier: hier liefst minimaal minimum + marge in de accu


@dataclass
class Result:
    g: list[float]
    s: list[float]
    d: list[float]
    x: list[float]
    e: list[float]
    objective: float


def solve(slots: list[Slot], e0: float, floor_e: float, reserve_e: float, margin_e: float,
          eff_c: float, eff_d: float, terminal_value: float, charge_hurdle: float = 0.0,
          export_hurdle: float = 0.0, margin_price: float = 0.0, time_limit: float = 5.0,
          spill_value: bool = False) -> Result | None:
    """spill_value: zon die de accu in gaat kost wat hij teruggeleverd had opgebracht (sl.spill).
    Voor de berekening achteraf, waar de zon vast staat en de vergelijking eerlijk moet zijn."""
    try:
        import highspy
    except Exception:  # noqa: BLE001  # pragma: no cover - zit in de image
        log.warning("highspy niet geïnstalleerd: geen exacte planning")
        return None
    n = len(slots)
    if not n:
        return None
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("time_limit", float(time_limit))
    h.setOptionValue("mip_rel_gap", 1e-4)
    inf = highspy.kHighsInf
    top = max([e0] + [sl.max_e for sl in slots])
    big = top + 1.0
    g, s, d, x, e, z = [], [], [], [], [], []
    # Marge: één tekort-variabele voor het laagste punt in de dure uren (zoals de gewone planner),
    # zacht: elk kWh tekort kost wat die kWh daar waard is
    short = h.addVariable(0, inf, margin_price) if margin_price > 0 and any(sl.margin for sl in slots) else None
    const = 0.0
    for t, sl in enumerate(slots):
        # Kosten: alles wat van het net komt (huis − d, + g, + auto) min wat het oplevert
        # (bewust terugleveren, zon die overloopt). Drempels als opslag per kWh, zodat het model
        # alleen laadt of teruglevert als het minstens dat oplevert, net als de gewone planner.
        # Zon die over loopt telt niet mee als opbrengst (net als bij de gewone planner: "niet op
        # rekenen"), anders gaat het model goedkoop van het net laden om de zon te kunnen verkopen.
        const += sl.price * (sl.need + sl.car_import)
        g.append(h.addVariable(0, sl.charge_cap if sl.grid_ok else 0, sl.price + (charge_hurdle if sl.price >= 0 else 0)))
        s.append(h.addVariable(0, min(sl.surplus, sl.solar_cap), sl.spill if spill_value else 0))
        d.append(h.addVariable(0, sl.need, -sl.price))
        x.append(h.addVariable(0, sl.export_cap, -(sl.sell - export_hurdle)))
        lo = min(floor_e, e0)
        # Wat er aan het eind nog in zit is wat waard (terminal_value per kWh)
        e.append(h.addVariable(lo, max(sl.max_e, e0), -terminal_value if t == n - 1 else 0))
        z.append(h.addVariable(0, 1, 0))
    h.setInteger(z)
    for t, sl in enumerate(slots):
        prev = e[t - 1] if t else None
        flow = eff_c * (g[t] + s[t]) - (d[t] + x[t]) * (1 / eff_d)
        if prev is None:
            h.addConstr(e[t] - flow == e0)
        else:
            h.addConstr(e[t] - prev - flow == 0)
        # Laadvermogen: van het net alleen wat naast de zon nog past
        h.addConstr(g[t] + s[t] <= max(sl.charge_cap, sl.solar_cap))
        # Terugleveren alleen boven de reserve
        h.addConstr(x[t] - sl.export_cap * z[t] <= 0)
        h.addConstr(e[t] - big * z[t] >= reserve_e - big)
        if short is not None and sl.margin:
            h.addConstr(e[t] + short >= margin_e)
    h.changeObjectiveOffset(const)
    h.minimize()
    status = h.getModelStatus()
    if status not in (highspy.HighsModelStatus.kOptimal, highspy.HighsModelStatus.kTimeLimit):
        log.warning("exacte planning: geen oplossing (%s)", h.modelStatusToString(status))
        return None
    vals = list(h.getSolution().col_value)
    if not vals:
        return None

    def col(vs):
        return [max(0.0, vals[v.index]) for v in vs]

    return Result(col(g), col(s), col(d), col(x), [vals[v.index] for v in e], h.getInfo().objective_function_value)
