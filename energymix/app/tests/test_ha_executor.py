import asyncio
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web

from energymix.config import Config, Control
from energymix.executor import Executor
from energymix.ha import HomeAssistant
from energymix.planner import SlotPlan
from energymix.store import Store


async def fake_ha(calls: list):
    async def ws_handler(req):
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        await ws.send_json({"type": "auth_required"})
        auth = await ws.receive_json()
        assert auth["access_token"] == "tok"
        await ws.send_json({"type": "auth_ok"})
        async for msg in ws:
            m = msg.json()
            if m["type"] == "get_states":
                res = [{"entity_id": "switch.pv", "state": "on"}, {"entity_id": "select.zappi", "state": "Eco+"}]
                await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": res})
            elif m["type"] == "subscribe_events":
                await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": None})
                await ws.send_json({"type": "event", "event": {"data": {
                    "entity_id": "select.zappi", "new_state": {"entity_id": "select.zappi", "state": "Fast"}}}})
            elif m["type"] == "call_service":
                calls.append(m)
                await ws.send_json({"id": m["id"], "type": "result", "success": True, "result": {}})
        return ws

    app = web.Application()
    app.router.add_get("/api/websocket", ws_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}"


def slot(**kw):
    now = datetime.now(timezone.utc)
    return SlotPlan(now, now + timedelta(hours=1), -0.01, **kw, reasons={"pv": "neg", "zappi": "goedkoop"})


async def test_ha_client_and_executor(tmp_path):
    calls: list = []
    runner, url = await fake_ha(calls)
    async with aiohttp.ClientSession() as session:
        ha = HomeAssistant(session, url, "tok")
        changes = []
        ha.on_change(lambda e, s: changes.append((e, s["state"])))
        task = asyncio.create_task(ha.run())
        await asyncio.wait_for(ha.connected.wait(), 5)
        await asyncio.sleep(0.1)
        assert ha.state("switch.pv") == "on"
        assert ha.state("select.zappi") == "Fast"
        assert changes == [("select.zappi", "Fast")]

        store = Store(tmp_path / "t.db")
        cfg = Config(pv_switch_entity="switch.pv", zappi_mode_entity="select.zappi")

        # Shadow: niets aanroepen, wel loggen
        ex = Executor(cfg, ha, None, store)
        acts = await ex.apply(slot(pv_on=False, zappi_mode="Fast"))
        assert not calls
        assert {a.component: a.executed for a in acts} == {"pv": False, "zappi": False}
        assert len(store.decisions()) == 2

        # Live pv: alleen wat afwijkt (zappi staat al op Fast)
        cfg.control = Control(pv=True, zappi=True)
        acts = await ex.apply(slot(pv_on=False, zappi_mode="Fast"))
        assert [c["service"] for c in calls] == ["turn_off"]
        assert calls[0]["target"] == {"entity_id": "switch.pv"}
        task.cancel()
    await runner.cleanup()


def test_supervisor_token_from_s6_env(tmp_path, monkeypatch):
    from energymix import ha as ha_mod

    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    monkeypatch.delenv("HASSIO_TOKEN", raising=False)
    monkeypatch.setattr(ha_mod, "S6_ENV", tmp_path)
    assert ha_mod.supervisor_token() == ""
    (tmp_path / "SUPERVISOR_TOKEN").write_text("abc\n")
    assert ha_mod.supervisor_token() == "abc"
    monkeypatch.setenv("SUPERVISOR_TOKEN", "env")
    assert ha_mod.supervisor_token() == "env"


async def test_restore_defaults_only_for_live_components(tmp_path):
    class FakeVictron:
        configured = True

        def __init__(self):
            self.writes = []

        async def write(self, kind, value):
            self.writes.append((kind, value))

    v = FakeVictron()
    cfg = Config(control=Control(ess=True, setpoint=True, dvcc=False), grid_setpoint_default_w=50)
    ex = Executor(cfg, None, v, Store(tmp_path / "t.db"))
    ex._last_written["setpoint"] = (-4000, 0)  # was aan het terugleveren
    await ex.restore_defaults("test")
    assert sorted(v.writes) == [("ess", 10), ("setpoint", 50)]  # dvcc niet live: niet aanraken


async def test_master_off_restores_once(tmp_path):
    from energymix.engine import Engine

    e = Engine(Config(control=Control(ess=True)), None, Store(tmp_path / "t.db"))
    calls = []

    async def fake_restore(why):
        calls.append(why)

    e.executor.restore_defaults = fake_restore
    e.ha.connected.set()
    e.base_cfg.create_helpers = False
    master = "input_boolean.energymix_aansturen"
    e.ha.states = {master: {"state": "off"}}
    await e._helpers()  # eerste keer uit: niets terugzetten (was al uit)
    assert calls == []
    e.ha.states[master]["state"] = "on"
    await e._helpers()
    e.ha.states[master]["state"] = "off"
    await e._helpers()
    assert calls == ["Aansturen uitgezet"]


async def test_boost_switches_itself_off(tmp_path):
    from energymix.engine import Engine
    from energymix.planner import State

    e = Engine(Config(car_boost=True), None, Store(tmp_path / "t.db"))
    calls = []

    async def fake_call(domain, service, entity_id, data=None):
        calls.append((service, entity_id, data))

    e.ha.call_service = fake_call
    # Aangezet vóór het insteken: niet meteen uit
    e.state = State(zappi_plug="EV Disconnected")
    await e._boost_auto_off()
    assert calls == [] and e.cfg.car_boost
    # Ingestoken, laadt, dan vol: uit
    e.state = State(zappi_plug="EV Connected", zappi_status="Charging")
    await e._boost_auto_off()
    assert calls == []
    e.state = State(zappi_plug="EV Connected", zappi_status="Complete")
    await e._boost_auto_off()
    assert calls == [("select_option", "input_select.energymix_auto_laden", {"option": "Goedkoopst"})]
    assert not e.cfg.car_boost


class ReadbackVictron:
    """Victron die terugmeldt wat er staat, zoals de GX via MQTT."""

    configured = True

    def __init__(self):
        self.writes = []
        self.now: dict[str, float] = {}

    async def write(self, kind, value):
        self.writes.append((kind, value))
        self.now[kind] = float(value)

    def setting(self, kind):
        return self.now.get(kind)


async def test_ess_reset_by_someone_else_is_written_again(tmp_path):
    from energymix import executor as ex_mod

    v = ReadbackVictron()
    cfg = Config(control=Control(ess=True, dvcc=True))
    ex = Executor(cfg, None, v, Store(tmp_path / "t.db"))
    sp = slot(ess_state=9, dvcc_current=40)
    await ex.apply(sp)
    assert v.writes == [("ess", 9), ("dvcc", 40)]

    # Node-RED zet de ESS terug op zelfverbruik; binnen de echo-tijd nog niets doen
    v.now["ess"] = 10.0
    assert await ex.enforce() == []
    for k in list(ex._last_written):
        val, _ = ex._last_written[k]
        ex._last_written[k] = (val, 0)  # lang geleden geschreven
    done = await ex.enforce()
    assert [(a.component, a.desired, a.actual) for a in done] == [("ess", 9, 10.0)]
    assert v.writes[-1] == ("ess", 9)
    assert ex.overrides[-1]["component"] == "ess" and ex.overrides[-1]["found"] == 10
    assert "teruggezet" in done[0].reason

    # Alles klopt: niets schrijven, ook niet bij het volgende kwartier
    n = len(v.writes)
    ex._last_written = {k: (val, 0) for k, (val, _) in ex._last_written.items()}
    assert await ex.enforce() == []
    await ex.apply(sp)
    assert len(v.writes) == n

    # Het volgende kwartier ziet het ook zonder enforce
    v.now["ess"] = 10.0
    await ex.apply(sp)
    assert v.writes[-1] == ("ess", 9)
    assert ex_mod.ECHO_SECONDS > 0


async def test_enforce_ignores_shadow_mode(tmp_path):
    v = ReadbackVictron()
    ex = Executor(Config(control=Control(ess=False)), None, v, Store(tmp_path / "t.db"))
    await ex.apply(slot(ess_state=9))
    v.now["ess"] = 10.0
    assert await ex.enforce() == []
    assert v.writes == []


async def test_victron_substates_of_self_consumption_are_not_an_override(tmp_path):
    # Bij lage SoC zet de Victron zelf 10 -> 11 (en 12 bij bijladen); dat is geen ingreep van buiten
    v = ReadbackVictron()
    ex = Executor(Config(control=Control(ess=True)), None, v, Store(tmp_path / "t.db"))
    await ex.apply(slot(ess_state=10))
    assert v.writes == [("ess", 10)]
    ex._last_written = {k: (val, 0) for k, (val, _) in ex._last_written.items()}
    for state in (11.0, 12.0):
        v.now["ess"] = state
        assert await ex.enforce() == []
        await ex.apply(slot(ess_state=10))
    assert v.writes == [("ess", 10)]
    assert ex.overrides == []
    # Laden (9) wil wel echt 9 hebben
    await ex.apply(slot(ess_state=9))
    assert v.writes[-1] == ("ess", 9)


async def test_override_reason_does_not_pile_up(tmp_path):
    v = ReadbackVictron()
    ex = Executor(Config(control=Control(ess=True)), None, v, Store(tmp_path / "t.db"))
    sp = slot(ess_state=9)
    sp.reasons["ess"] = "laden van het net"
    await ex.apply(sp)
    for _ in range(3):
        v.now["ess"] = 10.0
        ex._last_written = {k: (val, 0) for k, (val, _) in ex._last_written.items()}
        done = await ex.enforce()
    assert done[0].reason == "teruggezet, Victron stond op 10 (iets anders veranderde het): laden van het net"


def test_live_refresh_follows_ha_without_regulator(tmp_path):
    """Het dashboard ziet nieuwe metingen binnen een paar seconden, los van de regelaar."""
    from energymix.engine import Engine

    e = Engine(Config(pv_power_entity="sensor.pv"), None, Store(tmp_path / "t.db"))
    e.ha.connected.set()
    e.ha.states = {"sensor.pv": {"state": "1200", "attributes": {"unit_of_measurement": "W"}}}
    e.refresh_live()
    assert e.live()["pv_w"] == 1200 and e.live()["state_at"]
    e.ha.states["sensor.pv"]["state"] = "3400"
    e.refresh_live()
    assert e.live()["pv_w"] == 3400
    assert e.executor._last_desired.get("dvcc") is None  # niets aangestuurd


async def test_zappi_that_ignores_commands_is_reported(tmp_path, monkeypatch):
    """7-8 dec 2026: myenergi stond stil, HA sprong na elke opdracht terug en de auto laadde niet."""
    from energymix import executor as ex_mod

    class FakeHA:
        def __init__(self):
            self.states = {"select.zappi": {"state": "Fast"}}  # stilstaande waarde uit myenergi
            self.calls, self.commands = [], []

        def state(self, e):
            return self.states.get(e, {}).get("state", "")

        async def call_service(self, *a):
            self.calls.append(a)

        async def command(self, payload):
            self.commands.append(payload)

    clock = [1000.0]
    monkeypatch.setattr(ex_mod.time, "time", lambda: clock[0])
    ha = FakeHA()
    cfg = Config(zappi_mode_entity="select.zappi", control=Control(zappi=True))
    ex = Executor(cfg, ha, None, Store(tmp_path / "t.db"))
    for i in range(ex_mod.ZAPPI_STUCK_WRITES - 1):
        await ex.apply(slot(zappi_mode="Eco+"))
        clock[0] += 60
    assert ex.zappi_stuck is None and not ha.commands
    await ex.apply(slot(zappi_mode="Eco+"))
    assert ex.zappi_stuck["desired"] == "Eco+" and ex.zappi_stuck["shown"] == "Fast"
    assert ha.commands[-1]["service"] == "create"

    # Nacht: plan wil Fast en de stilstaande waarde is toevallig Fast: niets nieuws, melding blijft
    clock[0] += 60
    await ex.apply(slot(zappi_mode="Fast"))
    assert ex.zappi_stuck is not None

    # Zappi weer online: geschreven stand blijft staan na de volgende poll -> melding weg
    clock[0] += 60
    await ex.apply(slot(zappi_mode="Eco+"))
    ha.states["select.zappi"]["state"] = "Eco+"
    clock[0] += 30
    await ex.apply(slot(zappi_mode="Eco+"))
    assert ex.zappi_stuck is not None  # te kort na schrijven om het te weten
    clock[0] += 90
    await ex.apply(slot(zappi_mode="Eco+"))
    assert ex.zappi_stuck is None
    assert ha.commands[-1]["service"] == "dismiss"
