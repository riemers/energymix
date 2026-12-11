import random
import sqlite3
from zoneinfo import ZoneInfo

from energymix.appliances import Appliances, Pairer, StepDetector, cluster, Event, guesses

TZ = ZoneInfo("Europe/Amsterdam")
T0 = 1765000000.0  # begin december 2025


def run(signal, phase=1):
    d, p = StepDetector(phase), Pairer()
    steps, events = [], []
    for t, w in signal:
        s = d.feed(t, w)
        if s:
            steps.append(s)
            e = p.feed(s)
            if e:
                events.append(e)
    return steps, events


def sig(base, blocks, seconds, noise=6, seed=1, spikes=False):
    """blocks: (start_s, end_s, watts)"""
    rnd = random.Random(seed)
    out = []
    for i in range(seconds):
        w = base + sum(b[2] for b in blocks if b[0] <= i < b[1]) + rnd.uniform(-noise, noise)
        if spikes and i % 97 == 0:
            w += 400  # korte piek van de regelaar
        out.append((T0 + i, w))
    return out


def test_kettle_step_and_pair():
    steps, events = run(sig(90, [(100, 280, 2150)], 600))
    assert len(steps) == 2 and all(abs(abs(s.delta) - 2150) < 40 for s in steps)
    assert len(events) == 1
    e = events[0]
    assert abs(e.watts - 2150) < 40 and abs(e.dur_s - 180) <= 3


def test_short_spikes_are_not_steps():
    steps, _ = run(sig(90, [], 1200, spikes=True))
    assert steps == []


def test_overlapping_loads_pair_correctly():
    # koelkast 110 W aan, waterkoker 2 kW erdoorheen, koelkast weer uit
    steps, events = run(sig(80, [(50, 1250, 110), (300, 480, 2000)], 1500))
    ws = sorted(round(e.watts, -1) for e in events)
    assert ws == [110, 2000]


def test_cluster_and_guess():
    evs = [Event(2, T0 + i * 3000, T0 + i * 3000 + 1000 + (i % 3) * 60, 105 + i % 7, 110) for i in range(20)]
    evs += [Event(3, T0 + i * 86400, T0 + i * 86400 + 170, 2200, 2200) for i in range(5)]
    groups = cluster(evs)
    assert sorted(len(g["events"]) for g in groups) == [5, 20]
    assert any(g["name"].startswith("Koelkast") for g in guesses(108, 1050, 28))
    assert any(g["name"] == "Waterkoker" for g in guesses(2200, 170, 1))


def feed_all(a, signal, phase=1):
    for t, w in signal:
        a.feed(phase, w, t)


def test_manager_label_and_summary():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    # 4 keer een waterkoker op L3 in een paar uur
    for k in range(4):
        feed_all(a, [(t + k * 3600, w) for t, w in sig(70, [(100, 280, 2150)], 900, seed=k)], phase=3)
    feed_all(a, [(T0 + 4 * 3600 + i, 70.0) for i in range(200)], phase=3)  # pending afronden
    s = a.summary(now=T0 + 5 * 3600)
    assert s["events_total"] == 4
    assert len(s["unknown"]) == 1
    u = s["unknown"][0]
    assert u["phase"] == 3 and abs(u["watts"] - 2150) < 50
    assert any(g["name"] == "Waterkoker" for g in u["guesses"])
    a.add_label("Waterkoker", **u["key"])
    s = a.summary(now=T0 + 5 * 3600 + 60)
    assert s["unknown"] == []
    assert s["appliances"][0]["name"] == "Waterkoker" and s["appliances"][0]["count"] == 4
    assert s["appliances"][0]["icon"] == "☕"


def test_car_steps_are_skipped():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    for i in range(0, 900, 5):
        a.zappi_w(T0 + i, 3600.0 if 100 <= i < 700 else 0.0)
    feed_all(a, sig(200, [(102, 702, 3600)], 900), phase=2)
    assert all(s.car for s in a.recent)
    assert db.execute("SELECT COUNT(*) FROM appl_events").fetchone()[0] == 0


def test_night_baseline_and_energy():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    # 02:00-03:00 lokale tijd op een dag, 80 W
    from datetime import datetime
    start = datetime(2025, 12, 3, 2, 0, tzinfo=TZ).timestamp()
    for i in range(3600):
        a.feed(1, 80.0, start + i)
    a.flush()
    row = db.execute("SELECT * FROM appl_daily").fetchone()
    assert abs(row["night_min_w"] - 80) < 1
    assert abs(row["kwh"] - 0.08) < 0.002


def test_guesses_have_certainty():
    g = guesses(2200, 170, 2)
    assert g[0]["name"] == "Waterkoker" and g[0]["sure"] in ("waarschijnlijk", "misschien")
    assert guesses(110, 18 * 60, 38)[0]["name"] == "Koelkast"
    assert guesses(86, 17, 144) == [] or all(x["sure"] != "waarschijnlijk" for x in guesses(86, 17, 144))


def test_learns_from_ha_power_plug():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    a.plug_w("sensor.huis_keuken_koelkast_power", "huis keuken koelkast Power", 0.0, T0)
    for k in range(2):
        base = T0 + k * 3600
        # stekker meldt 4 s na de stap
        a.plug_w("sensor.huis_keuken_koelkast_power", "huis keuken koelkast Power", 112.0, base + 104)
        a.plug_w("sensor.huis_keuken_koelkast_power", "huis keuken koelkast Power", 0.0, base + 1204)
        feed_all(a, [(t + k * 3600, w) for t, w in sig(150, [(100, 1200, 110)], 1500, seed=k)], phase=2)
    feed_all(a, [(T0 + 2 * 3600 + i, 150.0) for i in range(200)], phase=2)
    labels = a.labels()
    assert len(labels) == 1
    assert labels[0]["name"] == "huis keuken koelkast" and labels[0]["phase"] == 2
    assert labels[0]["source"] == "sensor.huis_keuken_koelkast_power"
    s = a.summary(now=T0 + 3 * 3600)
    assert s["appliances"] == []  # staat bij de meters, niet dubbel
    assert s["metered"][0]["name"] == "huis keuken koelkast" and s["metered"][0]["phase"] == 2
    assert any(r["source"] for r in s["recent"])


def test_flicker_is_separated():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    for i in range(200):
        a._save_raw(3, T0 + i * 600, T0 + i * 600 + 17, 86, 90)
    s = a.summary(now=T0 + 200 * 600)
    assert s["unknown"] == [] and len(s["flicker"]) == 1


def test_whole_house_meter_is_not_learned():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    eid = "sensor.power_usage"
    a.plug_w(eid, "Power meter Current power usage", 560.0, T0)
    for k in range(3):
        base = T0 + k * 3600
        a.plug_w(eid, "Power meter Current power usage", 670.0, base + 104)
        a.plug_w(eid, "Power meter Current power usage", 560.0, base + 1204)
        feed_all(a, [(t + k * 3600, w) for t, w in sig(150, [(100, 1200, 110)], 1500, seed=k)], phase=2)
    feed_all(a, [(T0 + 3 * 3600 + i, 150.0) for i in range(200)], phase=2)
    assert a.labels() == []


def test_meter_jumping_on_two_phases_not_blocked_one_phase():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    eid = "sensor.groep"
    a.plug_w(eid, "Groep", 0.0, T0)
    for k, ph in enumerate((2, 3, 2, 3, 2, 3)):
        base = T0 + k * 3600
        a.plug_w(eid, "Groep", 112.0, base + 104)
        a.plug_w(eid, "Groep", 0.0, base + 1204)
        feed_all(a, [(t + k * 3600, w) for t, w in sig(150, [(100, 1200, 110)], 1500, seed=k)], phase=ph)
        feed_all(a, [(base + 1500 + i, 150.0) for i in range(200)], phase=ph)
    # niet meer blokkeren (gewone stekkers verdwenen zo door toeval), wel maar op één fase benoemd
    assert eid not in a.blocked
    assert len({r["phase"] for r in a.labels() if r["source"] == eid}) <= 1


def test_same_name_on_two_phases_is_split_and_flagged():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    for i in range(4):
        a._save_raw(1, T0 + i * 3600, T0 + i * 3600 + 170, 2150, 2150)
        a._save_raw(3, T0 + i * 3600 + 900, T0 + i * 3600 + 1000, 2100, 2100)
        a._save_raw(2, T0 + i * 3600 + 1500, T0 + i * 3600 + 2100, 1500, 1500)
        a._save_raw(3, T0 + i * 3600 + 1500, T0 + i * 3600 + 2100, 1500, 1500)
    a.add_label("Waterkoker", 1, 2150, 170)
    a.add_label("Waterkoker", 3, 2100, 100)
    a.add_label("Kookplaat", 2, 1500, 600)
    a.add_label("Kookplaat", 3, 1500, 600)
    s = a.summary(now=T0 + 5 * 3600)
    wk = [x for x in s["appliances"] if x["name"] == "Waterkoker"]
    assert sorted(x["phase"] for x in wk) == [1, 3] and all(x["phase_conflict"] for x in wk)
    kp = [x for x in s["appliances"] if x["name"] == "Kookplaat"]
    assert len(kp) == 1 and kp[0]["phases"] == [2, 3] and not kp[0]["phase_conflict"]
    a.rename_ids(wk[1]["label_ids"], "Koffie")
    names = sorted(x["name"] for x in a.summary(now=T0 + 6 * 3600)["appliances"])
    assert names == ["Koffie", "Kookplaat", "Waterkoker"]


def test_metered_plugs_listed_with_energy():
    from datetime import datetime
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    day = datetime(2025, 12, 3, 0, 0, tzinfo=TZ).timestamp()
    # vriezer: 2 dagen geschiedenis uit HA, 100 W de helft van de tijd = 1,2 kWh/dag
    pts = [(day - 2 * 86400 + i * 1800, 100.0 if i % 2 == 0 else 0.0) for i in range(96)]
    a.plug_seen("sensor.vriezer_power", "Vriezer Power", 0.0, day)
    a.backfill_plug("sensor.vriezer_power", pts, day)
    a.plug_w("sensor.vriezer_power", "Vriezer Power", 100.0, day + 3600)
    m = a.metered(day + 7200)
    assert len(m) == 1 and m[0]["name"] == "Vriezer" and m[0]["icon"] == "🧊"
    assert abs(m[0]["kwh_day"] - 1.2) < 0.05
    assert abs(m[0]["kwh_today"] - 0.1) < 0.01  # 1 uur 100 W
    s = a.summary(now=day + 7200)
    assert s["metered"][0]["eid"] == "sensor.vriezer_power"


def test_plug_reporting_in_steps_with_inrush_still_matches():
    # Zo meldt Erik's koelkast-stekker: 0 -> 801 -> 55 -> 49 ... 49 -> 23 -> 0, elke ~10 s
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    eid, nm = "sensor.huis_keuken_koelkast_power", "huis keuken koelkast Power"
    a.plug_seen(eid, nm, 0.0, T0)
    for k in range(2):
        b = T0 + k * 3600
        for dt, w in ((105, 801.0), (115, 55.0), (125, 49.0), (1205, 23.0), (1215, 0.0)):
            a.plug_w(eid, nm, w, b + dt)
        feed_all(a, [(t + k * 3600, w) for t, w in sig(150, [(100, 1200, 50)], 1500, seed=k)], phase=3)
    feed_all(a, [(T0 + 2 * 3600 + i, 150.0) for i in range(200)], phase=3)
    assert a.metered(T0 + 3 * 3600)[0]["phase"] == 3
    assert [l["phase"] for l in a.labels()] == [3]


def test_plug_phase_from_votes_for_small_lamp():
    # 12 W lamp op L1: geen stap voor de detector, maar na een paar keer aan/uit wint L1
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    a = Appliances(db, TZ)
    eid = "sensor.huis_keuken_lamp_power"
    a.plug_seen(eid, "Huis Keuken Lamp Power", 0.0, T0)
    rnd = random.Random(5)
    on = False
    for k in range(6):
        b = T0 + k * 300
        on = not on
        for i in range(300):
            t = b + i
            lamp = 12.0 if (on and i >= 100) or (not on and i < 100) else 0.0
            for p in (1, 2, 3):
                base = {1: 150, 2: 300, 3: 500}[p] + rnd.uniform(-3, 3)
                a.feed(p, base + (lamp if p == 1 else 0), t)
            if i == 106:  # stekker meldt 6 s later
                a.plug_w(eid, "Huis Keuken Lamp Power", 12.0 if on else 0.0, t)
    pv = a.plug_phase(eid)
    assert pv["n"] >= 5 and pv["phase"] == 1
    assert a.metered(T0 + 2000)[0]["phase"] == 1


def mk():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    return Appliances(db, TZ)


def _volt_world(seed=3):
    """Drie fases die elk anders schommelen, ~1 meting per seconde."""
    rnd = random.Random(seed)
    v = [232.0, 235.0, 233.0]
    out = []
    for i in range(4 * 3600):
        for p in range(3):
            v[p] += rnd.uniform(-0.6, 0.6) + (233.5 - v[p]) * 0.01
        out.append((T0 + i, list(v)))
    return out


def test_plug_phase_from_own_voltage():
    a = mk()
    a.plug_seen("sensor.wasdroger_power", "Wasdroger", 0.0, T0)
    world = _volt_world()
    last = None
    for t, vs in world:
        for p in range(3):
            a.phase_v(p + 1, vs[p], t)
        # de stekker meldt (afgerond, 1 V te hoog) als zijn meting 2 V of meer van de vorige melding afwijkt
        mine = round(vs[1] + 1.0)
        if last is None or abs(mine - last) >= 2:
            a.plug_v("sensor.wasdroger_power", float(mine), t)
            last = mine
    vp = a.volt_phase("sensor.wasdroger_power")
    assert vp["n"] >= 6 and vp["phase"] == 2
    r = a.resolve_phase("sensor.wasdroger_power", T0 + 4 * 3600)
    assert r["phase"] == 2 and r["how"] == "spanning"


def test_plugs_reporting_together_share_phase():
    a = mk()
    for e, n in (("sensor.vriezer_power", "Vriezer"), ("sensor.wasdroger_power", "Wasdroger"),
                 ("sensor.koelkast_power", "Koelkast"), ("sensor.airco_power", "Airco")):
        a.plug_seen(e, n, 10.0, T0)
    rnd = random.Random(5)
    for k in range(40):
        t = T0 + k * 900
        a.backfill_volt("sensor.vriezer_power", [(t, 230.0 + k % 2 * 6)])
        a.backfill_volt("sensor.wasdroger_power", [(t + rnd.uniform(0, 4), 230.0 + k % 2 * 6)])
        a.backfill_volt("sensor.koelkast_power", [(t + 400, 231.0 + k % 2 * 6)])
        a.backfill_volt("sensor.airco_power", [(t + 650, 229.0 + k % 2 * 5)])
        if k % 5 == 0:  # het hele net: iedereen tegelijk
            for e in ("sensor.vriezer_power", "sensor.wasdroger_power", "sensor.koelkast_power", "sensor.airco_power"):
                a.backfill_volt(e, [(t + 200 + rnd.uniform(0, 3), 240.0)])
    g = a.volt_groups(T0 + 40 * 900)
    assert g["sensor.wasdroger_power"] == {"sensor.vriezer_power"}
    assert "sensor.koelkast_power" not in g and "sensor.airco_power" not in g
    # vriezer heeft al een fase (uit stroom): wasdroger krijgt hem ook
    a.db.execute("INSERT INTO appl_plug_votes VALUES ('sensor.vriezer_power', 4, 0.1, 0.0, 3.8)")
    r = a.resolve_phase("sensor.wasdroger_power", T0 + 40 * 900)
    assert r["phase"] == 3 and r["how"] == "samen met Vriezer"
    m = {x["eid"]: x for x in a.metered(T0 + 40 * 900)}
    assert m["sensor.wasdroger_power"]["phase"] == 3 and m["sensor.wasdroger_power"]["same_as"] == ["Vriezer"]


def test_voltage_sensors_mapped_to_plug():
    from energymix.engine import volt_sensors
    states = {
        "sensor.vriezer_power": {"state": "30", "attributes": {"unit_of_measurement": "W"}},
        "sensor.vriezer_voltage": {"state": "236", "attributes": {"unit_of_measurement": "V"}},
        "sensor.airco_kantoor_pm_power": {"state": "4", "attributes": {"unit_of_measurement": "W"}},
        "sensor.airco_spanning": {"state": "229.4", "attributes": {"unit_of_measurement": "V"}},
        "sensor.phase_1_voltage_2": {"state": "232.6", "attributes": {"unit_of_measurement": "V"}},
        "sensor.victron_battery_voltage": {"state": "49.0", "attributes": {"unit_of_measurement": "V"}},
    }
    plugs = ["sensor.vriezer_power", "sensor.airco_kantoor_pm_power"]
    dev = {"sensor.airco_kantoor_pm_power": "d1", "sensor.airco_spanning": "d1", "sensor.phase_1_voltage_2": "p1"}
    assert volt_sensors(states, plugs, dev) == {
        "sensor.vriezer_voltage": "sensor.vriezer_power", "sensor.airco_spanning": "sensor.airco_kantoor_pm_power"}


def test_victron_voltage_listener():
    from energymix.victron import Victron
    v = Victron("h", 1883, "abc", "276")
    got = []
    v.voltage_listeners.append(lambda p, x, t: got.append((p, x)))
    v.handle("N/abc/vebus/276/Ac/Out/L2/V", b'{"value": 235.5}', now=T0)
    v.handle("N/abc/vebus/276/Ac/Out/L2/P", b'{"value": 100}', now=T0)
    assert got == [(2, 235.5)]


def _house(a, seconds, plug_eid, plug_phase, plug_on, seed=7, report_every=10, delay=4, each=None):
    """1 s per fase met veel ruis en andere apparaten; de stekker meldt om de ~10 s, iets te laat."""
    rnd = random.Random(seed)
    base = [600.0, 900.0, 400.0]
    others = [0.0, 0.0, 0.0]
    last_rep = -999
    for i in range(seconds):
        t = T0 + i
        if each:
            each(i, t)
        for p in range(3):
            if rnd.random() < 0.002:  # andere apparaten springen (soms groot)
                others[p] = rnd.choice([0.0, 0.0, 40.0, 80.0, 150.0, 600.0, 2000.0])
        pw = plug_on(i)
        for p in range(3):
            w = base[p] + others[p] + rnd.gauss(0, 25) + (pw if p + 1 == plug_phase else 0)
            a.feed(p + 1, w, t)
        if i - last_rep >= report_every and i >= delay:
            a.plug_w(plug_eid, "Vriezer", plug_on(i - delay), t)
            last_rep = i


def test_phase_from_minutes_for_small_fridge_despite_noise():
    a = mk()
    a.plug_seen("sensor.vriezer_power", "Vriezer", 0.0, T0)
    # 35 W, 12 min aan en 18 min uit, 6 uur lang
    _house(a, 6 * 3600, "sensor.vriezer_power", 2, lambda i: 35.0 if (i // 60) % 30 < 12 else 0.0)
    c = a.corr_phase("sensor.vriezer_power")
    assert c["phase"] == 2, c
    r = a.resolve_phase("sensor.vriezer_power", T0 + 6 * 3600)
    assert r["phase"] == 2 and r["how"] == "minuten"


def test_minutes_with_car_changing_are_skipped():
    a = mk()
    a.plug_seen("sensor.x_power", "X", 0.0, T0)
    def car(i, t):  # auto springt elke minuut
        if i % 5 == 0:
            a.zappi_w(t, 7000.0 if (i // 60) % 2 else 1000.0)
    _house(a, 3600, "sensor.x_power", 1, lambda i: 300.0 if (i // 60) % 4 < 2 else 0.0, each=car)
    assert a.corr_phase("sensor.x_power")["n"] == 0


def _probe_house(a, seconds, eid, phase, lamp, seed=11, noise=15.0, t0=T0):
    """Schoon fasesignaal (net - Multi in + Multi uit) met ruis; de stekker meldt om de 10 s het
    gemiddelde van de laatste 10 s, 2 s te laat."""
    rnd = random.Random(seed)
    base = [300.0, 150.0, 500.0]
    seen = []
    for i in range(seconds):
        t = t0 + i
        on = lamp(i)
        seen.append(on)
        for p in range(3):
            a.feed_raw(p + 1, base[p] + rnd.gauss(0, noise) + (on if p + 1 == phase else 0), t)
        if i % 10 == 2 and i >= 12:
            avg = sum(seen[i - 12:i - 2]) / 10
            a.plug_w(eid, "Evi lamp", round(avg, 1), t)


def test_probe_finds_small_lamp():
    a = mk()
    a.plug_seen("sensor.evi_power", "Evi lamp", 0.0, T0)
    a.probe_start("sensor.evi_power", T0)
    # lamp van 20 W, 20 s aan, 20 s uit
    _probe_house(a, 200, "sensor.evi_power", 2, lambda i: 20.0 if (i // 20) % 2 else 0.0)
    res = a.probe_result["sensor.evi_power"]
    assert res["phase"] == 2, res
    r = a.resolve_phase("sensor.evi_power", T0 + 200)
    assert r["phase"] == 2 and r["how"] == "test"


def test_probe_attempts_add_up():
    a = mk()
    a.plug_seen("sensor.evi_power", "Evi lamp", 0.0, T0)
    # 8 W lamp met veel ruis: één poging is te weinig, een paar samen wel
    lamp = lambda i: 8.0 if (i // 20) % 2 else 0.0  # noqa: E731
    results = []
    for k in range(5):
        t0 = T0 + k * 400
        a.probe_start("sensor.evi_power", t0)
        _probe_house(a, 200, "sensor.evi_power", 3, lamp, seed=20 + k, noise=20.0, t0=t0)
        results.append(a.probe_result["sensor.evi_power"])
        if results[-1]["phase"]:
            break
    assert results[0]["phase"] is None and results[-1]["phase"] == 3, results
    assert results[-1]["n"] > results[0]["n"]


def test_victron_house_signal_not_clamped():
    from energymix.victron import Victron
    v = Victron("h", 1883, "abc", "276")
    got = []
    v.house_listeners.append(lambda p, w, t: got.append((p, w)))
    v.handle("N/abc/system/0/Ac/Grid/L2/Power", b'{"value": -300}', now=T0)
    v.handle("N/abc/vebus/276/Ac/ActiveIn/L2/P", b'{"value": -320}', now=T0)
    v.handle("N/abc/vebus/276/Ac/Out/L2/P", b'{"value": -10}', now=T0)
    # net -300, Multi in -320, uit -10: huis (min zon) = -300 + 320 - 10 = 10 W
    assert got == [(2, 10.0)]
