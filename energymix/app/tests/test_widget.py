from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from energymix import widget
from energymix.planner import CarPlan, Plan, SlotPlan
from energymix.prices import PriceSlot

TZ = ZoneInfo("Europe/Amsterdam")


def _prices(day: datetime, base: float, days: int = 1) -> list[PriceSlot]:
    out = []
    for h in range(24 * days):
        s = day + timedelta(hours=h)
        p = base + (0.08 if 17 <= s.astimezone(TZ).hour <= 20 else 0.0)
        for q in range(4):
            out.append(PriceSlot(s + timedelta(minutes=15 * q), s + timedelta(minutes=15 * (q + 1)), p))
    return out


def test_build_summary():
    today = datetime(2026, 12, 15, tzinfo=TZ)
    now = datetime(2026, 12, 15, 15, 10, tzinfo=TZ).astimezone(timezone.utc)
    history = _prices(today - timedelta(days=7), 0.25, days=7)
    prices = _prices(today, 0.30, days=2)
    slots = [SlotPlan(p.start, p.end, p.price) for p in prices if p.end > now]
    for sp in slots:
        if datetime(2026, 12, 16, 2, tzinfo=TZ) <= sp.start < datetime(2026, 12, 16, 5, tzinfo=TZ):
            sp.grid_charge_kwh = 2.0
    car = CarPlan(name="Auto")
    car.sessions = [{"mode": "Fast", "kinds": ["vannacht"], "start": datetime(2026, 12, 16, 1, tzinfo=TZ).isoformat(),
                     "end": datetime(2026, 12, 16, 5, 30, tzinfo=TZ).isoformat(), "kwh": 30.0, "avg_price": 0.3}]
    plan = Plan(now, slots, car, {}, {"runway": {"expected": "2026-12-15T22:00:00+01:00"}}, [],
                [{"kind": "charge", "start": datetime(2026, 12, 16, 2, tzinfo=TZ).isoformat(),
                  "end": datetime(2026, 12, 16, 5, tzinfo=TZ).isoformat(), "kwh": 24.0, "soc_end": 95.2}])
    state, a = widget.build(plan, prices, history, 62.4, 47, True, TZ, now)
    assert state == 0.30
    assert len(a["prijzen_vandaag"]) == 24 and a["prijzen_vandaag"][18] == 0.38
    assert len(a["prijzen_morgen"]) == 24
    assert a["vandaag"] == "duur" and a["piek_uur"] == 17
    assert a["auto"]["van"] == "01:00" and a["auto"]["tot"] == "05:30" and not a["auto"]["nu"]
    assert a["accu"]["laden"]["van"] == "02:00" and a["accu"]["laden"]["tot_soc"] == 95
    assert a["accu"]["laden"]["prijs"] == 0.30
    assert a["accu_soc"] == 62


def test_verdict():
    assert widget.verdict(0.30, 0.25) == "duur"
    assert widget.verdict(0.22, 0.25) == "goedkoop"
    assert widget.verdict(0.25, 0.25) == "gemiddeld"
    assert widget.verdict(0.25, None) is None
