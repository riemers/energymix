"""De planner: één plek die beslist.

Puur en zonder I/O: krijgt prijzen, een momentopname van de toestand, de
verwachtingen (zon, huisverbruik) en de config, en geeft per tijdslot terug wat
elk apparaat moet doen, mét de reden.

Volgorde:
1. Auto (heeft altijd voorrang): wat onder het minimum zit moet vóór de
   vertrektijd in de goedkoopste slots; de rest tot vol alleen als het goedkoop is.
2. Accu: simulatie van het laadniveau per slot (zon, huis, auto-eco). Daarna
   greedy: steeds de ene actie (in slot X van het net laden, of in slot Y
   terugleveren) die na verliezen en slijtage het meest oplevert, tot er niets
   meer te winnen valt. Zo komen "niet laden als de zon het toch vult",
   "terugleveren bij een piek en later goedkoop bijladen" en "reserve houden"
   uit dezelfde rekensom.
3. Vertalen naar apparaat-instellingen (ESS-state, DVCC, setpoint, feed-in,
   Zappi-modus, PV-schakelaar), elk met een leesbare reden.
"""

from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, time, timedelta
from statistics import mean
from zoneinfo import ZoneInfo

from .config import DEFAULT_PRICE_MARKUP, SALDEREN_END, Config
from .phases import (
    battery_ac_limit_w,
    expected_others_a,
    export_grid_cap_w,
    inverter_limit_w,
)
from .prices import PriceSlot

ESS_KEEP_CHARGED = 9  # Victron BatteryLife state: "Keep batteries charged"
ESS_OPTIMIZED = 10  # BatteryLife state: "Optimized (without BatteryLife)"

UNAVAILABLE = {"", "unknown", "unavailable", "none", "null"}
EPS = 0.01  # kWh


# --------------------------------------------------------------------------- toestand


@dataclass
class CarState:
    name: str
    max_range_km: float
    cable: str = ""
    location: str = ""
    range_km: str = ""
    kwh_per_km: float = 0.17
    soc: float | None = None  # accu % van de auto
    charge_limit: float | None = None  # laadlimiet %
    time_to_full_min: float | None = None  # volgens de auto
    charge_rate_kmh: float | None = None  # volgens de auto
    learned_max_km: float | None = None
    learned_speed_kmh: float | None = None

    @property
    def max_km(self) -> float:
        return self.learned_max_km or self.max_range_km

    @property
    def connected(self) -> bool:
        return self.cable.strip().lower() in {"connected", "on", "true", "plugged", "charging"}

    @property
    def home(self) -> bool:
        return self.location.strip().lower() in {"home", "thuis"}

    @property
    def range_value(self) -> float | None:
        return _num(self.range_km)


@dataclass
class State:
    soc: float | None = None
    min_soc: float | None = None  # ESS-minimum van de Victron (%), anders cfg.battery_min_soc
    last_full: str | None = None  # laatst (bijna) 100% (ISO-tijd): voor de onderhoudslading
    boost: dict | None = None  # "bijladen"-knop: {"kwh", "goal_soc", "deadline" (iso), "created" (iso)}
    solar_today_kwh: float | None = None
    solar_remaining_kwh: float | None = None
    solar_tomorrow_kwh: float | None = None
    sunchance: float | None = None
    carcharger_mode: str = "auto"  # auto | fast | slow | ecoa
    vannacht: bool = False
    zappi_plug: str = ""
    zappi_status: str = ""
    zappi_mode: str = ""
    cars: list[CarState] = field(default_factory=list)
    # live vermogens (W)
    pv_w: float | None = None
    grid_w: float | None = None
    phase_a: list[float | None] = field(default_factory=list)  # gemeten stroom per fase
    battery_w: float | None = None
    house_w: float | None = None
    zappi_w: float | None = None

    @property
    def car_plugged(self) -> bool:
        return self.zappi_plug.strip() not in UNAVAILABLE and self.zappi_plug != "EV Disconnected"

    @property
    def zappi_charging(self) -> bool:
        return self.zappi_status.strip().lower() in {"charging", "boosting"}

    @property
    def car_full(self) -> bool:
        return self.zappi_status.strip().lower() == "complete"


@dataclass
class Forecast:
    pv_kwh: dict[datetime, float] = field(default_factory=dict)
    house_kwh: dict[datetime, float] = field(default_factory=dict)
    battery_charge_w: float | None = None  # geleerd laadvermogen bij max DVCC
    house_profile_w: dict[int, float] = field(default_factory=dict)  # gemiddeld huisverbruik per uur van de dag


# --------------------------------------------------------------------------- uitvoer


@dataclass
class SlotPlan:
    start: datetime
    end: datetime
    price: float
    sell_price: float = 0.0
    level: str | None = None  # Tibber: VERY_CHEAP, CHEAP, NORMAL, EXPENSIVE, VERY_EXPENSIVE
    pv_on: bool | None = None
    ess_state: int | None = None
    dvcc_current: int | None = None
    setpoint_w: int | None = None
    zappi_mode: str | None = None
    feed_in_disabled: int | None = None  # Hub4/DisableFeedIn: 1 = alleen critical loads
    # verwachting
    soc: float | None = None  # % aan het eind van het slot
    pv_kwh: float = 0.0
    house_kwh: float = 0.0
    car_kwh: float = 0.0
    grid_charge_kwh: float = 0.0
    export_kwh: float = 0.0
    import_kwh: float = 0.0
    car_range_km: float | None = None  # verwachte actieradius aan het eind van het slot
    car_eco_kwh: float = 0.0  # auto op Eco uit accu/zon (niet van het net)
    reasons: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start"] = self.start.isoformat()
        d["end"] = self.end.isoformat()
        return d


@dataclass
class CarPlan:
    name: str | None = None
    range_km: float | None = None
    need_min_kwh: float = 0.0
    need_full_kwh: float = 0.0
    planned_kwh: float = 0.0
    deadline: datetime | None = None
    full_at: datetime | None = None
    max_range_km: float | None = None
    kwh_per_km: float = 0.17
    need_km: float = 0.0
    need_minutes: float = 0.0
    eco_km: float = 0.0
    eco_reason: str = ""
    boost: bool = False
    off: bool = False
    max_source: str = "ingesteld"
    charge_limit: float | None = None
    speed_kmh: float | None = None
    speed_source: str = "ingesteld"
    time_source: str = "berekend"
    window_mode: str = "auto"
    window_options: list[dict] = field(default_factory=list)
    sessions: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("deadline", "full_at"):
            d[k] = d[k].isoformat() if d[k] else None
        return d


@dataclass
class Plan:
    created_at: datetime
    slots: list[SlotPlan]
    car: CarPlan
    season: dict
    summary: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    battery_sessions: list[dict] = field(default_factory=list)

    @property
    def now(self) -> SlotPlan | None:
        for s in self.slots:
            if s.start <= self.created_at < s.end:
                return s
        return None

    # compat met v0.1
    @property
    def charge_window(self):
        fast = [s for s in self.slots if s.zappi_mode == "Fast"]
        return (fast[0].start, fast[-1].end) if fast else None

    def to_dict(self) -> dict:
        cw = self.charge_window
        return {
            "created_at": self.created_at.isoformat(),
            "car": self.car.to_dict(),
            "active_car": self.car.name,
            "charge_window": [t.isoformat() for t in cw] if cw else None,
            "season": self.season,
            "summary": self.summary,
            "notes": self.notes,
            "car_sessions": self.car.sessions,
            "battery_sessions": self.battery_sessions,
            "slots": [s.to_dict() for s in self.slots],
        }


# --------------------------------------------------------------------------- hulp


def _num(v) -> float | None:
    try:
        if v is None or str(v).strip().lower() in UNAVAILABLE:
            return None
        return float(str(v).replace(",", "."))
    except ValueError:
        return None


def _fmt(t: datetime, tz: ZoneInfo, now: datetime | None = None) -> str:
    local = t.astimezone(tz)
    hm = local.strftime("%H:%M")
    if now is not None:
        days = (local.date() - now.astimezone(tz).date()).days
        if days == 1:
            return f"{hm} (morgen)"
        if days > 1:
            return f"{hm} (+{days}d)"
    return hm


def _hours(s) -> float:
    return (s.end - s.start).total_seconds() / 3600


def export_mode(cfg: Config, start: datetime) -> str:
    """Welke terugleverprijs geldt op dit moment: total, energy of spot."""
    mode = cfg.export_price
    if mode == "auto_2027":
        local = start.astimezone(ZoneInfo(cfg.timezone)).date()
        return "total" if local.isoformat() < SALDEREN_END else "spot"
    return mode if mode in ("total", "energy", "spot") else "total"


def sell_price_at(cfg: Config, start: datetime, price: float, energy: float | None = None) -> float:
    """Wat een teruggeleverde kWh oplevert. Salderen: de afnameprijs. Zonder salderen (vanaf 2027):
    de kale beursprijs = afnameprijs min Tibber's opslag (energiebelasting + inkoopvergoeding),
    min eventuele terugleverkosten."""
    mode = export_mode(cfg, start)
    if mode == "energy":
        return energy if energy is not None else price
    if mode == "spot":
        markup = cfg.price_markup_eur if cfg.price_markup_eur > 0 else DEFAULT_PRICE_MARKUP
        return round(price - markup - cfg.export_fee_eur, 5)
    return price


def sell_price(cfg: Config, s: PriceSlot) -> float:
    return sell_price_at(cfg, s.start, s.price, s.energy)


def next_time(now: datetime, tz: ZoneInfo, hhmm: str) -> datetime:
    try:
        h, m = (int(x) for x in hhmm.split(":")[:2])
    except ValueError:
        h, m = 7, 30
    local = now.astimezone(tz)
    t = datetime.combine(local.date(), time(h, m), tzinfo=tz)
    if t <= now:
        t = datetime.combine(local.date() + timedelta(days=1), time(h, m), tzinfo=tz)
    return t


def detect_season(history: list[PriceSlot], tz: ZoneInfo, now: datetime, days: int = 7) -> dict:
    """Zomer- of winterpatroon: is de middag (11-16u) of de nacht (0-6u) goedkoper?

    Kijkt naar de prijzen van de afgelopen `days` dagen plus wat er al bekend is.
    """
    since = now - timedelta(days=days)
    day, night = [], []
    for s in history:
        if s.start < since:
            continue
        h = s.start.astimezone(tz).hour
        if 11 <= h < 16:
            day.append(s.price)
        elif 0 <= h < 6:
            night.append(s.price)
    if not day or not night:
        return {"detected": "unknown", "day_avg": None, "night_avg": None}
    d, n = mean(day), mean(night)
    detected = "day" if d < n - 0.01 else "night" if n < d - 0.01 else "neutral"
    return {"detected": detected, "day_avg": round(d, 4), "night_avg": round(n, 4)}


# --------------------------------------------------------------------------- planner


def make_plan(
    cfg: Config,
    prices: list[PriceSlot],
    state: State,
    now: datetime,
    fc: Forecast | None = None,
    history: list[PriceSlot] | None = None,
) -> Plan:
    tz = ZoneInfo(cfg.timezone)
    fc = fc or Forecast()
    horizon_end = now + timedelta(hours=cfg.horizon_hours)
    slots = [s for s in prices if s.end > now and s.start < horizon_end]
    notes: list[str] = []
    if not slots:
        notes.append("Geen prijsdata voor de komende periode")

    season = detect_season(history or prices, tz, now)
    season["mode"] = cfg.season_mode
    season["effective"] = cfg.season_mode if cfg.season_mode in ("day", "night") else season["detected"]

    plans = [SlotPlan(s.start, s.end, s.price, sell_price(cfg, s), level=s.level) for s in slots]
    for sp, s in zip(plans, slots):
        sp.pv_kwh = fc.pv_kwh.get(s.start, 0.0)
        sp.house_kwh = fc.house_kwh.get(s.start, cfg.house_load_default_w / 1000 * _hours(s))
        # Eerste slot loopt al: alleen het resterende deel telt
        if s.start < now:
            frac = (s.end - now) / (s.end - s.start)
            sp.house_kwh *= frac

    # 1. PV-curtailment
    if cfg.pv_switch_entity:
        for sp in plans:
            sp.pv_on = sp.price >= 0
            sp.reasons["pv"] = (
                f"negatieve prijs €{sp.price:.4f}: panelen uit" if sp.price < 0 else "prijs ≥ 0: panelen aan"
            )
            if sp.price < 0:
                sp.pv_kwh = 0.0

    # 2. Auto
    car = _plan_car(cfg, tz, now, slots, plans, state, notes, season)

    # 3. Accu
    summary: dict = {}
    if cfg.has_battery and state.soc is not None:
        # Wat zou bewaren opleveren? Reken de andere keuze ook door, zodat de schakelaar
        # kan laten zien of het om €5 of om 45 cent gaat.
        alt_plans = copy.deepcopy(plans)
        past = past_price_median(history or [], now)
        alt = _plan_battery(cfg, tz, now, slots, alt_plans, state, fc, season, car, allow_hold=not cfg.hold_enabled,
                            past_median=past, exact=True)
        summary = _plan_battery(cfg, tz, now, slots, plans, state, fc, season, car, allow_hold=cfg.hold_enabled,
                                past_median=past, exact=True)
        on, off = (summary, alt) if cfg.hold_enabled else (alt, summary)
        on_plans = plans if cfg.hold_enabled else alt_plans
        summary["hold_value_eur"] = round(max(0.0, on.get("saving_eur", 0) - off.get("saving_eur", 0)), 2)
        summary["hold_windows"] = [
            {"start": b["start"], "end": b["end"]} for b in _battery_sessions(on_plans) if b["kind"] == "hold"
        ] if summary["hold_value_eur"] >= 0.01 else []
        summary["runway"] = battery_runway(cfg, tz, now, plans, state.soc, floor_pct(cfg, state))
        if summary.get("hold_slots") and summary.get("empty_why"):
            notes.append(f"Accu bewaren: {summary['empty_why']}")
        if summary.get("cheap_fill_why"):
            notes.append(f"Accu: {summary['cheap_fill_why']}")
        for f in summary.get("forced") or []:
            if f["kwh"] > 0.05:
                at = f" (vol/klaar om {_fmt(datetime.fromisoformat(f['reached_at']), tz, now)})" if f.get("reached_at") else ""
                notes.append(f"Accu: {f['why']}: {f['kwh']:.0f} kWh van het net{at}")
        if summary.get("maintenance_note"):
            notes.append(f"Accu: {summary['maintenance_note']}")
        summary["maintenance"] = maintenance_status(cfg, state, now)
        summary["floor_pct"] = floor_pct(cfg, state)
        if summary.get("grid_charge_skip"):
            notes.append(f"Accu: {summary['grid_charge_skip']}")
        if not cfg.hold_enabled and summary["hold_value_eur"] >= 0.05:
            # Zonder bewaren loopt geladen stroom in de goedkope uren meteen weer weg
            notes.append(
                f"Accu: met \"Accu bewaren\" aan scheelt deze planning €{summary['hold_value_eur']:.2f} "
                "(goedkoop laden en vasthouden tot de dure uren)"
            )
    elif cfg.has_battery:
        notes.append("Accu-SoC onbekend: accu niet gepland")

    # Victron loads: alleen open als accu de auto mag laden (eco) of bij terugleveren
    for sp in plans:
        if sp.feed_in_disabled is None:
            sp.feed_in_disabled = 1
            sp.reasons.setdefault("feed_in", "standaard: alleen critical loads")

    # Nederlandse notatie in de redenen: €0,162 i.p.v. €0.162
    for sp in plans:
        sp.reasons = {k: _nl(v) for k, v in sp.reasons.items()}
    speed_eff = (
        car.need_km / (car.need_minutes / 60) if car.need_minutes > 0.5 and car.need_km > 0.5
        else (car.speed_kmh or cfg.charge_speed_km_per_hour)
    )
    car.sessions = _car_sessions(plans, car, state, speed_eff, cfg.zappi_max_w / 1000)
    sessions = _battery_sessions(plans)
    uses = {u["start"]: u for u in summary.get("charge_uses", [])}
    huses = {u["start"]: u for u in summary.get("hold_uses", [])}
    pub = next_price_update(tz, now, [s for s in prices if s.end > now])
    for b in sessions:
        if b["kind"] == "hold" and b["start"] in huses:
            u = b["hold"] = huses[b["start"]]
            u["why"] = _nl(hold_use_text(u, tz, now))
            for sp in plans:
                if b["start"] <= sp.start.isoformat() < b["end"] and sp.reasons.get("ess", "").startswith("accu bewaren"):
                    sp.reasons["ess"] = "accu bewaren: " + u["why"]
            b["reason"] = "accu bewaren: " + u["why"]
        if b["kind"] == "charge" and b["start"] in uses:
            u = b["use"] = uses[b["start"]]
            u["why"] = _nl(charge_use_text(u, tz, now))
            # De algemene reden ("bespaart om 09:00") noemt maar één kwartier; zeg per kwartier waar
            # de stroom van dit blok echt heen gaat. Eigen regels (marge, vol bij goedkoop) blijven staan.
            for sp in plans:
                if b["start"] <= sp.start.isoformat() < b["end"] and ": +€" in sp.reasons.get("ess", ""):
                    sp.reasons["ess"] = _nl(f"laden à €{sp.price:.3f}: ") + u["why"]
        b["provisional"] = pub is not None and datetime.fromisoformat(b["end"]) > pub
    summary["provisional_from"] = pub.isoformat() if pub else None
    return Plan(now, plans, car, season, summary, [_nl(n) for n in notes], sessions)


def charge_use_text(u: dict, tz, now: datetime) -> str:
    """Waar de stroom van een laadblok heen gaat, in gewone woorden."""
    def k(x: float) -> str:
        return f"{x:.1f}".replace(".", ",")
    parts = []
    if u["own_kwh"] >= 0.1:
        parts.append(f"{k(u['own_kwh'])} kWh bespaart op eigen verbruik"
                     + (f" (vooral om {_fmt(datetime.fromisoformat(u['own_at']), tz, now)}, gem. €{u['own_avg_price']:.3f})"
                        if u["own_at"] else ""))
    if u["export_kwh"] >= 0.1:
        parts.append(f"{k(u['export_kwh'])} kWh om terug te leveren"
                     + (f" (vooral om {_fmt(datetime.fromisoformat(u['export_at']), tz, now)}, gem. €{u['export_avg_price']:.3f})"
                        if u["export_at"] else ""))
    if u["end_kwh"] >= 0.1:
        parts.append(f"{k(u['end_kwh'])} kWh blijft in de accu voor na de bekende prijzen "
                     f"(gerekend à €{u['end_value']:.3f}: {u['end_why']})")
    return "; ".join(parts) if parts else "weinig effect"


def hold_use_text(u: dict, tz, now: datetime) -> str:
    """Waarom een bewaar-blok: prijs nu tegen wat dezelfde kWh later waard is."""
    def k(x: float) -> str:
        return f"{x:.1f}".replace(".", ",")
    later = []
    if u["own_kwh"] >= 0.1:
        later.append(f"{k(u['own_kwh'])} kWh eigen verbruik"
                     + (f" (vooral om {_fmt(datetime.fromisoformat(u['own_at']), tz, now)}, gem. €{u['own_avg_price']:.3f})"
                        if u["own_at"] else ""))
    if u["export_kwh"] >= 0.1:
        later.append(f"{k(u['export_kwh'])} kWh terugleveren"
                     + (f" (vooral om {_fmt(datetime.fromisoformat(u['export_at']), tz, now)}, gem. €{u['export_avg_price']:.3f})"
                        if u["export_at"] else ""))
    if u["end_kwh"] >= 0.1:
        later.append(f"{k(u['end_kwh'])} kWh blijft over (gerekend à €{u['end_value']:.3f})")
    text = (f"huis {k(u['grid_kwh'])} kWh van het net à gem. €{u['grid_avg_price']:.3f}; "
            f"de accu bewaart die kWh voor " + (" en ".join(later) if later else "niets"))
    if u.get("later_avg_price") is not None:
        d = u["later_avg_price"] - u["grid_avg_price"]
        text += (f": later €{u['later_avg_price']:.3f} − nu €{u['grid_avg_price']:.3f} = "
                 f"{'+' if d >= 0 else '−'}€{abs(d):.3f}/kWh")
    text += f", netto {'+' if u['gain_eur'] >= 0 else '−'}€{abs(u['gain_eur']):.2f}"
    if u.get("paid_price") is not None:
        text += (f". De lading is al betaald (gem. €{u['paid_price']:.3f}); die kosten zijn hetzelfde of je nu "
                 "bewaart of niet")
    return text


def next_price_update(tz, now: datetime, slots) -> datetime | None:
    """Vanaf wanneer is de planning voorlopig? De prijzen voor de dag na de laatst bekende dag komen
    rond 13:00 op die laatste dag. Wat daarna gepland staat kan dan nog veranderen. Zijn ze al te laat
    (na 13:00 nog niet binnen), dan kan alles vanaf nu veranderen."""
    if not slots:
        return None
    last_day = (slots[-1].end - timedelta(minutes=1)).astimezone(tz).date()
    pub = datetime(last_day.year, last_day.month, last_day.day, PRICE_PUBLISH_HOUR, tzinfo=tz)
    if pub >= slots[-1].end:
        return None
    return max(pub, now)


ECO_KW = 3.7  # geschat laadvermogen op Eco (zon/accu)
MIN_EXPORT_KWH = 0.5  # minder terugleveren in een slot is de moeite niet
HOLD_MIN_MINUTES = 60  # bewaren altijd in blokken van minstens een uur, geen losse kwartiertjes
HOLD_STICKY_EUR = 0.03
PASSTHROUGH_MIN_EUR = 0.02  # bewaren (huis van het net, accu sparen) loont al vanaf 2 cent per kWh
CHARGE_STEP_KWH = 1.0
WEAK_SUN_MONTHS = (10, 11, 12, 1, 2)
PRICE_PUBLISH_HOUR = 13  # rond deze tijd komen de prijzen van morgen
CHEAP_FILL_WAIT_EUR = 0.02  # goedkoop vol laden: wachten als er later minstens zoveel goedkoper geladen kan worden
WEEK_VALUE_MIN_HOURS = 18  # "zoals de afgelopen week" pas als de prijzen van morgen bekend zijn  # laden van het net per portie afwegen  # liever een bewaar-blok verlengen dan een los blok erbij


def _car_sessions(plans: list[SlotPlan], car: CarPlan, state: State, speed: float = 65.0, fast_kw: float = 11.0) -> list[dict]:
    """Laadsessies van de auto: aaneengesloten slots met dezelfde Zappi-modus."""
    if not state.car_plugged:
        return []
    km = car.range_km
    out: list[dict] = []
    cur: dict | None = None
    for sp in plans:
        mode = sp.zappi_mode if sp.zappi_mode in ("Fast", "Eco") else None
        kwh = sp.car_kwh if mode == "Fast" else (sp.car_eco_kwh if mode == "Eco" else 0.0)
        km_before = km
        if km is not None and car.max_range_km:
            # Fast: laadsnelheid in km/u (zoals Node-RED); Eco: via kWh per km
            gain = (kwh / fast_kw * speed) if mode == "Fast" and fast_kw else kwh / car.kwh_per_km
            gain = min(gain, max(0.0, car.max_range_km - km))
            km = km + gain
            sp.car_range_km = round(km)
        if mode and kwh > EPS:
            why = sp.reasons.get("zappi", "")
            kind = (
                "vannacht" if why.startswith("vannacht") else
                "goedkoopst" if why.startswith("goedkoopste") else
                "eco" if why.startswith("ochtend-eco") else
                "snel" if why.startswith("snel laden") else "handmatig"
            )
            if cur and cur["mode"] == mode and cur["end"] == sp.start.isoformat():
                cur["end"] = sp.end.isoformat()
                cur["kwh"] += kwh
                cur["cost"] += kwh * sp.price
                if kind not in cur["kinds"]:
                    cur["kinds"].append(kind)
            else:
                cur = {"mode": mode, "kinds": [kind], "start": sp.start.isoformat(), "end": sp.end.isoformat(),
                       "kwh": kwh, "cost": kwh * sp.price,
                       "range_start_km": round(km_before) if km_before is not None else None, "reason": why}
                out.append(cur)
            cur["range_end_km"] = sp.car_range_km
    for c in out:
        c["kwh"] = round(c["kwh"], 1)
        c["avg_price"] = round(c["cost"] / c["kwh"], 4) if c["kwh"] else None
        c["cost"] = round(c["cost"], 2)
    return out


def _battery_sessions(plans: list[SlotPlan]) -> list[dict]:
    """Accu-acties als blokken: laden van het net, bewaren, terugleveren."""
    out: list[dict] = []
    cur: dict | None = None
    for sp in plans:
        if sp.setpoint_w is not None and sp.setpoint_w < 0:
            kind = "export"
        elif sp.ess_state == ESS_KEEP_CHARGED and sp.dvcc_current == 0:
            kind = "hold"
        elif sp.ess_state == ESS_KEEP_CHARGED:
            kind = "charge"
        else:
            cur = None
            continue
        if cur and cur["kind"] == kind and cur["end"] == sp.start.isoformat():
            cur["end"] = sp.end.isoformat()
            cur["kwh"] += sp.export_kwh if kind == "export" else sp.grid_charge_kwh
            cur["soc_end"] = sp.soc
        else:
            cur = {"kind": kind, "start": sp.start.isoformat(), "end": sp.end.isoformat(),
                   "kwh": sp.export_kwh if kind == "export" else sp.grid_charge_kwh, "soc_end": sp.soc,
                   "reason": sp.reasons.get("setpoint" if kind == "export" else "ess", "")}
            out.append(cur)
    for b in out:
        b["kwh"] = round(b["kwh"], 1)
    return out


_EUR_RE = re.compile(r"(€-?\d+)\.(\d+)")


def _nl(text: str) -> str:
    return _EUR_RE.sub(r"\1,\2", text)


# --------------------------------------------------------------------------- auto


def _active_car(state: State) -> CarState | None:
    for car in state.cars:
        if car.connected and car.home and car.range_value is not None:
            return car
    return None


def _plan_car(cfg, tz, now, slots, plans, state: State, notes, season: dict | None = None) -> CarPlan:
    cp = CarPlan()
    if not cfg.zappi_mode_entity:
        return cp
    mode = state.carcharger_mode

    if cfg.car_off:
        # "Auto laden: Niet": helemaal niet laden, ook niet op zon
        cp.off = True
        for sp in plans:
            sp.zappi_mode, sp.reasons["zappi"] = "Stopped", "auto laden staat op Niet"
        return cp

    if mode == "ecoa":
        for sp in plans:
            sp.feed_in_disabled = 0
            sp.reasons["feed_in"] = "EcoA: accu mag de auto laden (all loads)"

    if not state.car_plugged:
        for sp in plans:
            sp.reasons["zappi"] = "geen auto aangesloten"
        return cp

    if cfg.car_boost:
        mode = "boost"
    manual = {"fast": ("Fast", "laadmodus fast"), "slow": ("Eco", "laadmodus slow"), "ecoa": ("Eco", "laadmodus EcoA")}
    if mode in manual:
        m, why = manual[mode]
        for sp in plans:
            sp.zappi_mode, sp.reasons["zappi"] = m, why
            if m == "Fast":
                sp.car_kwh = cfg.zappi_max_w / 1000 * _hours(sp)
        return cp
    if mode not in ("auto", "boost"):
        for sp in plans:
            sp.reasons["zappi"] = f"onbekende laadmodus '{mode}': niets doen"
        return cp

    # Zoals in Node-RED: wat mist er tot de max-actieradius, en hoe lang duurt dat
    # bij de laadsnelheid (km per uur)? Die tijd in de goedkoopste uren.
    active = _active_car(state)
    deadline = next_time(now, tz, cfg.car_ready_time) if state.vannacht else None
    cp.deadline = deadline
    speed = max(1.0, cfg.charge_speed_km_per_hour)

    if active:
        rng = active.range_value or 0.0
        cp.name, cp.range_km = active.name, rng
        kpk = active.kwh_per_km or 0.17
        cp.max_range_km, cp.kwh_per_km = active.max_km, kpk
        cp.max_source = "geleerd" if active.learned_max_km else "ingesteld"
        cp.charge_limit = active.charge_limit
        if active.learned_speed_kmh:
            speed = active.learned_speed_kmh
            cp.speed_source = "gemeten"
        cp.speed_kmh = speed
        cp.need_km = max(0.0, active.max_km - rng)
        cp.need_minutes = min(720.0, cp.need_km / speed * 60)
        # Laadt hij al op Fast? Dan weet de auto zelf het best hoe lang het nog duurt
        if (active.time_to_full_min is not None and state.zappi_mode == "Fast" and state.zappi_charging
                and cp.need_km > 0.5):
            cp.need_minutes = min(720.0, active.time_to_full_min)
            cp.time_source = "auto"
    else:
        cp.need_minutes = float(cfg.default_charge_minutes)
        cp.need_km = cp.need_minutes / 60 * speed
        notes.append("Aangesloten auto niet herkend (kabel/locatie/actieradius): standaard laadduur")
    if state.car_full:
        cp.need_km = cp.need_minutes = 0.0
    cp.need_full_kwh = cp.need_km * cp.kwh_per_km

    if mode == "boost":
        # Handmatig "nu snel laden": Fast vanaf nu tot vol, boven alle planning.
        # Onbekende auto: Fast tot de Zappi "Complete" meldt.
        left = 0.0 if state.car_full else (cp.need_minutes if active else float("inf"))
        for sp in plans:
            mins = min(_eff_minutes(sp, now), left)
            if mins > 0.5:
                sp.zappi_mode = "Fast"
                sp.car_kwh = cfg.zappi_max_w / 1000 * mins / 60
                cp.planned_kwh += sp.car_kwh
                sp.reasons["zappi"] = "snel laden aangezet: nu Fast tot de auto vol is"
                left -= mins
                if active and left <= 0.5:
                    cp.full_at = max(sp.start, now) + timedelta(minutes=mins)
            else:
                sp.zappi_mode = "Eco+"
                sp.reasons["zappi"] = "snel laden: auto vol, daarna Eco+"
        cp.boost = True
        return cp

    # a. Ochtend-eco: accu (al behoorlijk vol) + een echte zonnedag -> auto op Eco,
    #    Victron op all loads. Wat dat oplevert gaat af van de Fast-laadtijd.
    eco_ok, eco_why = _eco_conditions(cfg, state, season or {})
    cp.eco_reason = eco_why
    eco_km = 0.0
    if eco_ok and cp.need_km > 0.5:
        today = now.astimezone(tz).date()
        for sp in plans:
            local = sp.start.astimezone(tz)
            if local.date() != today or not cfg.eco_morning_start_hour <= local.hour < cfg.eco_morning_end_hour:
                continue
            if eco_km >= cp.need_km - 0.5:
                break
            kwh = ECO_KW * _hours(sp) * (((sp.end - now) / (sp.end - sp.start)) if sp.start < now else 1)
            kwh = min(kwh, (cp.need_km - eco_km) * cp.kwh_per_km)
            sp.zappi_mode = "Eco"
            sp.car_eco_kwh = kwh
            sp.feed_in_disabled = 0
            sp.reasons["zappi"] = sp.reasons["feed_in"] = f"ochtend-eco: {eco_why}"
            eco_km += kwh / cp.kwh_per_km
    cp.eco_km = eco_km

    # b. Rest in de goedkoopste uren (Fast van het net)
    base = [sp for sp in plans if (deadline is None or sp.start < deadline) and sp.zappi_mode != "Eco"]
    rest_km = max(0.0, cp.need_km - eco_km)
    left = (cp.need_minutes * rest_km / cp.need_km) if cp.need_km else 0.0
    # Vergelijk: goedkoopste blok 's nachts vs overdag (binnen de bekende prijzen)
    if left > 0.5:
        for kind in ("night", "day"):
            w = _best_window([sp for sp in base if _part_of_day(sp, tz) == kind], left, now)
            if w:
                starts = sorted(w[0])
                last = max(starts)
                end = next(sp for sp in base if sp.start == last)
                end_t = max(end.start, now) + timedelta(minutes=w[0][last])
                cp.window_options.append({
                    "kind": kind, "start": starts[0].isoformat(), "end": end_t.isoformat(), "avg_price": round(w[1], 4),
                })
    cp.window_mode = cfg.car_window
    cands = base if cfg.car_window not in ("night", "day") else [sp for sp in base if _part_of_day(sp, tz) == cfg.car_window]
    night_end = None
    if cfg.car_window == "night":
        # "Nacht" betekent deze nacht: vanavond, of de lopende nacht als het al na middernacht is.
        # Nooit doorschuiven naar een latere, goedkopere nacht.
        night_end = _upcoming_night_end(now, tz)
        cands = [sp for sp in cands if sp.start < night_end]
    # "Goedkoopst" zonder deadline, en de prijzen van morgen zijn er nog niet (vóór ~13:00):
    # dan kent hij alleen de rest van vandaag. Overdag of 's avonds laden is dan alleen "het
    # goedkoopste van vandaag", terwijl de nacht die nog komt meestal goedkoper is. Dus wachten
    # op de nieuwe prijzen, behalve als de stroom nu al echt goedkoop is. De nacht mag wel.
    wait_until = None
    if cfg.car_window not in ("night", "day") and deadline is None and left > 0.5:
        today = now.astimezone(tz).date()
        if slots and (slots[-1].end - timedelta(minutes=1)).astimezone(tz).date() <= today:
            wait_until = next_price_update(tz, now, slots)
        if wait_until is not None:
            before = len(cands)
            cands = [sp for sp in cands
                     if _part_of_day(sp, tz) == "night" or sp.price <= cfg.car_opportunistic_price]
            if len(cands) == before:
                wait_until = None
    chosen: dict[datetime, float] = {}  # slot -> minuten laden
    if left > 0.5:
        # Eén aaneengesloten blok (zoals Node-RED): geen losse kwartieren, geen gependel
        best = _best_window(cands, left, now)
        if best and state.zappi_mode == "Fast" and state.zappi_charging:
            # Laadt hij al? Dan doorladen, tenzij een later blok echt goedkoper is
            from_now = _best_window(cands, left, now, start_now=True)
            if from_now and from_now[1] <= best[1] + CAR_STICKY_EUR:
                best = from_now
        if best:
            chosen = best[0]
            left = 0.0
        else:
            # Past niet als één blok (bv. gat in de data of eco ertussen): goedkoopste slots
            for sp in sorted(cands, key=lambda s: (s.price, s.start)):
                if left <= 0.5:
                    break
                mins = min(_eff_minutes(sp, now), left)
                if mins <= 0:
                    continue
                chosen[sp.start] = mins
                left -= mins
    waiting = left > 0.5 and wait_until is not None
    if waiting:
        notes.append(
            f"Auto: wacht op de prijzen van morgen (rond {_fmt(wait_until, tz, now)}) voor {left:.0f} min laden; "
            f"overdag alleen onder €{cfg.car_opportunistic_price:.2f}"
        )
        left = 0.0
    if left > 0.5:
        where = (f"vóór {_fmt(deadline, tz, now)}" if deadline
                 else f"deze nacht (tot {_fmt(night_end, tz, now)})" if night_end else "binnen de bekende prijzen")
        notes.append(f"Auto: {left:.0f} min laden past niet {where}")

    need_txt = (
        f"{rest_km:.0f} km ({_dur(cp.need_minutes * rest_km / cp.need_km if cp.need_km else 0)}"
        + (", volgens de auto" if cp.time_source == "auto" else "") + ")"
        + (f", na {eco_km:.0f} km eco" if eco_km > 0.5 else "")
    )
    for sp in plans:
        if sp.start not in chosen:
            continue
        mins = chosen[sp.start]
        sp.zappi_mode = "Fast"
        start_at = max(sp.start, now)
        sp.car_kwh = cfg.zappi_max_w / 1000 * mins / 60
        cp.planned_kwh += sp.car_kwh
        sp.reasons["zappi"] = (
            f"vannacht: vol vóór {_fmt(deadline, tz, now)}, goedkoopste blok voor {need_txt} (€{sp.price:.3f})"
            if deadline
            else f"goedkoopste blok {'deze nacht ' if night_end else WINDOW_TXT.get(cfg.car_window, '')}voor {need_txt} (€{sp.price:.3f})"
        )
        cp.full_at = start_at + timedelta(minutes=mins)
    if not chosen and eco_km > 0.5 and eco_km >= cp.need_km - 0.5:
        last = max((sp for sp in plans if sp.zappi_mode == "Eco"), key=lambda x: x.end)
        cp.full_at = last.end
    # Overige slots: Eco+ (alleen zonne-overschot)
    for sp in plans:
        if sp.zappi_mode is None:
            sp.zappi_mode = "Eco+"
            sp.reasons["zappi"] = "Eco+: alleen zonne-overschot" + (
                " (auto vol)" if cp.need_km <= 0.5
                else f" (wacht op de prijzen van morgen, rond {_fmt(wait_until, tz, now)})" if waiting
                else "")
    return cp


WINDOW_TXT = {"night": "'s nachts ", "day": "overdag "}
CAR_STICKY_EUR = 0.01  # doorladen tenzij een later blok meer dan 1 ct/kWh goedkoper is


NIGHT_START, DAY_START = 22, 7  # 's nachts 22-07, overdag 07-19 (19-22 telt als avond)


def _upcoming_night_end(now: datetime, tz) -> datetime:
    """Einde (07:00) van deze nacht: de lopende nacht vóór 07:00, anders de komende nacht."""
    local = now.astimezone(tz)
    day = local.date() if local.hour < DAY_START else local.date() + timedelta(days=1)
    return datetime.combine(day, time(DAY_START), tzinfo=tz)


def _part_of_day(sp: SlotPlan, tz) -> str:
    h = sp.start.astimezone(tz).hour
    if h >= NIGHT_START or h < DAY_START:
        return "night"
    if h < 19:
        return "day"
    return "evening"


def _eff_minutes(sp: SlotPlan, now: datetime) -> float:
    """Minuten van het slot die nog komen (het lopende slot is deels voorbij)."""
    return max(0.0, (sp.end - max(sp.start, now)).total_seconds() / 60)


def _best_window(cands: list[SlotPlan], need_min: float, now: datetime, start_now: bool = False):
    """Goedkoopste aaneengesloten blok van `need_min` minuten.

    Geeft ({slot_start: minuten}, gemiddelde prijs) of None. Met start_now alleen
    het blok dat in het eerste slot begint.
    """
    best = None
    starts = range(1) if start_now else range(len(cands))
    for i in starts:
        if i >= len(cands):
            break
        used: dict[datetime, float] = {}
        left, cost = need_min, 0.0
        for j in range(i, len(cands)):
            if j > i and cands[j].start != cands[j - 1].end:
                break
            m = min(_eff_minutes(cands[j], now), left)
            if m <= 0:
                if j == i:
                    break
                continue
            used[cands[j].start] = m
            cost += cands[j].price * m
            left -= m
            if left <= 0.5:
                avg = cost / need_min
                if best is None or avg < best[1] - 1e-9:
                    best = (used, avg)
                break
    return best


def _dur(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m} min" if m < 60 else f"{m // 60}u{m % 60:02d}"


def _eco_conditions(cfg, state: State, season: dict) -> tuple[bool, str]:
    """Mag de auto vandaag 's ochtends op Eco uit de accu laden?

    Alleen als de accu al behoorlijk vol is én het een echte zonnedag wordt:
    dan is de accu later op de dag weer vol (of goedkoop bij te laden).
    """
    if season.get("effective") == "night":
        return False, "winterpatroon: geen ochtend-eco"
    if state.car_full:
        return False, "auto vol"
    soc = state.soc
    if soc is None or soc <= cfg.eco_battery_soc_min:
        return False, f"accu {soc or 0:.0f}% ≤ {cfg.eco_battery_soc_min:.0f}%"
    solar = state.solar_today_kwh or 0
    if solar < cfg.eco_solar_min:
        return False, f"zon vandaag {solar:.0f} kWh < {cfg.eco_solar_min:.0f} kWh"
    if state.sunchance is not None and state.sunchance < cfg.eco_sunchance_min:
        return False, f"zonkans {state.sunchance:.0f}% < {cfg.eco_sunchance_min:.0f}%"
    return True, f"accu {soc:.0f}% en zon vandaag {solar:.0f} kWh: auto uit accu/zon, Victron all loads"


# --------------------------------------------------------------------------- accu


RUNWAY_DAYS = 7
# (huis x, zon x): verwacht, krap (meer verbruik, minder zon) en ruim
RUNWAY_CASES = {"expected": (1.0, 1.0), "early": (1.2, 0.7), "late": (0.85, 1.3)}


def floor_pct(cfg, state: State) -> float:
    """Tot waar ontlaadt de accu voor het huis: het ESS-minimum van de Victron, anders de instelling.

    Staat er een bodem ingesteld, dan zet de add-on de Victron daarop; tot de Victron dat terugmeldt
    rekenen we al met de bodem.
    """
    v = state.min_soc if state.min_soc is not None else cfg.battery_min_soc
    if cfg.battery_floor_pct and cfg.battery_floor_pct > 0:
        v = max(v, min(50.0, cfg.battery_floor_pct))
    return max(0.0, min(100.0, v))


FULL_SOC = 99.0  # vanaf hier telt de accu als vol
FORCE_WINDOW_H = 8  # bijladen/onderhoud: laden binnen zoveel uur vóór het moment dat het niveau gehaald moet zijn
ABSORB_SLOTS = 4  # onderhoud: na het volladen nog zoveel kwartier vol houden (cellen balanceren bovenin)
MAINT_WAIT_KNOWN_H = 20  # onderhoud: wachten op de prijzen van morgen, tenzij hij al een dag te laat is


def maintenance_status(cfg, state: State, now: datetime) -> dict:
    """Hoe lang geleden was de accu vol, en wanneer moet hij weer?"""
    days = cfg.maintenance_days
    last = datetime.fromisoformat(state.last_full) if state.last_full else None
    out: dict = {"enabled": bool(days and days > 0), "every_days": days, "last_full": state.last_full}
    if last:
        age = (now - last).total_seconds() / 86400
        out["days_since"] = round(age, 1)
        if days and days > 0:
            grace = max(0, cfg.maintenance_grace_days)
            out["due_at"] = (last + timedelta(days=days)).isoformat()
            out["force_at"] = (last + timedelta(days=days + grace)).isoformat()
            out["due"] = age >= days
            out["forced"] = age >= days + grace  # wacht niet meer op een goede prijs
            out["max_price"] = cfg.maintenance_max_price
    else:
        out["days_since"] = None  # onbekend (nog geen metingen): niet zomaar volladen
        out["due"] = False
    return out


def force_goals(cfg, state: State, now: datetime, plans: list[SlotPlan], tz) -> tuple[list[dict], str]:
    """Niveaus die de accu moet halen: de "bijladen"-knop en de onderhoudslading.

    Elk doel: {"kind", "goal_pct", "last" (laatste slot-index), "why"}. Plus een korte notitie als
    het onderhoud nog even wacht.
    """
    goals: list[dict] = []
    note = ""
    if state.soc is None or not plans:
        return goals, note
    b = state.boost
    if b:
        try:
            goal = min(100.0, float(b.get("goal_soc") or 0))
            dl = datetime.fromisoformat(b["deadline"])
        except (KeyError, TypeError, ValueError):
            goal, dl = 0.0, now
        if goal > state.soc + 0.5 and dl > now:
            last = max((k for k in range(len(plans)) if plans[k].end <= dl + timedelta(minutes=1)), default=None)
            if last is not None:
                kwh = float(b.get("kwh") or 0)
                what = "tot 100%" if goal >= 100 else f"{kwh:.0f} kWh, naar {goal:.0f}%"
                when = "nu meteen" if b.get("now") else f"klaar vóór {_fmt(dl, tz, now)}"
                goals.append({"kind": "boost", "goal_pct": goal, "last": last, "now": bool(b.get("now")),
                              "why": f"bijladen op verzoek ({what}, {when})"})
    m = maintenance_status(cfg, state, now)
    if m["enabled"] and m.get("due") and state.soc < FULL_SOC and cfg.grid_charge_enabled:
        age = m.get("days_since")
        since = f"{age:.0f} dagen niet vol"
        known_h = (plans[-1].end - now).total_seconds() / 3600
        forced = m.get("forced", True)
        # Eerst een goede prijs afwachten (die komt in de winter meestal binnen een week vanzelf langs).
        # Pas na de extra dagen in de goedkoopste bekende uren; vóór 13:00 dan nog wel op morgen wachten.
        max_price = None if forced else cfg.maintenance_max_price
        if forced and known_h < MAINT_WAIT_KNOWN_H and age < cfg.maintenance_days + cfg.maintenance_grace_days + 1:
            note = f"onderhoud: {since}; wacht op de prijzen van morgen om het goedkoopste moment te kiezen"
        elif not any(g["kind"] == "boost" and g["goal_pct"] >= 100 for g in goals):
            fa = datetime.fromisoformat(m["force_at"]).astimezone(tz) if m.get("force_at") else None
            months = "jan feb mrt apr mei jun jul aug sep okt nov dec".split()
            until = f"{fa.day} {months[fa.month - 1]}" if fa else ""
            goals.append({"kind": "maintenance", "goal_pct": 100.0, "last": len(plans) - 1, "max_price": max_price,
                          "why": f"onderhoud: {since}, één keer helemaal vol zodat de cellen balanceren",
                          "wait_note": (f"onderhoud: {since}; wacht op een moment onder €{max_price:.2f} "
                                        f"(uiterlijk {until}, daarna in de goedkoopste uren)") if max_price else ""})
    return goals, note


def plan_floor_pct(cfg, state: State) -> float:
    """Ondergrens waar de planner mee rekent: ESS-minimum plus de ingestelde marge.

    De marge vangt op wat de prognose mist (meer verbruik, minder zon): zakt de verwachte stand
    hieronder, dan laadt de planner vooraf goedkoop bij. In het echt mag de accu verder zakken,
    tot het ESS-minimum.
    """
    return min(100.0, floor_pct(cfg, state) + max(0.0, cfg.battery_margin_pct))


def floor_label(cfg, state: State) -> str:
    lo, m = floor_pct(cfg, state), max(0.0, cfg.battery_margin_pct)
    return f"{lo + m:.0f}%: minimum {lo:.0f}% + {m:.0f}% marge" if m > 0 else f"minimum {lo:.0f}%"


def battery_runway(cfg, tz, now: datetime, plans: list[SlotPlan], soc: float, floor: float = 10.0) -> dict:
    """Wanneer is de accu leeg (ESS-minimum) als er geen auto laadt en Energymix niets stuurt?

    Alleen huis en zon: de zon laadt bij, het huis trekt eraf. Binnen de planning met de
    prognose; daarna herhaalt hij het laatst bekende dagpatroon (verbruik en zon per uur).
    Met marge: krap = 20% meer verbruik en 30% minder zon, ruim = 15% minder en 30% meer zon.
    """
    cap = cfg.battery_capacity_kwh
    if not plans or not cap:
        return {}
    eff_c = cfg.charge_efficiency if 0 < cfg.charge_efficiency <= 1 else 0.93
    eff_rt = cfg.roundtrip_efficiency if 0 < cfg.roundtrip_efficiency <= 1 else 0.85
    eff_d = min(1.0, eff_rt / eff_c)
    floor_e = cap * floor / 100

    # Stappen: (start, uren, huis kW, zon kW); na de planning het laatst bekende patroon per uur
    steps = []
    pattern: dict[int, tuple[float, float]] = {}
    for sp in plans:
        h = _hours(sp)
        start = max(sp.start, now)
        hrs = (sp.end - start).total_seconds() / 3600
        if h <= 0 or hrs <= 0:
            continue
        house_kw, pv_kw = sp.house_kwh / h, sp.pv_kwh / h
        steps.append((start, hrs, house_kw, pv_kw))
        pattern[sp.start.astimezone(tz).hour] = (house_kw, pv_kw)
    t = plans[-1].end
    end = now + timedelta(days=RUNWAY_DAYS)
    default = (cfg.house_load_default_w / 1000, 0.0)
    while t < end:
        house_kw, pv_kw = pattern.get(t.astimezone(tz).hour, default)
        steps.append((t, 1.0, house_kw, pv_kw))
        t += timedelta(hours=1)

    out: dict = {"basis_until": plans[-1].end.isoformat()}
    for name, (fh, fp) in RUNWAY_CASES.items():
        e = cap * soc / 100
        at_ = None
        if e <= floor_e:
            at_ = now
        for start, hrs, house_kw, pv_kw in steps:
            if at_ is not None:
                break
            net_kw = pv_kw * fp - house_kw * fh
            if net_kw >= 0:
                e = max(e, min(cap, e + net_kw * hrs * eff_c))  # zon laadt bij tot vol
                continue
            drain = -net_kw / eff_d  # kWh uit de accu per uur
            left_h = (e - floor_e) / drain
            if left_h <= hrs:
                at_ = start + timedelta(hours=left_h)
            e -= drain * hrs
        out[name] = at_.isoformat() if at_ else None
    return out


@dataclass
class _Sim:
    soc_e: list[float]
    cost: list[float]
    imp: list[float]
    exp: list[float]
    terminal_e: float
    gb: list[float] = field(default_factory=list)  # van het net de accu in


def past_price_median(history: list[PriceSlot], now: datetime, days: int = 7) -> float | None:
    """Mediaan van de prijzen van de afgelopen dagen (wat stroom "normaal" kost)."""
    since = now - timedelta(days=days)
    past = sorted(s.price for s in history if since <= s.start < now)
    return past[len(past) // 2] if len(past) >= 24 else None


def next_day_solar_surplus(cfg, state: State, fc: Forecast, plan_end: datetime, tz) -> float | None:
    """Hoeveel zon (kWh) blijft er de dag na de planning over voor de accu, na het huisverbruik overdag?

    In de zwakke zonmaanden (okt-feb) niets: dan valt de prognose vaak tegen en loont wachten op
    de zon niet. Anders de prognose voor morgen (of die van vandaag als schatting); zonder
    prognose weten we het niet (None).
    """
    if plan_end.astimezone(tz).month in WEAK_SUN_MONTHS:
        return 0.0
    solar = state.solar_tomorrow_kwh if state.solar_tomorrow_kwh is not None else state.solar_today_kwh
    if solar is None:
        return None
    prof = fc.house_profile_w or {}
    house_day = sum(prof.get(h, cfg.house_load_default_w) for h in range(9, 17)) / 1000
    return max(0.0, solar - house_day)


def _blocks(plans: list[SlotPlan], kinds: list[str], kwh: list[float]) -> list[dict]:
    """Aaneengesloten kwartieren met dezelfde actie als blokken (laden / bewaren / terugleveren)."""
    out: list[dict] = []
    for i, k in enumerate(kinds):
        if not k:
            continue
        if out and out[-1]["kind"] == k and out[-1]["_last"] == i - 1:
            b = out[-1]
            b["end"], b["_last"] = plans[i].end.isoformat(), i
            b["kwh"] += kwh[i]
            b["_eur"] += kwh[i] * (plans[i].sell_price if k == "export" else plans[i].price)
        else:
            out.append({"kind": k, "start": plans[i].start.isoformat(), "end": plans[i].end.isoformat(),
                        "kwh": kwh[i], "_last": i,
                        "_eur": kwh[i] * (plans[i].sell_price if k == "export" else plans[i].price)})
    for b in out:
        b["avg_price"] = round(b.pop("_eur") / b["kwh"], 4) if b["kwh"] > EPS else None
        b["kwh"] = round(b["kwh"], 1)
        b.pop("_last")
    return out


def _exact_plan(cfg, plans, slots, state, eco, charge_cap, charge_w, export_cap, spill, max_e, e0, floor_e,
                reserve_e, margin_e, eff_c, eff_d, eff_rt, terminal_value, cheap_limit, now, allow_hold, min_e,
                gc, hold, ex, sim_at, total, cur_total, tz):
    """Rekent de accu exact door (optimizer.py) en vergelijkt dat met de stap-voor-stap planning.

    Geeft (info voor het dashboard, (gc, hold, ex) van de exacte planning of None). De exacte
    planning wordt met dezelfde simulatie nagerekend; alleen als die echt goedkoper is komt er een
    voorstel terug.
    """
    import time as _time

    from . import optimizer

    n = len(plans)
    day_end = now + timedelta(hours=24)
    rows = []
    for i, sp in enumerate(plans):
        h = _hours(sp)
        pv_car = min(sp.pv_kwh, sp.car_kwh)
        net = sp.pv_kwh - pv_car - sp.house_kwh - eco[i]
        car_on = sp.car_kwh > EPS
        rows.append(optimizer.Slot(
            price=sp.price, sell=sp.sell_price, spill=spill[i],
            need=max(0.0, -net), surplus=max(0.0, net), car_import=sp.car_kwh - pv_car,
            charge_cap=charge_cap[i], solar_cap=charge_cap[i] if car_on else charge_w / 1000 * h,
            export_cap=export_cap[i], max_e=max_e[i],
            grid_ok=(cfg.grid_charge_enabled or sp.price < 0) and eco[i] <= EPS,
            margin=(i > 0 and sp.start < day_end and sp.price > cheap_limit and sp.house_kwh > sp.pv_kwh + EPS),
        ))
    pricey = [plans[k].price for k in range(n) if rows[k].margin]
    margin_price = (sorted(pricey)[len(pricey) // 2] * eff_d
                    if pricey and cfg.grid_charge_enabled and margin_e > floor_e + EPS else 0.0)
    cap = cfg.battery_capacity_kwh

    def run(r_e):
        res = optimizer.solve(rows, e0, floor_e, r_e, margin_e, eff_c, eff_d, terminal_value,
                              charge_hurdle=max(0.0, cfg.arbitrage_min_spread) * eff_c * eff_d,
                              export_hurdle=max(0.0, cfg.export_min_spread), margin_price=margin_price)
        if res is None:
            return None
        # Terug naar de vorm van de planner, en met de simulatie narekenen
        gc2, hold2, ex2 = [0.0] * n, [False] * n, [0.0] * n
        for i in range(n):
            g = res.g[i]
            if g > 0.01 and g >= min_e[i] * 0.9:
                gc2[i] = g
            elif rows[i].need > EPS and allow_hold and res.d[i] < rows[i].need * 0.5:
                hold2[i] = True
            if res.x[i] > 0.01:
                ex2[i] = res.x[i]
        keep = gc[:], hold[:], ex[:]
        gc[:], hold[:], ex[:] = gc2, hold2, ex2
        sim_ = sim_at(r_e)
        gc[:], hold[:], ex[:] = keep
        return gc2, hold2, ex2, sim_, total(sim_)

    # Reserve: wat jij instelt, en (als terugleveren aan staat) ook een paar lagere standen tot
    # minimum + marge. Lager kiezen alleen als dat per stap genoeg extra oplevert.
    user_pct = cfg.battery_reserve_soc
    low_pct = max(margin_e / cap * 100 if cap else 0.0, 5.0)
    cands = [user_pct]
    if cfg.export_enabled and any(r.export_cap > EPS for r in rows):
        p = user_pct - 5
        while p > low_pct + 0.5 and len(cands) < 4:
            cands.append(p)
            p -= 5
        if user_pct - low_pct > 2.5 and len(cands) < 5:
            cands.append(round(low_pct, 1))
    t0 = _time.monotonic()
    runs: dict = {}
    for p in cands:
        out = run(cap * p / 100)
        if out is not None:
            runs[p] = out
        if p == user_pct and out is None:
            break
    ms = int((_time.monotonic() - t0) * 1000)
    if user_pct not in runs:
        return {"ok": False, "solve_ms": ms}, None, reserve_e
    best = user_pct
    min_gain = max(0.0, cfg.reserve_auto_min_gain_eur)
    for p in cands[1:]:
        if p in runs and runs[p][4] < runs[best][4] - min_gain:
            best = p
    chosen = best if cfg.reserve_mode == "auto" else user_pct
    gc2, hold2, ex2, sim, exact_total = runs[chosen]
    plan_sim = sim_at(reserve_e)

    def kinds(gcs, holds, sim_):
        out, kwh = [], []
        for i in range(n):
            if min(gcs[i], sim_.imp[i]) > 0.01:
                out.append("charge")
                kwh.append(min(gcs[i], sim_.imp[i]))
            elif ex_cur[i] > 0.01 and sim_.exp[i] > 0.01:
                out.append("export")
                kwh.append(min(ex_cur[i], sim_.exp[i]))
            elif holds[i]:
                out.append("hold")
                kwh.append(sim_.imp[i])
            else:
                out.append("")
                kwh.append(0.0)
        return out, kwh

    ex_cur = ex2
    k_exact, kwh_exact = kinds(gc2, hold2, sim)
    ex_cur = ex
    k_plan, kwh_plan = kinds(gc, hold, plan_sim)
    gain = cur_total - exact_total
    info = {
        "ok": True,
        "solve_ms": ms,
        "reserve_pct": chosen,
        "reserve_user_pct": user_pct,
        "reserve_best_pct": best,
        "reserves": [{"pct": p, "gain_eur": round(cur_total - runs[p][4], 2)} for p in cands if p in runs],
        "plan_eur": round(cur_total, 2),
        "exact_eur": round(exact_total, 2),
        "gain_eur": round(gain, 2),
        "adopted": False,
        "plan_blocks": _blocks(plans, k_plan, kwh_plan),
        "exact_blocks": _blocks(plans, k_exact, kwh_exact),
        "exact_soc": [round(e / cfg.battery_capacity_kwh * 100, 1) for e in sim.soc_e],
        "export_kwh": {"plan": round(sum(plan_sim.exp[i] for i in range(n) if ex[i] > EPS), 1),
                       "exact": round(sum(sim.exp[i] for i in range(n) if ex2[i] > EPS), 1)},
        "charge_kwh": {"plan": round(sum(min(gc[i], plan_sim.imp[i]) for i in range(n)), 1),
                       "exact": round(sum(min(gc2[i], sim.imp[i]) for i in range(n)), 1)},
    }
    return info, ((gc2, hold2, ex2) if gain > 0.05 else None), cap * chosen / 100


def _plan_battery(cfg, tz, now, slots, plans: list[SlotPlan], state: State, fc: Forecast, season, car: CarPlan,
                  allow_hold: bool = True, past_median: float | None = None, exact: bool = False) -> dict:
    cap = cfg.battery_capacity_kwh
    eff_c = cfg.charge_efficiency if 0 < cfg.charge_efficiency <= 1 else 0.93
    eff_rt = cfg.roundtrip_efficiency if 0 < cfg.roundtrip_efficiency <= 1 else 0.85
    eff_d = min(1.0, eff_rt / eff_c)
    floor_e = cap * floor_pct(cfg, state) / 100  # Victron ESS-minimum: tot hier ontlaadt de accu
    margin_e = cap * plan_floor_pct(cfg, state) / 100  # minimum + marge: buffer voor als de prognose tegenvalt
    reserve_e = cap * cfg.battery_reserve_soc / 100
    target_e = cap * cfg.battery_target_soc / 100
    e0 = cap * state.soc / 100
    # Laadvermogen van de accu: wat de Victron kan (DVCC max). Het "geleerde" vermogen uit de
    # statistiek is meestal gemeten terwijl de zon laadde en dus te laag om mee te plannen.
    charge_w = cfg.dvcc_max_charge_current * cfg.battery_nominal_voltage * eff_c
    n = len(plans)

    # Laadvermogen per slot: begrensd door de aansluiting als de auto laadt
    charge_cap = []
    for sp in plans:
        h = _hours(sp)
        car_w = sp.car_kwh / h * 1000 if h else 0
        house_w = sp.house_kwh / h * 1000 if h else 0
        pv_w = sp.pv_kwh / h * 1000 if h else 0
        ac_limit = battery_ac_limit_w(cfg, expected_others_a(cfg, house_w, car_w, pv_w))
        charge_cap.append(max(0.0, min(charge_w, ac_limit * eff_c)) / 1000 * h)
    max_e = [cap if sp.price < 0 else target_e for sp in plans]
    # Terugleveren: de Multi's leveren huis + net samen, en mogen samen niet boven hun grens
    # (een deel van hun continu vermogen, op 100% is het rendement slecht). Verbruikt het huis
    # op dat moment meer, dan gaat er minder naar het net.
    inv_w, grid_cap_w = inverter_limit_w(cfg), export_grid_cap_w(cfg)
    export_cap = []
    for sp in plans:
        h = _hours(sp)
        if not (cfg.export_enabled and sp.car_kwh <= EPS and sp.zappi_mode != "Fast"):
            export_cap.append(0.0)
            continue
        house_from_battery = max(0.0, sp.house_kwh - max(0.0, sp.pv_kwh - sp.car_kwh))
        export_cap.append(max(0.0, min(grid_cap_w / 1000 * h, inv_w / 1000 * h - house_from_battery)))
    # Waarde van energie die aan het eind nog in de accu zit: wat die later bespaart
    # (goedkope prijs, na ontlaadverlies). Voorzichtig gerekend, anders lijkt "bewaren"
    # tot na de planning altijd winst en gaat hij 's nachts zonder reden bewaren.
    q = sorted(sp.price for sp in plans) or [0.2]
    terminal_value = q[len(q) // 4] * eff_d
    # Op verzoek: wat na de bekende prijzen nog in de accu zit waarderen tegen wat stroom de
    # afgelopen week normaal kostte. Na een windige (goedkope) periode laadt hij dan vol, in de
    # verwachting dat het daarna weer duurder wordt.
    terminal_why = "voorzichtig: goedkope prijs uit de planning"
    # Alleen als de prijzen van morgen al bekend zijn (na ±13:00): anders zou hij vóór 13:00 al vol
    # laden terwijl morgen misschien nog goedkoper is. Eerst kiezen tussen vandaag en morgen.
    known_h = (plans[-1].end - now).total_seconds() / 3600 if plans else 0
    # De weekmediaan is een gok over de prijzen na de bekende uren: een marge eraf, zodat hij alleen
    # vol laadt als het nu duidelijk goedkoper is dan normaal, niet voor een paar cent die in het
    # weekend zomaar weg kan zijn.
    margin = min(90.0, max(0.0, cfg.week_value_margin_pct)) / 100
    week_e = past_median * (1 - margin) if past_median is not None else None
    if (cfg.battery_end_value == "week" and week_e is not None and week_e * eff_d > terminal_value
            and known_h >= WEEK_VALUE_MIN_HOURS):
        terminal_value = week_e * eff_d
        terminal_why = (f"mediaan afgelopen week €{past_median:.3f} min {margin * 100:.0f}% marge, na verlies"
                        if margin > 0 else f"mediaan afgelopen week €{past_median:.3f}, na verlies")

    # Ochtend-eco (door de autoplanning gekozen): accu/zon → auto
    eco = [sp.car_eco_kwh for sp in plans]

    gc = [0.0] * n
    ex = [0.0] * n
    hold = [False] * n  # accu niet ontladen: huis van het net (bewaren voor later)
    spill = [min(sp.sell_price, sl.energy if sl.energy is not None else sp.price - cfg.energy_tax_eur)
             for sp, sl in zip(plans, slots)]

    def simulate() -> _Sim:
        e = e0
        soc_e, cost, imp_l, exp_l, gb_l = [], [], [], [], []
        for i, sp in enumerate(plans):
            # Laadt de auto, dan pakt hij de zon eerst; de rest komt van het net
            # (feed-in dicht: de accu levert niet aan de auto). Pas wat daarna aan
            # zon over is gaat naar huis en accu.
            pv_car = min(sp.pv_kwh, sp.car_kwh)
            imp = sp.car_kwh - pv_car
            exp = 0.0
            net = sp.pv_kwh - pv_car - sp.house_kwh - eco[i]
            ch_cap = charge_cap[i] if sp.car_kwh > EPS else charge_w / 1000 * _hours(sp)
            used = 0.0
            if net >= 0:
                room = max(0.0, (max(max_e[i], e) - e) / eff_c)
                ch = min(net, room, ch_cap)
                e += ch * eff_c
                used = ch
                exp += net - ch
            else:
                need = -net
                if hold[i] or gc[i] > EPS:
                    imp += need  # accu bewaart (of laadt): huis van het net
                else:
                    avail = max(0.0, (e - floor_e) * eff_d)
                    dis = min(need, avail)
                    e -= dis / eff_d
                    imp += need - dis
            g = min(gc[i], max(0.0, (max_e[i] - e) / eff_c), max(0.0, charge_cap[i] - used))
            e += g * eff_c
            imp += g
            gb_l.append(g)
            x = min(ex[i], max(0.0, (e - reserve_e) * eff_d), export_cap[i])
            e -= x / eff_d
            exp += x
            # Zonnestroom die over loopt omdat de accu vol is: kale prijs (niet op rekenen);
            # bewust terugleveren: de ingestelde terugleverprijs
            c = imp * sp.price - (exp - x) * spill[i] - x * sp.sell_price
            soc_e.append(e)
            cost.append(c)
            imp_l.append(imp)
            exp_l.append(exp)
        return _Sim(soc_e, cost, imp_l, exp_l, e, gb_l)

    def total(sim: _Sim) -> float:
        return sum(sim.cost) - sim.terminal_e * terminal_value

    base = simulate()
    base_total = total(base)
    # Wanneer raakt de accu leeg als we niets doen? En waarom (verbruik vs zon tot dan)?
    empty_idx = next((i for i in range(n) if base.soc_e[i] <= floor_e + 0.05 and plans[i].house_kwh > plans[i].pv_kwh), None)
    upto = empty_idx + 1 if empty_idx is not None else n
    why_empty = ""
    if empty_idx is not None:
        when = (f"nu al op of onder het minimum ({state.soc:.0f}%, minimum {floor_e / cap * 100:.0f}%)"
                if e0 <= floor_e + 0.05 else
                f"om {_fmt(plans[empty_idx].start, tz, now)} op het minimum ({floor_e / cap * 100:.0f}%)")
        why_empty = (
            f"; zonder bewaren is de accu {when} "
            f"(tot dan huis {sum(p.house_kwh for p in plans[:upto]):.0f} kWh"
            + (f", auto eco {sum(eco[:upto]):.0f} kWh" if sum(eco[:upto]) > 0.5 else "")
            + f", zon {sum(p.pv_kwh for p in plans[:upto]):.0f} kWh)"
        )
    cur = base
    cur_total = base_total
    charge_why: dict[int, str] = {}
    export_why: dict[int, str] = {}
    hold_why: dict[int, str] = {}

    step_charge = [min(charge_cap[i], charge_w / 1000 * _hours(plans[i])) for i in range(n)]
    # Laden in kleine porties: vaak loont alleen de eerste kWh (die de avondpiek dekt) en de rest
    # niet (die vervangt goedkopere nachtstroom). Met een heel slot tegelijk middelde dat weg.
    # Minstens de minimale laadstroom, anders valt het later weg als "mini-actie".
    min_e = [cfg.dvcc_min_charge_current * cfg.battery_nominal_voltage * eff_c / 1000 * _hours(sp) for sp in plans]
    step_small = [min(step_charge[i], max(CHARGE_STEP_KWH, min_e[i] * 1.05)) for i in range(n)]
    # Alleen zinvolle kandidaten proberen: laden in de goedkoopste helft, leveren in de duurste
    by_price = sorted(p.price for p in plans)
    by_sell = sorted(p.sell_price for p in plans)
    cheap_limit = by_price[len(by_price) // 2] if by_price else 0
    sell_limit = by_sell[(len(by_sell) * 2) // 3] if by_sell else 0
    # Tijdens ochtend-eco levert de accu aan de auto: dan niet bewaren of van het net laden
    charge_idx = [i for i in range(n) if (plans[i].price <= cheap_limit or plans[i].price < 0) and eco[i] <= EPS]
    export_idx = [i for i in range(n) if export_cap[i] > EPS and plans[i].sell_price >= sell_limit]
    hold_ok = set(i for i in charge_idx if plans[i].house_kwh > plans[i].pv_kwh + EPS)
    hold_blocks: list[list[int]] = []
    for i in range(n):
        block, j = [], i
        while j < n and j in hold_ok and (not block or plans[j].start == plans[block[-1]].end):
            block.append(j)
            if (plans[j].end - plans[i].start).total_seconds() >= HOLD_MIN_MINUTES * 60:
                hold_blocks.append(block)
                break
            j += 1
    def via_export(sim: _Sim, skip, applied: float) -> bool:
        """Komt de winst vooral uit extra terugleveren later? Dan is het eigenlijk
        inkopen om te verkopen, en geldt de (hogere) drempel voor terugleveren."""
        extra = sum(sim.exp[k] - cur.exp[k] for k in range(n) if k not in skip)
        return extra > 0.5 * applied * eff_c * eff_d

    # Laden én bewaren in één keer. De greedy hieronder probeert één actie tegelijk, en
    # dan levert "'s nachts goedkoop laden" niets op: de accu loopt in de goedkope uren
    # erna (de ochtend) gewoon weer leeg. Pas samen met "niet ontladen zolang het goedkoop
    # is" komt de energie bij de dure piek terecht. Daarom eerst een eenvoudige regel
    # doorrekenen: B kWh in de goedkoopste uren laden, en de accu alleen gebruiken boven
    # prijs d. Alle combinaties van B en d, de beste is het startpunt voor de greedy.
    seed_best = None  # (per_kwh, gain, gc, hold, sim)
    if (cfg.grid_charge_enabled and cap) and charge_idx:
        cheap_first = sorted(charge_idx, key=lambda k: (plans[k].price, k))
        room_e = max(0.0, (target_e - floor_e) / eff_c)
        budgets = [1.0, 2.0, 3.0] + [room_e * f for f in (0.1, 0.2, 0.3, 0.4, 0.5, 0.65, 0.8, 1.0)]
        levels = sorted({p.price for p in plans})
        cutoffs = [None]
        if allow_hold:
            cutoffs += sorted({levels[int(len(levels) * f)] for f in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8)})
        min_run = timedelta(minutes=HOLD_MIN_MINUTES)
        # Ook laden óm terug te leveren: goedkoop laden, bewaren, en in de duurste uren
        # terugleveren. Eén stap tegelijk vindt dat nooit: laden zonder geplande teruglevering
        # levert alleen eigen gebruik op, en terugleveren zonder lading kan niet. Daarom hier ook
        # varianten met teruglevering in de duurste K kwartieren.
        export_sets: list[list[int]] = [[]]
        if export_idx:
            dearest = sorted(export_idx, key=lambda k: (-plans[k].sell_price, k))
            for count in (4, 8, 12, 16, 24):
                if count > len(dearest):
                    break
                export_sets.append(dearest[:count])
        for d in cutoffs:
            hold_try = [False] * n
            if d is not None:
                for k in range(n):
                    hold_try[k] = plans[k].price < d and plans[k].house_kwh > plans[k].pv_kwh + EPS and eco[k] <= EPS
                # Alleen blokken van minstens een uur
                k = 0
                while k < n:
                    if not hold_try[k]:
                        k += 1
                        continue
                    j = k
                    while j + 1 < n and hold_try[j + 1] and plans[j + 1].start == plans[j].end:
                        j += 1
                    if plans[j].end - plans[k].start < min_run:
                        for m in range(k, j + 1):
                            hold_try[m] = False
                    k = j + 1
            for budget in budgets:
                gc_try = [0.0] * n
                left = budget
                for k in cheap_first:
                    if left <= EPS:
                        break
                    gc_try[k] = min(step_charge[k], left)
                    left -= gc_try[k]
                for ex_set in export_sets:
                    ex_try = [0.0] * n
                    for k in ex_set:
                        if not hold_try[k] and gc_try[k] <= EPS:
                            ex_try[k] = export_cap[k]
                    gc[:], hold[:], ex[:] = gc_try, hold_try, ex_try
                    sim = simulate()
                    if not ex_set:
                        no_export = sim
                    else:
                        # De teruglevering zelf moet ook de drempel voor terugleveren halen,
                        # anders verkoopt hij bestaande lading bij een klein prijsverschil
                        sold = sum(sim.exp) - sum(no_export.exp)
                        if sold <= EPS or (total(no_export) - total(sim)) / sold <= cfg.export_min_spread:
                            continue
                    touched = [k for k in range(n) if gc_try[k] > EPS or hold_try[k]]
                    applied = sum(max(0.0, sim.imp[k] - cur.imp[k]) for k in touched)
                    gain = cur_total - total(sim)
                    if applied > EPS and gain > 0.01:
                        per_kwh = gain / applied
                        threshold = cfg.arbitrage_min_spread
                        if via_export(sim, set(touched), applied):
                            threshold = max(threshold, cfg.export_min_spread)
                        if per_kwh > threshold and (seed_best is None or seed_best[2] is None or gain > seed_best[1]):
                            seed_best = (per_kwh, gain, gc_try, hold_try, sim, ex_try)
                        elif seed_best is None or seed_best[2] is None:
                            # Niet goed genoeg: onthouden voor de uitleg waarom er niet geladen wordt
                            if seed_best is None or per_kwh > seed_best[0]:
                                seed_best = (per_kwh, gain, None, None, None, None)
        gc[:], hold[:], ex[:] = [0.0] * n, [False] * n, [0.0] * n
        if seed_best and seed_best[2] is not None:
            per_kwh, _, gc_try, hold_try, sim, ex_try = seed_best
            gc[:], hold[:], ex[:] = gc_try, hold_try, ex_try
            # Teruglevering die niets oplevert (geen lading boven de reserve) niet meenemen
            seed_total = total(sim)
            for k in range(n):
                if ex[k] > EPS:
                    keep = ex[k]
                    ex[k] = 0.0
                    sim_k = simulate()
                    if total(sim_k) <= seed_total + 0.001:
                        sim, seed_total = sim_k, total(sim_k)
                    else:
                        ex[k] = keep
            # Waar wordt de energie gebruikt? Het slot dat het meest goedkoper wordt.
            touched = {k for k in range(n) if gc[k] > EPS or hold[k]}
            diffs = [(cur.cost[j] - sim.cost[j], j) for j in range(n) if j not in touched]
            j = max(diffs)[1] if diffs else None
            use = f"bespaart om {_fmt(plans[j].start, tz, now)} (€{plans[j].price:.3f})" if j is not None else "bespaart later"
            sold = [k for k in range(n) if ex[k] > EPS]
            if sold:
                top = max(sold, key=lambda k: plans[k].sell_price)
                use += f", en terugleveren om {_fmt(plans[top].start, tz, now)} (€{plans[top].sell_price:.3f})"
            for k in sold:
                export_why[k] = (f"terugleveren à €{plans[k].sell_price:.3f}: goedkoop geladen en bewaard "
                                 f"voor de duurste uren")
            for k in range(n):
                if gc[k] > EPS:
                    charge_why[k] = (
                        f"negatieve prijs €{plans[k].price:.4f}: accu laden" if plans[k].price < 0
                        else f"laden à €{plans[k].price:.3f}, {use}: +€{per_kwh:.2f}/kWh"
                    )
                elif hold[k]:
                    hold_why[k] = f"accu bewaren: huis nu van het net (€{plans[k].price:.3f}), {use}: +€{per_kwh:.2f}/kWh"
            cur, cur_total = sim, total(sim)

    for _ in range(300):
        best = None
        for i in charge_idx:
            sp = plans[i]
            # Laden van het net
            if (cfg.grid_charge_enabled or sp.price < 0) and gc[i] < step_charge[i] - EPS:
                # Negatieve prijs: meteen vol; anders in porties (de eerste portie minstens de minimale stroom)
                delta = step_charge[i] - gc[i] if sp.price < 0 else min(step_charge[i] - gc[i], step_small[i])
                gc[i] += delta
                sim = simulate()
                gc[i] -= delta
                gain = cur_total - total(sim)
                applied = sim.imp[i] - cur.imp[i]
                if applied > EPS:
                    per_kwh = gain / applied
                    threshold = 0.0 if sp.price < 0 else cfg.arbitrage_min_spread
                    if sp.price >= 0 and via_export(sim, (i,), applied):
                        threshold = max(threshold, cfg.export_min_spread)
                    if per_kwh > threshold and (best is None or per_kwh > best[0]):
                        best = (per_kwh, "gc", i, delta, sim, per_kwh)
        for block in hold_blocks if allow_hold else []:
            # Bewaren: een heel blok (min. een uur) het huis van het net, accu sparen.
            # Per blok i.p.v. per kwartier, anders kiest hij losse goedkope kwartiertjes.
            new_slots = [k for k in block if not hold[k]]
            if not new_slots or any(gc[k] > EPS for k in block):
                continue
            for k in new_slots:
                hold[k] = True
            sim = simulate()
            for k in new_slots:
                hold[k] = False
            gain = cur_total - total(sim)
            applied = sum(sim.imp[k] - cur.imp[k] for k in new_slots)
            if applied > EPS:
                per_kwh = gain / applied
                # Sluit het aan op een blok dat al bewaart, dan liever dat verlengen:
                # één lang blok i.p.v. een paar losse (scheelt geschakel)
                touches = (block[0] > 0 and hold[block[0] - 1]) or (block[-1] + 1 < n and hold[block[-1] + 1]) or any(
                    hold[k] for k in block
                )
                rank = per_kwh + (HOLD_STICKY_EUR if touches else 0.0)
                # Bewaren kost geen extra laadverlies (er gaat niets extra de accu in en uit), dus
                # een kleinere drempel dan voor laden van het net
                threshold = min(cfg.arbitrage_min_spread, PASSTHROUGH_MIN_EUR)
                if via_export(sim, block, applied):
                    threshold = max(threshold, cfg.export_min_spread)
                if per_kwh > threshold and (best is None or rank > best[0]):
                    best = (rank, "hold", new_slots, 0.0, sim, per_kwh)
        for i in export_idx:
            # Terugleveren
            if ex[i] < export_cap[i] - EPS:
                delta = export_cap[i] - ex[i]
                ex[i] += delta
                sim = simulate()
                ex[i] -= delta
                gain = cur_total - total(sim)
                applied = sim.exp[i] - cur.exp[i]
                if applied > EPS:
                    per_kwh = gain / applied
                    if per_kwh > cfg.export_min_spread and (best is None or per_kwh > best[0]):
                        best = (per_kwh, "ex", i, delta, sim, per_kwh)
        if best is None:
            break
        _, kind, i, delta, sim, per_kwh = best
        # Waar zit het effect? Bij laden: het slot dat het meest goedkoper wordt;
        # bij leveren: het slot dat duurder wordt (daar wordt later bijgekocht)
        held = i if kind == "hold" else [i]
        diffs = [(cur.cost[j] - sim.cost[j], j) for j in range(n) if j not in held]
        if kind in ("gc", "hold"):
            _, j = max(diffs) if diffs else (0, i)
        else:
            d, j = min(diffs) if diffs else (0, i)
            if d > -EPS:
                j = None
        exp_gain = [(sim.exp[k] - cur.exp[k], k) for k in range(n) if k not in held]
        sells_later = kind in ("gc", "hold") and via_export(sim, held, sum(sim.imp[k] - cur.imp[k] for k in held))
        if sells_later:
            j = max(exp_gain)[1]
            use = f"meer terugleveren om {_fmt(plans[j].start, tz, now)} (€{plans[j].sell_price:.3f})"
        elif kind in ("gc", "hold") and j is not None:
            use = f"accu dekt om {_fmt(plans[j].start, tz, now)} (€{plans[j].price:.3f})"
        if kind == "hold":
            for k in held:
                hold[k] = True
                hold_why[k] = (
                    f"accu bewaren: huis nu van het net (€{plans[k].price:.3f}), {use}: +€{per_kwh:.2f}/kWh"
                    + ("" if sells_later else why_empty)
                )
        elif kind == "gc":
            gc[i] += delta
            if plans[i].price < 0:
                charge_why[i] = f"negatieve prijs €{plans[i].price:.4f}: accu laden"
            else:
                charge_why[i] = (
                    f"laden à €{plans[i].price:.3f}, "
                    + (use if sells_later else f"bespaart om {_fmt(plans[j].start, tz, now)} (€{plans[j].price:.3f})")
                    + f": +€{per_kwh:.2f}/kWh"
                )
        else:
            ex[i] += delta
            later = (
                f"later bijkopen om {_fmt(plans[j].start, tz, now)} à €{plans[j].price:.3f}"
                if j is not None
                else f"later goedkoop bijladen (≈€{terminal_value:.3f})"
            )
            export_why[i] = f"terugleveren à €{plans[i].sell_price:.3f}, {later}: +€{per_kwh:.2f}/kWh"
        cur, cur_total = sim, total(sim)

    # Bewaren nog eens nalopen. De greedy kiest bewaren soms vóór het laden: dan lijkt "vanavond
    # het huis van het net (€0,19) en de accu sparen" winst, terwijl de accu morgen toch goedkoop
    # (€0,13) vol laadt. Ontladen nu en straks goedkoper bijladen is dan beter. Per bewaar-blok:
    # haal het weg, laad waar nodig opnieuw bij in de goedkoopste uren, en houd wat het goedkoopst is.
    def topup() -> tuple[_Sim, float]:
        sim_c = simulate()
        tot_c = total(sim_c)
        for _ in range(200):
            pick = None
            for k in charge_idx:
                if not (cfg.grid_charge_enabled or plans[k].price < 0) or gc[k] >= step_charge[k] - EPS:
                    continue
                d = min(step_charge[k] - gc[k], step_small[k])
                gc[k] += d
                sim_t = simulate()
                gc[k] -= d
                applied_t = sim_t.imp[k] - sim_c.imp[k]
                if applied_t > EPS:
                    per = (tot_c - total(sim_t)) / applied_t
                    thr = 0.0 if plans[k].price < 0 else cfg.arbitrage_min_spread
                    if per > thr and (pick is None or per > pick[0]):
                        pick = (per, k, d, sim_t)
            if pick is None:
                break
            _, k, d, sim_c = pick
            gc[k] += d
            tot_c = total(sim_c)
            charge_why.setdefault(k, f"laden à €{plans[k].price:.3f}: goedkoper dan de accu eerder sparen")
        return sim_c, tot_c

    def try_unhold(slots_off: list[int], slack: float) -> bool:
        nonlocal cur, cur_total
        keep_gc, keep_hold, keep_why = gc[:], hold[:], dict(charge_why)
        for m in slots_off:
            hold[m] = False
        sim_p, tot_p = topup()
        if tot_p < cur_total - slack:
            cur, cur_total = sim_p, tot_p
            for m in slots_off:
                hold_why.pop(m, None)
            return True
        gc[:], hold[:] = keep_gc, keep_hold
        charge_why.clear()
        charge_why.update(keep_why)
        return False

    if allow_hold and any(hold):
        # Per uur, het duurste bewaar-uur eerst: vaak is alleen het begin (vanavond, nog wat duurder)
        # beter uit de accu, en de rest (net zo goedkoop als het laden) wel bewaren.
        hours_held: dict = {}
        for k in range(n):
            if hold[k]:
                hours_held.setdefault(plans[k].start.replace(minute=0), []).append(k)
        for _, ks in sorted(hours_held.items(), key=lambda kv: -max(plans[k].price for k in kv[1])):
            try_unhold(ks, 0.005)
        # Restjes korter dan een uur: liever weg (geen los geschakel), tenzij dat echt geld kost
        k = 0
        while k < n:
            if not hold[k]:
                k += 1
                continue
            j = k
            while j + 1 < n and hold[j + 1] and plans[j + 1].start == plans[j].end:
                j += 1
            if plans[j].end - plans[k].start < timedelta(minutes=HOLD_MIN_MINUTES):
                try_unhold(list(range(k, j + 1)), -0.02)
            k = j + 1

    # Geen mini-acties: een kwartier laden onder de minimale laadstroom, of een
    # restje terugleveren, is de moeite niet en geeft alleen geschakel.
    v_nom = cfg.battery_nominal_voltage
    for _ in range(n):
        tiny = None
        for i in range(n):
            h = _hours(plans[i])
            g = min(gc[i], cur.imp[i])
            if g > EPS and h and g * eff_c / h * 1000 / v_nom < cfg.dvcc_min_charge_current:
                tiny = ("gc", i)
                break
            if ex[i] > EPS and 0 < cur.exp[i] and ex[i] < MIN_EXPORT_KWH:
                tiny = ("ex", i)
                break
        if not tiny:
            break
        kind, i = tiny
        if kind == "gc":
            gc[i] = 0.0
            charge_why.pop(i, None)
        else:
            ex[i] = 0.0
            export_why.pop(i, None)
        cur = simulate()
        cur_total = total(cur)

    # Heel goedkoop (onder cheap_fill_price) en de zon vult de accu de dag na de planning niet:
    # dan meteen vol laden, ook vóór 13:00. Anders wacht hij op de prijzen van morgen terwijl het
    # nu al goedkoper is dan het meestal wordt. Zijn de prijzen van morgen bekend, dan doet het
    # goedkoopste moment het (morgen, als dat goedkoper is en genoeg uren heeft).
    fill_kwh = 0.0
    fill_note = ""
    fill_wait_note = ""
    cheap_fill = sorted((k for k in range(n) if 0 <= plans[k].price < cfg.cheap_fill_price and eco[k] <= EPS),
                        key=lambda k: (plans[k].price, k))
    if cfg.grid_charge_enabled and cfg.cheap_fill_price > 0 and cheap_fill and cap:
        surplus = next_day_solar_surplus(cfg, state, fc, plans[-1].end, tz)
        if surplus is not None:
            # Zo goedkoop: helemaal vol (100%), niet alleen tot het gewone laaddoel
            goal_e = cap - surplus * eff_c
            # Komt er binnen de bekende prijzen duidelijk goedkopere stroom, en past wat nog in de accu
            # moet daar in? Dan nu niet: de lading zou toch maar bewaard worden tot dat goedkopere moment.
            # Eindigen de bekende prijzen in zo'n goedkoop stuk (zakkende prijzen naar de nacht), dan gaat
            # dat goedkope stuk waarschijnlijk door na de bekende prijzen: dan ook wachten.
            room = goal_e - cur.terminal_e
            waited: list[int] = []
            for k in list(cheap_fill):
                later = [j for j in range(k + 1, n) if plans[j].price <= plans[k].price - CHEAP_FILL_WAIT_EUR
                         and eco[j] <= EPS]
                if not later:
                    continue
                fits = sum(step_charge[j] for j in later) * eff_c >= room
                if (n - 1) in later or fits:
                    waited.append(k)
            if waited:
                cheap_fill = [k for k in cheap_fill if k not in waited]
                best = min(range(min(waited) + 1, n), key=lambda j: plans[j].price)
                fill_wait_note = (f"niet vol geladen à €{plans[min(waited)].price:.3f}: om "
                                  f"{_fmt(plans[best].start, tz, now)} is het €{plans[best].price:.3f}, dan laden")
            for k in cheap_fill:
                max_e[k] = cap
            # Per portie, en alleen houden wat echt in de accu blijft: een portie die later
            # alleen zonnestroom wegdrukt (accu al vol als de zon komt) laat hij weg.
            # Wat onder de grens geladen wordt, houdt de accu vast tot de stroom duur genoeg is om
            # het rendementsverlies terug te verdienen: in goedkopere uren het huis direct van het net.
            # Ook als dat pas na de bekende prijzen is: dan blijft het gewoon in de accu.
            fill_hold: list[int] = []
            if allow_hold and cheap_fill:
                top = max(plans[k].price for k in cheap_fill)
                first = min(cheap_fill)
                fill_hold = [j for j in range(first, n) if not hold[j] and gc[j] <= EPS and eco[j] <= EPS
                             and plans[j].price * eff_rt < top]
                for j in fill_hold:
                    hold[j] = True
                cur = simulate()
                cur_total = total(cur)
            todo = list(cheap_fill)
            for _ in range(200):
                short = goal_e - cur.terminal_e
                if short <= 0.2 or not todo:
                    break
                k = todo[0]
                d = min(step_charge[k] - gc[k], max(step_small[k], short / eff_c))
                if d <= EPS:
                    todo.pop(0)
                    continue
                gc[k] += d
                sim = simulate()
                # Wat er echt van het net bijkomt: met zon erbij is de laadstroom al deels bezet,
                # dan past er maar een deel van de portie bij. Dat deel telt, niet de hele portie.
                applied = sim.imp[k] - cur.imp[k]
                # Blijft het in de accu, of wordt het later bewust teruggeleverd? Dan nuttig. Drukt het
                # alleen zonnestroom of later (goedkoper) laden weg, dan niet.
                sold = sum(sim.exp[j] - cur.exp[j] for j in range(n) if ex[j] > EPS)
                # Of het dekt later het huis in uren die duurder zijn dan dit laden: ook nuttig (de accu
                # staat dan vol tot het duurder wordt). Minder bijladen elders telt niet: dat is verschuiven.
                own = sum(cur.imp[j] - sim.imp[j] for j in range(n)
                          if j != k and gc[j] <= EPS and plans[j].price * eff_c * eff_d > plans[k].price)
                kept = sim.terminal_e - cur.terminal_e + max(0.0, sold) / eff_d + max(0.0, own) / eff_d
                if applied < 0.05 or kept < 0.5 * applied * eff_c:
                    gc[k] -= d
                    todo.pop(0)
                    continue
                gc[k] += applied - d
                cur, cur_total = sim, total(sim)
                fill_kwh += applied
                charge_why[k] = (
                    f"laden à €{plans[k].price:.3f}: onder €{cfg.cheap_fill_price:.2f} en de zon vult de accu "
                    f"niet{f' (verwacht {surplus:.0f} kWh zon over)' if surplus > 0.5 else ''}, dus nu vol"
                )
            if fill_hold:
                # Alleen bewaren wat er geladen is: vóór de eerste lading (en zonder lading) niet
                filled = [k for k in cheap_fill if gc[k] > EPS]
                start = min(filled) if filled and fill_kwh > EPS else n
                for j in fill_hold:
                    if j < start:
                        hold[j] = False
                    else:
                        hold_why[j] = (f"bewaren: onder €{cfg.cheap_fill_price:.2f} geladen, accu pas gebruiken "
                                       f"als de stroom het verlies terugverdient (vanaf €{top / eff_rt:.3f})")
                cur = simulate()
                cur_total = total(cur)
            if fill_kwh > EPS:
                fill_note = (f"prijs onder €{cfg.cheap_fill_price:.2f} en weinig zon verwacht"
                             + (f" ({surplus:.0f} kWh over)" if surplus > 0.5 else "")
                             + f": {fill_kwh:.0f} kWh extra geladen, naar {cur.soc_e and max(cur.soc_e) / cap * 100:.0f}%")
            if fill_wait_note:
                fill_note = f"{fill_note}; {fill_wait_note}" if fill_note else fill_wait_note

    # Niet van het net geladen? Zeg dan wat het beste laadmoment zou opleveren tegenover de
    # drempel, anders lijkt het in de herfst (kleine verschillen dag/nacht) alsof hij niets doet.
    skip_why = ""
    if cfg.grid_charge_enabled and not any(gc[i] > EPS for i in range(n)):
        tried = None
        for i in charge_idx:
            if plans[i].price < 0 or step_charge[i] <= EPS:
                continue
            gc[i] = step_small[i]
            sim = simulate()
            gc[i] = 0.0
            applied = sim.imp[i] - cur.imp[i]
            if applied > EPS:
                per_kwh = (cur_total - total(sim)) / applied
                if tried is None or per_kwh > tried[0]:
                    tried = (per_kwh, i)
        if seed_best and seed_best[2] is None and seed_best[0] > 0 and (not tried or seed_best[0] >= tried[0]):
            skip_why = (
                f"laden in de goedkoopste uren{' en bewaren voor de piek' if allow_hold else ''} levert na verliezen "
                f"+€{seed_best[0]:.3f}/kWh op voor eigen gebruik, minder dan de drempel €{cfg.arbitrage_min_spread:.2f}/kWh: niet geladen"
            )
        elif tried and tried[0] > 0:
            per_kwh, i = tried
            skip_why = (
                f"van het net laden om {_fmt(plans[i].start, tz, now)} (€{plans[i].price:.3f}) levert na verliezen "
                f"+€{per_kwh:.3f}/kWh op voor eigen gebruik, minder dan de drempel €{cfg.arbitrage_min_spread:.2f}/kWh: niet geladen"
            )

    # Marge: zakt de verwachte stand in de dure uren (komende 24 uur) onder minimum + marge, dan
    # vooraf in de goedkoopste uren zoveel bijladen dat de buffer er is. Die energie is voor als
    # de prognose tegenvalt (meer verbruik, minder zon); in het echt mag de accu gewoon tot het
    # ESS-minimum zakken. In goedkope uren maakt een lage stand niet uit: het net is dan goedkoop.
    # De marge is zacht: alleen bijladen als dat na verliezen goedkoper is dan het uur dat hij
    # beschermt. Anders zakt de accu daar liever even onder de marge (niet onder het minimum) en
    # laadt hij later goedkoper.
    margin_kwh = 0.0
    day_end = now + timedelta(hours=24)
    pricey = [k for k in range(1, n) if plans[k].start < day_end and plans[k].price > cheap_limit
              and plans[k].house_kwh > plans[k].pv_kwh + EPS]
    if cfg.grid_charge_enabled and margin_e > floor_e + EPS and pricey:
        for _ in range(24):
            # Laagste punt eerst; kan dat nergens goedkoper, dan het volgende
            later = sorted((cur.soc_e[k], k) for k in pricey if margin_e - cur.soc_e[k] > 0.05)
            pick = None
            for low, m in later:
                # Goedkoopste slots vóór dat punt, met laadruimte, die na verliezen goedkoper zijn
                cands = sorted((k for k in range(m) if eco[k] <= EPS and gc[k] < step_charge[k] - EPS
                                and plans[k].price / eff_rt < plans[m].price),
                               key=lambda k: (plans[k].price, k))
                if cands:
                    pick = (low, m, cands)
                    break
            if pick is None:
                break
            low, m, cands = pick
            added = 0.0
            for k in cands:
                need = (margin_e - cur.soc_e[m]) / eff_c
                if need <= EPS:
                    break
                d = min(step_charge[k] - gc[k], need)
                keep_hold = hold[k]
                gc[k] += d
                hold[k] = False
                sim = simulate()
                # Komt het ook echt aan bij het lage punt? Loopt de accu ertussen vol (de goedkopere
                # uren erna laden hem toch al vol), dan duwt dit alleen goedkopere lading weg: dan
                # laadt hij eerder en duurder, en zit er om het lage punt niets extra in.
                rise = sim.soc_e[m] - cur.soc_e[m]
                if rise < 0.5 * d * eff_c:
                    gc[k] -= d
                    hold[k] = keep_hold
                    continue
                cur, cur_total = sim, total(sim)
                added += d
                charge_why[k] = (
                    f"laden voor de marge à €{plans[k].price:.3f}: anders om {_fmt(plans[m].start, tz, now)} "
                    f"op {low / cap * 100:.0f}% (marge tot {floor_label(cfg, state)})"
                )
            margin_kwh += added
            if added <= EPS:
                # Hier helpt bijladen niet (accu loopt ervoor al vol): dit punt overslaan
                pricey = [k for k in pricey if k != m]
                if not pricey:
                    break

    # Bijladen (knop) en onderhoud (af en toe vol): de accu moet uiterlijk in slot "last" een
    # niveau halen. Kies het moment j waarvoor de goedkoopste kwartieren in de uren ervoor dat het
    # goedkoopst halen (gemiddelde prijs per kWh), laad daar, en vul bij tot de simulatie het haalt.
    forced: list[dict] = []
    absorb: set[int] = set()
    goals, maint_note = force_goals(cfg, state, now, plans, tz)
    for goal in goals:
        goal_e = cap * min(100.0, goal["goal_pct"]) / 100
        need_e = goal_e - 0.2
        last = min(goal["last"], n - 1)
        # Haalt het gewone plan het al? Dan niets extra (bij "Nu" telt alleen: zo snel mogelijk)
        if not goal.get("now") and any(cur.soc_e[j] >= need_e for j in range(last + 1)):
            continue

        asap = goal.get("now", False)
        # Venster: minstens FORCE_WINDOW_H, en ruim (1,5×) de tijd die het laden kost
        rate = sorted(step_charge[k] / max(EPS, _hours(plans[k])) for k in range(last + 1))[(last + 1) // 2]
        need_h = (goal_e - min(cur.soc_e[: last + 1])) / eff_c / max(EPS, rate)
        win_h = max(FORCE_WINDOW_H, 1.5 * need_h)
        wide = False

        def window(j: int) -> list[int]:
            if asap or wide:
                return [k for k in range(j + 1) if asap or eco[k] <= EPS]  # "Nu": vanaf nu, ook als de auto laadt
            t0 = plans[j].end - timedelta(hours=win_h)
            return [k for k in range(j + 1) if plans[k].start >= t0 and eco[k] <= EPS]

        def order(ks: list[int]) -> list[int]:
            return ks if asap else sorted(ks, key=lambda k: (plans[k].price, k))

        best = None
        for j in range(last + 1):
            short = (goal_e - cur.soc_e[j]) / eff_c
            ks = order(window(j))
            got, cost = 0.0, 0.0
            for k in ks:
                d = min(step_charge[k] - gc[k], short - got)
                if d <= EPS:
                    continue
                got += d
                cost += d * plans[k].price
                if got >= short - EPS:
                    break
            if got < short - 0.3:
                continue
            avg = cost / got if got > EPS else 0.0
            if best is None or avg < best[0] - 1e-6:
                best = (avg, j)
            if asap:
                break  # het eerste moment dat het kan
        if goal.get("max_price") is not None and (best is None or best[0] > goal["max_price"]):
            # Onderhoud kan wachten: nu niet goedkoop genoeg
            maint_note = goal["wait_note"] + (f"; nu kost het gemiddeld €{best[0]:.3f}" if best else "")
            continue
        if goal.get("max_price") is not None and best is not None:
            # Eindigen de bekende prijzen op hun laagste punt (zakkend naar de nacht), dan loopt
            # dat waarschijnlijk door na de bekende prijzen: onderhoud kan dan nog even wachten tot die
            # prijzen er zijn, in plaats van nu duurder vol te laden. Na de extra dagen wacht hij niet meer.
            tail_price = plans[last].price
            low = min(sp.price for sp in plans[: last + 1])
            if tail_price <= low + 0.005 and best[0] >= tail_price + CHEAP_FILL_WAIT_EUR:
                maint_note = (f"{goal['wait_note']}; nu gemiddeld €{best[0]:.3f}, maar om "
                              f"{_fmt(plans[last].start, tz, now)} is het €{tail_price:.3f} en dat loopt "
                              f"waarschijnlijk door: wacht op de volgende prijzen")
                continue
        if best is None:
            # Niet haalbaar binnen het venster: dan zoveel mogelijk in de goedkoopste uren ervoor
            best, wide = (0.0, last), True
        j = best[1]
        ks = order(window(j))
        for k in range(j + 1):
            max_e[k] = max(max_e[k], goal_e)
        added = 0.0
        spent: set[int] = set()
        for _ in range(4 * len(ks) + 4):
            short = (goal_e - cur.soc_e[j]) / eff_c
            if short <= 0.2:
                break
            k = next((k for k in ks if k not in spent and gc[k] < step_charge[k] - EPS), None)
            if k is None:
                break
            keep = (gc[k], hold[k])
            gc[k] = min(step_charge[k], gc[k] + short)
            hold[k] = False
            sim = simulate()
            applied = sim.imp[k] - cur.imp[k]
            if applied < 0.05:
                # Hier past niets bij (accu loopt al vol of laadstroom is bezet): volgende kwartier
                gc[k], hold[k] = keep
                spent.add(k)
                continue
            gc[k] = keep[0] + applied  # alleen wat er echt bijkomt
            cur = sim
            added += applied
            charge_why[k] = f"{goal['why']}: laden à €{plans[k].price:.3f}"
            if gc[k] >= step_charge[k] - EPS or applied < short - 0.05:
                spent.add(k)
        cur = simulate()
        if goal["kind"] == "maintenance" and cur.soc_e[j] >= need_e:
            # Even vol houden: de BMS balanceert de cellen in de absorptiefase
            for k in range(j + 1, min(n, j + 1 + ABSORB_SLOTS)):
                if gc[k] <= EPS and eco[k] <= EPS:
                    gc[k] = min_e[k]
                    hold[k] = False
                    max_e[k] = max(max_e[k], goal_e)
                    charge_why[k] = "onderhoud: accu vol houden zodat de cellen balanceren"
                    absorb.add(k)
            cur = simulate()
        cur_total = total(cur)
        reached = next((i for i in range(last + 1) if cur.soc_e[i] >= need_e), None)
        forced.append({
            "kind": goal["kind"], "goal_pct": round(goal["goal_pct"], 1), "kwh": round(added, 1),
            "why": goal["why"],
            "reached_at": plans[reached].end.isoformat() if reached is not None else None,
            "avg_price": round(sum(min(gc[k], cur.imp[k]) * plans[k].price for k in ks) /
                               max(EPS, sum(min(gc[k], cur.imp[k]) for k in ks)), 4) if ks else None,
            "from": next((plans[k].start.isoformat() for k in range(j + 1) if k in ks and gc[k] > EPS), None),
        })
    forced_kwh = sum(f["kwh"] for f in forced)

    # Exacte berekening: hetzelfde probleem in één rekenmodel (alle kwartieren tegelijk). De uitkomst
    # wordt met dezelfde simulatie nagerekend als de stap-voor-stap planning; is hij echt goedkoper,
    # dan neemt hij die planning over. De stap-voor-stap planning blijft de basis en het vangnet.
    exact_info = None
    if exact and cap and n:
        def sim_at(r_e: float) -> _Sim:
            nonlocal reserve_e
            keep_r, reserve_e = reserve_e, r_e
            try:
                return simulate()
            finally:
                reserve_e = keep_r

        exact_info, adopt, adopt_reserve_e = _exact_plan(
            cfg, plans, slots, state, eco, charge_cap, charge_w, export_cap, spill, max_e, e0, floor_e, reserve_e,
            margin_e, eff_c, eff_d, eff_rt, terminal_value, cheap_limit, now, allow_hold, min_e,
            gc, hold, ex, sim_at, total, cur_total, tz)
        # "Onder de vulprijs vol laden" is een eigen regel van je instellingen: dan blijft de gewone planning staan
        if adopt is not None and forced_kwh > EPS:
            exact_info["kept_reason"] = "forced"
        elif adopt is not None and fill_kwh > EPS:
            exact_info["kept_reason"] = "cheap_fill"
        elif adopt is not None:
            gc[:], hold[:], ex[:] = adopt
            reserve_e = adopt_reserve_e
            cur = simulate()
            cur_total = total(cur)
            exact_info["adopted"] = True
            for k in range(n):
                if gc[k] > EPS:
                    charge_why[k] = (f"negatieve prijs €{plans[k].price:.4f}: accu laden" if plans[k].price < 0
                                     else f"laden à €{plans[k].price:.3f} (exacte berekening)")
                else:
                    charge_why.pop(k, None)
                if hold[k]:
                    hold_why[k] = f"accu bewaren: huis nu van het net (€{plans[k].price:.3f}), exacte berekening"
                else:
                    hold_why.pop(k, None)
                if ex[k] > EPS:
                    export_why[k] = f"terugleveren à €{plans[k].sell_price:.3f} (exacte berekening)"
                else:
                    export_why.pop(k, None)

    # Passthrough: het huis direct van het net terwijl de accu zijn lading houdt (bewaren, of de
    # accu is vol in een laadkwartier). Wat levert dat op? Vergelijk met dezelfde planning waarin
    # de accu in die kwartieren gewoon het huis voedt: dan moet die stroom later (met verlies)
    # weer worden bijgeladen of mist hij in een duur uur.
    through = [i for i in range(n) if (hold[i] or gc[i] > EPS) and cur.gb[i] < 0.05
               and cur.imp[i] > EPS and plans[i].house_kwh > plans[i].pv_kwh + EPS]
    passthrough: dict = {"value_eur": 0.0, "kwh": 0.0, "slots": []}
    if through:
        keep_gc, keep_hold = gc[:], hold[:]
        for i in through:
            gc[i], hold[i] = 0.0, False
        alt_sim = simulate()
        gc[:], hold[:] = keep_gc, keep_hold
        value = max(0.0, total(alt_sim) - cur_total)
        for i in through:
            if gc[i] > EPS and i not in absorb:
                charge_why[i] = f"accu vol: huis direct van het net (€{plans[i].price:.3f}), accu sparen voor later"
        # Wat is een kWh die zo in de accu blijft later waard? Het verschil tussen beide planningen
        # plus wat het net nu kost, per kWh die het huis nu van het net haalt. Dat verdeelt de winst
        # eerlijk over de kwartieren: winst = kWh × (waarde later − prijs nu).
        grid_kwh = sum(cur.imp[i] for i in through)
        grid_cost = sum(cur.imp[i] * plans[i].price for i in through)
        later = (value + grid_cost) / grid_kwh if grid_kwh > EPS else 0.0
        passthrough = {
            "value_eur": round(value, 2),
            "kwh": round(grid_kwh, 1),
            "later_eur_kwh": round(later, 4),
            "slots": [{"start": plans[i].start.isoformat(), "end": plans[i].end.isoformat(),
                       "price": round(plans[i].price, 4), "kwh": round(cur.imp[i], 3),
                       "gain_eur": round(cur.imp[i] * (later - plans[i].price), 3),
                       "kind": "hold" if hold[i] else "full"} for i in through],
        }

    # Vertalen naar instellingen
    v = cfg.battery_nominal_voltage
    for i, sp in enumerate(plans):
        h = _hours(sp)
        sp.soc = round(cur.soc_e[i] / cap * 100, 1)
        sp.import_kwh = round(cur.imp[i], 3)
        sp.export_kwh = round(cur.exp[i], 3)
        g = min(gc[i], cur.imp[i])
        sp.grid_charge_kwh = round(g, 3)
        if g > EPS:
            sp.ess_state = ESS_KEEP_CHARGED
            sp.reasons["ess"] = charge_why.get(i, "laden van het net")
            amps = g * eff_c / h * 1000 / v if h else cfg.dvcc_max_charge_current
            step = max(1, cfg.dvcc_step_a)
            amps = round(amps / step) * step
            sp.dvcc_current = int(max(cfg.dvcc_min_charge_current, min(cfg.dvcc_max_charge_current, amps)))
            sp.reasons["dvcc"] = f"{g:.1f} kWh in dit slot: {sp.dvcc_current} A" + (
                " (beperkt: auto laadt)" if sp.car_kwh > EPS else ""
            )
        elif hold[i]:
            # "Keep batteries charged" met laadstroom 0: niet laden, niet ontladen
            sp.ess_state = ESS_KEEP_CHARGED
            sp.dvcc_current = 0
            sp.reasons["ess"] = hold_why.get(i, "accu bewaren voor later")
            sp.reasons["dvcc"] = "0 A: accu bewaren (niet van het net laden)"
        else:
            sp.ess_state = ESS_OPTIMIZED
            sp.dvcc_current = cfg.dvcc_max_charge_current
            sp.reasons["dvcc"] = "standaard max laadstroom (zon mag vol laden)"
            if cur.soc_e[i] >= target_e - 0.2 and sp.pv_kwh > sp.house_kwh:
                sp.reasons["ess"] = "zelfverbruik, accu (bijna) op doel"
            else:
                sp.reasons["ess"] = f"zelfverbruik (€{sp.price:.3f})"
        if ex[i] > EPS and cur.exp[i] > EPS:
            w = min(export_cap[i], ex[i]) / h * 1000 if h else export_grid_cap_w(cfg)
            sp.setpoint_w = -int(round(w / 100) * 100)
            sp.feed_in_disabled = 0
            sp.reasons["setpoint"] = export_why.get(i, "terugleveren")
            sp.reasons["feed_in"] = "terugleveren: accu mag naar het net"
        else:
            sp.setpoint_w = int(cfg.grid_setpoint_default_w)
            sp.reasons["setpoint"] = "normaal (geen terugleveren)"

    # Waar gaat de geladen stroom heen? Per laadblok: haal het laden weg en kijk wat er verandert.
    # Meer van het net in een later (duurder) kwartier = eigen verbruik; minder terugleveren =
    # terugleveren; minder in de accu aan het eind = bewaard voor na de bekende prijzen.
    charge_uses: list[dict] = []
    blocks: list[list[int]] = []
    for i in range(n):
        if min(gc[i], cur.imp[i]) > EPS:
            if blocks and blocks[-1][-1] == i - 1:
                blocks[-1].append(i)
            else:
                blocks.append([i])
    for blk in blocks:
        keep = [gc[k] for k in blk]
        for k in blk:
            gc[k] = 0.0
        alt_c = simulate()
        for k, g in zip(blk, keep):
            gc[k] = g
        others = [k for k in range(n) if k not in blk]
        bought = sum(min(gc[k], cur.imp[k]) for k in blk)
        avg_buy = sum(min(gc[k], cur.imp[k]) * plans[k].price for k in blk) / bought if bought > EPS else 0.0
        more = {k: alt_c.imp[k] - cur.imp[k] for k in others if alt_c.imp[k] - cur.imp[k] > 0.01}
        # Eigen verbruik telt alleen waar het later duurder is; elders (bv. het laatste kwartier, als
        # de accu net leeg zou raken) is het gewoon energie die hij voor later in de accu heeft.
        own = {k: v for k, v in more.items() if plans[k].price > avg_buy}
        own_kwh = sum(own.values())
        later_kwh = sum(v for k, v in more.items() if k not in own)
        # Alleen bewust terugleveren; zonnestroom die overloopt omdat de accu vol is telt niet
        sold = {k: cur.exp[k] - alt_c.exp[k] for k in others if ex[k] > EPS and cur.exp[k] - alt_c.exp[k] > 0.01}
        export_kwh = sum(sold.values())
        end_kwh = max(0.0, (cur.terminal_e - alt_c.terminal_e) * eff_d) + later_kwh
        top_own = max(own, key=lambda k: own[k] * plans[k].price) if own else None
        top_sold = max(sold, key=lambda k: sold[k] * plans[k].sell_price) if sold else None
        charge_uses.append({
            "start": plans[blk[0]].start.isoformat(),
            "own_kwh": round(own_kwh, 1),
            "own_avg_price": round(sum(v * plans[k].price for k, v in own.items()) / own_kwh, 4) if own_kwh > EPS else None,
            "own_at": plans[top_own].start.isoformat() if top_own is not None else None,
            "export_kwh": round(export_kwh, 1),
            "export_avg_price": (round(sum(v * plans[k].sell_price for k, v in sold.items()) / export_kwh, 4)
                                 if export_kwh > EPS else None),
            "export_at": plans[top_sold].start.isoformat() if top_sold is not None else None,
            "end_kwh": round(end_kwh, 1),
            "end_value": round(terminal_value, 4),
            "end_why": terminal_why,
            "cost_eur": round(sum(min(gc[k], cur.imp[k]) * plans[k].price for k in blk), 2),
            "gain_eur": round(total(alt_c) - cur_total, 2),
        })

    # Per bewaar-blok dezelfde vraag: wat als de accu in dit blok gewoon het huis voedt? Dan haalt hij
    # nu minder van het net, maar mist hij die kWh later (duurder bijkopen, minder terugleveren, of
    # minder over aan het eind). De stroom in de accu is al betaald; het gaat alleen om wanneer hij
    # gebruikt wordt. Laat zien: prijs nu tegen de waarde later, en wat dat netto oplevert.
    hold_uses: list[dict] = []
    now_h = simulate()
    now_total = total(now_h)
    hblocks: list[list[int]] = []
    for i in range(n):
        if hold[i] and not min(gc[i], now_h.imp[i]) > EPS:
            if hblocks and hblocks[-1][-1] == i - 1:
                hblocks[-1].append(i)
            else:
                hblocks.append([i])
    for blk in hblocks:
        for k in blk:
            hold[k] = False
        alt_h = simulate()
        for k in blk:
            hold[k] = True
        others = [k for k in range(n) if k not in blk]
        now_kwh = sum(max(0.0, now_h.imp[k] - alt_h.imp[k]) for k in blk)
        if now_kwh <= EPS:
            continue
        now_cost = sum(max(0.0, now_h.imp[k] - alt_h.imp[k]) * plans[k].price for k in blk)
        more = {k: alt_h.imp[k] - now_h.imp[k] for k in others if alt_h.imp[k] - now_h.imp[k] > 0.01}
        # Ook zonnestroom die anders niet de accu in kan telt hier mee: alles wat meer teruggaat
        sold = {k: now_h.exp[k] - alt_h.exp[k] for k in others if now_h.exp[k] - alt_h.exp[k] > 0.01}
        own_kwh = sum(more.values())
        export_kwh = sum(sold.values())
        end_kwh = max(0.0, (now_h.terminal_e - alt_h.terminal_e) * eff_d)
        # Wat dezelfde kWh later opleveren, per kWh die het huis nu van het net haalt: de winst van het
        # bewaren plus wat het net nu kost. Zo klopt "later − nu" precies met de netto winst.
        gain_h = total(alt_h) - now_total
        later_eur = gain_h + now_cost
        later_kwh = now_kwh
        top_own = max(more, key=lambda k: more[k] * plans[k].price) if more else None
        top_sold = max(sold, key=lambda k: sold[k] * plans[k].sell_price) if sold else None
        # Wat kostte de lading? Gemiddelde van al het laden van het net vóór dit blok (alleen ter info:
        # dat bedrag is al betaald, of je nu bewaart of niet)
        paid = None
        pk = [k for k in range(blk[0]) if min(gc[k], now_h.imp[k]) > EPS]
        bought = sum(min(gc[k], now_h.imp[k]) for k in pk)
        if bought > 0.5:
            paid = round(sum(min(gc[k], now_h.imp[k]) * plans[k].price for k in pk) / bought, 4)
        hold_uses.append({
            "start": plans[blk[0]].start.isoformat(),
            "grid_kwh": round(now_kwh, 1),
            "grid_avg_price": round(now_cost / now_kwh, 4),
            "grid_cost_eur": round(now_cost, 2),
            "own_kwh": round(own_kwh, 1),
            "own_avg_price": round(sum(v * plans[k].price for k, v in more.items()) / own_kwh, 4) if own_kwh > EPS else None,
            "own_at": plans[top_own].start.isoformat() if top_own is not None else None,
            "export_kwh": round(export_kwh, 1),
            "export_avg_price": (round(sum(v * plans[k].sell_price for k, v in sold.items()) / export_kwh, 4)
                                 if export_kwh > EPS else None),
            "export_at": plans[top_sold].start.isoformat() if top_sold is not None else None,
            "end_kwh": round(end_kwh, 1),
            "end_value": round(terminal_value, 4),
            "end_why": terminal_why,
            "later_avg_price": round(later_eur / later_kwh, 4) if later_kwh > EPS else None,
            "paid_price": paid,
            "gain_eur": round(gain_h, 2),
        })

    if state.soc is not None and cap:
        lowest = min(range(n), key=lambda k: cur.soc_e[k]) if n else None
        summary = {
            "charge_uses": charge_uses,
            "hold_uses": hold_uses,
            "cost_eur": round(cur_total + cur.terminal_e * terminal_value, 2),
            "baseline_cost_eur": round(base_total + base.terminal_e * terminal_value, 2),
            "saving_eur": round(base_total - cur_total, 2),
            "grid_charge_kwh": round(sum(min(gc[i], cur.imp[i]) for i in range(n)), 1),
            "hold_slots": sum(1 for i in range(n) if hold[i]),
            "export_kwh": round(sum(ex[i] for i in range(n) if cur.exp[i] > EPS), 1),
            "soc_end": round(cur.terminal_e / cap * 100, 1),
            "soc_min": round(cur.soc_e[lowest] / cap * 100, 1) if lowest is not None else None,
            "soc_min_at": plans[lowest].start.isoformat() if lowest is not None else None,
            "empty_at": plans[empty_idx].start.isoformat() if empty_idx is not None else None,
            "empty_why": why_empty.lstrip("; "),
            "grid_charge_skip": "" if margin_kwh > EPS or fill_kwh > EPS or forced_kwh > EPS else skip_why,
            "margin_charge_kwh": round(margin_kwh, 1),
            "cheap_fill_kwh": round(fill_kwh, 1),
            "cheap_fill_why": fill_note,
            "forced": forced,
            "maintenance_note": _nl(maint_note),
            "passthrough": passthrough,
            "exact": exact_info,
            "end_value_eur_kwh": round(terminal_value, 4),
            "end_value_why": terminal_why,
            "house_kwh_24h": round(sum(p.house_kwh for p in plans if p.start < now + timedelta(hours=24)), 1),
            "pv_kwh_24h": round(sum(p.pv_kwh for p in plans if p.start < now + timedelta(hours=24)), 1),
        }
        full = next((plans[i].end for i in range(n) if cur.soc_e[i] >= target_e - 0.2), None)
        summary["target_reached_at"] = full.isoformat() if full else None
        return summary
    return {}

