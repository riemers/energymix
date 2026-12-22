"""Add-on configuratie.

Alle persoonlijke gegevens (tokens, IP's, serienummers, auto's) komen uit de
add-on-opties (`/data/options.json`), nooit uit de code.

Instellingen die je in het dashboard aanpast (entities, drempels) worden
bewaard in `/data/settings.json` en gaan boven de add-on-opties. Geheimen
(tokens, wachtwoorden) zijn alleen via de add-on-opties te zetten.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

OPTIONS_PATH = Path(os.environ.get("ENERGYMIX_OPTIONS", "/data/options.json"))
SETTINGS_PATH = Path(os.environ.get("ENERGYMIX_SETTINGS", "/data/settings.json"))

DEFAULT_PRICE_MARKUP = 0.136  # €/kWh, Tibber 2026: energiebelasting + inkoopvergoeding incl. btw
SALDEREN_END = "2027-01-01"  # vanaf deze dag geen salderen meer (export_price auto_2027)

SECRET_KEYS = {"tibber_token", "ha_token", "mqtt_password", "mqtt_username", "ha_url"}


@dataclass
class Car:
    name: str
    max_range_km: float
    cable_entity: str
    location_entity: str
    range_entity: str
    kwh_per_km: float = 0.17
    # Leeg = automatisch zoeken op basis van de naam (bv. sensor.witte_koets_battery_level)
    battery_level_entity: str = ""
    charge_limit_entity: str = ""
    time_to_full_entity: str = ""
    charge_rate_entity: str = ""


@dataclass
class Control:
    """Welke onderdelen de add-on echt mag aansturen. Alles uit = shadow mode."""

    pv: bool = False
    ess: bool = False
    dvcc: bool = False
    zappi: bool = False
    feed_in: bool = False
    setpoint: bool = False  # Victron grid setpoint (terugleveren)

    @property
    def any(self) -> bool:
        return any(getattr(self, f.name) for f in fields(self))


@dataclass
class Config:
    # Verbindingen
    tibber_token: str = ""
    price_resolution: str = "HOURLY"  # HOURLY of QUARTER_HOURLY
    early_prices: bool = True  # na 13:00 voorlopig EnergyZero-prijzen gebruiken tot Tibber ze heeft
    ha_url: str = ""  # leeg = via Supervisor
    ha_token: str = ""  # leeg = SUPERVISOR_TOKEN
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    victron_portal_id: str = ""
    victron_vebus_instance: str = "276"
    timezone: str = "Europe/Amsterdam"

    # Entities: bediening en toestand
    carcharger_select_entity: str = "input_select.carcharger"
    vannacht_entity: str = "input_boolean.vannacht"
    battery_soc_entity: str = "sensor.victron_battery_soc"  # alleen terugval als de GX niets geeft
    battery_soc_source: str = "system"  # "system" = actieve accumonitor van de GX, of "battery/<instance>"
    solar_today_entity: str = "sensor.energy_production_today"
    solar_remaining_entity: str = "sensor.energy_production_today_remaining"
    solar_tomorrow_entity: str = "sensor.energy_production_tomorrow"
    sunchance_entity: str = ""
    pv_switch_entity: str = ""
    zappi_plug_entity: str = ""
    zappi_status_entity: str = ""
    zappi_mode_entity: str = ""
    cars: list[Car] = field(default_factory=list)

    # Entities: live vermogens (W). Leeg = niet tonen / afleiden.
    pv_power_entity: str = ""
    grid_power_entity: str = ""  # positief = afname van het net
    battery_power_entity: str = ""  # positief = laden
    house_power_entity: str = ""  # leeg = afleiden uit de rest
    house_power_car: str = "excl"  # incl = de sensor telt de auto mee; dan trekt Energymix de Zappi eraf
    zappi_power_entity: str = ""

    # Aansluiting en apparaten (per fase rekenen: één volle fase begrenst alles)
    grid_phases: int = 3
    grid_phase_max_a: float = 25  # hoofdzekering per fase
    grid_phase_margin_a: float = 2  # veiligheidsmarge per fase
    grid_voltage: float = 230
    grid_l1_entity: str = ""  # vermogen (W/kW) of stroom (A) per fase, positief = afname
    grid_l2_entity: str = ""
    grid_l3_entity: str = ""
    victron_phases: str = "auto"  # fase(s) waarop de Victron laadt: "auto" (uit de Multi's), "1" of "1,2,3"
    zappi_phases: int = 3
    # Oud (v0.2.0), niet meer gebruikt: per fase rekenen vervangt dit
    grid_max_import_w: float = 17000
    grid_margin_w: float = 1500
    zappi_max_w: float = 11000
    export_max_w: float = 0  # grens op wat naar het net gaat (W); 0 = alleen de grens van de omvormers
    # Totaal wat de Multi's mogen leveren bij terugleveren (huis + net), als % van hun continu
    # vermogen (MultiPlus-II 48/5000: 4000 W per stuk). Op 100% zakt het rendement en worden ze heet.
    inverter_load_pct: float = 80
    grid_setpoint_default_w: float = 50

    # Accu
    has_battery: bool = True
    battery_capacity_kwh: float = 47.0
    battery_capacity_mode: str = "measured"  # measured | fixed: gemeten capaciteit gebruiken zodra die er is
    battery_nominal_voltage: float = 52.0
    victron_multi_va: str = "5000"  # type Multi's (48/3000 of 48/5000), voor de verwachte rendementslijn
    charge_efficiency: float = 0.93
    roundtrip_efficiency: float = 0.85
    dvcc_max_charge_current: int = 150
    dvcc_min_charge_current: int = 20
    dvcc_step_a: int = 10
    battery_target_soc: float = 95
    battery_reserve_soc: float = 30
    battery_min_soc: float = 10  # ESS-minimum als de Victron het niet doorgeeft
    battery_margin_pct: float = 5  # zoveel procent boven het ESS-minimum blijven (prognose kan tegenvallen)
    # Bodem: de add-on zet het ESS-minimum van de Victron hierop (0 = de Victron-instelling laten staan).
    # Een LiFePO4 dagen op 1% (cellen ~2,8 V) geeft low-battery alarmen en laat geen noodstroom over.
    battery_floor_pct: float = 10
    # Onderhoud: is de accu zoveel dagen niet vol (100%) geweest, dan één keer vol laden in de
    # goedkoopste uren. Cellen balanceren alleen bovenin. 0 = uit.
    maintenance_days: int = 14
    # Na die dagen eerst alleen vol laden als het gemiddeld onder deze prijs kan; pas als het daarna nog
    # maintenance_grace_days langer duurt, in de goedkoopste bekende uren, wat het ook kost.
    maintenance_max_price: float = 0.25
    maintenance_grace_days: int = 7
    house_load_default_w: float = 600

    # Prijzen en strategie
    cheap_price: float = 0.10
    force_fast_price: float = 0.15
    arbitrage_min_spread: float = 0.03  # €/kWh winst na verliezen om van het net te laden (eigen gebruik)
    export_min_spread: float = 0.15  # €/kWh winst na verliezen om terug te leveren
    # Terugleverprijs: total (salderen: hetzelfde als de afnameprijs), energy (Tibber `energy`),
    # spot (kale beursprijs incl. btw, zonder energiebelasting en inkoopvergoeding) of
    # auto_2027 (t/m 2026 salderen, vanaf 1 januari 2027 de kale beursprijs)
    export_price: str = "auto_2027"
    # Opslag van Tibber boven de kale beursprijs (energiebelasting + inkoopvergoeding, incl. btw).
    # 0 = leren uit EnergyZero (als die integratie er is), anders DEFAULT_PRICE_MARKUP
    price_markup_eur: float = 0.0
    export_fee_eur: float = 0.0  # gaat per teruggeleverde kWh van de beursprijs af (terugleverkosten)
    energy_tax_eur: float = 0.11  # belasting+btw per kWh, als Tibber geen kale prijs geeft
    export_enabled: bool = False
    grid_charge_enabled: bool = True
    cheap_fill_price: float = 0.15  # onder deze prijs meteen vol laden als de zon het niet vult (0 = uit)
    battery_end_value: str = "careful"  # careful | week: waarde van accu-inhoud na de bekende prijzen
    # Bij "week": zoveel procent onder de weekmediaan rekenen, want de prijzen na de bekende uren zijn een
    # gok (ze kunnen ook verder dalen, bv. in het weekend). Alleen bij een duidelijk goedkope periode vol laden.
    week_value_margin_pct: float = 10
    hold_enabled: bool = False  # accu bewaren (huis van net, accu sparen voor later)
    # Planner: "step" = stap voor stap (de vertrouwde planner), "exact" = het rekenmodel (optimizer.py)
    # mag de planning overnemen als dat na narekenen goedkoper is. Het rekenmodel rekent altijd mee.
    # Bij de exacte planning de reserve zelf kiezen (tot minimum + marge), maar alleen een lagere stand
    # als dat minstens zoveel euro extra oplevert over de planning
    reserve_mode: str = "fixed"  # fixed | auto
    reserve_auto_min_gain_eur: float = 0.25
    season_mode: str = "auto"  # auto | day | night

    # Auto
    car_min_range_km: float = 250
    car_ready_time: str = "07:30"
    car_boost: bool = False  # "Auto nu snel laden": Fast tot vol, boven alle planning
    car_window: str = "auto"  # laadmoment: auto (goedkoopst) | night (22-07) | day (07-19)
    car_off: bool = False  # "Auto laden: Niet": Zappi op Stopped, ook geen zon
    car_opportunistic_price: float = 0.15  # boven het minimum alleen laden onder deze prijs
    charge_speed_km_per_hour: float = 65
    default_charge_minutes: int = 360
    vannacht_ready_hour: int = 8
    eco_battery_soc_min: float = 60
    eco_solar_min: float = 35  # kWh zon vandaag (prognose) nodig voor ochtend-eco
    eco_sunchance_min: float = 50
    eco_morning_start_hour: int = 5
    eco_morning_end_hour: int = 12

    # Gedrag
    interval_minutes: int = 15
    regulator_seconds: int = 30
    horizon_hours: int = 36
    create_helpers: bool = True
    control: Control = field(default_factory=Control)

    # Oud (v0.1), nog geaccepteerd zodat bestaande configs blijven werken
    solar_skip_grid_charge: bool = True
    solar_skip_grid_charge_buffer: float = 1.0
    lowest_price_ess_minutes: int = 360
    lowest_price_ess_soc_below: float = 30
    lowest_price_ess_solar_below: float = 20

    @property
    def shadow(self) -> bool:
        return not self.control.any

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Config":
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in raw.items() if k in known and v is not None}
        data["cars"] = [Car(**c) for c in raw.get("cars") or []]
        data["control"] = Control(**(raw.get("control") or {}))
        return cls(**data)

    @classmethod
    def load(cls, path: Path = OPTIONS_PATH, settings: Path = SETTINGS_PATH) -> "Config":
        raw: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
        if settings.exists():
            raw.update({k: v for k, v in json.loads(settings.read_text()).items() if k not in SECRET_KEYS})
        return cls.from_dict(raw)

    def to_public_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in SECRET_KEYS:
            d.pop(k, None)
        d["tibber_configured"] = bool(self.tibber_token)
        return d

    def update(self, changes: dict[str, Any], settings: Path = SETTINGS_PATH) -> None:
        """Pas instellingen aan vanuit het dashboard en bewaar ze."""
        known = {f.name for f in fields(self)} - SECRET_KEYS
        clean = {k: v for k, v in changes.items() if k in known}
        current = json.loads(settings.read_text()) if settings.exists() else {}
        current.update(clean)
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps(current, indent=2, ensure_ascii=False))
        merged = Config.from_dict({**asdict(self), **clean})
        for f in fields(self):
            setattr(self, f.name, getattr(merged, f.name))
