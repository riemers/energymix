"""Einde salderen: vanaf 1 januari 2027 levert teruggeleverde stroom alleen de kale beursprijs op."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from energymix.config import DEFAULT_PRICE_MARKUP, Car, Config
from energymix.planner import State, export_mode, make_plan, sell_price_at
from energymix.prices import build_slots

TZ = ZoneInfo("Europe/Amsterdam")


def cfg(**kw) -> Config:
    base = dict(
        pv_switch_entity="switch.pv",
        zappi_mode_entity="select.zappi_mode",
        zappi_plug_entity="sensor.zappi_plug",
        zappi_status_entity="sensor.zappi_status",
        cars=[Car("Auto A", 400, "b.cable", "d.loc", "s.range", kwh_per_km=0.2)],
        house_load_default_w=0,
        battery_margin_pct=0,
    )
    base.update(kw)
    return Config(**base)


def test_auto_switches_at_local_new_year():
    c = cfg()
    assert c.export_price == "auto_2027"
    assert export_mode(c, datetime(2026, 12, 31, 23, 45, tzinfo=TZ)) == "total"
    assert export_mode(c, datetime(2027, 1, 1, 0, 0, tzinfo=TZ)) == "spot"
    # 1 januari 00:00 in Nederland is 31 december 23:00 UTC
    assert export_mode(c, datetime(2026, 12, 31, 23, 0, tzinfo=ZoneInfo("UTC"))) == "spot"


def test_sell_price_before_and_after_2027():
    c = cfg(price_markup_eur=0.14, export_fee_eur=0.01)
    assert sell_price_at(c, datetime(2026, 12, 6, 18, tzinfo=TZ), 0.50) == 0.50
    assert sell_price_at(c, datetime(2027, 1, 6, 18, tzinfo=TZ), 0.50) == 0.35  # 0,50 - 0,14 - 0,01
    # Geen geleerde of ingestelde opslag: de standaard
    assert sell_price_at(cfg(), datetime(2027, 1, 6, 18, tzinfo=TZ), 0.50) == round(0.50 - DEFAULT_PRICE_MARKUP, 5)
    # Vast ingesteld blijft vast
    assert export_mode(cfg(export_price="total"), datetime(2027, 6, 1, tzinfo=TZ)) == "total"


def _peak_day(day: datetime, peak: float):
    # Nacht €0,40, morgen eind van de middag een piek
    p = [0.45] * 22 + [0.40, 0.40] + [0.40] * 6 + [0.55] * 10 + [peak] * 3 + [0.55] * 5
    return build_slots((day + timedelta(hours=i), x, None) for i, x in enumerate(p))


def _plan(day: datetime, peak: float):
    c = cfg(export_enabled=True, hold_enabled=True, battery_reserve_soc=25, victron_phases="1,2,3")
    return make_plan(c, _peak_day(day, peak), State(soc=5, min_soc=5), day.replace(hour=22, minute=5))


def test_no_charging_to_export_without_salderen():
    # Piek €0,85: met salderen levert dat €0,85 op tegen €0,40/0,85 = €0,47 ingekocht (+€0,38/kWh).
    # Zonder salderen €0,85 - €0,136 = €0,71: +€0,24, nog net boven de drempel van €0,15.
    # Bij een piek van €0,70 levert het met salderen genoeg op, zonder (€0,56 - €0,47) niet meer.
    before = _plan(datetime(2026, 12, 1, tzinfo=TZ), 0.70)
    after = _plan(datetime(2027, 1, 12, tzinfo=TZ), 0.70)
    assert before.summary["export_kwh"] > 10
    assert after.summary["export_kwh"] == 0
    assert after.summary["grid_charge_kwh"] == 0
    assert all(abs(s.sell_price - (s.price - DEFAULT_PRICE_MARKUP)) < 1e-6 for s in after.slots)


def test_big_peak_still_worth_exporting_after_2027():
    after = _plan(datetime(2027, 1, 12, tzinfo=TZ), 1.20)
    assert after.summary["export_kwh"] > 10
    assert after.summary["grid_charge_kwh"] > 10


def test_own_use_charging_unchanged_after_2027():
    # Huis 2 kW, goedkoop 02-04u en duur in de avond: laden voor eigen gebruik blijft lonen
    p = [0.25, 0.25, 0.05, 0.05, 0.25] + [0.25] * 13 + [0.45] * 4 + [0.25] * 2
    c = cfg(house_load_default_w=2000)
    d = datetime(2027, 1, 12, tzinfo=TZ)
    plan = make_plan(c, build_slots((d + timedelta(hours=i), x, None) for i, x in enumerate(p)),
                     State(soc=20), d + timedelta(minutes=30))
    assert plan.summary["grid_charge_kwh"] > 0


def test_summer_2027_empties_battery_at_evening_peak_before_sunny_day():
    # Juni 2027, accu 90%, morgen veel zon (meer dan in de accu past). Midden op de dag levert
    # teruggeleverde zon maar ~€0,04 op; dus 's avonds bij de piek (€0,26-0,28 kaal) leegleveren tot de
    # reserve, zodat de zon morgen de accu weer vult in plaats van voor bijna niets het net op te gaan.
    import math

    from energymix.planner import Forecast

    d = datetime(2027, 6, 14, tzinfo=TZ)
    hp = [0.25] * 6 + [0.30, 0.33, 0.28, 0.22] + [0.18] * 6 + [0.25, 0.32, 0.40, 0.42, 0.40, 0.33, 0.28, 0.26]
    slots = build_slots((d + timedelta(hours=i), x, None) for i, x in enumerate(hp + hp))
    pv = {d + timedelta(hours=i): 8.0 * math.sin(math.pi * (i % 24 - 6) / 14)
          for i in range(48) if 6 <= i % 24 <= 20}
    c = cfg(export_enabled=True, hold_enabled=True, battery_reserve_soc=25, victron_phases="1,2,3",
            house_load_default_w=600, battery_capacity_kwh=47)
    plan = make_plan(c, slots, State(soc=90, min_soc=5), d.replace(hour=17, minute=5), Forecast(pv_kwh=pv))
    evening = [s for s in plan.slots if s.start.astimezone(TZ).day == 14 and 18 <= s.start.astimezone(TZ).hour <= 20]
    assert all((s.setpoint_w or 0) < 0 for s in evening)
    assert plan.summary["grid_charge_kwh"] == 0
