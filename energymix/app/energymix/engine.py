"""Collector → Planner → Executor, plus de snelle regelaar en metingen."""

from __future__ import annotations

import asyncio
import os
import logging
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiohttp

from . import helpers, widget
from .config import Config
from .appliances import Appliances
from .carlearn import CarLearner, discover, parse_time_to_full
from .discovery import suggest
from .executor import Executor
from .forecast import house_per_slot, pv_per_slot
from .ha import HomeAssistant
from .phases import headroom_a, victron_phase_idx
from .planner import FULL_SOC, CarState, Forecast, Plan, State, floor_pct, make_plan, plan_floor_pct
from .prices import PriceSlot, slot_at
from .regulator import ExportRegulator, Regulator
from .store import Store
from .story import tell
from .tibber import fetch_prices
from . import energyzero
from .victron import Victron

log = logging.getLogger(__name__)

SAMPLE_SECONDS = 60
ARCHIVE_SECONDS = 3600  # metingen per minuut → blijvend archief per kwartier
# Live waarden voor het dashboard: HA en de Victron sturen hun metingen direct door,
# dus de toestand vaker opnieuw opbouwen dan de regelaar (die blijft op regulator_seconds)
LIVE_SECONDS = 2
PUBLISH_PREFIX = "energymix"
PRICE_RETRY_AFTER_13 = 60  # s tussen pogingen zolang de prijzen van morgen ontbreken
# Geen apparaat-stroommeters: totalen van het huis, net, zon, accu en auto
PLUG_EXCLUDE = ("victron", "envoy", "tibber", "zappi", "myenergi", "energymix", "inverter", "grid", "netto", "net_",
                "solar", "zon", "pv", "battery", "accu", "verbruik", "consumption", "production", "p1", "dsmr",
                "phase", "fase", "total", "totaal", "average", "max_power", "min_power", "forecast", "estimated",
                "power_usage", "power meter", "house_power", "home_power", "charger", "laadpaal")
PLUG_BACKFILL_DAYS = 7



def volt_sensors(states: dict, plugs: list[str], device_of: dict) -> dict[str, str]:
    """Spanningssensoren (V, rond 230) die bij een stekker horen: zelfde apparaat, of zelfde naam."""
    plugset = set(plugs)
    by_dev: dict[str, list[str]] = {}
    for p in plugs:
        if device_of.get(p):
            by_dev.setdefault(device_of[p], []).append(p)
    out = {}
    for eid, st in states.items():
        if not eid.startswith("sensor.") or eid in plugset:
            continue
        attrs = st.get("attributes") or {}
        if str(attrs.get("unit_of_measurement", "")) != "V":
            continue
        try:
            if not 195 <= float(st.get("state")) <= 260:
                continue
        except (TypeError, ValueError):
            continue
        cands = by_dev.get(device_of.get(eid) or "", [])
        if not cands:
            base = eid.rsplit("_voltage", 1)[0] if "_voltage" in eid else None
            cands = [p for p in plugs if base and p.startswith(base + "_")]
        if not cands:
            continue
        out[eid] = max(cands, key=lambda p: len(os.path.commonprefix([p, eid])))
    return out

class Engine:
    def __init__(self, cfg: Config, session: aiohttp.ClientSession, store: Store):
        self.base_cfg = cfg
        self.cfg = cfg
        self.session, self.store = session, store
        self.ha = HomeAssistant(session, cfg.ha_url, cfg.ha_token)
        self.victron = Victron(
            cfg.mqtt_host, cfg.mqtt_port, cfg.victron_portal_id, cfg.victron_vebus_instance,
            cfg.mqtt_username, cfg.mqtt_password,
        )
        self.appliances = Appliances(store.db, ZoneInfo(cfg.timezone))
        self.victron.consumption_listeners.append(self._on_consumption)
        self.victron.voltage_listeners.append(self._on_voltage)
        self.victron.house_listeners.append(self._on_house)
        self.volt_map: dict[str, str] = {}  # spanningssensor van een stekker -> zijn stroommeter
        self.executor = Executor(cfg, self.ha, self.victron, store)
        self.regulator = Regulator(cfg)
        self.export_regulator = ExportRegulator(cfg)
        self.learner = CarLearner(store)
        self.car_entities: dict[str, dict[str, str]] = {}
        self.prices: list[PriceSlot] = []
        self.prices_fetched = 0.0
        self.provisional_since: datetime | None = None  # sinds wanneer morgen voorlopig van EnergyZero komt
        self._ez_entry: str | None = None
        self.price_markup: float | None = None  # geleerde Tibber-opslag boven de beursprijs (€/kWh)
        self._markup_day: str | None = None
        self.plan: Plan | None = None
        self.state: State | None = None
        self.story: list[str] = []
        self.helper_values: dict = {}
        self.master = True
        self.errors: list[str] = []
        self.stats_cache: tuple[float, dict] | None = None
        self.house_info: dict = {}
        self._profile: tuple[float, dict[int, float]] | None = None
        self._helpers_checked = False
        self._wake = asyncio.Event()
        self._last_sample = 0.0
        self._last_archive = 0.0
        self.sources: dict[str, str] = {}
        self._soc_warned = False
        self.state_at: datetime | None = None
        self._master_seen = False
        self._boost_plugged = False
        self.battery_boost: dict | None = store.get_kv("battery_boost")  # "bijladen"-knop
        self._last_full: tuple[float, str | None] = (0.0, None)
        self.ha.on_change(self._on_ha_change)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.cfg.timezone)

    # ------------------------------------------------------------ toestand
    @property
    def watched(self) -> set[str]:
        c = self.cfg
        ents = {
            c.carcharger_select_entity, c.vannacht_entity, c.zappi_plug_entity,
            c.zappi_status_entity, c.zappi_mode_entity,
        }
        for car in c.cars:
            ents |= {car.cable_entity, car.location_entity}
        ents |= {h.entity_id for h in helpers.HELPERS}
        return {e for e in ents if e}

    def _plug_candidate(self, entity_id: str, new: dict) -> bool:
        """Een stroommeter van één apparaat (stekker, schakelaar met meting), geen totaalmeter."""
        if not entity_id.startswith("sensor."):
            return False
        attrs = new.get("attributes") or {}
        if str(attrs.get("unit_of_measurement", "")).lower() not in {"w", "kw"}:
            return False
        c = self.cfg
        if entity_id in {c.pv_power_entity, c.grid_power_entity, c.battery_power_entity, c.house_power_entity,
                         c.zappi_power_entity, c.grid_l1_entity, c.grid_l2_entity, c.grid_l3_entity}:
            return False
        low = (entity_id + " " + str(attrs.get("friendly_name", ""))).lower()
        return not any(k in low for k in PLUG_EXCLUDE)

    async def _plugs_init(self) -> None:
        """Alle stroommeters van apparaten meteen tonen, met hun verbruik van de afgelopen week uit HA."""
        await self.ha.connected.wait()
        now = time.time()
        plugs = []
        for eid, st in list(self.ha.states.items()):
            if not self._plug_candidate(eid, st):
                continue
            attrs = st.get("attributes") or {}
            try:
                w = float(st.get("state"))
                if str(attrs.get("unit_of_measurement", "")).lower() == "kw":
                    w *= 1000
            except (TypeError, ValueError):
                w = None
            self.appliances.plug_seen(eid, str(attrs.get("friendly_name") or eid), w, now)
            plugs.append(eid)
        log.info("Apparaten: %d stroommeters gevonden", len(plugs))
        await self._volt_init(plugs)
        start = datetime.fromtimestamp(now - PLUG_BACKFILL_DAYS * 86400, timezone.utc).isoformat()
        for eid in plugs:
            if self.appliances.has_plug_history(eid):
                continue
            try:
                res = await self.ha._call({
                    "type": "history/history_during_period", "start_time": start, "entity_ids": [eid],
                    "minimal_response": True, "no_attributes": True, "significant_changes_only": False,
                })
            except Exception as e:  # noqa: BLE001
                log.debug("Geschiedenis %s niet op te halen: %s", eid, e)
                continue
            unit = str(self.ha.attributes(eid).get("unit_of_measurement", "")).lower()
            pts = []
            for row in (res or {}).get(eid, []):
                try:
                    w = float(row.get("s"))
                except (TypeError, ValueError):
                    continue
                t = row.get("lu") or row.get("lc")
                if isinstance(t, (int, float)):
                    pts.append((float(t), w * (1000 if unit == "kw" else 1)))
            if pts:
                self.appliances.backfill_plug(eid, pts, now)
            await asyncio.sleep(0.2)

    async def _volt_init(self, plugs: list[str]) -> None:
        """Stekkers die ook hun spanning melden: koppel die aan hun stroommeter en haal de week op."""
        try:
            reg = await self.ha._call({"type": "config/entity_registry/list"}) or []
        except Exception as e:  # noqa: BLE001
            log.debug("Entiteitenregister niet op te halen: %s", e)
            reg = []
        dev = {r.get("entity_id"): r.get("device_id") for r in reg if isinstance(r, dict)}
        self.volt_map = volt_sensors(self.ha.states, plugs, dev)
        if self.volt_map:
            log.info("Apparaten: %d stekkers melden ook hun spanning", len(self.volt_map))
        now = time.time()
        start = datetime.fromtimestamp(now - PLUG_BACKFILL_DAYS * 86400, timezone.utc).isoformat()
        for veid, peid in self.volt_map.items():
            if self.appliances.has_volt_history(peid):
                continue
            try:
                res = await self.ha._call({
                    "type": "history/history_during_period", "start_time": start, "entity_ids": [veid],
                    "minimal_response": True, "no_attributes": True, "significant_changes_only": False,
                })
            except Exception as e:  # noqa: BLE001
                log.debug("Geschiedenis %s niet op te halen: %s", veid, e)
                continue
            pts = []
            for row in (res or {}).get(veid, []):
                try:
                    v = float(row.get("s"))
                except (TypeError, ValueError):
                    continue
                t = row.get("lu") or row.get("lc")
                if isinstance(t, (int, float)):
                    pts.append((float(t), v))
            self.appliances.backfill_volt(peid, pts[1:])  # de eerste is de stand bij het begin, geen melding
            await asyncio.sleep(0.2)

    def _on_house(self, phase: int, w: float, t: float) -> None:
        try:
            self.appliances.feed_raw(phase, w, t)
        except Exception:  # noqa: BLE001
            log.exception("Fase-signaal verwerken mislukt")

    def _on_voltage(self, phase: int, v: float, t: float) -> None:
        try:
            self.appliances.phase_v(phase, v, t)
        except Exception:  # noqa: BLE001
            log.exception("Spanning verwerken mislukt")

    def _on_ha_change(self, entity_id: str, _new: dict) -> None:
        if entity_id in self.volt_map:
            try:
                self.appliances.plug_v(self.volt_map[entity_id], float(_new.get("state")), time.time())
            except (TypeError, ValueError):
                pass
            return
        if self._plug_candidate(entity_id, _new):
            try:
                w = float(_new.get("state"))
                if str((_new.get("attributes") or {}).get("unit_of_measurement", "")).lower() == "kw":
                    w *= 1000
                if 0 <= w <= 4000:
                    self.appliances.plug_w(entity_id, str((_new.get("attributes") or {}).get("friendly_name") or entity_id),
                                           w, time.time())
            except (TypeError, ValueError):
                pass
        if entity_id in self.watched:
            log.debug("Wijziging %s: opnieuw plannen", entity_id)
            self._wake.set()

    def collect(self) -> State:
        c, s, num = self.cfg, self.ha.state, self.ha.number
        st = State(
            soc=num(c.battery_soc_entity),
            solar_today_kwh=num(c.solar_today_entity),
            solar_remaining_kwh=num(c.solar_remaining_entity),
            solar_tomorrow_kwh=num(c.solar_tomorrow_entity),
            sunchance=num(c.sunchance_entity),
            carcharger_mode=s(c.carcharger_select_entity).strip().lower() or "auto",
            vannacht=s(c.vannacht_entity).strip().lower() in {"on", "true"},
            zappi_plug=s(c.zappi_plug_entity),
            zappi_status=s(c.zappi_status_entity),
            zappi_mode=s(c.zappi_mode_entity),
            cars=[
                CarState(car.name, car.max_range_km, s(car.cable_entity), s(car.location_entity), s(car.range_entity), car.kwh_per_km)
                for car in c.cars
            ],
            pv_w=num(c.pv_power_entity),
            grid_w=num(c.grid_power_entity),
            battery_w=num(c.battery_power_entity),
            house_w=num(c.house_power_entity),
            zappi_w=num(c.zappi_power_entity),
        )
        # kW-sensoren omrekenen
        for attr, eid in (("pv_w", c.pv_power_entity), ("grid_w", c.grid_power_entity),
                          ("battery_w", c.battery_power_entity), ("house_w", c.house_power_entity),
                          ("zappi_w", c.zappi_power_entity)):
            unit = str(self.ha.attributes(eid).get("unit_of_measurement", "")).lower() if eid else ""
            if unit == "kw" and getattr(st, attr) is not None:
                setattr(st, attr, getattr(st, attr) * 1000)
        self._car_details(st)
        # Stroom per fase (A); sensoren mogen W, kW of A zijn. Geen sensoren: Victron MQTT.
        self.sources = {}
        phase_ents = [c.grid_l1_entity, c.grid_l2_entity, c.grid_l3_entity][: max(1, c.grid_phases)]
        if any(phase_ents):
            st.phase_a = [self._phase_current(eid) for eid in phase_ents]
            self.sources["phases"] = "HA"
        else:
            vw = self.victron.grid_phase_w()[: max(1, c.grid_phases)]
            if any(x is not None for x in vw):
                st.phase_a = [x / c.grid_voltage if x is not None else None for x in vw]
                self.sources["phases"] = "Victron MQTT"
        if st.grid_w is None:
            vw = self.victron.grid_phase_w()
            if any(x is not None for x in vw):
                st.grid_w = sum(x for x in vw if x is not None)
                self.sources["grid_w"] = "Victron MQTT"
        if st.battery_w is None and self.victron.battery_w() is not None:
            st.battery_w = self.victron.battery_w()
            self.sources["battery_w"] = "Victron MQTT"
        # Accuniveau: de GX zelf gaat voor (dat is wat VRM/het display toont); HA-sensor als terugval
        st.min_soc = self.victron.min_soc()
        v_soc = self.victron.soc(c.battery_soc_source)
        if v_soc is not None:
            ha_soc = st.soc
            st.soc = v_soc
            self.sources["soc"] = "Victron MQTT" + ("" if c.battery_soc_source == "system" else f" ({c.battery_soc_source})")
            if ha_soc is not None and abs(ha_soc - st.soc) >= 5 and not self._soc_warned:
                self._soc_warned = True
                log.warning(
                    "Accuniveau wijkt af: %s zegt %.1f%%, de Victron GX %.1f%%. Energymix gebruikt de GX.",
                    c.battery_soc_entity, ha_soc, st.soc,
                )
        elif st.soc is not None:
            self.sources["soc"] = "HA"
        st.last_full = self.last_full(st.soc)
        st.boost = self.battery_boost
        # Zonnepanelen: de Envoy is leidend; de Victron PV-omvormer alleen als reserve
        # (die valt soms weg). Geen entity ingesteld: zoek de Envoy-sensor zelf op.
        pv_eid = c.pv_power_entity or suggest(self.ha.states, "pv_power_entity") or ""
        if pv_eid and st.pv_w is None:
            st.pv_w = self._watts(pv_eid)
        if st.pv_w is not None:
            self.sources["pv_w"] = "Envoy" + ("" if c.pv_power_entity else f" (gevonden: {pv_eid})")
        elif self.victron.pv_w() is not None:
            st.pv_w = self.victron.pv_w()
            self.sources["pv_w"] = "Victron PV-omvormer (Envoy niet beschikbaar)"
        if st.house_w is not None and c.house_power_car == "incl" and st.zappi_w is not None:
            st.house_w = max(0.0, st.house_w - st.zappi_w)
        if st.house_w is None and st.grid_w is not None:
            st.house_w = (st.pv_w or 0) + st.grid_w - (st.battery_w or 0) - (st.zappi_w or 0)
        return st

    def last_full(self, soc: float | None) -> str | None:
        """Wanneer was de accu voor het laatst vol? Uit de metingen, hooguit eens per 10 minuten opgezocht."""
        now = time.time()
        if soc is not None and soc >= FULL_SOC:
            iso = datetime.now(timezone.utc).isoformat()
            self._last_full = (now, iso)
            return iso
        if now - self._last_full[0] >= 600:
            try:
                t = self.store.last_full(FULL_SOC)
                self._last_full = (now, t.isoformat() if t else None)
            except Exception as e:  # noqa: BLE001
                log.warning("Laatst vol opzoeken: %s", e)
        return self._last_full[1]

    def set_battery_boost(self, kwh: float | None, deadline: datetime | None, now: bool = False) -> dict | None:
        """"Bijladen"-knop: kwh None = tot 100%; kwh 0 of geen deadline = annuleren."""
        st = self.state
        if not kwh and kwh is not None or deadline is None or st is None or st.soc is None:
            self.battery_boost = None
        else:
            cap = self.cfg.battery_capacity_kwh or 1
            goal = 100.0 if kwh is None else min(100.0, st.soc + kwh / cap * 100)
            self.battery_boost = {
                "kwh": round(kwh if kwh is not None else (100 - st.soc) / 100 * cap, 1),
                "goal_soc": round(goal, 1), "soc_start": round(st.soc, 1),
                "deadline": deadline.astimezone(timezone.utc).isoformat(),
                "created": datetime.now(timezone.utc).isoformat(),
                "now": now,  # meteen op vol vermogen, niet in de goedkoopste uren
            }
        self.store.set_kv("battery_boost", self.battery_boost)
        return self.battery_boost

    def _boost_done(self, now: datetime) -> None:
        """Bijladen klaar (niveau gehaald) of de tijd is om: terug naar het gewone plan."""
        b, st = self.battery_boost, self.state
        if not b or st is None or st.soc is None:
            return
        try:
            over = datetime.fromisoformat(b["deadline"]) <= now
        except (KeyError, ValueError):
            over = True
        if over or st.soc >= float(b.get("goal_soc", 0)) - 0.5:
            log.info("Bijladen %s: accu %.0f%% (doel %s%%)", "verlopen" if over else "klaar", st.soc, b.get("goal_soc"))
            self.battery_boost = None
            self.store.set_kv("battery_boost", None)
            st.boost = None

    def _car_details(self, st: State) -> None:
        """Tesla-gegevens per auto (accu %, laadlimiet, tijd tot vol, laadsnelheid) + leren."""
        now_dt = datetime.now(timezone.utc)
        fast = st.zappi_mode == "Fast" and st.zappi_charging and (
            st.zappi_w is None or st.zappi_w >= self.cfg.zappi_max_w * 0.8
        )
        complete = st.car_full
        self.car_entities = {}
        for car_cfg, cs in zip(self.cfg.cars, st.cars):
            ents = discover(self.ha.states, car_cfg)
            self.car_entities[car_cfg.name] = ents
            num = self.ha.number
            cs.soc = num(ents["battery_level"]) if "battery_level" in ents else None
            cs.charge_limit = num(ents["charge_limit"]) if "charge_limit" in ents else None
            if "time_to_full" in ents:
                cs.time_to_full_min = parse_time_to_full(
                    self.ha.state(ents["time_to_full"]), self.ha.attributes(ents["time_to_full"]), now_dt
                )
            if "charge_rate" in ents:
                rate = num(ents["charge_rate"])
                unit = str(self.ha.attributes(ents["charge_rate"]).get("unit_of_measurement", "")).lower()
                cs.charge_rate_kmh = rate * 1.609 if rate is not None and "mi" in unit else rate
            plugged_here = cs.connected and cs.home
            lr = self.learner.update(
                car_cfg.name, cs.range_value, cs.soc, cs.charge_limit, cs.charge_rate_kmh,
                charging_fast=fast and plugged_here, complete=complete and plugged_here,
            )
            cs.learned_max_km = round(lr.max_range_km) if lr.max_range_km else None
            cs.learned_speed_kmh = round(lr.speed_kmh, 1) if lr.speed_kmh and lr.speed_n >= 2 else None

    def _watts(self, eid: str) -> float | None:
        val = self.ha.number(eid)
        if val is None:
            return None
        unit = str(self.ha.attributes(eid).get("unit_of_measurement", "")).lower()
        return val * 1000 if unit == "kw" else val

    def _phase_current(self, eid: str) -> float | None:
        val = self.ha.number(eid)
        if val is None:
            return None
        unit = str(self.ha.attributes(eid).get("unit_of_measurement", "")).lower()
        if unit == "a":
            return val
        if unit == "kw":
            val *= 1000
        return val / self.cfg.grid_voltage

    def forecast(self, now: datetime) -> Forecast:
        c = self.cfg
        home = self.ha.attributes("zone.home")
        lat = float(home.get("latitude", 52.1))
        lon = float(home.get("longitude", 5.1))
        detailed = None
        for eid in (c.solar_remaining_entity, c.solar_tomorrow_entity):
            d = self.ha.attributes(eid).get("detailedForecast") if eid else None
            if d:
                detailed = (detailed or []) + list(d)
        st = self.state or State()
        pv = pv_per_slot(self.prices, now, self.tz, st.solar_remaining_kwh, st.solar_tomorrow_kwh, lat, lon, detailed)
        if self._profile is None or time.time() - self._profile[0] > 3600:
            info = self.store.house_profile_info(self.tz)
            self._profile = (time.time(), info["profile"])
            self.house_info = {k: v for k, v in info.items() if k != "profile"}
            if not info["profile"]:
                log.warning(
                    "Geen huisverbruik per uur te leren (%d metingen, %d zonder huiswaarde, %d terwijl de auto laadde): "
                    "planner rekent met %d W", info["samples"], info["skipped_no_value"], info["skipped_car"],
                    c.house_load_default_w)
        house = house_per_slot(self.prices, self.tz, self._profile[1], c.house_load_default_w)
        stats = self.battery_stats()
        return Forecast(pv, house, stats.get("learned_charge_w"), dict(self._profile[1]))

    def battery_stats(self) -> dict:
        if self.stats_cache is None or time.time() - self.stats_cache[0] > 600:
            self.stats_cache = (time.time(), self.store.battery_stats(self.tz, self.cfg.battery_capacity_kwh))
        return self.stats_cache[1]

    # ------------------------------------------------------------ prijzen
    def _price_retry_seconds(self, now: datetime | None = None) -> float | None:
        """Seconden tot de volgende poging om ontbrekende prijzen op te halen, None als er niets ontbreekt.

        Morgen komt na 13:00 binnen (bij Tibber meestal tussen 13:30 en 13:45). Ervoor is elk uur proberen
        genoeg, vanaf 13:00 elke minuut: dan ziet het plan de nieuwe prijzen hooguit een minuut na de Tibber-app.
        """
        now = now or datetime.now(timezone.utc)
        real = [p for p in self.prices if p.level != energyzero.PROVISIONAL]
        if not real:
            return max(0.0, self.prices_fetched + 60 - now.timestamp())
        if real[-1].end > now + timedelta(hours=12):
            return None
        wait = PRICE_RETRY_AFTER_13 if now.astimezone(self.tz).hour >= 13 else 3600
        return max(0.0, self.prices_fetched + wait - now.timestamp())

    async def refresh_prices(self, force: bool = False) -> None:
        retry = self._price_retry_seconds()
        if not force and (retry is None or retry > 0):
            return
        if not self.cfg.tibber_token:
            raise RuntimeError("Geen Tibber-token ingesteld")
        self.prices_fetched = time.time()  # laatste poging, ook als die mislukt: niet elke 5 s opnieuw
        tibber = await fetch_prices(self.session, self.cfg.tibber_token, self.cfg.price_resolution)
        self.store.save_prices(tibber)
        self.prices = tibber
        await self._learn_markup(tibber)
        if self._price_retry_seconds() is None:
            if self.provisional_since:
                log.info("Tibber heeft de prijzen van morgen; voorlopige EnergyZero-prijzen vervangen")
            self.provisional_since = None
            return
        if self.cfg.early_prices and datetime.now(self.tz).hour >= 13:
            try:
                extra = await self._energyzero_tomorrow(tibber)
            except Exception as e:  # noqa: BLE001
                log.warning("EnergyZero: %s", e)
                extra = []
            if extra:
                if not self.provisional_since:
                    self.provisional_since = datetime.now(timezone.utc)
                    log.info("Morgen voorlopig van EnergyZero (%d uur) tot Tibber ze heeft", len(extra))
                self.prices = [*tibber, *extra]

    async def _learn_markup(self, tibber: list[PriceSlot]) -> None:
        """Eén keer per dag Tibber's opslag boven de beursprijs leren (energiebelasting + inkoopvergoeding).
        Zonder salderen (vanaf 2027) is de terugleverprijs de beursprijs: afnameprijs min deze opslag."""
        if self.base_cfg.price_markup_eur > 0:
            return
        day = datetime.now(self.tz).date().isoformat()
        if self._markup_day == day:
            return
        self._markup_day = day
        try:
            spot = await self._energyzero_spot()
        except Exception as e:  # noqa: BLE001
            log.warning("EnergyZero (opslag leren): %s", e)
            return
        markup = energyzero.tibber_markup(tibber, spot) if spot else None
        if markup is not None:
            if self.price_markup is None or abs(markup - self.price_markup) > 0.001:
                log.info("Tibber-opslag boven de beursprijs: €%.4f/kWh", markup)
            self.price_markup = round(markup, 4)

    async def _energyzero_tomorrow(self, tibber: list[PriceSlot]) -> list[PriceSlot]:
        """Prijzen van morgen via de EnergyZero-integratie in HA, als die er is."""
        spot = await self._energyzero_spot()
        return energyzero.provisional_slots(tibber, spot) if spot else []

    async def _energyzero_spot(self) -> dict:
        """Kale beursprijzen (incl. btw) van vandaag en morgen via de EnergyZero-integratie in HA."""
        if not self.ha.connected.is_set():
            return {}
        if self._ez_entry is None:
            entries = await self.ha.command({"type": "config_entries/get", "domain": "energyzero"}) or []
            loaded = [e for e in entries if e.get("state") == "loaded"]
            if not loaded:
                self._ez_entry = ""
                log.info("Geen EnergyZero-integratie in HA: wachten op Tibber")
            else:
                self._ez_entry = loaded[0]["entry_id"]
        if not self._ez_entry:
            return {}
        today = datetime.now(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
        resp = await self.ha.command({
            "type": "call_service", "domain": "energyzero", "service": "get_energy_prices",
            "service_data": {
                "config_entry": self._ez_entry, "incl_vat": True,
                "start": today.strftime("%Y-%m-%d %H:%M:%S"),
                "end": (today + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
            },
            "return_response": True,
        })
        return energyzero.parse_response(resp)

    # ------------------------------------------------------------ helpers
    async def _helpers(self) -> None:
        if not self.ha.connected.is_set():
            return
        if self.base_cfg.create_helpers and not self._helpers_checked:
            self._helpers_checked = True
            await helpers.ensure_helpers(self.ha)
            await asyncio.sleep(1)
        self.helper_values = helpers.read_helpers(self.ha)
        self.cfg = self.effective(helpers.apply_overrides(self.base_cfg, self.helper_values))
        was, seen = self.master, self._master_seen
        self.master = self.helper_values.get("master", True)
        self._master_seen = True
        if seen and was and not self.master:
            log.warning("Aansturen uitgezet: Victron terug naar standaardwaarden")
            await self.executor.restore_defaults("Aansturen uitgezet")
        self.executor.cfg = self.cfg
        self.regulator.cfg = self.export_regulator.cfg = self.cfg

    def effective(self, cfg: Config) -> Config:
        """Vul "auto"-waarden in met wat de installatie zelf meldt."""
        from dataclasses import replace

        if str(cfg.victron_phases).strip().lower() == "auto":
            n = self.victron.vebus_phases() or 1
            cfg = replace(cfg, victron_phases=",".join(str(i) for i in range(1, n + 1)))
        cap = self.measured_capacity(cfg)
        if cap:
            cfg = replace(cfg, battery_capacity_kwh=cap)
        if cfg.price_markup_eur <= 0 and self.price_markup is not None:
            cfg = replace(cfg, price_markup_eur=self.price_markup)
        return cfg

    def measured_capacity(self, cfg: Config) -> float | None:
        """Gemeten capaciteit, als die aanstaat en niet onzinnig ver van de ingestelde zit."""
        if cfg.battery_capacity_mode != "measured":
            return None
        try:
            cap = (self.battery_stats().get("capacity") or {}).get("kwh")
        except Exception as e:  # noqa: BLE001
            log.warning("Accucapaciteit meten: %s", e)
            return None
        if cap and 0.5 * cfg.battery_capacity_kwh <= cap <= 2 * cfg.battery_capacity_kwh:
            return cap
        return None

    # ------------------------------------------------------------ cyclus
    async def cycle(self) -> None:
        errors: list[str] = []
        try:
            await self.refresh_prices()
        except Exception as e:  # noqa: BLE001
            errors.append(f"Prijzen: {e}")
            log.warning("Prijzen ophalen mislukt: %s", e)
        if not self.ha.connected.is_set():
            errors.append("Geen verbinding met Home Assistant")
        try:
            await self._helpers()
        except Exception as e:  # noqa: BLE001
            log.warning("Helpers: %s", e)
        now = datetime.now(timezone.utc)
        self.state = self.collect()
        await self._boost_auto_off()
        self._boost_done(now)
        history = list({p.start: p for p in [*self.store.price_history(8), *self.prices]}.values())
        # In een thread: de exacte berekening kan op een Raspberry Pi een paar seconden duren, en de
        # live-lus (elke 2 s) moet blijven lopen
        self.plan = await asyncio.to_thread(make_plan, self.cfg, self.prices, self.state, now, self.forecast(now), history)
        self.story = tell(self.plan, self.state, self.tz)
        if self.provisional_since and any(p.level == energyzero.PROVISIONAL for p in self.prices):
            self.story.append("De prijzen van morgen zijn nog voorlopig: beursprijs van EnergyZero plus de opslag van "
                              "Tibber. Zodra Tibber ze heeft, worden ze vervangen.")
        self.store.save_plan(self.plan.to_dict(), asdict(self.state), self.tz)
        if self.plan.now and self.ha.connected.is_set():
            dvcc = self.regulator.step(self.plan.now, self.state)
            await self.executor.apply(self.plan.now, self.master, dvcc, self._export_step())
            await self.executor.apply_floor(self.master, self.state.soc if self.state else None)
            try:
                await self.publish()
            except Exception as e:  # noqa: BLE001
                log.warning("Sensoren publiceren mislukt: %s", e)
        self.errors = errors

    async def fast_tick(self) -> None:
        """Elke paar seconden: live toestand, regelaar en metingen."""
        if not self.ha.connected.is_set():
            return
        # Aantal fases van de Multi's komt pas binnen na de eerste MQTT-berichten
        if str(self.base_cfg.victron_phases).strip().lower() == "auto":
            eff = self.effective(helpers.apply_overrides(self.base_cfg, self.helper_values))
            if eff.victron_phases != self.cfg.victron_phases:
                log.info("Victron laadt op fase(s) %s (uit de Multi's)", eff.victron_phases)
                self.cfg = self.executor.cfg = self.regulator.cfg = self.export_regulator.cfg = eff
        self.state = self.collect()
        self.state_at = datetime.now(timezone.utc)
        if self.battery_boost:
            self._boost_done(self.state_at)
            if not self.battery_boost:
                self._wake.set()  # bijladen klaar: direct opnieuw plannen
        if self.cfg.car_boost:
            before = self.cfg.car_boost
            await self._boost_auto_off()
            if before and not self.cfg.car_boost:
                self._wake.set()  # direct opnieuw plannen
        now = time.time()
        if now - self._last_sample >= SAMPLE_SECONDS:
            self._last_sample = now
            st = self.state
            cur = slot_at(self.prices, datetime.now(timezone.utc))
            ac_in, ac_out = self.victron.inverter_energy_kwh()
            self.store.add_sample(
                datetime.now(timezone.utc), soc=st.soc, pv_w=st.pv_w, grid_w=st.grid_w,
                battery_w=st.battery_w, house_w=st.house_w, zappi_w=st.zappi_w, price=cur.price if cur else None,
                inverter_ac_w=self.victron.inverter_ac_w(), ac_to_inv_kwh=ac_in, inv_to_ac_kwh=ac_out,
            )
        if now - self._last_archive >= ARCHIVE_SECONDS:
            if not self._last_archive:
                try:
                    n = self.store.backfill_kept_plans(self.tz)
                    if n:
                        log.info("archief: %d dagplannen bewaard uit de laatste 30 dagen", n)
                except Exception:  # noqa: BLE001
                    log.exception("archief: dagplannen bewaren mislukt")
            self._last_archive = now
            try:
                behind = self.store.archive()  # per keer hooguit een paar dagen, zodat de regeling niet stil staat
                if behind:
                    self._last_archive = now - ARCHIVE_SECONDS + SAMPLE_SECONDS  # nog niet bij: over een minuut verder
            except Exception:  # noqa: BLE001
                log.exception("archief bijwerken mislukt")
        if self.plan and self.plan.now:
            value, why = self.regulator.step(self.plan.now, self.state)
            if value is not None and value != self.executor._last_desired.get("dvcc"):
                await self.executor.apply_dvcc(value, why, self.master)
            sp_value, sp_why = self._export_step()
            if sp_value is not None and sp_value != self.executor._last_desired.get("setpoint"):
                await self.executor.apply_setpoint(sp_value, sp_why, self.master)
            # Iets anders (Node-RED?) kan de Victron terugzetten: niet een kwartier wachten
            await self.executor.enforce(self.master)

    def _export_step(self) -> tuple[int | None, str]:
        """Teruglevering bijregelen op wat de Multi's nu werkelijk leveren (huis telt mee)."""
        out = getattr(self.victron, "inverter_output_w", None)
        total, phases = out() if out else (None, [])
        return self.export_regulator.step(self.plan.now if self.plan else None, total, phases)

    async def run(self) -> None:
        asyncio.create_task(self.ha.run())
        asyncio.create_task(self.victron.run())
        asyncio.create_task(self._fast_loop())
        asyncio.create_task(self._live_loop())
        try:
            await asyncio.wait_for(self.ha.connected.wait(), 20)
        except asyncio.TimeoutError:
            log.warning("HA nog niet verbonden, plan toch")
        asyncio.create_task(self._plugs_init())
        while True:
            try:
                await self.cycle()
            except Exception:  # noqa: BLE001
                log.exception("Cyclus mislukt")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), self._seconds_to_next_cycle())
                await asyncio.sleep(5)  # debounce: meerdere wijzigingen tegelijk
            except asyncio.TimeoutError:
                pass

    async def _boost_auto_off(self) -> None:
        """"Auto laden: Nu" gaat vanzelf terug naar Goedkoopst als de auto vol is of de stekker eruit gaat.

        Aangezet vóór het insteken? Dan wachten we tot de auto eerst aangesloten is
        geweest, anders zou hij direct weer uitgaan.
        """
        if not self.cfg.car_boost or not self.state:
            self._boost_plugged = False
            return
        st = self.state
        if st.car_plugged:
            self._boost_plugged = True
        reason = "auto vol" if st.car_full else "stekker eruit" if (self._boost_plugged and not st.car_plugged) else None
        if not reason:
            return
        log.info("Nu laden klaar (%s): terug naar Goedkoopst", reason)
        self._boost_plugged = False
        try:
            await helpers.set_helper(self.ha, "car_charge", "auto")
            self.helper_values["car_charge"] = "auto"
            self.cfg = self.executor.cfg = self.regulator.cfg = self.export_regulator.cfg = self.effective(
                helpers.apply_overrides(self.base_cfg, self.helper_values)
            )
        except Exception as e:  # noqa: BLE001
            log.warning("Snel laden uitzetten mislukt: %s", e)

    async def shutdown(self) -> None:
        """Bij stoppen van de add-on: Victron niet in een tijdelijke stand achterlaten."""
        try:
            self.appliances.flush()
        except Exception:  # noqa: BLE001
            log.exception("Apparaten opslaan mislukt")
        if self.master and self.cfg.control.any:
            log.info("Afsluiten: Victron terug naar standaardwaarden")
            try:
                await asyncio.wait_for(self.executor.restore_defaults("add-on gestopt"), 10)
            except Exception as e:  # noqa: BLE001
                log.error("Standaardwaarden terugzetten mislukt: %s", e)

    async def _fast_loop(self) -> None:
        while True:
            try:
                await self.fast_tick()
            except Exception:  # noqa: BLE001
                log.exception("Snelle lus mislukt")
            await asyncio.sleep(max(5, self.cfg.regulator_seconds))

    async def _live_loop(self) -> None:
        """Alleen de live toestand verversen (geen sturing), zodat het dashboard bijblijft."""
        while True:
            await asyncio.sleep(LIVE_SECONDS)
            try:
                self.refresh_live()
            except Exception:  # noqa: BLE001
                log.exception("Live verversen mislukt")

    def refresh_live(self) -> None:
        if self.ha.connected.is_set():
            self.state = self.collect()
            self.state_at = datetime.now(timezone.utc)
            self.appliances.zappi_w(time.time(), self.state.zappi_w)

    def _on_consumption(self, phase: int, w: float, t: float) -> None:
        try:
            self.appliances.feed(phase, w, t)
        except Exception:  # noqa: BLE001
            log.exception("Apparaten herkennen mislukt")

    def _seconds_to_next_tick(self) -> float:
        step = self.cfg.interval_minutes * 60
        return step - (time.time() % step) + 2

    def _seconds_to_next_cycle(self) -> float:
        """Volgende kwartier, of eerder als er na 13:00 nog op de prijzen van morgen gewacht wordt."""
        tick = self._seconds_to_next_tick()
        retry = self._price_retry_seconds()
        return tick if retry is None else max(5.0, min(tick, retry + 1))

    # ------------------------------------------------------------ naar HA
    async def publish(self) -> None:
        plan, st, p = self.plan, self.state, PUBLISH_PREFIX
        if not plan or not plan.now or not st:
            return
        cur = plan.now
        season_label = {"day": "Zomer (middag goedkoop)", "night": "Winter (nacht goedkoop)", "neutral": "Neutraal"}.get(
            plan.season.get("effective"), "Onbekend"
        )
        through = cur.ess_state == 9 and (cur.dvcc_current == 0 or (cur.reasons.get("ess") or "").startswith("accu vol"))
        ess_label = ("Passthrough (huis van net)" if through else "Laden van net" if cur.ess_state == 9
                     else "Terugleveren" if (cur.setpoint_w or 0) < 0 else "Zelfverbruik")
        story = " ".join(self.story)
        sensors = {
            f"sensor.{p}_status": (story[:250], {"friendly_name": "Energymix status", "icon": "mdi:lightning-bolt", "verhaal": self.story}),
            f"sensor.{p}_prijs_nu": (round(cur.price, 4), {"friendly_name": "Energymix prijs nu", "unit_of_measurement": "EUR/kWh", "icon": "mdi:currency-eur"}),
            f"sensor.{p}_accu_modus": (ess_label, {"friendly_name": "Energymix accu", "icon": "mdi:home-battery", "reden": cur.reasons.get("ess")}),
            f"sensor.{p}_zappi_plan": (cur.zappi_mode or "geen", {"friendly_name": "Energymix Zappi", "icon": "mdi:ev-station", "reden": cur.reasons.get("zappi")}),
            f"sensor.{p}_seizoen": (season_label, {"friendly_name": "Energymix seizoenpatroon", "icon": "mdi:weather-sunny-alert", **plan.season}),
            f"sensor.{p}_besparing": (plan.summary.get("saving_eur", 0), {"friendly_name": "Energymix verwachte besparing", "unit_of_measurement": "EUR", "icon": "mdi:piggy-bank"}),
            f"binary_sensor.{p}_terugleveren": ("on" if (cur.setpoint_w or 0) < 0 else "off", {"friendly_name": "Energymix levert terug", "icon": "mdi:transmission-tower-export"}),
        }
        if plan.summary.get("target_reached_at"):
            sensors[f"sensor.{p}_accu_vol_om"] = (plan.summary["target_reached_at"], {"friendly_name": "Energymix accu op doel om", "device_class": "timestamp"})
        if "hold_value_eur" in plan.summary:
            sensors[f"sensor.{p}_bewaren_waarde"] = (
                plan.summary["hold_value_eur"],
                {"friendly_name": "Energymix accu bewaren zou schelen", "unit_of_measurement": "€",
                 "icon": "mdi:battery-lock", "blokken": plan.summary.get("hold_windows", [])},
            )
        pt = plan.summary.get("passthrough")
        if pt is not None:
            sensors[f"sensor.{p}_passthrough_winst"] = (
                pt.get("value_eur", 0),
                {"friendly_name": "Energymix passthrough winst", "unit_of_measurement": "€", "icon": "mdi:transmission-tower-import",
                 "kwh_van_net": pt.get("kwh", 0), "waarde_later_per_kwh": pt.get("later_eur_kwh"),
                 "uitleg": "huis direct van het net terwijl de accu zijn lading houdt, tegenover de accu laten ontladen"},
            )
        rw = plan.summary.get("runway") or {}
        if rw:
            sensors[f"sensor.{p}_accu_leeg_om"] = (
                rw.get("expected") or "unknown",
                {"friendly_name": "Energymix accu leeg om (zonder auto)", "device_class": "timestamp",
                 "icon": "mdi:battery-clock", "krap": rw.get("early"), "ruim": rw.get("late"),
                 "uitleg": "alleen huis en zon; krap = 20% meer verbruik en 30% minder zon; leeg = ESS-minimum"},
            )
        if plan.car.full_at:
            sensors[f"sensor.{p}_auto_vol_om"] = (plan.car.full_at.isoformat(), {"friendly_name": "Energymix auto vol om", "device_class": "timestamp", "auto": plan.car.name})
        try:
            sensors[f"sensor.{p}_widget"] = widget.build(
                plan, self.prices, self.store.price_history(8), st.soc, self.cfg.battery_capacity_kwh,
                st.car_plugged, self.tz, datetime.now(timezone.utc))
        except Exception:  # noqa: BLE001  de widget mag de rest nooit tegenhouden
            log.exception("widget-sensor niet gemaakt")
        for eid, (state, attrs) in sensors.items():
            await self.ha.set_state(eid, state, attrs)

    # ------------------------------------------------------------ live
    def live(self) -> dict:
        st = self.state or State()
        cars = []
        for car, cs in zip(self.cfg.cars, st.cars):
            cars.append({
                "name": car.name, "range_km": cs.range_value, "max_range_km": cs.max_km,
                "configured_max_km": car.max_range_km, "learned_max_km": cs.learned_max_km,
                "learned_speed_kmh": cs.learned_speed_kmh, "soc": cs.soc, "charge_limit": cs.charge_limit,
                "time_to_full_min": cs.time_to_full_min, "charge_rate_kmh": cs.charge_rate_kmh,
                "connected": cs.connected, "home": cs.home, "entities": self.car_entities.get(car.name, {}),
            })
        cur = slot_at(self.prices, datetime.now(timezone.utc))
        reg = self.regulator.st.to_dict()
        if not reg["phase_free_a"] and st.phase_a and all(x is not None for x in st.phase_a):
            # Ook buiten het laden laten zien hoeveel ruimte elke fase heeft (zonder de accu zelf)
            vp = victron_phase_idx(self.cfg)
            batt_ac = max(0.0, st.battery_w or 0.0) / (self.cfg.charge_efficiency or 0.93)
            others = [float(x) - (batt_ac / len(vp) / self.cfg.grid_voltage if i in vp else 0) for i, x in enumerate(st.phase_a)]
            reg["phase_free_a"] = [round(x, 1) for x in headroom_a(self.cfg, others)]
        return {
            "ts": datetime.now(timezone.utc).isoformat(),
            "state_at": self.state_at.isoformat() if self.state_at else None,
            "soc": st.soc, "pv_w": st.pv_w, "grid_w": st.grid_w, "battery_w": st.battery_w,
            "house_w": st.house_w, "zappi_w": st.zappi_w, "zappi_mode": st.zappi_mode,
            "zappi_status": st.zappi_status, "zappi_plug": st.zappi_plug, "cars": cars,
            "price": cur.price if cur else None,
            "phase_a": [round(x, 1) if x is not None else None for x in st.phase_a],
            "phase_max_a": self.cfg.grid_phase_max_a,
            "victron_phases": [p + 1 for p in victron_phase_idx(self.cfg)],
            "sources": self.sources,
            "victron_connected": self.victron.connected,
            "regulator": reg,
            "export_regulator": self.export_regulator.to_dict(),
            "victron_overrides": self.executor.overrides[-5:],
            "zappi_stuck": self.executor.zappi_stuck,
            "victron_ess": self.victron.setting("ess"),
            "battery": self.battery_live(st),
        }

    def battery_live(self, st: State) -> dict:
        """Capaciteit en inhoud voor het accubolletje."""
        cap = self.cfg.battery_capacity_kwh
        measured = (self.battery_stats().get("capacity") or {})
        floor = floor_pct(self.cfg, st)
        return {
            "capacity_kwh": round(cap, 1),
            "capacity_source": "gemeten" if self.measured_capacity(self.base_cfg) else "ingesteld",
            "configured_kwh": self.base_cfg.battery_capacity_kwh,
            "measured_kwh": measured.get("kwh"),
            "measured_runs": measured.get("runs", 0),
            "stored_kwh": round(cap * st.soc / 100, 1) if st.soc is not None else None,
            "usable_kwh": round(max(0.0, cap * (st.soc - floor) / 100), 1) if st.soc is not None else None,
            "floor_pct": floor,
            "margin_floor_pct": plan_floor_pct(self.cfg, st),
        }
