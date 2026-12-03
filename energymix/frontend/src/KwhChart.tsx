import type { SlotPlan } from "./types";

export const KWH_COLOR = { import: "#60a5fa", export: "#fbbf24", charge: "#34d399", house: "#f87171", car: "#f472b6", sun: "#fde047" };

const H = 132;
const TOP = 8;
const BOTTOM = 8;

/** Accu aan de AC-kant: wat er binnenkomt (zon + net) min wat er weggaat (huis, auto, terug). + = laden. */
export function batteryKwh(s: SlotPlan): number {
  return s.pv_kwh + s.import_kwh - s.house_kwh - s.car_kwh - s.export_kwh;
}

interface Props {
  slots: SlotPlan[];
  width: number;
  padL: number;
  padR: number;
  x: (t: number) => number;
  ticks: number[];
  now: number;
  t0: number;
  t1: number;
  hover: number | null;
  onHover: (i: number | null) => void;
}

/** kWh per kwartier onder de prijsgrafiek: net in (boven) / terug (onder), accu laden/ontladen, huisverbruik en zon. */
export default function KwhChart({ slots, width, padL, padR, x, ticks, now, t0, t1, hover, onHover }: Props) {
  const batt = slots.map(batteryKwh);
  const load = slots.map((s) => s.house_kwh);
  const car = slots.map((s) => s.car_kwh);
  const carOn = car.some((v) => v > 0.01);
  const up = Math.max(0.2, ...slots.map((s, i) => Math.max(s.import_kwh, batt[i], load[i], car[i], s.pv_kwh)));
  const down = Math.max(0.1, ...slots.map((s, i) => Math.max(s.export_kwh, -batt[i])));
  const scale = (H - TOP - BOTTOM) / (up + down);
  const y0 = TOP + up * scale;
  const y = (v: number) => y0 - v * scale;
  const step = niceStep(Math.max(up, down));
  const grid: number[] = [];
  for (let v = step; v <= up; v += step) grid.push(v);
  for (let v = -step; v >= -down; v -= step) grid.push(v);

  // Accu als trap-vlak achter de netbalken
  let battPath = `M${x(Date.parse(slots[0].start)).toFixed(1)},${y0}`;
  slots.forEach((s, i) => {
    const yy = y(batt[i]).toFixed(1);
    battPath += ` L${x(Date.parse(s.start)).toFixed(1)},${yy} L${x(Date.parse(s.end)).toFixed(1)},${yy}`;
  });
  battPath += ` L${x(Date.parse(slots[slots.length - 1].end)).toFixed(1)},${y0} Z`;
  const line = (vals: number[]) =>
    slots.map((s, i) => `${i ? "L" : "M"}${x(Date.parse(s.start)).toFixed(1)},${y(vals[i]).toFixed(1)} L${x(Date.parse(s.end)).toFixed(1)},${y(vals[i]).toFixed(1)}`).join(" ");
  const sunOn = slots.some((s) => s.pv_kwh > 0.01);

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const t = t0 + ((e.clientX - rect.left - padL) / (width - padL - padR)) * (t1 - t0);
    const i = slots.findIndex((s) => Date.parse(s.start) <= t && t < Date.parse(s.end));
    onHover(i >= 0 ? i : null);
  };

  return (
    <div className="mt-1">
      <div className="flex items-baseline gap-2 px-1 text-[11px] text-slate-500">
        <span className="font-medium uppercase tracking-wider">kWh per kwartier</span>
        <span>boven de lijn: van het net / accu laadt · onder: terug naar het net / accu levert</span>
      </div>
      <svg width={width} height={H} className="block touch-none" onPointerMove={onMove} onPointerLeave={() => onHover(null)}>
        {grid.map((v) => (
          <g key={v}>
            <line x1={padL} x2={width - padR} y1={y(v)} y2={y(v)} stroke="#1e293b" strokeDasharray="2 5" />
            <text x={padL - 6} y={y(v) + 3} textAnchor="end" className="fill-slate-500 text-[10px]">{fmt(v)}</text>
          </g>
        ))}
        {ticks.map((t) => <line key={t} x1={x(t)} x2={x(t)} y1={0} y2={H} stroke="#fff" opacity={0.035} />)}

        <path d={battPath} fill={KWH_COLOR.charge} fillOpacity={0.14} stroke={KWH_COLOR.charge} strokeOpacity={0.8} strokeWidth={1} />

        {slots.map((s, i) => {
          const xs = x(Date.parse(s.start));
          const full = x(Date.parse(s.end)) - xs;
          const w = Math.max(1, full * 0.62);
          const xo = xs + (full - w) / 2;
          const dim = hover === null || hover === i ? 1 : 0.7;
          return (
            <g key={s.start} opacity={dim}>
              {s.import_kwh > 0.005 && <rect x={xo} y={y(s.import_kwh)} width={w} height={y0 - y(s.import_kwh)} rx={Math.min(1.5, w / 3)} fill={KWH_COLOR.import} />}
              {s.export_kwh > 0.005 && <rect x={xo} y={y0} width={w} height={y(-s.export_kwh) - y0} rx={Math.min(1.5, w / 3)} fill={KWH_COLOR.export} />}
            </g>
          );
        })}

        {sunOn && <path d={line(slots.map((s) => s.pv_kwh))} fill="none" stroke={KWH_COLOR.sun} strokeWidth={1.3} strokeOpacity={0.8} />}
        {carOn && <path d={line(car)} fill="none" stroke={KWH_COLOR.car} strokeWidth={1.3} strokeOpacity={0.85} strokeDasharray="2 2" />}
        <path d={line(load)} fill="none" stroke={KWH_COLOR.house} strokeWidth={1.3} strokeOpacity={0.85} strokeDasharray="4 3" />
        <line x1={padL} x2={width - padR} y1={y0} y2={y0} stroke="#475569" />
        <text x={width - padR + 4} y={y0 + 3} className="fill-slate-500 text-[10px]">0</text>

        {now >= t0 && now <= t1 && <line x1={x(now)} x2={x(now)} y1={0} y2={H} stroke="#fff" strokeWidth={1.5} opacity={0.6} />}
        {hover !== null && slots[hover] && (
          <rect x={x(Date.parse(slots[hover].start))} y={0} width={x(Date.parse(slots[hover].end)) - x(Date.parse(slots[hover].start))}
            height={H} fill="#fff" opacity={0.06} pointerEvents="none" />
        )}
      </svg>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 px-1 text-[11px] text-slate-400">
        <Key c={KWH_COLOR.import} l="van het net" />
        <Key c={KWH_COLOR.export} l="terug naar het net" />
        <Key c={KWH_COLOR.charge} l="accu laden (boven) / leveren (onder)" soft />
        <Key c={KWH_COLOR.house} l="huis" line />
        <Key c={KWH_COLOR.car} l="auto" line />
        <Key c={KWH_COLOR.sun} l="zon" line />
      </div>
    </div>
  );
}

function Key({ c, l, line, soft }: { c: string; l: string; line?: boolean; soft?: boolean }) {
  return (
    <span className="flex items-center gap-1.5">
      <span className={line ? "h-0.5 w-3 rounded" : "h-2.5 w-2.5 rounded-sm"} style={{ background: c, opacity: soft ? 0.5 : 1 }} />
      {l}
    </span>
  );
}

function niceStep(max: number): number {
  return [0.25, 0.5, 1, 2, 5].find((s) => max / s <= 3) ?? 5;
}

const fmt = (v: number) => `${v > 0 ? "" : "−"}${Math.abs(v).toString().replace(".", ",")}`;
