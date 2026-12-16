import type { Exact as ExactT, ExactBlock, Plan } from "./types";
import { BATT_COLOR } from "./Timeline";
import { Card } from "./ui";
import { eur, relDay, time } from "./format";

const LABEL: Record<string, string> = { charge: "Laden", hold: "Bewaren", export: "Terug" };
const kwh = (v: number) => `${v.toFixed(1).replace(".", ",")} kWh`;

/** Twee balken onder elkaar: de planning zoals hij nu is, en wat de exacte berekening zou doen. */
export default function Exact({ plan, tz }: { plan: Plan; tz: string }) {
  const x = plan.summary.exact;
  if (!x || !x.ok || !plan.slots.length) return null;
  const t0 = new Date(plan.slots[0].start).getTime();
  const t1 = new Date(plan.slots[plan.slots.length - 1].end).getTime();
  const gain = x.gain_eur ?? 0;
  const better = gain > 0.05;
  const ticks: number[] = [];
  const first = new Date(t0);
  first.setMinutes(0, 0, 0);
  for (let t = first.getTime() + 3600_000; t < t1; t += 3600_000) {
    const h = Number(new Date(t).toLocaleTimeString("nl-NL", { hour: "2-digit", hour12: false, timeZone: tz }).slice(0, 2));
    if (h % 6 === 0) ticks.push(t);
  }
  const pos = (t: number) => `${((t - t0) / (t1 - t0)) * 100}%`;

  return (
    <Card
      title="Exacte berekening"
      right={
        <span className={`text-[11px] ${x.adopted ? "text-emerald-300" : "text-slate-500"}`}>
          {x.adopted ? "in gebruik" : x.kept_reason === "cheap_fill" ? "vulregel gaat voor" : x.kept_reason === "forced" ? "bijladen/onderhoud gaat voor" : "rekent mee, stuurt niet"}
        </span>
      }
    >
      <div className="mb-3 flex items-baseline gap-3">
        <span className={`text-2xl font-semibold tabular-nums ${better ? "text-amber-300" : "text-slate-300"}`}>
          {better ? `${eur(gain, 2)} goedkoper` : "geen verschil"}
        </span>
        <span className="text-xs text-slate-500">
          {better
            ? x.adopted
              ? "dan stap voor stap; deze planning wordt nu gebruikt"
              : "dan de planning hierboven, met dezelfde accu en regels"
            : "de planning hierboven is al (bijna) de beste"}
        </span>
      </div>

      <div className="relative">
        <Lane label={x.adopted ? "stap voor stap" : "nu"} blocks={x.plan_blocks ?? []} pos={pos} t0={t0} t1={t1} tz={tz} dim={x.adopted} />
        <Lane label="exact" blocks={x.exact_blocks ?? []} pos={pos} t0={t0} t1={t1} tz={tz} dim={!x.adopted && !better} />
        <div className="relative ml-24 h-4 text-[10px] text-slate-500">
          {ticks.map((t) => (
            <span key={t} className="absolute -translate-x-1/2" style={{ left: pos(t) }}>
              {time(new Date(t).toISOString(), tz)}
            </span>
          ))}
        </div>
      </div>

      {x.export_kwh && x.charge_kwh && (
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-400">
          <Delta label="terugleveren" a={x.export_kwh.plan} b={x.export_kwh.exact} color={BATT_COLOR.export} />
          <Delta label="van het net laden" a={x.charge_kwh.plan} b={x.charge_kwh.exact} color={BATT_COLOR.charge} />
        </div>
      )}
      {x.reserves && x.reserves.length > 1 && (
        <div className="mt-3">
          <div className="mb-1 text-[11px] text-slate-500">
            Reserve (terugleveren tot): wat de exacte planning oplevert t.o.v. de planning hierboven
          </div>
          <div className="flex flex-wrap gap-1.5">
            {x.reserves.map((r) => {
              const chosen = r.pct === x.reserve_pct;
              const best = r.pct === x.reserve_best_pct;
              return (
                <span key={r.pct}
                  className={`rounded-md px-2 py-1 text-[11px] tabular-nums ${chosen ? "bg-amber-400/20 text-amber-200 ring-1 ring-amber-400/50" : "bg-white/[0.04] text-slate-400"}`}
                  title={best && !chosen ? "zou gekozen worden met reserve automatisch" : undefined}>
                  {Math.round(r.pct)}%{r.pct === x.reserve_user_pct ? " (ingesteld)" : ""} · {eur(r.gain_eur, 2)}{best && !chosen ? " ★" : ""}
                </span>
              );
            })}
          </div>
        </div>
      )}
      {!x.adopted && better && (
        <p className="mt-2 text-[11px] text-slate-500">
          Wil je dat hij deze gebruikt? Zet onder Instellingen › Strategie "Planning" op exact. Hij neemt hem dan alleen over
          als hij na narekenen echt goedkoper is.
        </p>
      )}
    </Card>
  );
}

function Lane({ label, blocks, pos, t0, t1, tz, dim }: {
  label: string; blocks: ExactBlock[]; pos: (t: number) => string; t0: number; t1: number; tz: string; dim?: boolean;
}) {
  return (
    <div className="mb-1.5 flex items-center gap-2">
      <span className="w-22 shrink-0 text-right text-[11px] text-slate-400">{label}</span>
      <div className={`relative h-6 flex-1 rounded-md bg-white/[0.04] ${dim ? "opacity-50" : ""}`}>
        {blocks.map((b) => {
          const s = Math.max(t0, new Date(b.start).getTime());
          const e = Math.min(t1, new Date(b.end).getTime());
          if (e <= s) return null;
          const wide = (e - s) / (t1 - t0) > 0.07;
          return (
            <div
              key={b.kind + b.start}
              title={`${LABEL[b.kind]} ${relDay(b.start, tz)}–${time(b.end, tz)} · ${kwh(b.kwh)}${b.avg_price != null ? ` à ${eur(b.avg_price)}` : ""}`}
              className="absolute top-0 flex h-6 items-center overflow-hidden rounded-[5px] px-1 text-[10px] font-medium text-slate-900"
              style={{ left: pos(s), width: `calc(${pos(e)} - ${pos(s)})`, background: BATT_COLOR[b.kind] }}
            >
              {wide && (b.kind === "export" && b.avg_price != null ? `Terug ${eur(b.avg_price, 2)}` : LABEL[b.kind])}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Delta({ label, a, b, color }: { label: string; a: number; b: number; color: string }) {
  const same = Math.abs(a - b) < 0.1;
  return (
    <span className="flex items-center gap-1.5">
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: color }} />
      {label} {kwh(a)}
      {!same && <> → <b className="text-slate-200">{kwh(b)}</b></>}
    </span>
  );
}

export type { ExactT };
