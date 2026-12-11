"""Apparaten herkennen uit het huisverbruik per fase (NILM-light).

De Victron GX stuurt via MQTT ongeveer elke seconde het verbruik per fase
(`system/0/Ac/Consumption/L1..3/Power`, accu zit daar niet in). Daaruit:

1. **Stappen**: per fase een sprong naar een nieuw, stabiel niveau (bijv. +2100 W).
   Korte pieken (regelaar van de Multi, inschakelstroom) tellen niet als stap.
2. **Aan/uit koppelen**: een stap omhoog en later een even grote stap omlaag op
   dezelfde fase worden één gebeurtenis: vermogen, duur, fase, tijdstip.
3. **Patronen**: gebeurtenissen die vaak terugkomen (zelfde fase, ±15 % vermogen,
   vergelijkbare duur) vormen een groep. Een groep krijgt een naam van de gebruiker,
   of een gok op basis van bekende vormen (koelkast, waterkoker, ...).

De auto (Zappi) zit ook in het verbruik: stappen die samenvallen met een
vermogenssprong van de Zappi worden weggelaten.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS appl_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, phase INTEGER, t_on REAL, t_off REAL, watts REAL, peak REAL
);
CREATE INDEX IF NOT EXISTS appl_events_t ON appl_events (t_on);
CREATE TABLE IF NOT EXISTS appl_labels (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, icon TEXT, phase INTEGER, watts REAL, dur_s REAL,
    ignore INTEGER DEFAULT 0, created TEXT
);
-- Per dag en fase: gemeten huisverbruik (kWh, zonder auto) en het laagste nachtniveau (W)
-- Stappen die samenvielen met een sprong van een stroommeter (stekker/schakelaar) in HA
CREATE TABLE IF NOT EXISTS appl_plug_hits (eid TEXT, name TEXT, phase INTEGER, watts REAL, t REAL, low REAL);
-- Meters die bij stappen op meerdere fases meespringen: totaalmeters, geen apparaat
CREATE TABLE IF NOT EXISTS appl_plug_block (eid TEXT PRIMARY KEY, reason TEXT);
-- Verbruik per dag per stroommeter (stekker) in HA, uit de meter zelf
CREATE TABLE IF NOT EXISTS appl_plug_daily (day TEXT, eid TEXT, wh REAL, seconds REAL, PRIMARY KEY (day, eid));
-- Fase van een stekker uit "stemmen": bij elke verandering van de stekker hoeveel elke fase meeveranderde
-- (r = faseverandering / stekkerverandering; de juiste fase zit gemiddeld rond 1, de andere rond 0)
CREATE TABLE IF NOT EXISTS appl_plug_votes (eid TEXT PRIMARY KEY, n INTEGER, r1 REAL, r2 REAL, r3 REAL);
-- Spanning die een stekker zelf meldt (alleen bij verandering, meestal ~5 V stappen)
CREATE TABLE IF NOT EXISTS appl_volt_reports (eid TEXT, t REAL, v REAL, PRIMARY KEY (eid, t));
CREATE INDEX IF NOT EXISTS appl_volt_reports_t ON appl_volt_reports (t);
-- Per fase: som en kwadraatsom van (stekkerspanning - fasespanning); de juiste fase schommelt mee, dus kleinste spreiding
CREATE TABLE IF NOT EXISTS appl_plug_volt (eid TEXT PRIMARY KEY, n INTEGER, s1 REAL, s2 REAL, s3 REAL,
    q1 REAL, q2 REAL, q3 REAL);
-- Fase per minuut: verandering van de stekker (dp) tegen verandering van elke fase (dv), opgeteld
CREATE TABLE IF NOT EXISTS appl_plug_corr (eid TEXT PRIMARY KEY, n INTEGER, sxx REAL,
    sxy1 REAL, sxy2 REAL, sxy3 REAL, syy1 REAL, syy2 REAL, syy3 REAL);
-- Fase vastgelegd: met de knop "zoek fase nu" of met de hand
CREATE TABLE IF NOT EXISTS appl_plug_set (eid TEXT PRIMARY KEY, phase INTEGER, how TEXT, t REAL);
-- "Zoek fase nu": opgetelde sommen per stekker (meerdere pogingen tellen samen)
CREATE TABLE IF NOT EXISTS appl_probe (eid TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS appl_daily (day TEXT, phase INTEGER, kwh REAL, seconds REAL, night_min_w REAL,
    PRIMARY KEY (day, phase));
"""

MIN_STEP_W = 30.0  # kleinere sprongen zijn niet van ruis te onderscheiden
SETTLE_N = 3  # zoveel metingen achter elkaar stabiel = nieuw niveau
MAX_TRANSITION_S = 30.0  # langer onrustig: geen nette stap (motor, regelend apparaat)
GAP_S = 30.0  # langer geen meting: niveau onbekend
MAX_OPEN_S = 24 * 3600  # langer "aan" zonder uit: vergeten
MATCH_W = 0.15  # aan en uit, of gebeurtenis en groep: binnen 15 % vermogen
MATCH_DUR = 3.0  # en duur binnen een factor 3
CAR_WINDOW_S = 90.0  # stap binnen zoveel s van een Zappi-sprong: auto
CAR_STEP_W = 300.0
CLUSTER_DAYS = 30
MIN_CLUSTER = 3  # pas vanaf zoveel keer een patroon
STATS_DAYS = 7
PLUG_MIN_W = 20.0  # kleinere veranderingen van een stekker negeren
# Stekkers melden ongeveer elke 10 s, vaak in stapjes (49 -> 23 -> 0) en met een inschakelpiek
# (0 -> 801 -> 55). Daarom: stand vlak voor de stap vergelijken met de stand een minuut erna.
PLUG_BEFORE_S = 3.0
PLUG_AFTER_S = 60.0
PLUG_MATCH = 0.35  # verschil van de stekker binnen 35 % (+15 W) van de stap
VOTE_MIN_W = 8.0  # kleinste stekkerverandering die meetelt (lampen)
VOTE_WAIT_S = 45.0  # zo lang na de eerste melding de nieuwe stand afwachten
VOTE_BEFORE = (-50.0, -15.0)  # fase-niveau vóór (stekkers melden tot ~10 s te laat)
VOTE_AFTER = (5.0, 40.0)  # en erna
VOTE_MIN_N = 3
CORR_MIN_DP = 3.0  # kleinere verandering van de stekker in een minuut: niets te leren
CORR_ZAPPI_W = 100.0  # verandert de auto meer in die minuut: minuut overslaan
CORR_OTHER_W = 400.0  # springt een fase veel meer dan de stekker: die minuut zegt niets over de stekker
CORR_MIN_N = 4  # minuten met verandering
CORR_T = 4.0  # zo zeker (t-waarde) moet de beste fase zijn
CORR_B = (0.5, 1.6)  # de juiste fase verandert ongeveer even veel mee (1,0)
CORR_GAP = 0.4  # en duidelijk meer dan de op een na beste
PROBE_S = 180.0  # "zoek fase nu": zo lang meekijken
PROBE_WAIT_S = 2.0  # na een melding even wachten tot de fasewaarden er zijn
PROBE_AVG_S = 10.0  # een stekker meldt ongeveer het gemiddelde over de laatste ~10 s
PROBE_LAGS = (0.0, 3.0, 6.0)  # en meldt soms iets te laat
PROBE_MIN_N = 8
PROBE_MIN_STD = 1.0  # W: anders veranderde de stekker niet genoeg
PROBE_T = 4.0  # zo zeker (t-waarde) moet de juiste fase zijn; pogingen tellen op
PROBE_GAP_B = 0.5  # de op een na beste fase beweegt duidelijk minder mee (helling)
PROBE_GAP_R = 0.25  # en hangt minder samen
PROBE_B = (0.5, 1.6)  # de juiste fase verandert ongeveer even veel als de stekker
VOLT_RANGE = (195.0, 260.0)  # daarbuiten: geen netspanning (of een meetfout)
VOLT_WIN = (-6.0, 1.0)  # fasespanning rond de melding van de stekker
VOLT_MIN_N = 6
VOLT_RATIO = 0.75  # spreiding op de beste fase hooguit dit deel van de op een na beste
CO_WINDOW_S = 10.0  # stekkers die binnen zoveel s allebei een nieuwe spanning melden: "samen"
CO_DAYS = 14
CO_MIN = 8  # pas vanaf zoveel meldingen per stekker vergelijken
CO_LINK = 0.15  # samen-score (gewogen, 0..1) vanaf hier: zelfde fase
CO_GLOBAL = 0.75  # melden (bijna) alle stekkers tegelijk: hele net, zegt niets over de fase
PLUG_LEARN_N = 2  # zo vaak samen gezien: naam vastleggen
PLUG_MAX_GAP_S = 6 * 3600  # stekkers melden alleen bij verandering; langer stil = onbetrouwbaar
PLUG_SMALL_KWH = 0.02  # minder per dag: onder "bijna geen verbruik"
NIGHT_HOURS = (1, 5)  # lokaal, voor het sluipverbruik
BUCKET_S = 300  # 5 minuten gemiddeld voor het nachtniveau


def tol_w(level: float) -> float:
    """Wat nog als "zelfde niveau" telt: ruis van de meter en kleine schommelingen."""
    return max(20.0, 0.02 * abs(level))


@dataclass
class Step:
    t: float
    phase: int  # 1..3
    delta: float
    peak: float  # hoogste waarde tijdens de overgang boven het oude niveau (inschakelpiek)
    car: bool = False
    source: str | None = None  # stroommeter in HA die op hetzelfde moment versprong
    source_name: str | None = None
    source_low: float | None = None


@dataclass
class Event:
    phase: int
    t_on: float
    t_off: float
    watts: float
    peak: float

    @property
    def dur_s(self) -> float:
        return self.t_off - self.t_on


class StepDetector:
    """Eén fase: zoekt sprongen naar een nieuw stabiel niveau."""

    def __init__(self, phase: int):
        self.phase = phase
        self.level: float | None = None
        self.last_t: float | None = None
        self.trans: list[tuple[float, float]] | None = None  # metingen sinds het niveau verliet
        self.before = 0.0
        self.warm: list[float] = []

    def feed(self, t: float, w: float) -> Step | None:
        if self.last_t is not None and t - self.last_t > GAP_S:
            self.level, self.trans, self.warm = None, None, []
        self.last_t = t
        if self.level is None:
            self.warm.append(w)
            self.warm = self.warm[-SETTLE_N:]
            if len(self.warm) == SETTLE_N and max(self.warm) - min(self.warm) <= 2 * tol_w(w):
                self.level = sum(self.warm) / SETTLE_N
            return None
        if self.trans is None:
            if abs(w - self.level) <= tol_w(self.level):
                self.level += 0.1 * (w - self.level)  # langzaam meebewegen
                return None
            self.trans, self.before = [(t, w)], self.level
            return None
        self.trans.append((t, w))
        tail = [x for _, x in self.trans[-SETTLE_N:]]
        if len(tail) == SETTLE_N:
            mean = sum(tail) / SETTLE_N
            if max(tail) - min(tail) <= 2 * tol_w(mean):
                start = self.trans[0][0]
                peak = max(x for _, x in self.trans) - self.before
                self.level, self.trans = mean, None
                delta = mean - self.before
                if abs(delta) >= MIN_STEP_W:
                    return Step(start, self.phase, delta, peak if delta > 0 else delta)
                return None
        if t - self.trans[0][0] > MAX_TRANSITION_S:
            self.level = median(x for _, x in self.trans[-5:])
            self.trans = None
        return None


class Pairer:
    """Koppelt een stap omhoog aan een latere, even grote stap omlaag op dezelfde fase."""

    def __init__(self):
        self.open: list[Step] = []

    def feed(self, s: Step) -> Event | None:
        self.open = [o for o in self.open if s.t - o.t <= MAX_OPEN_S]
        if s.delta > 0:
            self.open.append(s)
            self.open = self.open[-40:]
            return None
        off = -s.delta
        best = None
        for o in reversed(self.open):  # meest recente eerst
            if abs(o.delta - off) <= max(25.0, MATCH_W * o.delta):
                best = o
                break
        if best is None:
            return None
        self.open.remove(best)
        return Event(s.phase, best.t, s.t, (best.delta + off) / 2, max(best.peak, best.delta))


# ---------------------------------------------------------------- gokken
@dataclass
class Rule:
    name: str
    icon: str
    w: tuple[float, float]
    dur_min: tuple[float, float]
    per_day: tuple[float, float] = (0, 1e9)


# Typische vermogens, duur per keer en hoe vaak per dag (uit o.a. UK-DALE/REFIT-metingen en fabrieksopgaven)
RULES = [
    Rule("Koelkast", "🧊", (50, 160), (6, 35), (10, 1e9)),
    Rule("Vriezer", "🧊", (70, 220), (12, 70), (6, 40)),
    Rule("Waterkoker", "☕", (1700, 3200), (0.7, 7), (0, 12)),
    Rule("Koffiezetapparaat", "☕", (900, 1600), (0.3, 8), (0, 15)),
    Rule("Magnetron", "🍲", (700, 1600), (0.3, 15), (0, 10)),
    Rule("Wasmachine (verwarmen)", "👕", (1700, 2500), (5, 35), (0, 3)),
    Rule("Vaatwasser (verwarmen)", "🍽️", (1700, 2500), (8, 40), (0, 3)),
    Rule("Oven", "🔥", (1800, 3600), (15, 120), (0, 3)),
    Rule("Oven (thermostaat)", "🔥", (1800, 3600), (0.5, 4), (0, 40)),
    Rule("Droger (warmtepomp)", "🌀", (400, 1000), (40, 180), (0, 3)),
    Rule("Droger (condens)", "🌀", (2000, 2800), (5, 90), (0, 3)),
    Rule("Elektrische boiler", "🚿", (1200, 3000), (20, 240), (0, 6)),
    Rule("Föhn", "💨", (1000, 2200), (1, 12), (0, 4)),
    Rule("Strijkijzer", "👔", (1000, 2400), (0.2, 2), (0, 60)),
    Rule("Inductie / kookplaat", "🍳", (1000, 3700), (2, 60), (0, 10)),
    Rule("Stofzuiger", "🧹", (500, 1500), (2, 30), (0, 3)),
    Rule("Afzuigkap", "🌬️", (80, 300), (5, 60), (0, 4)),
    Rule("CV-pomp / ketel", "♨️", (30, 120), (5, 240), (2, 1e9)),
    Rule("Airco / warmtepomp", "❄️", (300, 2500), (10, 300), (0, 20)),
    Rule("Waterpomp / hydrofoor", "💧", (300, 1200), (0.2, 5), (0, 100)),
    Rule("Verlichting / tv", "💡", (30, 250), (30, 600), (0, 6)),
    Rule("Computer / spelcomputer", "🖥️", (60, 400), (30, 600), (0, 4)),
]


def _fit(v: float, lo: float, hi: float, width: float = 0.35) -> float:
    """1 binnen het bereik, daarbuiten zachtjes minder (log-schaal)."""
    if v <= 0:
        return 0.0
    if lo <= v <= hi:
        # midden van het bereik past beter dan de rand
        c = math.sqrt(lo * hi)
        half = math.log(hi / c) or 1.0
        return 1.0 - 0.3 * abs(math.log(v / c)) / half
    d = math.log(lo / v) if v < lo else math.log(v / hi)
    return math.exp(-((d / width) ** 2))


def guesses(watts: float, dur_s: float, per_day: float) -> list[dict]:
    """Beste gokken met zekerheid: "waarschijnlijk", "misschien" of "gok"."""
    m = dur_s / 60
    scored = []
    for r in RULES:
        f = _fit(watts, *r.w) * _fit(m, *r.dur_min, width=0.6)
        if per_day > 0:
            f *= _fit(per_day, max(r.per_day[0], 0.01), r.per_day[1], width=0.8) if r.per_day[0] > 0 else (
                _fit(per_day, 0.01, r.per_day[1], width=0.8))
        if f >= 0.15:
            scored.append((f, r))
    scored.sort(key=lambda x: -x[0])
    out = []
    for f, r in scored[:3]:
        nxt = next((x[0] for x in scored if x[1] is not r), 0.0)
        sure = ("waarschijnlijk" if r is scored[0][1] and f >= 0.6 and f - nxt >= 0.1
                else "misschien" if f >= 0.45 else "gok")
        out.append({"name": r.name, "icon": r.icon, "score": round(f, 2), "sure": sure})
    return out


MULTI_PHASE = ("kook", "inductie", "fornuis", "warmtepomp", "laadpaal", "auto", "3-fase", "3 fase", "driefase")


def multi_phase(name: str) -> bool:
    """Apparaten die op meer dan één fase kunnen zitten (de rest zit altijd op één fase)."""
    low = (name or "").lower()
    return any(k in low for k in MULTI_PHASE)


def clean_name(name: str) -> str:
    """"Huis Keuken Koelkast Power" -> "Huis Keuken Koelkast"."""
    n = re.sub(r"(\s+(switch[ _]?\d+|pm))?\s+(power|vermogen)$", "", (name or "").strip(), flags=re.I)
    return n.strip() or name


def icon_for(name: str) -> str:
    low = name.lower()
    for k, ic in (("koel", "🧊"), ("vries", "🧊"), ("was", "👕"), ("vaat", "🍽️"), ("droog", "🌀"), ("oven", "🔥"),
                  ("kook", "🍳"), ("pomp", "♨️"), ("lamp", "💡"), ("tv", "📺"), ("pc", "🖥️"), ("computer", "🖥️"),
                  ("koffie", "☕"), ("aquarium", "🐠"), ("airco", "❄️"), ("server", "🖥️"),
                  ("boiler", "🚿"), ("waterkoker", "☕"), ("magnetron", "🍲"), ("föhn", "💨"), ("strijk", "👔"),
                  ("ventilat", "🌬️"), ("rolluik", "🪟"), ("zonnewering", "🪟")):
        if k in low:
            return ic
    for r in RULES:
        if r.name.split()[0].lower() in low:
            return r.icon
    return "🔌"


def _close(watts: float, dur_s: float, cw: float, cd: float) -> float | None:
    """Afstand tot een groep/label (None = past niet)."""
    if cw <= 0 or abs(watts - cw) > MATCH_W * cw + 10:
        return None
    if cd > 0 and dur_s > 0:
        r = abs(math.log(dur_s / cd))
        if r > math.log(MATCH_DUR):
            return None
    else:
        r = 0.0
    return abs(watts - cw) / cw + r / 4


def cluster(events: list[Event]) -> list[dict]:
    """Groepeer gebeurtenissen: zelfde fase, vermogen binnen 15 %, duur binnen factor 3."""
    groups: list[dict] = []
    for e in sorted(events, key=lambda e: -e.watts):
        best, bd = None, None
        for g in groups:
            if g["phase"] != e.phase:
                continue
            d = _close(e.watts, e.dur_s, g["watts"], g["dur_s"])
            if d is not None and (bd is None or d < bd):
                best, bd = g, d
        if best is None:
            groups.append({"phase": e.phase, "watts": e.watts, "dur_s": e.dur_s, "_lw": [e.watts],
                           "_ld": [math.log(max(e.dur_s, 1))], "events": [e]})
        else:
            best["events"].append(e)
            best["_lw"].append(e.watts)
            best["_ld"].append(math.log(max(e.dur_s, 1)))
            best["watts"] = median(best["_lw"])
            best["dur_s"] = math.exp(median(best["_ld"]))
    for g in groups:
        g.pop("_lw"), g.pop("_ld")
    return groups


# ---------------------------------------------------------------- beheer
@dataclass
class PhaseRate:
    times: deque = field(default_factory=lambda: deque(maxlen=120))

    def hz(self, now: float) -> float | None:
        ts = [t for t in self.times if now - t <= 60]
        if len(ts) < 2:
            return None
        return (len(ts) - 1) / (ts[-1] - ts[0]) if ts[-1] > ts[0] else None


class Appliances:
    def __init__(self, db: sqlite3.Connection, tz: ZoneInfo):
        self.db, self.tz = db, tz
        self.db.executescript(SCHEMA)
        self.db.commit()
        self.det = {p: StepDetector(p) for p in (1, 2, 3)}
        self.pair = {p: Pairer() for p in (1, 2, 3)}
        self.rate = {p: PhaseRate() for p in (1, 2, 3)}
        self.last_w: dict[int, tuple[float, float]] = {}
        self.recent: deque = deque(maxlen=40)  # recente stappen, voor "zojuist"
        self.pending: list[Step] = []  # stappen die nog op de Zappi-check wachten
        self.zappi: deque = deque(maxlen=200)  # (t, W)
        self._bucket: dict[int, list[float]] = {}  # fase -> [start, energie Ws, seconden]
        self._cache: tuple[float, dict] | None = None
        self.plug_last: dict[str, float] = {}
        self.plug_info: dict[str, dict] = {}  # eid -> naam, laatste W, tijd
        self._plug_buf: dict[tuple[str, str], list[float]] = {}  # (dag, eid) -> [Wh, s]
        self.plug_hist: dict[str, deque] = {}
        self.phase_hist = {p: deque(maxlen=400) for p in (1, 2, 3)}  # (t, W), ~6 minuten
        self._mb: dict[int, list] = {}  # fase -> [minuut, som W, aantal]
        self._mdone: dict[int, dict[int, float]] = {}  # minuut -> fase -> gemiddelde W
        self._prev_min: tuple[int, list[float], dict[str, float]] | None = None
        self.probes: dict[str, float] = {}  # eid -> begin van "zoek fase nu"
        self.probe_result: dict[str, dict] = {}
        self.probe_pending: list[tuple[str, float, float]] = []
        # Schoon huisverbruik per fase (net - Multi in + Multi uit): niet afgekapt op 0 zoals "Consumption"
        self.raw_hist = {p: deque(maxlen=600) for p in (1, 2, 3)}
        self._raw_seen = False
        self.volt_hist = {p: deque(maxlen=300) for p in (1, 2, 3)}  # (t, V) van de Victron
        self.volt_pending: list[tuple[str, float, float]] = []  # (eid, t, V) wacht op de fasespanning erna
        self._groups: tuple[float, dict] | None = None
        self.volt_last: dict[str, float] = {}
        self.vote_pending: dict[str, tuple[float, float]] = {}  # eid -> (tijd eerste melding, stand ervoor)  # eid -> (tijd, W) van de laatste meldingen
        have = {r[1] for r in self.db.execute("PRAGMA table_info(appl_labels)")}
        if "source" not in have:
            self.db.execute("ALTER TABLE appl_labels ADD COLUMN source TEXT")
        hits = {r[1] for r in self.db.execute("PRAGMA table_info(appl_plug_hits)")}
        if "low" not in hits:
            # 0.2.66 leerde ook van totaalmeters (bv. een meter in de meterkast): opnieuw beginnen
            self.db.execute("DELETE FROM appl_labels WHERE source IS NOT NULL")
            self.db.execute("DROP TABLE appl_plug_hits")
            self.db.executescript(SCHEMA)
        self.db.commit()
        # tot 0.2.71 werden gewone stekkers geblokkeerd door toevallig meespringen op een andere fase
        self.db.execute("DELETE FROM appl_plug_block WHERE reason = 'springt mee op meerdere fases'")
        self.db.commit()
        self.blocked = {r[0] for r in self.db.execute("SELECT eid FROM appl_plug_block")}

    # ------------------------------------------------------------ invoer
    def plug_w(self, eid: str, name: str, w: float | None, t: float | None = None) -> None:
        """Een stroommeter in HA (stekker, schakelaar met meting) meldt een nieuwe waarde."""
        if w is None or eid in self.blocked:
            return
        t = time.time() if t is None else t
        info = self.plug_info.get(eid)
        if info and info["w"] is not None and 0 < t - info["t"] <= PLUG_MAX_GAP_S:
            self._plug_energy(eid, info["w"], info["t"], t)
        self.plug_info[eid] = {"name": clean_name(name), "w": w, "t": t}
        prev = self.plug_last.get(eid)
        self.plug_last[eid] = w
        hist = self.plug_hist.setdefault(eid, deque(maxlen=120))
        if eid in self.probes and hist:
            self._probe_report(eid, hist[-1][0], t, w)
        hist.append((t, w))
        if prev is not None and abs(w - prev) >= VOTE_MIN_W and eid not in self.vote_pending:
            self.vote_pending[eid] = (t, prev)

    def plug_seen(self, eid: str, name: str, w: float | None, t: float) -> None:
        """Beginstand van een meter (zonder sprong-detectie of energie)."""
        if eid in self.blocked or eid in self.plug_info:
            return
        self.plug_info[eid] = {"name": clean_name(name), "w": w, "t": t}
        if w is not None:
            self.plug_last[eid] = w
            self.plug_hist.setdefault(eid, deque(maxlen=120)).append((t, w))

    def _plug_energy(self, eid: str, w: float, t0: float, t1: float) -> None:
        """Energie van t0 tot t1 bij vermogen w, verdeeld over lokale dagen."""
        while t0 < t1:
            local = datetime.fromtimestamp(t0, self.tz)
            nxt = (local.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
            end = min(t1, nxt)
            b = self._plug_buf.setdefault((local.date().isoformat(), eid), [0.0, 0.0])
            b[0] += max(0.0, w) * (end - t0) / 3600
            b[1] += end - t0
            t0 = end

    def flush_plugs(self) -> None:
        if not self._plug_buf:
            return
        self.db.executemany(
            "INSERT INTO appl_plug_daily (day, eid, wh, seconds) VALUES (?,?,?,?) "
            "ON CONFLICT(day, eid) DO UPDATE SET wh = wh + excluded.wh, seconds = seconds + excluded.seconds",
            [(d, e, b[0], b[1]) for (d, e), b in self._plug_buf.items()])
        self.db.commit()
        self._plug_buf = {}
        self._cache = None

    def has_plug_history(self, eid: str) -> bool:
        return self.db.execute("SELECT 1 FROM appl_plug_daily WHERE eid = ? LIMIT 1", (eid,)).fetchone() is not None

    def backfill_plug(self, eid: str, points: list[tuple[float, float]], until: float) -> None:
        """Geschiedenis van een meter uit HA (tijd, W) omzetten naar kWh per dag."""
        pts = sorted(points)
        for (t0, w), (t1, _) in zip(pts, [*pts[1:], (until, 0.0)]):
            if 0 < t1 - t0 <= PLUG_MAX_GAP_S:
                self._plug_energy(eid, w, t0, t1)
        self.flush_plugs()

    def _votes(self, now: float) -> None:
        """Na een verandering van een stekker: welke fase veranderde even veel mee?"""
        for eid, (t0, before_w) in list(self.vote_pending.items()):
            if now - t0 < VOTE_WAIT_S:
                continue
            del self.vote_pending[eid]
            hist = self.plug_hist.get(eid) or []
            after_w = next((w for t, w in reversed(hist) if t <= t0 + VOTE_WAIT_S - 5), None)
            if after_w is None or eid in self.blocked:
                continue
            dp = after_w - before_w
            if abs(dp) < VOTE_MIN_W:
                continue  # weer terug (korte piek)
            rs = []
            for p in (1, 2, 3):
                b = [w for t, w in self.phase_hist[p] if VOTE_BEFORE[0] <= t - t0 <= VOTE_BEFORE[1]]
                a = [w for t, w in self.phase_hist[p] if VOTE_AFTER[0] <= t - t0 <= VOTE_AFTER[1]]
                if len(b) < 5 or len(a) < 5:
                    break
                rs.append(max(-2.0, min(2.0, (median(a) - median(b)) / dp)))
            if len(rs) != 3:
                continue
            self.db.execute(
                "INSERT INTO appl_plug_votes VALUES (?,1,?,?,?) ON CONFLICT(eid) DO UPDATE SET n = n + 1, "
                "r1 = r1 + excluded.r1, r2 = r2 + excluded.r2, r3 = r3 + excluded.r3", (eid, *rs))
            self.db.commit()
            self._cache = None

    def plug_phase(self, eid: str) -> dict:
        """Fase uit de stemmen: gemiddelde r per fase; de juiste moet duidelijk boven de rest uitkomen."""
        r = self.db.execute("SELECT * FROM appl_plug_votes WHERE eid = ?", (eid,)).fetchone()
        if not r or not r["n"]:
            return {"phase": None, "n": 0, "share": None}
        n = r["n"]
        means = [r["r1"] / n, r["r2"] / n, r["r3"] / n]
        order = sorted(range(3), key=lambda i: -means[i])
        best, second = means[order[0]], means[order[1]]
        sure = n >= VOTE_MIN_N and best >= 0.5 and best - second >= 0.35
        return {"phase": order[0] + 1 if sure else None, "n": n, "share": [round(m, 2) for m in means]}

    # ------------------------------------------------------- fase per minuut
    def feed_raw(self, phase: int, w: float, t: float | None = None) -> None:
        """Huisverbruik per fase uit net + Multi's (~1x per seconde), zonder de afkapping op 0 en zonder
        de trage zonnepanelenmeter die in "Consumption" zit. Gebruikt voor de fase van stekkers."""
        t = time.time() if t is None else t
        if phase not in self.raw_hist:
            return
        self._raw_seen = True
        self.raw_hist[phase].append((t, w))
        self._minute(phase, w, t)
        if self.probes or self.probe_pending:
            self._probe_check(t)

    def _sig(self, phase: int):
        return self.raw_hist[phase] if self._raw_seen else self.phase_hist[phase]

    def _minute(self, phase: int, w: float, t: float) -> None:
        m = int(t // 60)
        b = self._mb.get(phase)
        if b is None or b[0] != m:
            if b is not None and b[2] >= 10:
                self._mdone.setdefault(b[0], {})[phase] = b[1] / b[2]
            self._mb[phase] = b = [m, 0.0, 0]
        b[1] += w
        b[2] += 1
        for mm in sorted(self._mdone):
            if len(self._mdone[mm]) == 3:
                self._corr_minute(mm, self._mdone.pop(mm))
            elif mm < m - 2:
                del self._mdone[mm]

    @staticmethod
    def _tw_mean(hist, t0: float, t1: float) -> float | None:
        """Tijdgewogen gemiddelde van een stekker (meldt alleen bij verandering) tussen t0 en t1."""
        cur, last_t, acc = None, t0, 0.0
        for t, w in hist:
            if t <= t0:
                cur = w
                continue
            if t >= t1:
                break
            if cur is None:
                return None  # stand aan het begin onbekend
            acc += cur * (t - last_t)
            cur, last_t = w, t
        if cur is None:
            return None
        return (acc + cur * (t1 - last_t)) / (t1 - t0)

    def _corr_minute(self, m: int, means: dict[int, float]) -> None:
        """Eén minuut klaar: tel bij elke stekker op hoeveel elke fase meeveranderde met de stekker."""
        t0, t1 = m * 60.0, m * 60.0 + 60.0
        phases = [means[1], means[2], means[3]]
        plugs = {}
        for eid, hist in self.plug_hist.items():
            if eid in self.blocked:
                continue
            v = self._tw_mean(hist, t0, t1)
            if v is not None:
                plugs[eid] = v
        prev, self._prev_min = self._prev_min, (m, phases, plugs)
        if prev is None or prev[0] != m - 1:
            return
        zs = [w for t, w in self.zappi if t0 - 60 <= t <= t1]
        if zs and max(zs) - min(zs) > CORR_ZAPPI_W:
            return  # de auto ging op of neer: die verandering zit in de fases, niet in een stekker
        dv = [a - b for a, b in zip(phases, prev[1])]
        rows = []
        for eid, v in plugs.items():
            if eid not in prev[2]:
                continue
            dp = v - prev[2][eid]
            if abs(dp) < CORR_MIN_DP or max(abs(x) for x in dv) > max(CORR_OTHER_W, 4 * abs(dp)):
                continue  # niets te leren, of er sprong tegelijk iets veel groters (waterkoker, oven)
            rows.append((eid, dp * dp, *(dp * x for x in dv), *(x * x for x in dv)))
        if rows:
            self.db.executemany(
                "INSERT INTO appl_plug_corr VALUES (?,1,?,?,?,?,?,?,?) ON CONFLICT(eid) DO UPDATE SET n = n + 1, "
                "sxx = sxx + excluded.sxx, sxy1 = sxy1 + excluded.sxy1, sxy2 = sxy2 + excluded.sxy2, "
                "sxy3 = sxy3 + excluded.sxy3, syy1 = syy1 + excluded.syy1, syy2 = syy2 + excluded.syy2, "
                "syy3 = syy3 + excluded.syy3", rows)
            self.db.commit()
            self._cache = None

    def corr_phase(self, eid: str) -> dict:
        """Fase uit de minuten: welke fase verandert steeds ongeveer even veel mee (helling ~1), en hoe zeker."""
        r = self.db.execute("SELECT * FROM appl_plug_corr WHERE eid = ?", (eid,)).fetchone()
        if not r or not r["n"] or r["sxx"] <= 0:
            return {"phase": None, "n": 0, "b": None, "sure": 0.0}
        n, sxx = r["n"], r["sxx"]
        b = [r[f"sxy{i}"] / sxx for i in (1, 2, 3)]
        tv = []
        for i, bi in enumerate(b, 1):
            var = max(1e-9, (r[f"syy{i}"] - bi * r[f"sxy{i}"]) / max(1, n - 1))
            tv.append(bi / math.sqrt(var / sxx))
        order = sorted(range(3), key=lambda i: -tv[i])
        best, second = order[0], order[1]
        ok = (n >= CORR_MIN_N and tv[best] >= CORR_T and CORR_B[0] <= b[best] <= CORR_B[1]
              and b[best] - b[second] >= CORR_GAP)
        return {"phase": best + 1 if ok else None, "n": n, "b": [round(x, 2) for x in b],
                "sure": round(max(0.0, min(1.0, tv[best] / CORR_T)), 2)}

    # ------------------------------------------------------- zoek fase nu / met de hand
    def probe_start(self, eid: str, t: float | None = None) -> None:
        self.probes[eid] = time.time() if t is None else t
        self.probe_result.pop(eid, None)
        if self.db.execute("SELECT 1 FROM appl_plug_set WHERE eid = ? AND how = 'test'", (eid,)).fetchone():
            self.db.execute("DELETE FROM appl_probe WHERE eid = ?", (eid,))  # opnieuw zoeken: vers beginnen
        self._cache = None

    def _probe_report(self, eid: str, t_prev: float, t: float, w: float) -> None:
        """Melding van een stekker tijdens "zoek fase nu": later vergelijken met de fases."""
        t0 = self.probes.get(eid)
        if t0 is not None and t >= t0 + 3 and 0 < t - t_prev <= 60:
            self.probe_pending.append((eid, t, w))

    def _probe_check(self, now: float) -> None:
        keep = []
        for eid, t, w in self.probe_pending:
            if now - t < PROBE_WAIT_S:
                keep.append((eid, t, w))
                continue
            self._probe_add(eid, t, w)
        self.probe_pending = keep
        for eid, t0 in list(self.probes.items()):
            if now - t0 < PROBE_S + PROBE_WAIT_S + 1:
                continue
            del self.probes[eid]
            self.probe_result[eid] = res = self.probe_eval(eid)
            if res.get("phase"):
                self.set_phase(eid, res["phase"], "test", now)
            self._cache = None

    def _probe_add(self, eid: str, t: float, w: float) -> None:
        """Stekkerwaarde (gemiddelde over ~de laatste 10 s) tegen het fasegemiddelde over dezelfde tijd,
        bij een paar mogelijke vertragingen van de stekker. Opgeteld per stekker, ook over meerdere pogingen."""
        row = self.db.execute("SELECT data FROM appl_probe WHERE eid = ?", (eid,)).fetchone()
        st = json.loads(row[0]) if row else {"n": 0, "sx": 0.0, "sxx": 0.0,
                                               "lags": [[[0.0, 0.0, 0.0] for _ in range(3)] for _ in PROBE_LAGS]}
        ys_all = []
        for lag in PROBE_LAGS:
            ys = []
            for p in (1, 2, 3):
                vals = [x for tt, x in self._sig(p) if t - lag - PROBE_AVG_S <= tt <= t - lag]
                if len(vals) < 3:
                    return
                ys.append(sum(vals) / len(vals))
            ys_all.append(ys)
        st["n"] += 1
        st["sx"] += w
        st["sxx"] += w * w
        for j, ys in enumerate(ys_all):
            for k, y in enumerate(ys):
                acc = st["lags"][j][k]
                acc[0] += y
                acc[1] += y * y
                acc[2] += w * y
        self.db.execute("INSERT OR REPLACE INTO appl_probe VALUES (?, ?)", (eid, json.dumps(st)))
        self.db.commit()

    def probe_eval(self, eid: str) -> dict:
        row = self.db.execute("SELECT data FROM appl_probe WHERE eid = ?", (eid,)).fetchone()
        if not row:
            return {"phase": None, "n": 0, "r": None, "why": "geen meldingen van de stekker gezien"}
        st = json.loads(row[0])
        n = st["n"]
        vx = st["sxx"] - st["sx"] ** 2 / n if n else 0.0
        if n < 3 or vx / max(1, n) < PROBE_MIN_STD ** 2:
            return {"phase": None, "n": n, "r": None, "why": "de stekker veranderde te weinig"}
        best = None  # (t-waarden, hellingen, r)
        for acc in st["lags"]:
            ts, bs, rs = [], [], []
            for sy, syy, sxy in acc:
                vy = syy - sy ** 2 / n
                cov = sxy - st["sx"] * sy / n
                r = cov / math.sqrt(vx * vy) if vx > 0 and vy > 0 else 0.0
                r = max(-0.999, min(0.999, r))
                rs.append(r)
                bs.append(cov / vx)
                ts.append(r * math.sqrt(max(1, n - 2) / (1 - r * r)))
            if best is None or max(ts) > max(best[0]):
                best = (ts, bs, rs)
        ts, bs, rs = best
        order = sorted(range(3), key=lambda i: -ts[i])
        i, j = order[0], order[1]
        ok = (n >= PROBE_MIN_N and ts[i] >= PROBE_T and PROBE_B[0] <= bs[i] <= PROBE_B[1]
              and bs[i] - bs[j] >= PROBE_GAP_B and rs[i] - rs[j] >= PROBE_GAP_R)
        why = None if ok else ("nog te weinig metingen" if n < PROBE_MIN_N
                               else "nog niet zeker genoeg")
        return {"phase": i + 1 if ok else None, "n": n, "r": [round(x, 2) for x in rs],
                "sure": round(max(0.0, min(1.0, ts[i] / PROBE_T)), 2), "why": why}

    def set_phase(self, eid: str, phase: int | None, how: str = "hand", t: float | None = None) -> None:
        if phase:
            self.db.execute("INSERT OR REPLACE INTO appl_plug_set VALUES (?,?,?,?)",
                            (eid, int(phase), how, time.time() if t is None else t))
        else:
            self.db.execute("DELETE FROM appl_plug_set WHERE eid = ?", (eid,))
        self.db.commit()
        self._cache = None

    # ------------------------------------------------------- fase via spanning
    def phase_v(self, phase: int, v: float, t: float | None = None) -> None:
        """Spanning per fase van de Victron (~1x per seconde)."""
        t = time.time() if t is None else t
        if phase in self.volt_hist and VOLT_RANGE[0] <= v <= VOLT_RANGE[1]:
            self.volt_hist[phase].append((t, v))
            if self.volt_pending:
                self._volt_votes(t)

    def plug_v(self, eid: str, v: float, t: float | None = None, live: bool = True) -> None:
        """Een stekker meldt zijn spanning (doen ze alleen als die genoeg veranderd is)."""
        t = time.time() if t is None else t
        if eid in self.blocked or not (VOLT_RANGE[0] <= v <= VOLT_RANGE[1]) or self.volt_last.get(eid) == v:
            return
        self.volt_last[eid] = v
        self.db.execute("INSERT OR IGNORE INTO appl_volt_reports VALUES (?,?,?)", (eid, round(t, 1), v))
        self.db.commit()
        self._groups = None
        if live:
            self.volt_pending.append((eid, t, v))

    def has_volt_history(self, eid: str) -> bool:
        return self.db.execute("SELECT 1 FROM appl_volt_reports WHERE eid = ? LIMIT 1", (eid,)).fetchone() is not None

    def backfill_volt(self, eid: str, points: list[tuple[float, float]]) -> None:
        self.db.executemany("INSERT OR IGNORE INTO appl_volt_reports VALUES (?,?,?)",
                            [(eid, round(t, 1), v) for t, v in points if VOLT_RANGE[0] <= v <= VOLT_RANGE[1]])
        self.db.commit()
        self._groups = None

    def _volt_votes(self, now: float) -> None:
        keep = []
        for eid, t, v in self.volt_pending:
            if now - t < VOLT_WIN[1] + 1:
                keep.append((eid, t, v))
                continue
            es = []
            for p in (1, 2, 3):
                xs = [x for tt, x in self.volt_hist[p] if VOLT_WIN[0] <= tt - t <= VOLT_WIN[1]]
                if not xs:  # de GX meldt alleen bij verandering: laatste waarde ervoor
                    xs = [x for tt, x in self.volt_hist[p] if 0 < t - tt <= 30][-1:]
                if not xs:
                    break
                es.append(v - sum(xs) / len(xs))
            if len(es) != 3:
                continue
            self.db.execute(
                "INSERT INTO appl_plug_volt VALUES (?,1,?,?,?,?,?,?) ON CONFLICT(eid) DO UPDATE SET n = n + 1, "
                "s1 = s1 + excluded.s1, s2 = s2 + excluded.s2, s3 = s3 + excluded.s3, "
                "q1 = q1 + excluded.q1, q2 = q2 + excluded.q2, q3 = q3 + excluded.q3",
                (eid, *es, *(e * e for e in es)))
            self.db.commit()
            self._cache = None
        self.volt_pending = keep

    def volt_phase(self, eid: str) -> dict:
        """Fase uit de spanning: op de juiste fase schommelt het verschil het minst."""
        r = self.db.execute("SELECT * FROM appl_plug_volt WHERE eid = ?", (eid,)).fetchone()
        if not r or not r["n"]:
            return {"phase": None, "n": 0, "std": None}
        n = r["n"]
        std = [math.sqrt(max(0.0, r[f"q{i}"] / n - (r[f"s{i}"] / n) ** 2)) for i in (1, 2, 3)]
        order = sorted(range(3), key=lambda i: std[i])
        sure = n >= VOLT_MIN_N and std[order[0]] <= VOLT_RATIO * std[order[1]]
        return {"phase": order[0] + 1 if sure else None, "n": n, "std": [round(x, 1) for x in std]}

    def volt_groups(self, now: float) -> dict[str, set[str]]:
        """Stekkers die steeds tegelijk een nieuwe spanning melden, zitten op dezelfde fase."""
        if self._groups and now - self._groups[0] < 600:
            return self._groups[1]
        rows = self.db.execute("SELECT eid, t FROM appl_volt_reports WHERE t >= ? ORDER BY t",
                               (now - CO_DAYS * 86400,)).fetchall()
        eids = {r["eid"] for r in rows} - self.blocked
        moments: list[tuple[float, set]] = []
        for r in rows:
            if r["eid"] not in eids:
                continue
            if moments and r["t"] - moments[-1][0] <= CO_WINDOW_S:
                moments[-1][1].add(r["eid"])
            else:
                moments.append((r["t"], {r["eid"]}))
        big = max(3, math.ceil(CO_GLOBAL * len(eids)))
        cnt: dict[str, int] = {}
        pair: dict[tuple[str, str], float] = {}
        for _, m in moments:
            if len(m) >= big:
                continue  # het hele net schoot op of neer
            for e in m:
                cnt[e] = cnt.get(e, 0) + 1
            ms = sorted(m)
            w = 1 / max(1, len(ms) - 1)  # meer stekkers tegelijk zegt minder over elk paar
            for i, a in enumerate(ms):
                for b in ms[i + 1:]:
                    pair[(a, b)] = pair.get((a, b), 0.0) + w
        parent = {e: e for e in eids}

        def root(e: str) -> str:
            while parent[e] != e:
                parent[e] = parent[parent[e]]
                e = parent[e]
            return e

        for (a, b), c in pair.items():
            na, nb = cnt.get(a, 0), cnt.get(b, 0)
            if min(na, nb) >= CO_MIN and c / math.sqrt(na * nb) >= CO_LINK:
                parent[root(a)] = root(b)
        groups: dict[str, set[str]] = {}
        for e in eids:
            groups.setdefault(root(e), set()).add(e)
        out = {e: groups[root(e)] - {e} for e in eids if len(groups[root(e)]) > 1}
        self._groups = (now, out)
        return out

    def _known_phase(self, eid: str) -> tuple[int | None, str | None]:
        r = self.db.execute("SELECT phase, how FROM appl_plug_set WHERE eid = ?", (eid,)).fetchone()
        if r:
            return r["phase"], r["how"]
        for how, fn in (("minuten", self.corr_phase), ("stroom", self.plug_phase), ("spanning", self.volt_phase)):
            ph = fn(eid)["phase"]
            if ph:
                return ph, how
        return None, None

    def resolve_phase(self, eid: str, now: float) -> dict:
        """Fase van een stekker: vastgelegd, uit de minuten, uit stappen, uit spanning, of via stekkers die samen melden."""
        pv = self.plug_phase(eid)
        vv = self.volt_phase(eid)
        cv = self.corr_phase(eid)
        mates = self.volt_groups(now).get(eid, set())
        res = {"phase": None, "how": None, "n": pv["n"] + cv["n"], "volt_n": vv["n"], "corr": cv["b"],
               "sure": cv["sure"], "probe": None,
               "same_as": sorted(self.plug_info[m]["name"] for m in mates if m in self.plug_info)}
        if eid in self.probes:
            res["probe"] = {"busy": True, "left": max(0, round(self.probes[eid] + PROBE_S - now))}
        elif eid in self.probe_result:
            res["probe"] = {"busy": False, **self.probe_result[eid]}
        ph, how = self._known_phase(eid)
        if ph:
            res.update(phase=ph, how=how)
            return res
        known: dict[int, list[str]] = {}
        for m in mates:
            mp, _ = self._known_phase(m)
            if mp:
                known.setdefault(mp, []).append(m)
        if len(known) == 1:
            ph, who = next(iter(known.items()))
            name = self.plug_info.get(who[0], {}).get("name", who[0])
            res.update(phase=ph, how=f"samen met {name}")
        return res

    def _plug_match(self, s: Step) -> tuple[str, str] | None:
        best, bd = None, None
        for eid, hist in self.plug_hist.items():
            if eid in self.blocked:
                continue
            before = after = None
            changed = False
            for t, w in hist:
                if t <= s.t - PLUG_BEFORE_S:
                    before = w
                elif t <= s.t + PLUG_AFTER_S:
                    after, changed = w, True
            if before is None or not changed:
                continue
            d, low = after - before, min(before, after)
            if abs(d) < PLUG_MIN_W or (d > 0) != (s.delta > 0):
                continue
            if low > max(30.0, 0.5 * abs(s.delta)):
                continue  # meter die meer meet dan dit ene apparaat (groep of hele huis)
            diff = abs(abs(d) - abs(s.delta))
            if diff <= PLUG_MATCH * abs(s.delta) + 15 and (bd is None or diff < bd):
                best, bd = (eid, self.plug_info.get(eid, {}).get("name", eid), low), diff
        return best

    def _learn_plug(self, s: Step) -> None:
        self.db.execute("INSERT INTO appl_plug_hits (eid, name, phase, watts, t, low) VALUES (?,?,?,?,?,?)",
                        (s.source, s.source_name, s.phase, abs(s.delta), s.t, s.source_low))
        counts = sorted(((r[1], r[0]) for r in self.db.execute(
            "SELECT phase, COUNT(*) FROM appl_plug_hits WHERE eid = ? GROUP BY phase", (s.source,))), reverse=True)
        # Niet meer blokkeren als hij ook op een andere fase meesprong: met ruis en andere apparaten
        # gebeurt dat bij gewone stekkers ook (vriezer verdween zo uit de lijst). Totaalmeters vallen al af
        # op naam en omdat ze nooit tot ~0 W zakken.
        phase = counts[0][1]  # de fase waar hij het vaakst bij hoort (toevallige samenloop telt niet)
        self.db.execute("DELETE FROM appl_labels WHERE source = ? AND phase != ? AND ignore = 0", (s.source, phase))
        ws = [r[0] for r in self.db.execute(
            "SELECT watts FROM appl_plug_hits WHERE eid = ? AND phase = ? ORDER BY t DESC LIMIT 20", (s.source, phase))]
        if len(ws) >= PLUG_LEARN_N:
            w = median(ws)
            row = self.db.execute("SELECT id FROM appl_labels WHERE source = ? AND phase = ?", (s.source, phase)).fetchone()
            if row:
                self.db.execute("UPDATE appl_labels SET watts = ? WHERE id = ?", (w, row[0]))
            elif not self.db.execute("SELECT 1 FROM appl_labels WHERE source = ? AND ignore = 1", (s.source,)).fetchone():
                name = s.source_name or s.source
                self.add_label(name, phase, w, 0, source=s.source)
        self.db.commit()
        self._cache = None

    def block_plug(self, eid: str, reason: str) -> None:
        self.blocked.add(eid)
        self.db.execute("INSERT OR REPLACE INTO appl_plug_block VALUES (?,?)", (eid, reason))
        self.db.execute("DELETE FROM appl_labels WHERE source = ?", (eid,))
        self.db.execute("DELETE FROM appl_plug_hits WHERE eid = ?", (eid,))
        self.db.commit()
        self._cache = None

    def zappi_w(self, t: float, w: float | None) -> None:
        if w is not None:
            self.zappi.append((t, w))

    def _zappi_jump(self, t: float, delta: float) -> bool:
        """Sprong in het Zappi-vermogen rond t, van ongeveer deze grootte?"""
        pts = [(tt, w) for tt, w in self.zappi if t - CAR_WINDOW_S - 60 <= tt <= t + CAR_WINDOW_S]
        if len(pts) < 2:
            return False
        for (t0, w0), (t1, w1) in zip(pts, pts[1:]):
            d = w1 - w0
            if abs(d) >= CAR_STEP_W and abs(t1 - t) <= CAR_WINDOW_S and (d > 0) == (delta > 0):
                if abs(abs(d) - abs(delta)) <= 0.35 * abs(d) + 200:
                    return True
        return False

    def feed(self, phase: int, w: float, t: float | None = None) -> None:
        t = time.time() if t is None else t
        if phase not in self.det:
            return
        self.rate[phase].times.append(t)
        self.phase_hist[phase].append((t, w))
        if not self._raw_seen:
            self._minute(phase, w, t)
            if self.probes or self.probe_pending:
                self._probe_check(t)
        if self.vote_pending:
            self._votes(t)
        prev = self.last_w.get(phase)
        self.last_w[phase] = (w, t)
        if prev is not None and 0 < t - prev[1] <= GAP_S:
            self._energy(phase, prev[0], t - prev[1], t)
        s = self.det[phase].feed(t, w)
        if s is not None:
            self.pending.append(s)
        self._flush_pending(t)

    def _flush_pending(self, now: float) -> None:
        """Na CAR_WINDOW_S weten we of de Zappi rond de stap ook sprong."""
        keep = []
        for s in self.pending:
            if now - s.t < CAR_WINDOW_S:
                keep.append(s)
                continue
            s.car = abs(s.delta) >= CAR_STEP_W and self._zappi_jump(s.t, s.delta)
            if not s.car:
                m = self._plug_match(s)
                if m:
                    s.source, s.source_name, s.source_low = m
                    self._learn_plug(s)
            self.recent.append(s)
            if s.car:
                continue
            ev = self.pair[s.phase].feed(s)
            if ev is not None:
                self._save(ev)
        self.pending = keep

    def _save_raw(self, phase: int, t_on: float, t_off: float, watts: float, peak: float) -> None:
        self._save(Event(phase, t_on, t_off, watts, peak))

    def _save(self, e: Event) -> None:
        self.db.execute("INSERT INTO appl_events (phase, t_on, t_off, watts, peak) VALUES (?,?,?,?,?)",
                        (e.phase, e.t_on, e.t_off, round(e.watts, 1), round(e.peak, 1)))
        self.db.commit()
        self._cache = None

    def _energy(self, phase: int, w: float, dt: float, t: float) -> None:
        b = self._bucket.get(phase)
        start = t - t % BUCKET_S
        if b is None:
            b = self._bucket[phase] = [start, 0.0, 0.0]
        if b[0] != start:
            self._close_bucket(phase, b)
            b[:] = [start, 0.0, 0.0]
        b[1] += max(0.0, w) * dt
        b[2] += dt

    def _close_bucket(self, phase: int, b: list[float]) -> None:
        self.flush_plugs()
        if b[2] <= 0:
            return
        local = datetime.fromtimestamp(b[0], self.tz)
        day = local.date().isoformat()
        avg = b[1] / b[2]
        night = NIGHT_HOURS[0] <= local.hour < NIGHT_HOURS[1] and b[2] >= BUCKET_S * 0.8
        self.db.execute(
            "INSERT INTO appl_daily (day, phase, kwh, seconds, night_min_w) VALUES (?,?,?,?,?) "
            "ON CONFLICT(day, phase) DO UPDATE SET kwh = kwh + excluded.kwh, seconds = seconds + excluded.seconds, "
            "night_min_w = CASE WHEN excluded.night_min_w IS NULL THEN night_min_w "
            "WHEN night_min_w IS NULL OR excluded.night_min_w < night_min_w THEN excluded.night_min_w "
            "ELSE night_min_w END",
            (day, phase, b[1] / 3.6e6, b[2], avg if night else None))
        self.db.commit()

    # ------------------------------------------------------------ labels
    def labels(self) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM appl_labels ORDER BY id"))

    def add_label(self, name: str, phase: int, watts: float, dur_s: float, ignore: bool = False,
                  icon: str | None = None, source: str | None = None) -> int:
        name = (name or "").strip()[:60] or ("Negeren" if ignore else "Apparaat")
        cur = self.db.execute(
            "INSERT INTO appl_labels (name, icon, phase, watts, dur_s, ignore, created, source) VALUES (?,?,?,?,?,?,?,?)",
            (name, icon or icon_for(name), int(phase), float(watts), float(dur_s), 1 if ignore else 0,
             datetime.now(timezone.utc).isoformat(), source))
        self.db.commit()
        self._cache = None
        return int(cur.lastrowid)

    def delete_label(self, label_id: int) -> None:
        self.db.execute("DELETE FROM appl_labels WHERE id = ?", (label_id,))
        self.db.commit()
        self._cache = None

    def rename_ids(self, ids: list[int], new: str) -> None:
        new = new.strip()[:60]
        if new and ids:
            self.db.executemany("UPDATE appl_labels SET name = ?, icon = ? WHERE id = ?", [(new, icon_for(new), int(i)) for i in ids])
            self.db.commit()
            self._cache = None

    def rename_by_name(self, old: str, new: str) -> None:
        new = new.strip()[:60]
        if new:
            self.db.execute("UPDATE appl_labels SET name = ?, icon = ? WHERE name = ?", (new, icon_for(new), old))
            self.db.commit()
            self._cache = None

    def match_label(self, phase: int, watts: float, dur_s: float, labels=None) -> sqlite3.Row | None:
        best, bd = None, None
        for lb in labels if labels is not None else self.labels():
            if lb["phase"] and lb["phase"] != phase:
                continue
            d = _close(watts, dur_s, lb["watts"], lb["dur_s"])
            if d is not None and (bd is None or d < bd):
                best, bd = lb, d
        return best

    # ------------------------------------------------------------ overzicht
    def events(self, since: float) -> list[Event]:
        return [Event(r["phase"], r["t_on"], r["t_off"], r["watts"], r["peak"] or r["watts"])
                for r in self.db.execute("SELECT * FROM appl_events WHERE t_on >= ? ORDER BY t_on", (since,))]

    def _hours(self, evs: list[Event]) -> tuple[int, int] | None:
        if len(evs) < 3:
            return None
        hs = sorted(datetime.fromtimestamp(e.t_on, self.tz).hour + datetime.fromtimestamp(e.t_on, self.tz).minute / 60
                    for e in evs)
        lo, hi = hs[len(hs) // 4], hs[(len(hs) * 3) // 4]
        if hi - lo > 10:
            return None  # de hele dag door
        return int(lo), int(math.ceil(hi + 0.01)) % 24

    def summary(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        if self._cache and now - self._cache[0] < 30:
            return {**self._cache[1], **self._live(now)}
        evs = self.events(now - CLUSTER_DAYS * 86400)
        first = self.db.execute("SELECT MIN(t_on) AS t FROM appl_events").fetchone()["t"]
        days_seen = max(1 / 24, min(STATS_DAYS, (now - first) / 86400)) if first else 0
        labels = self.labels()
        stats_from = now - STATS_DAYS * 86400

        def describe(group: list[Event]) -> dict:
            recent = [e for e in group if e.t_on >= stats_from]
            span = days_seen or 1
            kwh = sum(e.watts * e.dur_s for e in recent) / 3.6e6
            return {
                "watts": round(median(e.watts for e in group)),
                "peak": round(median(e.peak for e in group)),
                "dur_s": round(math.exp(median(math.log(max(e.dur_s, 1)) for e in group))),
                "count": len(group), "per_day": round(len(recent) / span, 1), "kwh_day": round(kwh / span, 3),
                "hours": self._hours(group) if len(recent) / span < 4 else None, "last": max(e.t_off for e in group),
                "phases": sorted({e.phase for e in group}),
            }

        # Eerst wat een naam heeft, de rest groeperen
        # Een apparaat zit op één fase: zelfde naam op twee fases = twee regels (en één klopt waarschijnlijk niet)
        def row_key(lb) -> tuple:
            return (lb["name"], 0 if multi_phase(lb["name"]) or not lb["phase"] else lb["phase"])

        named: dict[tuple, dict] = {}
        rest: list[Event] = []
        for e in evs:
            lb = self.match_label(e.phase, e.watts, e.dur_s, labels)
            if lb is None:
                rest.append(e)
                continue
            n = named.setdefault(row_key(lb), {"name": lb["name"], "icon": lb["icon"], "ignore": bool(lb["ignore"]),
                                               "label_ids": set(), "_ev": [], "source": lb["source"]})
            n["label_ids"].add(lb["id"])
            n["_ev"].append(e)
        # namen zonder recente gebeurtenissen toch tonen
        for lb in labels:
            named.setdefault(row_key(lb), {"name": lb["name"], "icon": lb["icon"], "ignore": bool(lb["ignore"]),
                                           "label_ids": set(), "_ev": [], "source": lb["source"]})["label_ids"].add(lb["id"])
        appliances, ignored = [], []
        for n in named.values():
            ev = n.pop("_ev")
            n["label_ids"] = sorted(n["label_ids"])
            n.update(describe(ev) if ev else {"watts": None, "dur_s": None, "count": 0, "per_day": 0, "kwh_day": 0,
                                              "hours": None, "last": None, "phases": [], "peak": None})
            (ignored if n["ignore"] else appliances).append(n)
        metered = self.metered(now)
        have_meter = {m["eid"] for m in metered}
        appliances = [a for a in appliances if a.get("source") not in have_meter]
        appliances.sort(key=lambda a: -(a["kwh_day"] or 0))
        per_name: dict[str, int] = {}
        for k in named:
            per_name[k[0]] = per_name.get(k[0], 0) + 1
        for (name, ph), n in named.items():
            n["phase"] = ph or None
            n["phase_conflict"] = per_name[name] > 1

        unknown, flicker = [], []
        for g in cluster(rest):
            if len(g["events"]) < MIN_CLUSTER:
                continue
            d = describe(g["events"])
            d.update(phase=g["phase"], key={"phase": g["phase"], "watts": round(g["watts"]), "dur_s": round(g["dur_s"])},
                     guesses=guesses(d["watts"], d["dur_s"], d["per_day"]))
            # Heel vaak kort en klein op en neer: regelend apparaat of meetruis, geen los apparaat
            if d["dur_s"] < 60 and d["watts"] < 300 and d["per_day"] > 40:
                flicker.append(d)
            else:
                unknown.append(d)
        unknown.sort(key=lambda u: -(u["kwh_day"] * 3 + u["per_day"] * 0.01 + u["count"] * 0.001))

        # Huisverbruik en sluipverbruik (laatste STATS_DAYS dagen)
        day0 = datetime.fromtimestamp(stats_from, self.tz).date().isoformat()
        today = datetime.fromtimestamp(now, self.tz).date().isoformat()
        rows = list(self.db.execute("SELECT * FROM appl_daily WHERE day >= ? AND day < ?", (day0, today)))
        tot_kwh = sum(r["kwh"] for r in rows)
        tot_s = max((sum(r["seconds"] for r in rows if r["phase"] == p) for p in (1, 2, 3)), default=0)
        house_kwh_day = tot_kwh / (tot_s / 86400) if tot_s >= 3600 * 6 else None
        base = []
        for p in (1, 2, 3):
            vals = [r["night_min_w"] for r in rows if r["phase"] == p and r["night_min_w"] is not None]
            base.append(round(median(vals)) if vals else None)
        base_w = sum(b for b in base if b is not None) if any(b is not None for b in base) else None
        out = {
            "appliances": appliances, "ignored": ignored, "unknown": unknown[:8], "unknown_total": len(unknown),
            "metered": metered,
            "flicker": sorted(flicker, key=lambda f: -f["per_day"])[:5],
            "plugs_learned": self.db.execute("SELECT COUNT(DISTINCT eid) FROM appl_plug_hits").fetchone()[0],
            "events_total": self.db.execute("SELECT COUNT(*) AS n FROM appl_events").fetchone()["n"],
            "first_event": first, "days_seen": round(days_seen, 2),
            "house_kwh_day": round(house_kwh_day, 2) if house_kwh_day is not None else None,
            "baseline": {"watts": base_w, "per_phase": base,
                         "kwh_day": round(base_w * 24 / 1000, 2) if base_w is not None else None},
        }
        self._cache = (now, out)
        return {**out, **self._live(now)}

    def _live(self, now: float) -> dict:
        labels = self.labels()
        recent = []
        for s in list(self.recent)[-15:][::-1]:
            lb = None if s.car else self.match_label(s.phase, abs(s.delta), 0, labels)
            recent.append({"t": s.t, "phase": s.phase, "delta": round(s.delta), "car": s.car,
                           "name": s.source_name or (lb["name"] if lb else None), "source": s.source})
        live = []
        for p in (1, 2, 3):
            v = self.last_w.get(p)
            live.append(round(v[0]) if v and now - v[1] <= 60 else None)
        return {"live_w": live, "rate_hz": [(lambda h: round(h, 2) if h else None)(self.rate[p].hz(now)) for p in (1, 2, 3)],
                "recent": recent, "open": [{"phase": o.phase, "t": o.t, "watts": round(o.delta)}
                                           for p in (1, 2, 3) for o in self.pair[p].open[-5:]]}

    def metered(self, now: float) -> list[dict]:
        """Apparaten met een eigen stroommeter in HA: verbruik rechtstreeks uit die meter."""
        self.flush_plugs()
        today = datetime.fromtimestamp(now, self.tz).date()
        day0 = (today - timedelta(days=STATS_DAYS)).isoformat()
        rows: dict[str, list] = {}
        for r in self.db.execute("SELECT * FROM appl_plug_daily WHERE day >= ?", (day0,)):
            rows.setdefault(r["eid"], []).append(r)
        phases: dict[str, list[int]] = {}
        for r in self.db.execute("SELECT eid, phase, COUNT(*) AS n FROM appl_plug_hits GROUP BY eid, phase ORDER BY n DESC"):
            phases.setdefault(r["eid"], []).append(r["phase"])
        out = []
        for eid, info in self.plug_info.items():
            if eid in self.blocked:
                continue
            rs = rows.get(eid, [])
            past = [r for r in rs if r["day"] < today.isoformat()]
            secs = sum(r["seconds"] for r in past)
            wh_today = sum(r["wh"] for r in rs if r["day"] == today.isoformat())
            if info["w"] is not None and 0 < now - info["t"] <= PLUG_MAX_GAP_S:
                wh_today += max(0.0, info["w"]) * (now - info["t"]) / 3600
            if secs >= 6 * 3600:
                kwh_day = sum(r["wh"] for r in past) / 1000 / (secs / 86400)
            else:
                midnight = datetime.combine(today, datetime.min.time(), self.tz).timestamp()
                kwh_day = wh_today / 1000 / max((now - midnight) / 86400, 1 / 24)
            pv = self.resolve_phase(eid, now)
            ph = [pv["phase"]] if pv["phase"] else phases.get(eid, [])
            out.append({"eid": eid, "name": info["name"], "icon": icon_for(info["name"]),
                        "now_w": round(info["w"]) if info["w"] is not None else None,
                        "kwh_today": round(wh_today / 1000, 3), "kwh_day": round(kwh_day, 3),
                        "phase": ph[0] if ph else None, "days": round(secs / 86400, 1),
                        "phase_n": pv["n"] + pv["volt_n"], "phase_how": pv["how"] or ("stap" if ph else None),
                        "same_as": pv["same_as"], "corr": pv["corr"], "sure": pv["sure"], "probe": pv["probe"]})
        out.sort(key=lambda m: -m["kwh_day"])
        return out

    def flush(self) -> None:
        self.flush_plugs()
        self.db.execute("DELETE FROM appl_volt_reports WHERE t < ?", (time.time() - 2 * CO_DAYS * 86400,))
        self.db.commit()
        for p, b in self._bucket.items():
            self._close_bucket(p, b)
            b[1] = b[2] = 0.0
