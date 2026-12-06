"""Achteraf: wat had de accu op een dag kunnen opleveren als we alles van tevoren wisten?

Per dag nemen we de echte prijzen, de echte zon en het echte verbruik van huis en auto (uit het
archief per kwartier) en laten het exacte rekenmodel (optimizer.py) de beste planning zoeken,
binnen de grenzen van de accu en de Victron. Dat vergelijken we met wat de accu echt opleverde
(dezelfde rekensom als de terugblik): het verschil is wat er die dag "te halen" was.

Let op: dit is een bovengrens. Het model kent de zon en het verbruik precies, de planner moet
het met een verwachting doen. Een deel van het verschil is dus niet te voorkomen; de lijst met
momenten laat zien wáár het zat, zodat je kunt zien of het aan de verwachting of aan een
instelling lag.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone

from . import optimizer
from .phases import export_grid_cap_w, inverter_limit_w
from .planner import sell_price_at
from .store import QUARTER

log = logging.getLogger(__name__)

HINDSIGHT_VERSION = 2  # 2: terugleverprijs zonder salderen vanaf 2027
MIN_MINUTES = 20 * 60  # minder gemeten: geen eerlijke vergelijking
EPS = 1e-6
HINT_MIN_KWH = 0.3


def _effs(cfg) -> tuple[float, float]:
    eff_c = cfg.charge_efficiency if 0 < cfg.charge_efficiency <= 1 else 0.93
    eff_rt = cfg.roundtrip_efficiency if 0 < cfg.roundtrip_efficiency <= 1 else 0.85
    return eff_c, min(1.0, eff_rt / eff_c)


def params_key(cfg, floor_pct: float) -> str:
    eff_c, eff_d = _effs(cfg)
    p = [HINDSIGHT_VERSION, cfg.battery_capacity_kwh, eff_c, eff_d, cfg.dvcc_max_charge_current,
         cfg.battery_nominal_voltage, cfg.export_enabled, cfg.grid_charge_enabled, cfg.export_price,
         cfg.energy_tax_eur, round(cfg.price_markup_eur, 2), cfg.export_fee_eur, cfg.battery_target_soc, round(floor_pct, 1), export_grid_cap_w(cfg), inverter_limit_w(cfg)]
    return hashlib.sha1(json.dumps(p, default=str).encode()).hexdigest()[:12]


def _segments(rows: list[tuple[int, float, float]], tz, starts: list[datetime]) -> list[dict]:
    """(index, kWh, prijs) → aaneengesloten blokken (een kwartier gat mag)."""
    out: list[dict] = []
    for i, kwh, price in rows:
        if out and i - out[-1]["_last"] <= 2:
            seg = out[-1]
        else:
            seg = {"_first": i, "_last": i, "kwh": 0.0, "eur": 0.0}
            out.append(seg)
        seg["_last"] = i
        seg["kwh"] += kwh
        seg["eur"] += kwh * price
    res = []
    for seg in out:
        if seg["kwh"] < HINT_MIN_KWH:
            continue
        res.append({
            "start": starts[seg["_first"]].isoformat(),
            "end": (starts[seg["_last"]] + QUARTER).isoformat(),
            "kwh": round(seg["kwh"], 1),
            "avg_price": round(seg["eur"] / seg["kwh"], 4),
        })
    return res


def day_hindsight(store, cfg, tz, day: date, floor_pct: float, detail: bool = False) -> dict:
    cap = cfg.battery_capacity_kwh
    eff_c, eff_d = _effs(cfg)
    def sell_at(t, p):  # zoals de dagkaartjes: "energy" = afnameprijs min de ingestelde belasting
        return sell_price_at(cfg, t, p, p - cfg.energy_tax_eur)

    review = store.day_review(tz, day, cap, eff_d, sell=sell_at)
    m = review["money"]
    start = datetime(day.year, day.month, day.day, tzinfo=tz)
    end = start + timedelta(days=1)
    qd = {k.astimezone(tz): b for k, b in store.quarter_data(start, end).items() if k >= start}
    base = {"day": day.isoformat(), "ok": False, "measured_minutes": review["measured_minutes"]}
    tot = {k: round(sum((b[f"{k}_kwh"] or 0) for b in qd.values()), 1) for k in ("pv", "house", "car")}
    base.update(pv_kwh=tot["pv"], house_kwh=tot["house"], car_kwh=tot["car"])
    plan = store.plan_before(start)
    if plan:
        fc = [s.get("pv_kwh") or 0 for s in plan.get("slots", [])
              if start <= datetime.fromisoformat(s["start"]).astimezone(tz) < end]
        base["pv_forecast_kwh"] = round(sum(fc), 1) if len(fc) >= 80 else None
    else:
        base["pv_forecast_kwh"] = None
    if review["measured_minutes"] < MIN_MINUTES or m["soc_start"] is None or m["median_price"] is None:
        base["reason"] = "te weinig metingen"
        return base

    # Kwartieren van de dag (zomer-/wintertijd: 92 of 100)
    starts: list[datetime] = []
    t, end_u = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    while t < end_u:
        starts.append(t.astimezone(tz))
        t += QUARTER
    last_price = m["median_price"]
    charge_w = cfg.dvcc_max_charge_current * cfg.battery_nominal_voltage * eff_c
    inv_w, grid_cap_w = inverter_limit_w(cfg), export_grid_cap_w(cfg)
    socs_min = [b["soc_min"] for b in qd.values() if b.get("soc_min") is not None]
    socs_max = [b["soc_max"] for b in qd.values() if b.get("soc_max") is not None]
    floor_e = cap * min(floor_pct, min(socs_min) if socs_min else floor_pct) / 100
    max_e = cap * max(cfg.battery_target_soc, max(socs_max) if socs_max else 0) / 100
    rows: list[optimizer.Slot] = []
    act: list[dict] = []
    nob_model = 0.0
    for k in starts:
        b = qd.get(k) or {}
        price = b.get("price")
        price = last_price if price is None else price
        last_price = price
        sell = sell_at(k, price)
        pv, house, car = (b.get("pv_kwh") or 0), (b.get("house_kwh") or 0), (b.get("car_kwh") or 0)
        pv_house = min(pv, house)
        need = house - pv_house
        left = pv - pv_house
        pv_car = min(left, car)
        car_import = car - pv_car
        surplus = left - pv_car
        h = 0.25
        cc = charge_w / 1000 * h
        exp = 0.0
        if cfg.export_enabled and car <= 0.01:
            exp = max(0.0, min(grid_cap_w / 1000 * h, inv_w / 1000 * h - need))
        rows.append(optimizer.Slot(price=price, sell=sell, spill=sell, need=need, surplus=surplus,
                                   car_import=car_import, charge_cap=cc, solar_cap=cc, export_cap=exp,
                                   max_e=max_e, grid_ok=cfg.grid_charge_enabled or price < 0))
        nob_model += price * (need + car_import) - sell * surplus
        b_in, g_out = (b.get("batt_in_kwh") or 0), (b.get("grid_out_kwh") or 0)
        solar_in = min(b_in, surplus)
        act.append({"price": price, "soc": b.get("soc"), "grid_charge": max(0.0, b_in - solar_in), "solar_in": solar_in,
                    "export": max(0.0, g_out - max(0.0, surplus - solar_in)),
                    "batt": b_in - (b.get("batt_out_kwh") or 0), "pv": pv, "use": house + car})
    e0 = cap * m["soc_start"] / 100
    terminal = m["median_price"] * eff_d
    res = optimizer.solve(rows, e0, floor_e, floor_e, floor_e, eff_c, eff_d, terminal, spill_value=True,
                          time_limit=10.0)
    if res is None:
        base["reason"] = "geen oplossing"
        return base
    best_cost = sum(sl.price * (sl.need - res.d[i] + sl.car_import + res.g[i]) - sl.sell * res.x[i]
                    - sl.sell * (sl.surplus - res.s[i]) for i, sl in enumerate(rows))
    best_stored = (res.e[-1] - e0) * terminal
    best_total = nob_model - best_cost + best_stored
    actual_total = m["total_eur"]
    prices = [r.price for r in rows]
    base.update(
        ok=True,
        price_min=round(min(prices), 4), price_max=round(max(prices), 4),
        price_avg=round(sum(prices) / len(prices), 4),
        actual={"total_eur": round(actual_total, 2), "grid_charge_kwh": round(sum(a["grid_charge"] for a in act), 1),
                "solar_in_kwh": round(sum(a["solar_in"] for a in act), 1),
                "export_kwh": round(sum(a["export"] for a in act), 1),
                "soc_start": m["soc_start"], "soc_end": m["soc_end"]},
        best={"total_eur": round(best_total, 2), "grid_charge_kwh": round(sum(res.g), 1),
              "solar_in_kwh": round(sum(res.s), 1), "export_kwh": round(sum(res.x), 1),
              "soc_end": round(res.e[-1] / cap * 100, 1)},
        missed_eur=round(best_total - actual_total, 2),
    )
    # Waar zat het verschil? Blokken waar het model duidelijk iets anders deed
    diff = {
        "more_grid_charge": [(i, res.g[i] - a["grid_charge"], a["price"]) for i, a in enumerate(act) if res.g[i] - a["grid_charge"] > 0.05],
        "less_grid_charge": [(i, a["grid_charge"] - res.g[i], a["price"]) for i, a in enumerate(act) if a["grid_charge"] - res.g[i] > 0.05],
        "more_export": [(i, res.x[i] - a["export"], a["price"]) for i, a in enumerate(act) if res.x[i] - a["export"] > 0.05],
        "less_export": [(i, a["export"] - res.x[i], a["price"]) for i, a in enumerate(act) if a["export"] - res.x[i] > 0.05],
        "more_solar_in": [(i, res.s[i] - a["solar_in"], a["price"]) for i, a in enumerate(act) if res.s[i] - a["solar_in"] > 0.05],
        "less_solar_in": [(i, a["solar_in"] - res.s[i], a["price"]) for i, a in enumerate(act) if a["solar_in"] - res.s[i] > 0.05],
    }
    hints = []
    for kind, rws in diff.items():
        for seg in _segments(rws, tz, starts):
            hints.append({"kind": kind, **seg})
    hints.sort(key=lambda s: -s["kwh"] * max(0.05, s["avg_price"]))
    base["hints"] = hints[:6]
    if detail:
        base["slots"] = [{
            "start": k.isoformat(), "price": round(act[i]["price"], 4),
            "soc": None if act[i]["soc"] is None else round(act[i]["soc"], 1),
            "best_soc": round(res.e[i] / cap * 100, 1),
            "batt_kwh": round(act[i]["batt"], 3),
            "best_batt_kwh": round(res.g[i] + res.s[i] - res.d[i] - res.x[i], 3),
            "pv_kwh": round(act[i]["pv"], 3), "use_kwh": round(act[i]["use"], 3),
        } for i, k in enumerate(starts)]
    return base


def history(store, cfg, tz, floor_pct: float, days: int = 120, today: date | None = None,
            max_new: int | None = None) -> tuple[list[dict], int]:
    """Samenvatting per dag (zonder kwartieren), van gisteren terug. Afgeronde dagen worden bewaard.

    Rekent per keer hooguit max_new nieuwe dagen (de rest de volgende keer), zodat de regeling
    niet stil staat. Geeft (dagen, nog te doen)."""
    today = today or datetime.now(tz).date()
    key = params_key(cfg, floor_pct)
    first = store.first_measured_day(tz)
    out = []
    pending = 0
    for n in range(1, days + 1):
        d = today - timedelta(days=n)
        if first is None or d < first:
            break
        cached = store.get_hindsight(d.isoformat())
        if cached and cached.get("key") == key:
            out.append(cached)
            continue
        if max_new is not None and max_new <= 0:
            pending += 1
            continue
        if max_new is not None:
            max_new -= 1
        try:
            r = day_hindsight(store, cfg, tz, d, floor_pct)
        except Exception:  # noqa: BLE001
            log.exception("achteraf-berekening %s mislukt", d)
            continue
        r["key"] = key
        store.save_hindsight(d.isoformat(), HINDSIGHT_VERSION, r)
        out.append(r)
    return out, pending
