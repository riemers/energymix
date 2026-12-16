"""Victron GX via MQTT: live waarden lezen en (in live mode) instellingen schrijven.

Lezen: de GX publiceert zijn waarden op `N/<portal>/...` zolang er elke ~30 s
een keepalive op `R/<portal>/keepalive` komt. Zo krijgen we zonder extra
HA-entities het netvermogen per fase, het accuvermogen en het aantal fases van
de Multi's.
"""

from __future__ import annotations

import asyncio
import json
import re
import logging
import time

import aiomqtt

log = logging.getLogger(__name__)

KEEPALIVE_SECONDS = 30
STALE_SECONDS = 120  # oudere waarden negeren


class Victron:
    def __init__(self, host: str, port: int, portal_id: str, vebus: str, username: str = "", password: str = ""):
        self.host, self.port = host, port
        self.portal_id, self.vebus = portal_id, vebus
        self.username, self.password = username or None, password or None
        self.values: dict[str, tuple[float, float]] = {}  # pad -> (waarde, tijd)
        self.texts: dict[str, str] = {}  # pad -> tekst (namen, actieve accu-service)
        self.connected = False
        # Wie het verbruik per fase direct wil horen (apparaten herkennen): fn(fase 1..3, W, tijd)
        self.consumption_listeners: list = []
        # En de spanning per fase: fn(fase 1..3, V, tijd)
        self.voltage_listeners: list = []
        # Huisverbruik per fase uit net + Multi's, niet afgekapt: fn(fase 1..3, W, tijd)
        self.house_listeners: list = []
        self._house_last: dict[int, float] = {}

    @property
    def configured(self) -> bool:
        return bool(self.host and self.portal_id)

    def topic(self, kind: str) -> str:
        p = self.portal_id
        return {
            "ess": f"W/{p}/settings/0/Settings/CGwacs/BatteryLife/State",
            "dvcc": f"W/{p}/settings/0/Settings/SystemSetup/MaxChargeCurrent",
            "feed_in": f"W/{p}/vebus/{self.vebus}/Hub4/DisableFeedIn",
            "setpoint": f"W/{p}/settings/0/Settings/CGwacs/AcPowerSetPoint",
            "min_soc": f"W/{p}/settings/0/Settings/CGwacs/BatteryLife/MinimumSocLimit",
        }[kind]

    def setting_path(self, kind: str) -> str | None:
        """Leespad (N/...) van een instelling die we schrijven, voor terugkoppeling."""
        return {
            "ess": "settings/0/Settings/CGwacs/BatteryLife/State",
            "dvcc": "settings/0/Settings/SystemSetup/MaxChargeCurrent",
            "setpoint": "settings/0/Settings/CGwacs/AcPowerSetPoint",
            "min_soc": "settings/0/Settings/CGwacs/BatteryLife/MinimumSocLimit",
        }.get(kind)

    def setting(self, kind: str) -> float | None:
        """Wat de Victron nu werkelijk heeft staan (None: onbekend of niet terug te lezen).

        Instellingen worden alleen bij wijziging gepubliceerd, dus geen verouderingscheck;
        wel alleen zolang de verbinding er is.
        """
        path = self.setting_path(kind)
        if not path or not self.connected:
            return None
        v = self.values.get(path)
        return v[0] if v else None

    async def write(self, kind: str, value: int) -> None:
        async with aiomqtt.Client(self.host, self.port, username=self.username, password=self.password) as c:
            await c.publish(self.topic(kind), json.dumps({"value": value}))
        log.info("MQTT %s <- %s", self.topic(kind), value)

    # ------------------------------------------------------------- lezen
    def _watch(self) -> list[str]:
        p = self.portal_id
        return [
            f"N/{p}/system/0/Ac/Grid/+/Power",
            f"N/{p}/system/0/Dc/Battery/Power",
            f"N/{p}/system/0/Dc/Battery/Soc",
            f"N/{p}/system/0/ActiveBatteryService",
            # ESS: tot waar mag de accu ontladen
            f"N/{p}/settings/0/Settings/CGwacs/BatteryLife/MinimumSocLimit",
            # Wat we zelf schrijven: teruglezen, zodat we zien als iets anders het terugzet
            f"N/{p}/settings/0/Settings/CGwacs/BatteryLife/State",
            f"N/{p}/settings/0/Settings/SystemSetup/MaxChargeCurrent",
            f"N/{p}/settings/0/Settings/CGwacs/AcPowerSetPoint",
            f"N/{p}/system/0/Ac/PvOnGrid/+/Power",
            # Huisverbruik per fase (zonder accu), ~1x per seconde: voor apparaten herkennen
            f"N/{p}/system/0/Ac/Consumption/+/Power",
            f"N/{p}/system/0/Ac/PvOnOutput/+/Power",
            f"N/{p}/vebus/{self.vebus}/Ac/NumberOfPhases",
            # AC-kant van de Multi's: voor het gemeten rendement heen en terug
            f"N/{p}/vebus/{self.vebus}/Ac/ActiveIn/P",
            f"N/{p}/vebus/{self.vebus}/Ac/Out/P",
            # Per fase: wat elke Multi levert (voor de grens bij terugleveren)
            f"N/{p}/vebus/{self.vebus}/Ac/ActiveIn/+/P",
            f"N/{p}/vebus/{self.vebus}/Ac/Out/+/P",
            # Spanning per fase aan de huiskant: om stekkers die hun spanning melden een fase te geven
            f"N/{p}/vebus/{self.vebus}/Ac/Out/+/V",
            f"N/{p}/vebus/{self.vebus}/Energy/+",
            # Alle accu's/monitoren die de GX kent (Lynx Shunt, BMS, ...)
            f"N/{p}/battery/+/Soc",
            f"N/{p}/battery/+/Dc/0/Power",
            f"N/{p}/battery/+/ProductName",
            f"N/{p}/battery/+/CustomName",
        ]

    def handle(self, topic: str, payload: bytes, now: float | None = None) -> None:
        prefix = f"N/{self.portal_id}/"
        if not topic.startswith(prefix):
            return
        try:
            val = json.loads(payload).get("value")
        except (ValueError, AttributeError):
            return
        path = topic[len(prefix):]
        if isinstance(val, bool):
            return
        if isinstance(val, (int, float)):
            t = now if now is not None else time.time()
            self.values[path] = (float(val), t)
            if self.consumption_listeners and path.startswith("system/0/Ac/Consumption/L") and path.endswith("/Power"):
                try:
                    phase = int(path[len("system/0/Ac/Consumption/L")])
                except ValueError:
                    return
                for fn in self.consumption_listeners:
                    fn(phase, float(val), t)
            if self.house_listeners and (path.endswith("/P") or path.endswith("/Power")):
                self._house(path, t)
            vp = f"vebus/{self.vebus}/Ac/Out/L"
            if self.voltage_listeners and path.startswith(vp) and path.endswith("/V"):
                try:
                    phase = int(path[len(vp)])
                except ValueError:
                    return
                for fn in self.voltage_listeners:
                    fn(phase, float(val), t)
        elif isinstance(val, str):
            self.texts[path] = val

    def _house(self, path: str, t: float) -> None:
        """Net - Multi in + Multi uit per fase: wat het huis op die fase gebruikt (min zon), zonder
        de afkapping op 0 en de trage zonnemeter van system/Ac/Consumption. Hooguit 1x per seconde."""
        m = re.match(rf"(?:system/0/Ac/Grid/L(\d)/Power|vebus/{re.escape(self.vebus)}/Ac/(?:ActiveIn|Out)/L(\d)/P)$", path)
        if not m or not self.house_listeners:
            return
        phase = int(m.group(1) or m.group(2))
        if t - self._house_last.get(phase, 0.0) < 0.9:
            return
        vals = [self.values.get(f"system/0/Ac/Grid/L{phase}/Power"),
                self.values.get(f"vebus/{self.vebus}/Ac/ActiveIn/L{phase}/P"),
                self.values.get(f"vebus/{self.vebus}/Ac/Out/L{phase}/P")]
        if any(v is None or t - v[1] > 10 for v in vals):
            return
        self._house_last[phase] = t
        w = vals[0][0] - vals[1][0] + vals[2][0]
        for fn in self.house_listeners:
            fn(phase, w, t)

    def get(self, path: str, now: float | None = None) -> float | None:
        v = self.values.get(path)
        if not v or (now if now is not None else time.time()) - v[1] > STALE_SECONDS:
            return None
        return v[0]

    def grid_phase_w(self) -> list[float | None]:
        return [self.get(f"system/0/Ac/Grid/L{i}/Power") for i in (1, 2, 3)]

    def battery_w(self) -> float | None:
        return self.get("system/0/Dc/Battery/Power")  # Victron: positief = laden

    def soc(self, source: str = "system") -> float | None:
        """SoC van de actieve accumonitor ("system") of van een specifieke ("battery/512")."""
        if source and source != "system":
            return self.get(f"{source}/Soc")
        return self.get("system/0/Dc/Battery/Soc")

    def min_soc(self) -> float | None:
        """Ingesteld ESS-minimum (%): daaronder ontlaadt de Victron niet voor het huis."""
        return self.values.get("settings/0/Settings/CGwacs/BatteryLife/MinimumSocLimit", (None,))[0]

    def pv_w(self) -> float | None:
        vals = [self.get(f"system/0/Ac/{k}/L{i}/Power") for k in ("PvOnGrid", "PvOnOutput") for i in (1, 2, 3)]
        vals = [v for v in vals if v is not None]
        return sum(vals) if vals else None

    def batteries(self) -> list[dict]:
        """Alle accu-services die de GX meldt, met naam, SoC en of het de actieve monitor is."""
        active = self.texts.get("system/0/ActiveBatteryService", "")  # bv. "com.victronenergy.battery/512"
        insts = sorted({p.split("/")[1] for p in [*self.values, *self.texts] if p.startswith("battery/")})
        out = []
        for inst in insts:
            key = f"battery/{inst}"
            name = self.texts.get(f"{key}/CustomName") or self.texts.get(f"{key}/ProductName") or f"Accu {inst}"
            out.append({
                "source": key, "name": name, "soc": self.get(f"{key}/Soc"),
                "power_w": self.get(f"{key}/Dc/0/Power"), "active": active.endswith(f"battery/{inst}"),
            })
        return out

    def vebus_phases(self) -> int | None:
        v = self.values.get(f"vebus/{self.vebus}/Ac/NumberOfPhases")
        return int(v[0]) if v else None

    def inverter_ac_w(self) -> float | None:
        """Wat de Multi's netto aan AC opnemen (+, laden en eigenverbruik) of leveren (-).

        Ingang min uitgang: wat van het net doorloopt naar de AC-uitgang telt zo niet mee.
        """
        a = self.get(f"vebus/{self.vebus}/Ac/ActiveIn/P")
        o = self.get(f"vebus/{self.vebus}/Ac/Out/P")
        return a - o if a is not None and o is not None else None

    def inverter_output_w(self) -> tuple[float | None, list[float | None]]:
        """Wat de Multi's nu leveren (+) of opnemen (-): totaal en per fase (uitgang min ingang)."""
        a = self.inverter_ac_w()
        phases = []
        for i in (1, 2, 3):
            pi = self.get(f"vebus/{self.vebus}/Ac/ActiveIn/L{i}/P")
            po = self.get(f"vebus/{self.vebus}/Ac/Out/L{i}/P")
            phases.append(po - pi if pi is not None and po is not None else None)
        return (-a if a is not None else None), phases

    def inverter_energy_kwh(self) -> tuple[float | None, float | None]:
        """Tellers van de Multi's (kWh): van AC naar de omvormer, en van de omvormer naar AC.

        Tellers veranderen alleen als er stroom loopt, dus hier geen verouderingscheck.
        """
        if not self.connected:
            return None, None
        e = f"vebus/{self.vebus}/Energy/"

        def total(names: tuple[str, ...]) -> float | None:
            vals = [self.values[e + n][0] for n in names if e + n in self.values]
            return sum(vals) if vals else None

        # De GX noemt laden vanaf de AC-uitgang (zon op de uitgang) "OutToInverter"
        return (total(("AcIn1ToInverter", "AcIn2ToInverter", "OutToInverter")),
                total(("InverterToAcIn1", "InverterToAcIn2", "InverterToAcOut")))

    async def run(self) -> None:
        """Abonneer op de live waarden; blijft herverbinden."""
        if not self.configured:
            return
        backoff = 5
        while True:
            try:
                async with aiomqtt.Client(self.host, self.port, username=self.username, password=self.password) as c:
                    for t in self._watch():
                        await c.subscribe(t)
                    self.connected = True
                    backoff = 5
                    log.info("Victron MQTT verbonden (%s)", self.host)
                    ka = asyncio.create_task(self._keepalive(c))
                    try:
                        async for msg in c.messages:
                            self.handle(str(msg.topic), msg.payload if isinstance(msg.payload, bytes) else str(msg.payload).encode())
                    finally:
                        ka.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("Victron MQTT weg (%s), opnieuw over %ss", e, backoff)
            self.connected = False
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 120)

    async def _keepalive(self, c: aiomqtt.Client) -> None:
        while True:
            await c.publish(f"R/{self.portal_id}/keepalive", "")
            await asyncio.sleep(KEEPALIVE_SECONDS)
