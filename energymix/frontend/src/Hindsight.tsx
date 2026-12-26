import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { getHindsight, getHindsightDay } from "./api";
import { eur, time } from "./format";
import { Card } from "./ui";
import type { HindsightDay, HindsightHintKind, HindsightList } from "./types";

const PERIODS = [
  { days: 30, label: "30 dagen" },
  { days: 90, label: "90 dagen" },
  { days: 730, label: "alles" },
];
const SORTS = [
  { key: "date", label: "datum" },
  { key: "sun", label: "zonnigste" },
  { key: "missed", label: "meeste gemist" },
] as const;
type SortKey = (typeof SORTS)[number]["key"];

const HINT: Record<HindsightHintKind, { label: string; color: string }> = {
  more_grid_charge: { label: "meer van het net laden", color: "#34d399" },
  less_grid_charge: { label: "minder van het net laden", color: "#f87171" },
  more_export: { label: "meer terugleveren", color: "#fbbf24" },
  less_export: { label: "minder terugleveren", color: "#f87171" },
  more_solar_in: { label: "meer zon in de accu", color: "#facc15" },
  less_solar_in: { label: "zon liever terugleveren dan opslaan", color: "#fbbf24" },
};

const kwh = (v: number) => `${v.toFixed(1).replace(".", ",")} kWh`;

function dayName(day: string): string {
  return new Date(`${day}T12:00:00Z`).toLocaleDateString("nl-NL", { weekday: "short", day: "numeric", month: "short" });
}

export default function Hindsight({ tz }: { tz: string }) {
  const [period, setPeriod] = useState(30);
  const [sort, setSort] = useState<SortKey>("date");
  const [data, setData] = useState<HindsightList | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    const load = () =>
      getHindsight(730)
        .then((r) => {
          if (!live) return;
          setData(r);
          // De add-on rekent per keer een paar dagen door: de rest even later ophalen
          if (r.pending > 0) timer = window.setTimeout(load, 800);
        })
        .catch(() => undefined);
    load();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, []);

  if (!data) return null;
  const all = data.days.filter((d) => d.ok);
  if (!all.length && !data.pending) return null;
  const cut = new Date(`${data.today}T12:00:00Z`);
  cut.setUTCDate(cut.getUTCDate() - period);
  const inPeriod = all.filter((d) => d.day >= cut.toISOString().slice(0, 10));
  const days = [...inPeriod].sort((a, b) =>
    sort === "sun" ? b.pv_kwh - a.pv_kwh : sort === "missed" ? (b.missed_eur ?? 0) - (a.missed_eur ?? 0) : b.day.localeCompare(a.day),
  );
  const sum = (f: (d: HindsightDay) => number) => days.reduce((a, d) => a + f(d), 0);
  const actual = sum((d) => d.actual!.total_eur);
  const best = sum((d) => d.best!.total_eur);
  const missed = sum((d) => Math.max(0, d.missed_eur ?? 0));
  const maxBest = Math.max(0.5, ...days.map((d) => Math.max(d.best!.total_eur, d.actual!.total_eur)));
  const maxPv = Math.max(1, ...days.map((d) => d.pv_kwh));
  const sunny = days.filter((d) => d.pv_kwh >= maxPv * 0.5);
  const sunnyMissed = sunny.reduce((a, d) => a + Math.max(0, d.missed_eur ?? 0), 0);

  const pill = (on: boolean) => `rounded-md px-2 py-0.5 ${on ? "bg-white/10 text-slate-100" : "text-slate-400 hover:bg-white/5"}`;
  const right = (
    <div className="flex items-center gap-1 text-[12px]">
      {PERIODS.map((p) => (
        <button key={p.days} className={pill(period === p.days)} onClick={() => setPeriod(p.days)}>{p.label}</button>
      ))}
    </div>
  );

  return (
    <Card title="Wat kon beter (achteraf)" right={right}>
      <div className="mb-3 text-[12px] leading-snug text-slate-400">
        Een terugblik, geen planning: per voorbije dag rekent hij uit wat de accu had kunnen opleveren als de prijzen, de
        zon en je verbruik van tevoren precies bekend waren. Het stuurt niets.
        <details className="mt-1 text-[11px] text-slate-500">
          <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">▸ hoe lees ik dit?</summary>
          <div className="mt-1 space-y-1">
            <p>De planning kijkt vooruit met een verwachting van zon en verbruik. Die zit er altijd wat naast. Deze kaart
              gebruikt dezelfde rekenmethode, maar achteraf met wat er echt gebeurde. Het verschil is dus wat een perfecte
              voorspelling extra had opgeleverd: een bovengrens, niet iets wat de planner fout deed.</p>
            <p>Groene balk: wat de accu echt opleverde. Omlijnd: wat achteraf mogelijk was. ☀ echt / verwacht (kWh).
              Klik een dag om te zien wanneer het verschil zat. Handig om na een paar maanden te zien op welke dagen
              (vooral zonnige) er het meest te halen valt.</p>
          </div>
        </details>
      </div>
      <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
        <Tile label="Accu leverde op" value={eur(actual, 2)} sub={`${days.length} dagen gemeten`} tone="green" />
        <Tile label="Achteraf mogelijk" value={eur(best, 2)} sub="met alles van tevoren bekend" />
        <Tile label="Gemist" value={eur(missed, 2)} sub={days.length ? `gem. ${eur(missed / days.length, 2)} per dag` : "–"} tone={missed > 0.5 ? "amber" : undefined} />
        <Tile label="Op zonnige dagen" value={eur(sunnyMissed, 2)} sub={`${sunny.length} dagen met ≥ ${Math.round(maxPv * 0.5)} kWh zon`} tone={sunnyMissed > 0.5 ? "amber" : undefined} />
      </div>
      {data.pending > 0 && <p className="mb-2 text-[11px] text-slate-500">Nog {data.pending} dagen aan het doorrekenen…</p>}
      <div className="mb-2 flex items-center gap-1 text-[11px] text-slate-500">
        sorteer op
        {SORTS.map((s) => (
          <button key={s.key} className={pill(sort === s.key)} onClick={() => setSort(s.key)}>{s.label}</button>
        ))}
      </div>
      <div className="max-h-[22rem] space-y-0.5 overflow-y-auto pr-1">
        {days.map((d) => (
          <div key={d.day}>
            <button className={`grid w-full grid-cols-[5.5rem_4.5rem_1fr_4rem] items-center gap-2 rounded-md px-1.5 py-1 text-left text-[12px] hover:bg-white/5 ${open === d.day ? "bg-white/5" : ""}`}
              onClick={() => setOpen(open === d.day ? null : d.day)}>
              <span className="text-slate-300">{dayName(d.day)}</span>
              <span className="tabular-nums text-amber-200/80" title={d.pv_forecast_kwh !== null ? `verwacht ${kwh(d.pv_forecast_kwh)}` : undefined}>
                ☀ {Math.round(d.pv_kwh)}
                {d.pv_forecast_kwh !== null && <span className="text-slate-500"> /{Math.round(d.pv_forecast_kwh)}</span>}
              </span>
              <Bar actual={d.actual!.total_eur} best={d.best!.total_eur} max={maxBest} />
              <span className={`text-right tabular-nums ${(d.missed_eur ?? 0) > 0.3 ? "text-amber-300" : "text-slate-500"}`}>
                {(d.missed_eur ?? 0) > 0.005 ? `−${eur(d.missed_eur!, 2).replace("−", "")}` : "✓"}
              </span>
            </button>
            {open === d.day && <Detail day={d.day} tz={tz} />}
          </div>
        ))}
      </div>
    </Card>
  );
}

function Bar({ actual, best, max }: { actual: number; best: number; max: number }) {
  const w = (v: number) => `${Math.max(0, Math.min(100, (v / max) * 100))}%`;
  return (
    <div className="relative h-3.5">
      <div className="absolute inset-y-0 left-0 rounded-sm border border-emerald-300/40" style={{ width: w(best) }} />
      <div className={`absolute inset-y-[3px] left-[2px] rounded-sm ${actual >= 0 ? "bg-emerald-400/80" : "bg-red-400/80"}`} style={{ width: w(Math.abs(actual)) }} />
    </div>
  );
}

function Tile({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "green" | "amber" }) {
  return (
    <div className="rounded-lg bg-white/[0.03] px-3 py-2">
      <div className="text-[11px] text-slate-500">{label}</div>
      <div className={`text-lg font-semibold tabular-nums ${tone === "green" ? "text-emerald-300" : tone === "amber" ? "text-amber-300" : "text-slate-100"}`}>{value}</div>
      {sub && <div className="text-[11px] text-slate-500">{sub}</div>}
    </div>
  );
}

function Detail({ day, tz }: { day: string; tz: string }) {
  const [d, setD] = useState<HindsightDay | null>(null);
  useEffect(() => {
    let live = true;
    getHindsightDay(day).then((r) => live && setD(r)).catch(() => undefined);
    return () => {
      live = false;
    };
  }, [day]);
  if (!d) return <div className="px-2 py-3 text-[11px] text-slate-500">rekenen…</div>;
  if (!d.ok || !d.slots) return <div className="px-2 py-3 text-[11px] text-slate-500">{d.reason ?? "geen gegevens"}</div>;
  const a = d.actual!;
  const b = d.best!;
  return (
    <div className="mb-2 rounded-lg bg-white/[0.02] px-2 py-2">
      <SocChart slots={d.slots} tz={tz} />
      <div className="mt-2 grid grid-cols-3 gap-2 text-[11px] text-slate-400">
        <Compare label="van het net geladen" a={a.grid_charge_kwh} b={b.grid_charge_kwh} />
        <Compare label="zon in de accu" a={a.solar_in_kwh} b={b.solar_in_kwh} />
        <Compare label="bewust teruggeleverd" a={a.export_kwh} b={b.export_kwh} />
      </div>
      {!!d.hints?.length && (
        <ul className="mt-2 space-y-1 text-[12px]">
          {d.hints.map((h) => (
            <li key={`${h.kind}${h.start}`} className="flex items-center gap-2">
              <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: HINT[h.kind].color }} />
              <span className="w-24 shrink-0 tabular-nums text-slate-400">{time(h.start, tz)}–{time(h.end, tz)}</span>
              <span className="text-slate-200">{HINT[h.kind].label}</span>
              <span className="ml-auto tabular-nums text-slate-500">{kwh(h.kwh)} à {eur(h.avg_price, 3)}</span>
            </li>
          ))}
        </ul>
      )}
      {!d.hints?.length && <p className="mt-2 text-[11px] text-slate-500">Geen grote verschillen: de planning zat er dicht bij.</p>}
    </div>
  );
}

function Compare({ label, a, b }: { label: string; a: number; b: number }) {
  return (
    <div className="rounded-md bg-white/[0.03] px-2 py-1">
      <div className="text-slate-500">{label}</div>
      <div className="tabular-nums text-slate-200">{kwh(a)} <span className="text-slate-500">→ {kwh(b)}</span></div>
    </div>
  );
}

const H = 120;
const PAD_L = 34;
const PAD_R = 30;

function SocChart({ slots, tz }: { slots: NonNullable<HindsightDay["slots"]>; tz: string }) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(700);
  const [hover, setHover] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(240, e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const n = slots.length;
  const bw = (width - PAD_L - PAD_R) / n;
  const x = (i: number) => PAD_L + i * bw;
  const y = (s: number) => 6 + ((100 - s) / 100) * (H - 12);
  const pMax = Math.max(0.05, ...slots.map((s) => s.price)) * 1.1;
  const yP = (p: number) => H - 6 - (Math.max(0, p) / pMax) * (H * 0.5);
  const pvMax = Math.max(0.3, ...slots.map((s) => s.pv_kwh));
  const line = (get: (i: number) => number | null) => {
    let d = "";
    let on = false;
    for (let i = 0; i < n; i++) {
      const v = get(i);
      if (v === null) {
        on = false;
        continue;
      }
      d += `${on ? "L" : "M"}${(x(i) + bw / 2).toFixed(1)},${y(v).toFixed(1)} `;
      on = true;
    }
    return d;
  };
  const h = hover !== null ? slots[hover] : null;
  return (
    <div ref={wrap} className="relative w-full select-none">
      <svg width={width} height={H + 16} className="block touch-none"
        onPointerMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          const i = Math.floor((e.clientX - r.left - PAD_L) / bw);
          setHover(i >= 0 && i < n ? i : null);
        }}
        onPointerLeave={() => setHover(null)}>
        {[0, 50, 100].map((s) => (
          <g key={s}>
            <line x1={PAD_L} x2={width - PAD_R} y1={y(s)} y2={y(s)} stroke="#1e293b" strokeDasharray="2 5" />
            <text x={width - PAD_R + 5} y={y(s) + 3} className="fill-emerald-400/50 text-[10px]">{s}%</text>
          </g>
        ))}
        {slots.map((s, i) => (
          <g key={s.start}>
            <rect x={x(i)} y={yP(s.price)} width={Math.max(1, bw - 0.8)} height={H - 6 - yP(s.price)} rx={1} fill="#64748b" opacity={hover === i ? 0.45 : 0.18} />
            {s.pv_kwh > 0.02 && <rect x={x(i)} y={6} width={Math.max(1, bw - 0.8)} height={(s.pv_kwh / pvMax) * 14} fill="#facc15" opacity={0.35} />}
          </g>
        ))}
        <text x={PAD_L - 5} y={yP(pMax / 1.1) + 3} textAnchor="end" className="fill-slate-500 text-[10px]">{Math.round((pMax / 1.1) * 100)}¢</text>
        <path d={line((i) => slots[i].best_soc)} fill="none" stroke="#a5b4fc" strokeWidth={1.8} strokeDasharray="5 4" />
        <path d={line((i) => slots[i].soc)} fill="none" stroke="#34d399" strokeWidth={2.2} strokeLinejoin="round" />
        {slots.map((s, i) => new Date(s.start).getMinutes() === 0 &&
          Number(new Date(s.start).toLocaleString("nl-NL", { hour: "2-digit", hour12: false, timeZone: tz })) % (width > 600 ? 3 : 6) === 0 && (
          <text key={s.start} x={x(i)} y={H + 13} textAnchor="middle" className="fill-slate-500 text-[10px]">{time(s.start, tz)}</text>
        ))}
        {h && <rect x={x(hover!)} y={0} width={bw} height={H} fill="#fff" opacity={0.06} />}
      </svg>
      <div className="mt-0.5 flex gap-3 text-[10px] text-slate-500">
        <span><span className="text-emerald-400">━</span> accu echt</span>
        <span><span className="text-indigo-300">┅</span> achteraf het beste</span>
        <span><span className="text-amber-300">▀</span> zon</span>
      </div>
      {h && (
        <div className="pointer-events-none absolute top-1 z-10 rounded-xl border border-white/10 bg-ink-800/95 p-2 text-[11px] shadow-2xl backdrop-blur"
          style={{ left: Math.max(4, Math.min(x(hover!) - 95, width - 196)), width: 190 }}>
          <div className="flex justify-between text-slate-400"><span>{time(h.start, tz)}</span><b className="text-slate-100">{eur(h.price, 3)}</b></div>
          <div className="text-slate-300">accu {h.soc === null ? "–" : `${Math.round(h.soc)}%`} · beste {Math.round(h.best_soc)}%</div>
          <div className="text-slate-500">accu {h.batt_kwh >= 0 ? "+" : ""}{h.batt_kwh.toFixed(2).replace(".", ",")} · beste {h.best_batt_kwh >= 0 ? "+" : ""}{h.best_batt_kwh.toFixed(2).replace(".", ",")} kWh</div>
          <div className="text-slate-500">zon {kwh(h.pv_kwh)} · verbruik {kwh(h.use_kwh)}</div>
        </div>
      )}
    </div>
  );
}
