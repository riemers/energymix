"""Executor: zet alleen wat afwijkt, en alleen voor onderdelen die live staan.

In shadow mode wordt niets geschreven; wel wordt elke wijziging in het gewenste
gedrag gelogd, zodat je kunt vergelijken met wat Node-RED doet.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from .config import Config
from .ha import HomeAssistant
from .planner import SlotPlan
from .store import Store
from .victron import Victron

log = logging.getLogger(__name__)

REASSERT_SECONDS = 3600  # Victron-instellingen zonder terugkoppeling eens per uur opnieuw zetten
ECHO_SECONDS = 20  # zo lang na schrijven nog niet teruglezen: de GX moet de nieuwe waarde eerst melden
READBACK = ("ess", "dvcc", "setpoint", "min_soc")  # instellingen die we van de Victron terug kunnen lezen
OVERRIDE_PREFIX = "teruggezet, Victron stond op "
# ESS BatteryLife/State: 10 = "Optimized zonder BatteryLife". De Victron schakelt zelf naar 11
# (accu op minimum-SoC) en 12 (bijladen vanaf minimum) en weer terug. Dat zijn dus geen
# afwijkingen van wat wij schreven: voor ons zijn 10, 11 en 12 hetzelfde.
ESS_SAME = ({10, 11, 12},)
# Zo vaak achter elkaar dezelfde Zappi-stand schrijven zonder dat hij blijft staan: dan komt de
# opdracht niet aan. Zo ging het op 7-8 december 2026: de myenergi-gegevens in HA stonden al sinds
# 00:15 stil, HA sprong na elke opdracht binnen een minuut terug naar de oude stand en de auto laadde
# 's nachts niet, zonder dat iemand het zag.
ZAPPI_STUCK_WRITES = 5
ZAPPI_NOTIFY_ID = "energymix_zappi_reageert_niet"
ZAPPI_SETTLE_SECONDS = 90  # HA toont na schrijven meteen de nieuwe stand; pas na de volgende myenergi-poll weten we het


@dataclass
class Action:
    component: str
    desired: object
    actual: object
    reason: str
    live: bool
    executed: bool = False
    error: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class Executor:
    def __init__(self, cfg: Config, ha: HomeAssistant, victron: Victron, store: Store):
        self.cfg, self.ha, self.victron, self.store = cfg, ha, victron, store
        self._last_desired: dict[str, object] = {}
        self._last_written: dict[str, tuple[object, float]] = {}
        self.last_actions: list[Action] = []
        self.overrides: list[dict] = []  # keren dat iets anders onze Victron-instelling veranderde
        self._zappi_streak: dict = {"desired": None, "count": 0, "since": 0.0}
        self.zappi_stuck: dict | None = None
        self._floor_ratchet: int | None = None  # bodem: minimum dat we zetten zolang de accu er nog onder zit  # Zappi neemt opdrachten niet aan (zie ZAPPI_STUCK_WRITES)

    def live(self, component: str, master: bool = True) -> bool:
        return master and getattr(self.cfg.control, component, False)

    def actions_for(self, sp: SlotPlan, master: bool = True, dvcc: tuple[int | None, str] | None = None,
                    setpoint: tuple[int | None, str] | None = None) -> list[Action]:
        c, r = self.cfg, sp.reasons
        actions: list[Action] = []
        if sp.pv_on is not None:
            desired = "on" if sp.pv_on else "off"
            actions.append(Action("pv", desired, self.ha.state(c.pv_switch_entity), r.get("pv", ""), self.live("pv", master)))
        if sp.zappi_mode is not None:
            actions.append(Action("zappi", sp.zappi_mode, self.ha.state(c.zappi_mode_entity), r.get("zappi", ""), self.live("zappi", master)))
        if sp.ess_state is not None:
            actions.append(Action("ess", sp.ess_state, self._actual("ess"), r.get("ess", ""), self.live("ess", master)))
        if sp.dvcc_current is not None:
            value, why = dvcc if dvcc and dvcc[0] is not None else (sp.dvcc_current, r.get("dvcc", ""))
            actions.append(Action("dvcc", value, self._actual("dvcc"), why, self.live("dvcc", master)))
        if sp.setpoint_w is not None:
            value, why = setpoint if setpoint and setpoint[0] is not None else (sp.setpoint_w, r.get("setpoint", ""))
            actions.append(Action("setpoint", value, self._actual("setpoint"), why, self.live("setpoint", master)))
        if sp.feed_in_disabled is not None:
            actions.append(Action("feed_in", sp.feed_in_disabled, self._written("feed_in"), r.get("feed_in", ""), self.live("feed_in", master)))
        return actions

    async def apply(self, sp: SlotPlan, master: bool = True, dvcc: tuple[int | None, str] | None = None,
                    setpoint: tuple[int | None, str] | None = None) -> list[Action]:
        actions = self.actions_for(sp, master, dvcc, setpoint)
        for a in actions:
            await self._run(a)
        self.last_actions = actions
        return actions

    async def apply_dvcc(self, value: int, reason: str, master: bool = True) -> Action:
        """Tussentijdse DVCC-aanpassing door de regelaar."""
        a = Action("dvcc", value, self._actual("dvcc"), reason, self.live("dvcc", master))
        await self._run(a)
        self.last_actions = [x for x in self.last_actions if x.component != "dvcc"] + [a]
        return a

    async def apply_floor(self, master: bool = True, soc: float | None = None) -> Action | None:
        """Bodem: het ESS-minimum van de Victron op de ingestelde waarde houden.

        Zit de accu er nog onder, dan niet meteen de bodem zetten: de Victron laadt dan zelf direct
        bij, ook als de stroom duur is (zo ging het op 16 dec 2026: van 1% meteen laden om 09:00).
        Dan het minimum op de huidige stand, en mee omhoog als de accu (goedkoop, volgens plan)
        voller wordt, tot de bodem. Mag alleen als de ESS-stand live staat. Bij uitzetten wordt het
        niet teruggezet: een hogere bodem is altijd veilig.
        """
        floor = self.cfg.battery_floor_pct
        if not floor or floor <= 0:
            return None
        value = int(round(min(50.0, floor)))
        why = f"bodem: accu niet verder ontladen dan {value}%"
        if soc is not None and soc < value:
            # Alleen omhoog: zakt de stand een fractie (meetruis, rond het minimum), dan niet mee omlaag
            value = min(value, max(0, int(soc), self._floor_ratchet or 0))
            self._floor_ratchet = value
            why = (f"bodem {int(round(floor))}%, accu staat op {soc:.0f}%: minimum op {value}% zodat de Victron "
                   "niet meteen (duur) bijlaadt; gaat mee omhoog als de accu voller wordt")
        else:
            self._floor_ratchet = None
        a = Action("min_soc", value, self._actual("min_soc"), why, self.live("ess", master))
        await self._run(a)
        self.last_actions = [x for x in self.last_actions if x.component != "min_soc"] + [a]
        return a

    async def apply_setpoint(self, value: int, reason: str, master: bool = True) -> Action:
        """Tussentijdse aanpassing van de teruglevering (Multi's onder hun grens houden)."""
        a = Action("setpoint", value, self._actual("setpoint"), reason, self.live("setpoint", master))
        await self._run(a)
        self.last_actions = [x for x in self.last_actions if x.component != "setpoint"] + [a]
        return a

    async def enforce(self, master: bool = True) -> list[Action]:
        """Tussendoor: staat de Victron nog op wat wij willen? Zo niet, direct terugzetten.

        Iets anders (bv. een Node-RED flow) kan de ESS-stand of laadstroom veranderen.
        Zonder deze controle bleef de add-on denken dat de accu laadt tot het volgende
        kwartier of zelfs een uur later.
        """
        done = []
        for a in list(self.last_actions):
            if a.component not in READBACK or not a.live or not master or self._echo_pending(a.component):
                continue
            actual = self._readback(a.component)
            if actual is None or _same(a.component, actual, a.desired):
                continue
            why = f"{OVERRIDE_PREFIX}{_fmt(actual)} (iets anders veranderde het): {_base_reason(a.reason)}"
            b = Action(a.component, a.desired, actual, why, a.live)
            await self._run(b)
            self.last_actions = [b if x is a else x for x in self.last_actions]
            done.append(b)
        return done

    async def _run(self, a: Action) -> None:
        if a.live:
            try:
                a.executed = await self._execute(a)
            except Exception as e:  # noqa: BLE001
                a.error = str(e)
                log.error("Uitvoeren %s mislukt: %s", a.component, e)
        if self._last_desired.get(a.component) != a.desired or a.executed:
            self.store.log_decision(a.component, a.desired, a.actual, a.reason, a.executed)
            log.info("%s %s -> %s (%s)", "LIVE" if a.live else "SHADOW", a.component, a.desired, a.reason)
        self._last_desired[a.component] = a.desired

    async def restore_defaults(self, why: str) -> list[Action]:
        """Zet de Victron terug naar veilige standaardwaarden (alleen onderdelen die live mochten).

        Gebruikt bij het uitzetten van "Aansturen" en bij stoppen van de add-on, zodat
        de Victron niet blijft terugleveren, bewaren of van het net laden.
        """
        c = self.cfg
        defaults = {
            "ess": 10,  # zelfverbruik
            "dvcc": c.dvcc_max_charge_current,
            "setpoint": int(c.grid_setpoint_default_w),
            "feed_in": 1,  # alleen critical loads
        }
        done = []
        for comp, value in defaults.items():
            if not getattr(c.control, comp, False):
                continue
            a = Action(comp, value, self._written(comp), f"standaardwaarde terug: {why}", True)
            self._last_written.pop(comp, None)  # altijd schrijven
            await self._run(a)
            done.append(a)
        return done

    async def _zappi_written(self, desired: object, shown: object) -> None:
        """Telt hoe vaak we dezelfde stand schrijven zonder dat hij blijft staan."""
        st = self._zappi_streak
        if st["desired"] != desired:
            self._zappi_streak = st = {"desired": desired, "count": 0, "since": time.time()}
        st["count"] += 1
        st["at"] = time.time()
        if st["count"] < ZAPPI_STUCK_WRITES:
            return
        first = self.zappi_stuck is None
        self.zappi_stuck = {"since": st["since"], "desired": desired, "shown": shown, "count": st["count"]}
        if first:
            log.warning("Zappi neemt de opdracht niet aan: %s keer %s gezet, HA blijft %s zeggen. "
                        "Staat de Zappi offline bij myenergi?", st["count"], desired, shown)
            await self._notify(
                "Energymix: Zappi reageert niet",
                f"Energymix zet de Zappi al {st['count']} keer op {desired}, maar Home Assistant springt steeds "
                f"terug naar {shown}. Waarschijnlijk is de Zappi offline bij myenergi (de gegevens in HA staan "
                "stil). De auto laadt dan niet volgens plan. Kijk in de myenergi-app of de Zappi online is, "
                "of herstart de Zappi/hub.")

    async def _zappi_held(self, desired: object) -> None:
        """De Zappi staat al goed. Alleen als dat de stand is die wij schreven, is hij weer bereikbaar.

        Stond de oude (stilstaande) waarde toevallig al goed, dan weten we niets nieuws.
        """
        st = self._zappi_streak
        if st["desired"] != desired or not st["count"] or time.time() - st.get("at", 0) < ZAPPI_SETTLE_SECONDS:
            return
        self._zappi_streak = {"desired": None, "count": 0, "since": 0.0}
        if self.zappi_stuck is not None:
            log.info("Zappi neemt opdrachten weer aan (%s blijft staan)", desired)
            self.zappi_stuck = None
            await self._notify(None, None)

    async def _notify(self, title: str | None, message: str | None) -> None:
        try:
            if title is None:
                await self.ha.command({"type": "call_service", "domain": "persistent_notification",
                                       "service": "dismiss", "service_data": {"notification_id": ZAPPI_NOTIFY_ID}})
            else:
                await self.ha.command({"type": "call_service", "domain": "persistent_notification",
                                       "service": "create", "service_data": {
                                           "notification_id": ZAPPI_NOTIFY_ID, "title": title, "message": message}})
        except Exception as e:  # noqa: BLE001
            log.warning("HA-melding Zappi mislukt: %s", e)

    def _written(self, kind: str):
        v = self._last_written.get(kind)
        return v[0] if v else None

    def _readback(self, kind: str) -> float | None:
        getter = getattr(self.victron, "setting", None)
        return getter(kind) if getter and kind in READBACK else None

    def _actual(self, kind: str):
        """Wat de Victron nu heeft: teruggelezen, anders wat we het laatst schreven."""
        v = self._readback(kind)
        return v if v is not None else self._written(kind)

    def _echo_pending(self, kind: str) -> bool:
        last = self._last_written.get(kind)
        return bool(last and time.time() - last[1] < ECHO_SECONDS)

    def _note_override(self, kind: str, found: float, desired: object) -> None:
        log.warning("Victron %s stond op %s in plaats van %s: iets anders (bv. Node-RED) heeft het veranderd, "
                    "zet het terug", kind, _fmt(found), desired)
        self.overrides = [*self.overrides, {"ts": time.time(), "component": kind, "found": _fmt(found),
                                            "desired": desired}][-20:]

    async def _execute(self, a: Action) -> bool:
        if a.component == "pv":
            if a.actual == a.desired:
                return False
            await self.ha.call_service("switch", f"turn_{a.desired}", self.cfg.pv_switch_entity)
            return True
        if a.component == "zappi":
            if a.actual == a.desired:
                await self._zappi_held(a.desired)
                return False
            await self.ha.call_service("select", "select_option", self.cfg.zappi_mode_entity, {"option": a.desired})
            await self._zappi_written(a.desired, a.actual)
            return True
        last = self._last_written.get(a.component)
        actual = None if self._echo_pending(a.component) else self._readback(a.component)
        if actual is not None:
            # Teruggelezen: alleen schrijven als de Victron iets anders heeft staan
            if _same(a.component, actual, a.desired):
                return False
            if last and last[0] == a.desired:
                self._note_override(a.component, actual, a.desired)
        elif last and last[0] == a.desired and time.time() - last[1] < REASSERT_SECONDS:
            # Geen terugkoppeling: schrijven bij wijziging of eens per uur
            return False
        if not self.victron.configured:
            raise RuntimeError("MQTT/Victron niet geconfigureerd")
        await self.victron.write(a.component, int(a.desired))
        self._last_written[a.component] = (a.desired, time.time())
        return True


def _same(kind: str, actual: float, desired: object) -> bool:
    try:
        a, d = float(actual), float(desired)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if abs(a - d) < 0.5:
        return True
    if kind == "ess":
        return any(round(a) in g and round(d) in g for g in ESS_SAME)
    return False


def _base_reason(reason: str) -> str:
    """De oorspronkelijke reden, zonder eerdere 'teruggezet ...'-voorvoegsels."""
    while reason.startswith(OVERRIDE_PREFIX) and "): " in reason:
        reason = reason.split("): ", 1)[1]
    return reason


def _fmt(v: float) -> object:
    return int(v) if float(v).is_integer() else v
