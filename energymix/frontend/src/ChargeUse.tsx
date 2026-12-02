import { eur, relDay } from "./format";
import type { BatterySession, ChargeUse, HoldUse } from "./types";

// Waar de stroom van een laadblok heen gaat
export const USE_COLOR = { own: "#34d399", export: "#fbbf24", end: "#94a3b8" };
const kwh = (v: number) => `${v.toFixed(1).replace(".", ",")} kWh`;

type Split = Pick<ChargeUse, "own_kwh" | "export_kwh" | "end_kwh">;

export function UseBar({ use, height = 6 }: { use: Split; height?: number }) {
  const total = use.own_kwh + use.export_kwh + use.end_kwh;
  if (total < 0.1) return null;
  const seg = (v: number, c: string, hatch = false) =>
    v > 0.05 && (
      <span
        className="h-full"
        style={{
          width: `${(v / total) * 100}%`,
          background: hatch ? `repeating-linear-gradient(135deg, ${c} 0 3px, transparent 3px 6px)` : c,
        }}
      />
    );
  return (
    <span className="flex w-full overflow-hidden rounded-full bg-white/5" style={{ height }}>
      {seg(use.own_kwh, USE_COLOR.own)}
      {seg(use.export_kwh, USE_COLOR.export)}
      {seg(use.end_kwh, USE_COLOR.end, true)}
    </span>
  );
}

/** Uitleg per laadblok: balk + regels "waarvoor" in gewone woorden */
export function UseDetails({ use, tz }: { use: ChargeUse; tz: string }) {
  const rows: [string, string, string][] = [];
  if (use.own_kwh >= 0.1)
    rows.push([USE_COLOR.own, `${kwh(use.own_kwh)} eigen verbruik`,
      use.own_at ? `later duurder: vooral ${relDay(use.own_at, tz)}${use.own_avg_price !== null ? `, gem. ${eur(use.own_avg_price, 3)}` : ""}` : "later duurder"]);
  if (use.export_kwh >= 0.1)
    rows.push([USE_COLOR.export, `${kwh(use.export_kwh)} terugleveren`,
      use.export_at ? `vooral ${relDay(use.export_at, tz)}${use.export_avg_price !== null ? ` à ${eur(use.export_avg_price, 3)}` : ""}` : ""]);
  if (use.end_kwh >= 0.1)
    rows.push([USE_COLOR.end, `${kwh(use.end_kwh)} voor later`,
      `blijft in de accu na de bekende prijzen, gerekend à ${eur(use.end_value, 3)} (${use.end_why.replace(/€(\d+)\.(\d+)/g, "€$1,$2")})`]);
  return (
    <div className="space-y-1">
      <UseBar use={use} />
      {rows.map(([c, a, b]) => (
        <div key={a} className="flex gap-1.5 text-[11px] leading-snug">
          <span className="mt-1 h-2 w-2 shrink-0 rounded-sm" style={{ background: c }} />
          <span>
            <b className="font-medium text-slate-200">{a}</b>
            {b && <span className="text-slate-400"> · {b}</span>}
          </span>
        </div>
      ))}
      <div className="text-[11px] text-slate-500">
        kost {eur(use.cost_eur, 2)} · levert naar verwachting {use.gain_eur >= 0 ? "+" : ""}{eur(use.gain_eur, 2)} op
      </div>
    </div>
  );
}

/** Uitleg per bewaarblok, als plaatje: drie prijzen naast elkaar.
 *  Grijs (gestreept): wat de lading kostte, al betaald en dus niet relevant.
 *  Paars: wat het huis nu van het net betaalt. Groen/oranje: wat dezelfde kWh later uit de accu opleveren.
 *  De boog van "nu" naar "later" draagt de winst per kWh. */
export function HoldDetails({ hold, tz }: { hold: HoldUse; tz: string }) {
  const later = hold.later_avg_price ?? hold.grid_avg_price;
  const diff = later - hold.grid_avg_price;
  const mostlyExport = hold.export_kwh > hold.own_kwh;
  const laterColor = diff < 0 ? "#f87171" : mostlyExport ? USE_COLOR.export : USE_COLOR.own;
  const cols: { key: string; v: number; color: string; label: string; ghost?: boolean }[] = [];
  if (hold.paid_price !== null) cols.push({ key: "paid", v: hold.paid_price, color: "#94a3b8", label: "al betaald", ghost: true });
  cols.push({ key: "now", v: hold.grid_avg_price, color: "#818cf8", label: "nu net" });
  cols.push({ key: "later", v: later, color: laterColor, label: "later accu" });
  const max = Math.max(...cols.map((c) => c.v), 0.01);
  const W = 260, H = 112, base = 92, top = 46, bw = 34;
  const gap = (W - 20) / cols.length;
  const x = (i: number) => 10 + gap * i + (gap - bw) / 2;
  const y = (v: number) => base - (Math.max(0, v) / max) * (base - top);
  const iNow = cols.findIndex((c) => c.key === "now");
  const iLater = cols.length - 1;
  const ax = x(iNow) + bw / 2, ay = y(cols[iNow].v) - 14;
  const bx = x(iLater) + bw / 2, by = y(later) - 14;
  const cy = Math.max(12, Math.min(ay, by) - 22);
  const id = `hatch-${hold.start.replace(/\W/g, "")}`;
  const t = (iso: string | null) => (iso ? relDay(iso, tz) : "");
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-3">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full max-w-[280px]" role="img"
          aria-label={`nu ${eur(hold.grid_avg_price)} van het net, later ${eur(later)} uit de accu`}>
          <title>{hold.why}</title>
          <defs>
            <pattern id={id} width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="2" height="5" fill="#94a3b8" opacity="0.5" />
            </pattern>
            <marker id={`${id}-arrow`} viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
              <path d="M0,0 L10,5 L0,10 z" fill={laterColor} />
            </marker>
          </defs>
          <line x1="6" x2={W - 6} y1={base} y2={base} stroke="white" strokeOpacity="0.1" />
          {cols.map((c, i) => (
            <g key={c.key}>
              <rect x={x(i)} y={y(c.v)} width={bw} height={base - y(c.v)} rx="4"
                fill={c.ghost ? `url(#${id})` : c.color} opacity={c.ghost ? 1 : 0.9} />
              <text x={x(i) + bw / 2} y={y(c.v) - 4} textAnchor="middle"
                className={c.ghost ? "fill-slate-500 text-[10px]" : "fill-slate-100 text-[11px] font-semibold"}>
                {eur(c.v, 2)}
              </text>
              <text x={x(i) + bw / 2} y={base + 13} textAnchor="middle" className="fill-slate-500 text-[9.5px]">{c.label}</text>
            </g>
          ))}
          <path d={`M${ax},${ay} Q${(ax + bx) / 2},${cy} ${bx},${by}`} fill="none" stroke={laterColor}
            strokeWidth="1.5" strokeDasharray="3 3" markerEnd={`url(#${id}-arrow)`} />
          <g transform={`translate(${(ax + bx) / 2}, ${(ay + 2 * cy + by) / 4})`}>
            <rect x="-26" y="-9" width="52" height="16" rx="8" fill={laterColor} />
            <text y="3" textAnchor="middle" className="fill-slate-950 text-[10px] font-bold">
              {diff >= 0 ? "+" : "−"}{Math.round(Math.abs(diff) * 100)} ct
            </text>
          </g>
        </svg>
        <div className="shrink-0 text-center">
          <div className={`text-lg font-semibold tabular-nums ${hold.gain_eur >= 0 ? "text-emerald-300" : "text-red-300"}`}>
            {hold.gain_eur >= 0 ? "+" : ""}{eur(hold.gain_eur, 2)}
          </div>
          <div className="text-[10px] text-slate-500">{kwh(hold.grid_kwh)}</div>
        </div>
      </div>
      <div className="flex flex-wrap gap-1 text-[10.5px]">
        {hold.own_kwh >= 0.1 && (
          <span className="rounded-full px-2 py-0.5" style={{ background: `${USE_COLOR.own}22`, color: USE_COLOR.own }}>
            🏠 {kwh(hold.own_kwh)} {t(hold.own_at)}
          </span>
        )}
        {hold.export_kwh >= 0.1 && (
          <span className="rounded-full px-2 py-0.5" style={{ background: `${USE_COLOR.export}22`, color: USE_COLOR.export }}>
            ⚡ {kwh(hold.export_kwh)} terug {t(hold.export_at)}
          </span>
        )}
        {hold.end_kwh >= 0.1 && (
          <span className="rounded-full bg-white/5 px-2 py-0.5 text-slate-400">🔋 {kwh(hold.end_kwh)} over</span>
        )}
      </div>
    </div>
  );
}

const sign = (v: number) => `${v >= 0 ? "+" : ""}${eur(v, 2)}`;

/** Eén regel per accublok: de kern, zonder uitleg (die komt bij aanklikken) */
export function SessionSummary({ b }: { b: BatterySession }) {
  if (b.hold) {
    const later = b.hold.later_avg_price;
    return (
      <span className="flex flex-wrap items-center gap-x-2 text-[11px] text-slate-400">
        <b className={`font-semibold ${b.hold.gain_eur >= 0 ? "text-emerald-300" : "text-red-300"}`}>{sign(b.hold.gain_eur)}</b>
        <span>
          <span style={{ color: "#a5b4fc" }}>nu {eur(b.hold.grid_avg_price, 2)}</span>
          {later !== null && <> → <span className="text-emerald-300">later {eur(later, 2)}</span></>}
        </span>
      </span>
    );
  }
  if (b.use) {
    return (
      <span className="flex items-center gap-2 text-[11px] text-slate-400">
        <b className={`font-semibold ${b.use.gain_eur >= 0 ? "text-emerald-300" : "text-red-300"}`}>{sign(b.use.gain_eur)}</b>
        <span className="w-24"><UseBar use={b.use} height={5} /></span>
      </span>
    );
  }
  return <span className="block truncate text-[11px] text-slate-500" title={b.reason}>{b.reason}</span>;
}

export const hasDetails = (b: BatterySession) => !!(b.hold || b.use);

/** De uitleg van een accublok: plaatje bij bewaren, verdeling bij laden, anders de reden */
export function SessionDetail({ b, tz }: { b: BatterySession; tz: string }) {
  if (b.hold) return <HoldDetails hold={b.hold} tz={tz} />;
  if (b.use) return <UseDetails use={b.use} tz={tz} />;
  return <p className="text-[11px] leading-snug text-slate-400">{b.reason}</p>;
}
