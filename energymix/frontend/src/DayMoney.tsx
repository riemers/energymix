import { eur } from "./format";
import type { Plan, Today } from "./types";

interface Day {
  key: string;
  label: string;
  cost: number;
  revenue: number;
  inKwh: number;
  outKwh: number;
  measuredCost: number;
  measuredRevenue: number;
  plannedFrom: string | null;
  provisional: boolean;
  partial: boolean;
}

const k1 = (v: number) => v.toFixed(1).replace(".", ",");

/** Per dag: wat het net kost (afname x prijs) en wat terugleveren oplevert. Vandaag = gemeten tot nu + de rest van de planning. */
export function dayMoney(plan: Plan, today: Today | null, tz: string): Day[] {
  const dayOf = (iso: string) => new Date(iso).toLocaleDateString("sv-SE", { timeZone: tz });
  const todayKey = dayOf(new Date().toISOString());
  const prov = plan.summary.provisional_from ? Date.parse(plan.summary.provisional_from) : null;
  const days = new Map<string, Day & { hours: number }>();
  for (const s of plan.slots) {
    const key = dayOf(s.start);
    let d = days.get(key);
    if (!d) {
      const label = key === todayKey ? "Vandaag" : new Date(s.start).toLocaleDateString("nl-NL", { weekday: "long", timeZone: tz });
      d = { key, label: label[0].toUpperCase() + label.slice(1), cost: 0, revenue: 0, inKwh: 0, outKwh: 0,
        measuredCost: 0, measuredRevenue: 0, plannedFrom: s.start, provisional: false, partial: false, hours: 0 };
      days.set(key, d);
    }
    d.cost += s.import_kwh * s.price;
    d.revenue += s.export_kwh * s.sell_price;
    d.inKwh += s.import_kwh;
    d.outKwh += s.export_kwh;
    d.hours += (Date.parse(s.end) - Date.parse(s.start)) / 3600_000;
    if (prov !== null && Date.parse(s.end) > prov) d.provisional = true;
  }
  const out: Day[] = [];
  for (const d of days.values()) {
    if (d.key === todayKey) {
      if (today && today.samples > 1 && today.grid_in_eur !== undefined) {
        d.measuredCost = today.grid_in_eur;
        d.measuredRevenue = today.grid_out_eur ?? 0;
        d.cost += d.measuredCost;
        d.revenue += d.measuredRevenue;
        d.inKwh += today.grid_in;
        d.outKwh += today.grid_out;
      } else {
        d.partial = true;
        d.label = "Rest van vandaag";
      }
    } else if (d.hours < 20) {
      continue; // van deze dag zijn de prijzen nog niet (helemaal) bekend
    }
    out.push(d);
  }
  return out;
}

export default function DayMoney({ plan, today, tz }: { plan: Plan; today: Today | null; tz: string }) {
  const days = dayMoney(plan, today, tz);
  if (!days.length) return null;
  const saving = plan.summary.saving_eur ?? 0;
  return (
    <div className="mb-3">
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {days.map((d) => {
          const net = d.revenue - d.cost;
          const max = Math.max(d.cost, d.revenue, 0.01);
          return (
            <div key={d.key} className={`rounded-xl border bg-white/[0.03] px-3 py-2.5 ${d.provisional ? "border-dashed border-white/15" : "border-white/5"}`}>
              <div className="flex items-baseline gap-2">
                <span className="text-[13px] font-medium text-slate-200">{d.label}</span>
                {d.provisional && <span className="text-[10.5px] text-slate-500">voorlopig</span>}
                <span className={`ml-auto text-[15px] font-semibold tabular-nums ${net >= 0 ? "text-emerald-300" : "text-red-300"}`}
                  title="Opbrengst terugleveren min kosten afname">
                  {net >= 0 ? "+" : "−"}{eur(Math.abs(net), 2)}
                </span>
              </div>
              <Bar label="kost" value={d.cost} kwh={d.inKwh} max={max} color="#f87171" measured={d.measuredCost} />
              <Bar label="levert op" value={d.revenue} kwh={d.outKwh} max={max} color="#fbbf24" measured={d.measuredRevenue} />
              {d.measuredCost + d.measuredRevenue > 0 && (
                <div className="mt-1 text-[10.5px] text-slate-500">volle kleur = al gemeten, licht = nog gepland</div>
              )}
            </div>
          );
        })}
      </div>
      {saving > 0.05 && (
        <div className="mt-1.5 px-1 text-[11px] text-slate-500"
          title="Verschil met wat dezelfde dagen zouden kosten als Energymix niets stuurt (accu alleen zelfverbruik)">
          Over de hele planning scheelt sturen ≈ {eur(saving, 2)} t.o.v. niets doen.
        </div>
      )}
    </div>
  );
}

function Bar({ label, value, kwh, max, color, measured }: { label: string; value: number; kwh: number; max: number; color: string; measured: number }) {
  const w = (value / max) * 100;
  const m = Math.min(value, measured) / max * 100;
  return (
    <div className="mt-1.5 flex items-center gap-2 text-[12px]">
      <span className="w-16 shrink-0 text-slate-400">{label}</span>
      <div className="relative h-2.5 flex-1 overflow-hidden rounded-full bg-white/5">
        <div className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${w}%`, background: color, opacity: 0.35 }} />
        <div className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${m}%`, background: color, opacity: 0.9 }} />
      </div>
      <span className="w-14 shrink-0 text-right font-semibold tabular-nums text-slate-200">{eur(value, 2)}</span>
      <span className="w-14 shrink-0 text-right text-[11px] tabular-nums text-slate-500">{k1(kwh)} kWh</span>
    </div>
  );
}
