"""Accu gezond houden: bodem, onderhoudslading (af en toe vol) en de bijladen-knop."""

from datetime import datetime, timedelta, timezone

from energymix.config import Config, Control
from energymix.executor import Executor
from energymix.planner import ESS_KEEP_CHARGED, State, make_plan
from energymix.store import Store

from test_ha_executor import ReadbackVictron
from test_planner import AUTUMN, TZ, at, cfg, hourly


def _cfg(**kw):
    base = dict(house_load_default_w=700, battery_capacity_kwh=45, battery_target_soc=100, arbitrage_min_spread=0.5)
    base.update(kw)
    return cfg(**base)


def _ago(days: float, now: datetime) -> str:
    return (now - timedelta(days=days)).astimezone(timezone.utc).isoformat()


# ------------------------------------------------------------------ bodem

def test_floor_keeps_battery_above_setting_even_if_victron_allows_less():
    prices = hourly(at(0), AUTUMN * 2)
    low = make_plan(_cfg(), prices, State(soc=12, min_soc=1), at(14))
    assert min(s.soc for s in low.slots) < 2
    plan = make_plan(_cfg(battery_floor_pct=10), prices, State(soc=12, min_soc=1), at(14))
    assert min(s.soc for s in plan.slots) >= 10 - 0.05
    assert plan.summary["floor_pct"] == 10


async def test_executor_sets_victron_minimum_to_floor(tmp_path):
    v = ReadbackVictron()
    v.now["min_soc"] = 1.0
    ex = Executor(Config(control=Control(ess=True), battery_floor_pct=10), None, v, Store(tmp_path / "t.db"))
    a = await ex.apply_floor()
    assert a.executed and v.writes == [("min_soc", 10)]
    # Staat goed: niets meer schrijven
    ex._last_written = {k: (val, 0) for k, (val, _) in ex._last_written.items()}
    assert await ex.enforce() == []
    await ex.apply_floor()
    assert v.writes == [("min_soc", 10)]
    # Iemand zet hem in VRM terug op 1%: de add-on zet hem weer op de bodem
    v.now["min_soc"] = 1.0
    done = await ex.enforce()
    assert [(d.component, d.desired) for d in done] == [("min_soc", 10)]


async def test_floor_below_soc_rises_with_battery_instead_of_charging_now(tmp_path):
    # Accu op 1%: niet meteen 10% zetten, anders laadt de Victron direct (dure) stroom bij
    v = ReadbackVictron()
    v.now["min_soc"] = 1.0
    ex = Executor(Config(control=Control(ess=True), battery_floor_pct=10), None, v, Store(tmp_path / "t.db"))
    a = await ex.apply_floor(soc=1.0)
    assert a.desired == 1 and v.writes == []
    await ex.apply_floor(soc=4.6)
    assert v.writes == [("min_soc", 4)]
    ex._last_written = {k: (val, 0) for k, (val, _) in ex._last_written.items()}
    await ex.apply_floor(soc=3.9)  # zakt een fractie: minimum blijft 4
    assert v.writes == [("min_soc", 4)]
    await ex.apply_floor(soc=12)
    assert v.writes[-1] == ("min_soc", 10)


async def test_floor_zero_or_shadow_leaves_victron_alone(tmp_path):
    v = ReadbackVictron()
    ex = Executor(Config(control=Control(ess=True), battery_floor_pct=0), None, v, Store(tmp_path / "t.db"))
    assert await ex.apply_floor() is None
    ex = Executor(Config(control=Control(ess=False), battery_floor_pct=10), None, v, Store(tmp_path / "t.db"))
    a = await ex.apply_floor()
    assert not a.executed and v.writes == []


# ------------------------------------------------------------------ onderhoud

def test_maintenance_fills_to_100_in_cheapest_hours_and_holds_a_while():
    prices = hourly(at(0), AUTUMN * 2)  # 14:00: vandaag en morgen bekend
    now = at(14)
    st = State(soc=20, min_soc=5, last_full=_ago(15, now))
    plan = make_plan(_cfg(maintenance_days=14), prices, st, now)
    assert max(s.soc for s in plan.slots) >= 99.5
    f = [x for x in plan.summary["forced"] if x["kind"] == "maintenance"]
    assert f and f[0]["kwh"] > 20 and f[0]["reached_at"]
    charged = [s for s in plan.slots if s.grid_charge_kwh > 0.05 and "vol houden" not in s.reasons["ess"]]
    # 's nachts en rond de middag, niet in de dure avond (€0,30-0,34)
    assert all(s.price <= 0.26 for s in charged), [(s.start.astimezone(TZ).hour, s.price) for s in charged]
    assert any("onderhoud" in s.reasons["ess"] for s in charged)
    # Na het vol worden nog even vol houden (keep charged) voor het balanceren
    full_at = datetime.fromisoformat(f[0]["reached_at"])
    after = [s for s in plan.slots if full_at <= s.start < full_at + timedelta(hours=1)]
    assert after and all(s.ess_state == ESS_KEEP_CHARGED for s in after)
    assert all("vol houden" in s.reasons["ess"] for s in after)
    assert plan.summary["maintenance"]["due"]


def test_no_maintenance_when_recently_full():
    prices = hourly(at(0), AUTUMN * 2)
    now = at(14)
    plan = make_plan(_cfg(maintenance_days=14), prices, State(soc=20, min_soc=5, last_full=_ago(3, now)), now)
    assert not plan.summary["forced"]
    assert max(s.soc for s in plan.slots) < 99
    assert plan.summary["maintenance"]["days_since"] == 3.0


def test_maintenance_waits_for_tomorrows_prices_when_forced_unless_overdue():
    prices = hourly(at(0), AUTUMN)  # 09:00, alleen vandaag bekend
    now = at(9)
    c = _cfg(maintenance_days=14, maintenance_grace_days=7, maintenance_max_price=0.10)
    plan = make_plan(c, prices, State(soc=20, min_soc=5, last_full=_ago(21.3, now)), now)
    assert not plan.summary["forced"] and "wacht op de prijzen van morgen" in plan.summary["maintenance_note"]
    late = make_plan(c, prices, State(soc=20, min_soc=5, last_full=_ago(22.5, now)), now)
    assert late.summary["forced"] and max(s.soc for s in late.slots) >= 99.5


# 22 en 23 dec 2026 (Erik): de hele dag €0,30–0,40, alleen morgen 23:00 €0,20. Na 14 dagen laadde hij
# morgenmiddag 53 kWh à €0,31 vol; beter een week wachten op een echt goedkoop moment.
DEC22 = [0.3097, 0.3093, 0.3093, 0.3099, 0.3121, 0.3188, 0.3358, 0.3536, 0.366, 0.3691, 0.3569, 0.35, 0.3494,
         0.3574, 0.3671, 0.3771, 0.3878, 0.3949, 0.398, 0.3941, 0.3795, 0.3604, 0.3516, 0.3324,
         0.3571, 0.3443, 0.3363, 0.3211, 0.3152, 0.317, 0.3378, 0.3489, 0.3555, 0.3557, 0.3459, 0.3309, 0.3195,
         0.3066, 0.305, 0.3066, 0.3156, 0.3229, 0.3238, 0.3134, 0.2865, 0.2612, 0.2394, 0.1961]


def test_maintenance_waits_for_a_good_price_within_the_grace_days():
    prices = hourly(at(0), DEC22)
    now = at(18, 41)
    c = _cfg(maintenance_days=14, maintenance_grace_days=7, maintenance_max_price=0.25)
    plan = make_plan(c, prices, State(soc=10, min_soc=10, last_full=_ago(14.2, now)), now)
    assert not plan.summary["forced"]
    assert "wacht op een moment onder €0,25" in plan.summary["maintenance_note"]
    assert max(s.soc for s in plan.slots) < 90
    assert plan.summary["maintenance"]["due"] and not plan.summary["maintenance"]["forced"]
    # Komt er een echt goedkope nacht langs, dan pakt hij die
    cheap = hourly(at(0), DEC22[:24] + [0.18] * 6 + DEC22[30:])
    plan = make_plan(c, cheap, State(soc=10, min_soc=10, last_full=_ago(14.2, now)), now)
    assert plan.summary["forced"] and max(s.soc for s in plan.slots) >= 99.5
    # Na de extra week: dan toch, in de goedkoopste bekende uren
    plan = make_plan(c, prices, State(soc=10, min_soc=10, last_full=_ago(21.2, now)), now)
    assert plan.summary["forced"] and plan.summary["maintenance"]["forced"]


def test_store_finds_last_full(tmp_path):
    s = Store(tmp_path / "t.db")
    t0 = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    assert s.last_full() is None
    s.add_sample(t0, soc=40)
    assert s.last_full() == t0  # nooit vol: sinds het begin van de metingen
    s.add_sample(t0 + timedelta(hours=1), soc=100)
    s.add_sample(t0 + timedelta(hours=2), soc=80)
    assert s.last_full() == t0 + timedelta(hours=1)


# ------------------------------------------------------------------ bijladen-knop

def test_boost_charges_kwh_in_cheapest_hours_before_deadline():
    prices = hourly(at(0), AUTUMN * 2)
    now = at(14)
    goal = 10 + 5 / 45 * 100
    st = State(soc=10, min_soc=5, boost={"kwh": 5, "goal_soc": goal, "deadline": at(7, day=7).isoformat()})
    plan = make_plan(_cfg(), prices, st, now)
    f = plan.summary["forced"][0]
    assert f["kind"] == "boost" and 4 < f["kwh"] < 12
    charged = [s for s in plan.slots if s.grid_charge_kwh > 0.05]
    assert charged and all(s.start < at(7, day=7) for s in charged)
    assert all(s.price <= 0.23 for s in charged)
    assert max(s.soc for s in plan.slots if s.start < at(7, day=7)) >= goal - 0.5
    assert "bijladen op verzoek" in charged[0].reasons["ess"]


def test_boost_now_starts_immediately_whatever_the_price():
    prices = hourly(at(0), AUTUMN * 2)
    now = at(18)  # duur
    st = State(soc=10, min_soc=5, boost={"kwh": 5, "goal_soc": 10 + 5 / 45 * 100, "now": True,
                                          "deadline": (now + timedelta(hours=12)).isoformat()})
    plan = make_plan(_cfg(), prices, st, now)
    assert plan.slots[0].grid_charge_kwh > 0.5 and plan.slots[0].ess_state == ESS_KEEP_CHARGED
    assert "nu meteen" in plan.slots[0].reasons["ess"]


def test_boost_now_does_not_wait_for_planned_night_charge():
    # Het gewone plan laadt 's nachts toch al vol; "Nu" moet dan toch meteen laden
    prices = hourly(at(0), AUTUMN * 2)
    now = at(18)
    c = _cfg(arbitrage_min_spread=0.01)
    base = make_plan(c, prices, State(soc=10, min_soc=5), now)
    assert base.slots[0].grid_charge_kwh == 0 and max(s.soc for s in base.slots) > 30
    st = State(soc=10, min_soc=5, boost={"kwh": 5, "goal_soc": 10 + 5 / 45 * 100, "now": True,
                                          "deadline": (now + timedelta(hours=12)).isoformat()})
    plan = make_plan(c, prices, st, now)
    assert plan.slots[0].grid_charge_kwh > 0.5


def test_boost_done_or_expired_is_ignored():
    prices = hourly(at(0), AUTUMN * 2)
    now = at(14)
    st = State(soc=30, min_soc=5, boost={"kwh": 5, "goal_soc": 25, "deadline": at(7, day=7).isoformat()})
    assert not make_plan(_cfg(), prices, st, now).summary["forced"]
    st = State(soc=10, min_soc=5, boost={"kwh": 5, "goal_soc": 21, "deadline": at(13).isoformat()})
    assert not make_plan(_cfg(), prices, st, now).summary["forced"]


def test_engine_boost_is_kept_and_cleared_when_reached(tmp_path):
    from energymix.engine import Engine

    store = Store(tmp_path / "t.db")
    e = Engine(Config(battery_capacity_kwh=45), None, store)
    e.state = State(soc=20)
    now = datetime.now(timezone.utc)
    b = e.set_battery_boost(4.5, now + timedelta(hours=10), now=True)
    assert b["goal_soc"] == 30 and b["now"] and store.get_kv("battery_boost") == b
    # Na een herstart nog bekend
    assert Engine(Config(), None, store).battery_boost == b
    e._boost_done(now)
    assert e.battery_boost == b
    e.state.soc = 29.6
    e._boost_done(now)
    assert e.battery_boost is None and store.get_kv("battery_boost") is None
    # Tot 100%
    assert e.set_battery_boost(None, now + timedelta(hours=10))["goal_soc"] == 100
    e.set_battery_boost(0, None)
    assert e.battery_boost is None


def test_maintenance_waits_when_known_prices_end_clearly_cheaper():
    # Zoals 26 dec: de hele dag €0,23-0,25 (onder de onderhoudsprijs), 's avonds zakt het naar €0,156 en
    # daar eindigen de bekende prijzen. Niet vannacht/overdag à €0,23 vol laden: de goedkope nacht loopt
    # waarschijnlijk door, dus wachten op de volgende prijzen.
    day = datetime(2026, 12, 26, tzinfo=TZ)
    prices = hourly(day, [0.26, 0.25] + [0.234] * 6 + [0.25] * 12 + [0.22, 0.19, 0.17, 0.156])
    now = day + timedelta(hours=1, minutes=30)
    c = _cfg(maintenance_days=14, maintenance_grace_days=7, maintenance_max_price=0.25)
    plan = make_plan(c, prices, State(soc=10, min_soc=10, last_full=_ago(18, now)), now)
    assert not plan.summary["forced"]
    assert "loopt waarschijnlijk door" in plan.summary["maintenance_note"]
    assert sum(s.grid_charge_kwh for s in plan.slots if s.start.astimezone(TZ).hour < 20) < 0.5
    # Na de extra dagen wacht hij niet meer
    late = make_plan(c, prices, State(soc=10, min_soc=10, last_full=_ago(21.2, now)), now)
    assert late.summary["forced"]
