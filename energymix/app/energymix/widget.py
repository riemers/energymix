"""Samenvatting voor de iPhone-widget (Scriptable): één sensor met alles wat de widget tekent.

De widget leest `sensor.energymix_widget` via de REST-API van Home Assistant. De staat is de prijs nu,
de attributen bevatten de uurprijzen van vandaag en morgen, het oordeel over de dag (duur, gemiddeld,
goedkoop) en de eerstvolgende laadmomenten van auto en accu.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import energyzero
from .planner import Plan, past_price_median
from .prices import PriceSlot

# Een dag is "duur" of "goedkoop" als het gemiddelde zoveel afwijkt van de mediaan van de afgelopen week.
DAY_MARGIN = 0.08


def verdict(avg: float | None, ref: float | None) -> str | None:
    if avg is None or ref is None or ref <= 0:
        return None
    if avg >= ref * (1 + DAY_MARGIN):
        return "duur"
    if avg <= ref * (1 - DAY_MARGIN):
        return "goedkoop"
    return "gemiddeld"


def hourly(prices: list[PriceSlot], day_start: datetime) -> list[float | None]:
    """24 uurprijzen (gemiddelde van de kwartieren) vanaf lokale middernacht; None als onbekend.

    Op de dagen dat de klok verzet wordt telt de dag 23 of 25 uur; we nemen gewoon 24 uur vanaf middernacht.
    """
    out: list[float | None] = []
    for h in range(24):
        a, b = day_start + timedelta(hours=h), day_start + timedelta(hours=h + 1)
        vals = [(p.price, p.minutes) for p in prices if p.start < b and p.end > a]
        w = sum(m for _, m in vals)
        out.append(round(sum(v * m for v, m in vals) / w, 4) if w else None)
    return out


def _avg(xs: list[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if len(vals) >= 12 else None


def _hm(iso: str, tz) -> str:
    return datetime.fromisoformat(iso).astimezone(tz).strftime("%H:%M")


def _block_price(plan: Plan, start: str, end: str, key: str) -> float | None:
    """Gewogen prijs van een blok (gewicht = kWh van het net voor laden, anders gewoon de uren)."""
    a, b = datetime.fromisoformat(start), datetime.fromisoformat(end)
    tot = kwh = 0.0
    for sp in plan.slots:
        if a <= sp.start < b:
            w = getattr(sp, key) if key else 1.0
            tot += w * sp.price
            kwh += w
    return round(tot / kwh, 4) if kwh > 0 else None


def build(plan: Plan, prices: list[PriceSlot], history: list[PriceSlot], soc: float | None,
          capacity_kwh: float | None, car_plugged: bool, tz, now: datetime) -> tuple[float | None, dict]:
    local = now.astimezone(tz)
    today = local.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = (today + timedelta(days=1, hours=2)).replace(hour=0)  # ook goed rond de klokwissel
    all_prices = list({p.start: p for p in [*history, *prices]}.values())
    h_today, h_tom = hourly(all_prices, today), hourly(prices, tomorrow)
    ref = past_price_median(history, today)
    avg_t, avg_m = _avg(h_today), _avg(h_tom)
    known = [(i, v) for i, v in enumerate(h_today) if v is not None]
    peak = max(known, key=lambda iv: iv[1])[0] if known else None
    provisional = any(p.level == energyzero.PROVISIONAL and p.start >= tomorrow for p in prices)

    cur = plan.now
    price_now = round(cur.price, 4) if cur else None

    car = None
    for c in plan.car.sessions:
        if datetime.fromisoformat(c["end"]) > now:
            car = {"start": c["start"], "end": c["end"], "van": _hm(c["start"], tz), "tot": _hm(c["end"], tz),
                   "modus": c["mode"], "soort": (c.get("kinds") or [""])[0], "kwh": c.get("kwh"),
                   "prijs": c.get("avg_price"), "nu": datetime.fromisoformat(c["start"]) <= now}
            break

    def nxt(kind: str):
        for b in plan.battery_sessions:
            if b["kind"] == kind and datetime.fromisoformat(b["end"]) > now:
                return b
        return None

    acc = {}
    ch = nxt("charge")
    if ch:
        acc["laden"] = {"start": ch["start"], "end": ch["end"], "van": _hm(ch["start"], tz), "tot": _hm(ch["end"], tz),
                        "tot_soc": round(ch["soc_end"]) if ch.get("soc_end") is not None else None,
                        "kwh": ch.get("kwh"), "prijs": _block_price(plan, ch["start"], ch["end"], "grid_charge_kwh"),
                        "nu": datetime.fromisoformat(ch["start"]) <= now}
    for kind, key in (("hold", "bewaren"), ("export", "terugleveren")):
        b = nxt(kind)
        if b:
            acc[key] = {"start": b["start"], "end": b["end"], "van": _hm(b["start"], tz), "tot": _hm(b["end"], tz),
                        "kwh": b.get("kwh"), "nu": datetime.fromisoformat(b["start"]) <= now}
    rw = (plan.summary or {}).get("runway") or {}
    if rw.get("expected"):
        acc["leeg_om"] = rw["expected"]

    attrs = {
        "friendly_name": "Energymix widget",
        "icon": "mdi:widgets",
        "unit_of_measurement": "EUR/kWh",
        "bijgewerkt": now.isoformat(),
        "datum": today.date().isoformat(),
        "prijs_nu": price_now,
        "prijzen_vandaag": h_today,
        "prijzen_morgen": h_tom if any(v is not None for v in h_tom) else None,
        "morgen_voorlopig": provisional,
        "gem_vandaag": round(avg_t, 4) if avg_t is not None else None,
        "gem_morgen": round(avg_m, 4) if avg_m is not None else None,
        "mediaan_week": round(ref, 4) if ref is not None else None,
        "vandaag": verdict(avg_t, ref),
        "morgen": verdict(avg_m, ref),
        "piek_uur": peak,
        "accu_soc": round(soc) if soc is not None else None,
        "accu_kwh": capacity_kwh,
        "accu": acc,
        "auto_aangesloten": car_plugged,
        "auto_naam": plan.car.name,
        "auto": car,
        "auto_vol_om": plan.car.full_at.isoformat() if plan.car.full_at else None,
    }
    return price_now, attrs
