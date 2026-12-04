from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from energymix.config import Config
from energymix.hindsight import day_hindsight, history
from energymix.store import Store

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 11, 10)
START = datetime(2026, 11, 10, tzinfo=TZ)


def _fill_day(st: Store, battery: bool):
    """Huis 2 kW de hele dag. Nacht €0,10, avond (17-21u) €0,40, rest €0,25.

    battery=True: 01-03u 6 kW laden (soc 50→75), 17-21u 3 kW ontladen; anders staat de accu stil."""
    for m in range(24 * 60):
        t = START + timedelta(minutes=m)
        h = m / 60
        price = 0.10 if h < 6 else 0.40 if 17 <= h < 21 else 0.25
        house, batt, soc = 2000, 0, 50.0
        if battery:
            if 1 <= h < 3:
                batt, soc = 6000, 50 + (h - 1) * 12.5
            elif 3 <= h < 17:
                soc = 75
            elif 17 <= h < 21:
                batt, soc = -2000, 75 - (h - 17) * 6.25
            elif h >= 21:
                soc = 50
        st.add_sample(t, soc=soc, grid_w=house + batt, battery_w=batt, price=price, house_w=house, pv_w=0, zappi_w=0)


def test_archive_keeps_review_after_minutes_are_gone(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    _fill_day(st, battery=True)
    before = st.day_review(TZ, DAY, 32, eff_d=0.9)
    now = START + timedelta(days=2)
    while st.archive(now):
        pass
    n = st.db.execute("SELECT count(*) AS n FROM quarters").fetchone()["n"]
    assert n == 96
    q = st.db.execute("SELECT * FROM quarters WHERE ts = ?",
                      ((START + timedelta(hours=1, minutes=30)).astimezone(timezone.utc).isoformat(),)).fetchone()
    assert abs(q["batt_in_kwh"] - 1.5) < 0.01 and abs(q["grid_in_kwh"] - 2.0) < 0.01 and abs(q["house_kwh"] - 0.5) < 0.01
    # 100 dagen later: minuten weg, terugblik komt uit het archief en is hetzelfde
    while st.archive(START + timedelta(days=100)):
        pass
    assert st.db.execute("SELECT count(*) AS n FROM samples").fetchone()["n"] == 0
    after = st.day_review(TZ, DAY, 32, eff_d=0.9)
    for k in ("total_eur", "charged_kwh", "discharged_kwh", "soc_start", "soc_end"):
        assert abs(after["money"][k] - before["money"][k]) < 0.02, k
    assert after["measured_minutes"] >= 1430


def test_archive_jumps_over_gap(tmp_path):
    st = Store(tmp_path / "db.sqlite")
    st.add_sample(START, soc=50, grid_w=0, battery_w=0, price=0.2, house_w=0)
    later = START + timedelta(days=10)
    for m in range(30):
        st.add_sample(later + timedelta(minutes=m), soc=50, grid_w=100, battery_w=0, price=0.2, house_w=100)
    for _ in range(20):
        if not st.archive(later + timedelta(hours=1)):
            break
    ts = [r["ts"] for r in st.db.execute("SELECT ts FROM quarters ORDER BY ts")]
    assert ts[-1] == (later + timedelta(minutes=15)).astimezone(timezone.utc).isoformat()


def test_day_plans_kept_after_pruning(tmp_path):
    st = Store(tmp_path / "db.sqlite")

    def plan(created, hours):
        slots = [{"start": (created + timedelta(minutes=15 * i)).isoformat(),
                  "end": (created + timedelta(minutes=15 * (i + 1))).isoformat(), "pv_kwh": 0.1}
                 for i in range(hours * 4)]
        return {"created_at": created.isoformat(), "slots": slots}

    st.keep_plan(plan(START + timedelta(minutes=5), 23), TZ)  # eerste van de dag
    st.keep_plan(plan(START + timedelta(minutes=20), 23), TZ)  # niet bewaard
    st.keep_plan(plan(START + timedelta(hours=13, minutes=35), 34), TZ)  # met prijzen van morgen
    st.keep_plan(plan(START + timedelta(hours=14), 34), TZ)  # niet bewaard
    kinds = sorted(r["kind"] for r in st.db.execute("SELECT kind FROM plans_kept"))
    assert kinds == ["day", "prices"]
    # Geen gewone plannen meer: plan_before vindt de bewaarde
    p = st.plan_before(START + timedelta(days=1))
    assert p["created_at"] == (START + timedelta(hours=13, minutes=35)).isoformat()


def test_hindsight_finds_missed_night_charge(tmp_path):
    cfg = Config(timezone="Europe/Amsterdam", battery_capacity_kwh=32, grid_charge_enabled=True, export_enabled=False)
    st = Store(tmp_path / "db.sqlite")
    _fill_day(st, battery=False)  # accu deed niets
    r = day_hindsight(st, cfg, TZ, DAY, floor_pct=10, detail=True)
    assert r["ok"]
    assert abs(r["actual"]["total_eur"]) < 0.05
    # Achteraf: 's nachts laden à €0,10 en 's avonds (€0,40) gebruiken
    assert r["missed_eur"] > 1.0
    assert r["best"]["grid_charge_kwh"] > 5
    kinds = {h["kind"] for h in r["hints"]}
    assert "more_grid_charge" in kinds
    assert len(r["slots"]) == 96 and r["slots"][0]["soc"] == 50.0


def test_hindsight_good_day_misses_little(tmp_path):
    cfg = Config(timezone="Europe/Amsterdam", battery_capacity_kwh=32, grid_charge_enabled=True, export_enabled=False)
    st = Store(tmp_path / "db.sqlite")
    _fill_day(st, battery=True)
    good = day_hindsight(st, cfg, TZ, DAY, floor_pct=10)
    st2 = Store(tmp_path / "db2.sqlite")
    _fill_day(st2, battery=False)
    bad = day_hindsight(st2, cfg, TZ, DAY, floor_pct=10)
    assert good["actual"]["total_eur"] > 0.5
    assert good["missed_eur"] < bad["missed_eur"]


def test_history_caches_and_limits(tmp_path):
    cfg = Config(timezone="Europe/Amsterdam", battery_capacity_kwh=32)
    st = Store(tmp_path / "db.sqlite")
    _fill_day(st, battery=True)
    today = DAY + timedelta(days=3)
    days, pending = history(st, cfg, TZ, 10, 10, today, max_new=1)
    assert pending == 2 and len(days) == 1
    days, pending = history(st, cfg, TZ, 10, 10, today, max_new=6)
    assert pending == 0 and [d["day"] for d in days] == ["2026-11-12", "2026-11-11", "2026-11-10"]
    assert days[-1]["ok"] and not days[0]["ok"]
