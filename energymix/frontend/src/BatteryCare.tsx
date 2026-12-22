import { useState } from "react";
import { batteryBoost } from "./api";
import { eur, relDay } from "./format";
import { Segmented } from "./ui";
import type { Status } from "./types";

type Amount = "1" | "5" | "10" | "full";
type When = "now" | "morning" | "12" | "24";

const AMOUNTS: { value: Amount; label: string }[] = [
  { value: "1", label: "1 kWh" },
  { value: "5", label: "5 kWh" },
  { value: "10", label: "10 kWh" },
  { value: "full", label: "tot 100%" },
];

/** Uren tot de eerstvolgende 07:00 (lokale tijd van de browser). */
function hoursToMorning(): number {
  const now = new Date();
  const t = new Date(now);
  t.setHours(7, 0, 0, 0);
  if (t <= now) t.setDate(t.getDate() + 1);
  return Math.max(0.5, (t.getTime() - now.getTime()) / 3600_000);
}

const shortDate = (iso: string, tz?: string) =>
  new Date(iso).toLocaleDateString("nl-NL", { day: "numeric", month: "short", timeZone: tz });

/** Accu gezond houden: bijladen-knop, onderhoudslading en bodem. */
export default function BatteryCare({ status, onStatus }: { status: Status; onStatus: (s: Status) => void }) {
  const [amount, setAmount] = useState<Amount>("5");
  const [when, setWhen] = useState<When>("morning");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tz = status.timezone;
  const s = status.plan?.summary;
  const boost = status.state?.boost ?? null;
  const forced = s?.forced ?? [];
  const planned = forced.find((f) => f.kind === "boost");
  const maint = s?.maintenance;
  const maintPlan = forced.find((f) => f.kind === "maintenance");
  const floor = s?.floor_pct;
  const victronMin = status.state?.min_soc;

  const run = async (body: Parameters<typeof batteryBoost>[0]) => {
    setBusy(true);
    setError(null);
    try {
      onStatus(await batteryBoost(body));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };
  const start = () =>
    run({
      kwh: amount === "full" ? null : Number(amount),
      hours: when === "now" ? 12 : when === "morning" ? hoursToMorning() : Number(when),
      now: when === "now",
    });

  const since = maint?.days_since;
  const every = maint?.every_days ?? 0;
  const pct = since != null && every > 0 ? Math.min(100, (since / every) * 100) : 0;

  return (
    <div className="space-y-4">
      {/* 1. Bijladen */}
      <div className="space-y-2">
        <div className="flex items-baseline justify-between">
          <span className="text-sm text-slate-200">Accu bijladen</span>
          <span className="text-[11px] text-slate-500">eenmalig, daarna weer het normale plan</span>
        </div>
        {boost ? (
          <div className="rounded-lg bg-sky-400/10 px-3 py-2 text-xs text-slate-300 ring-1 ring-sky-400/30">
            <div className="flex items-center justify-between gap-2">
              <span>
                ⚡ <b>{boost.goal_soc >= 100 ? "tot 100%" : `${boost.kwh.toLocaleString("nl-NL")} kWh`}</b>{" "}
                {boost.now ? "nu meteen" : `vóór ${relDay(boost.deadline, tz)}`} (naar {Math.round(boost.goal_soc)}%)
              </span>
              <button type="button" disabled={busy} onClick={() => run({ cancel: true })}
                className="rounded-md px-2 py-0.5 text-slate-400 hover:bg-white/5 hover:text-slate-200">
                annuleer
              </button>
            </div>
            {planned && planned.kwh > 0.05 ? (
              <div className="mt-1 text-slate-400">
                Gepland: {planned.kwh.toLocaleString("nl-NL", { maximumFractionDigits: 1 })} kWh van het net
                {planned.from && <> vanaf {relDay(planned.from, tz)}</>}
                {planned.reached_at && <>, klaar om {relDay(planned.reached_at, tz)}</>}
                {planned.avg_price != null && <> à gemiddeld {eur(planned.avg_price, 2)}</>}
              </div>
            ) : (
              <div className="mt-1 text-slate-400">Nog niets nodig: de accu haalt dit niveau al met het gewone plan.</div>
            )}
          </div>
        ) : (
          <>
            <Segmented value={amount} onChange={setAmount} options={AMOUNTS} />
            <div className="flex items-center gap-2">
              <div className="flex-1">
                <Segmented
                  value={when}
                  onChange={setWhen}
                  options={[
                    { value: "now", label: "Nu" },
                    { value: "morning", label: "vóór 07:00" },
                    { value: "12", label: "binnen 12 u" },
                    { value: "24", label: "binnen 24 u" },
                  ]}
                />
              </div>
              <button type="button" disabled={busy} onClick={start}
                className="rounded-lg bg-sky-400 px-3 py-1.5 text-xs font-semibold text-slate-900 hover:bg-sky-300 disabled:opacity-50">
                Bijladen
              </button>
            </div>
            <p className="text-[11px] leading-snug text-slate-500">
              {when === "now"
                ? "Meteen op vol vermogen, wat de stroom nu ook kost."
                : "In de goedkoopste kwartieren tot dat moment."}
            </p>
          </>
        )}
        {error && <p className="text-[11px] text-red-300">{error}</p>}
      </div>

      {/* 2. Onderhoud */}
      {maint && (
        <div className="space-y-1.5 border-t border-white/5 pt-3">
          <div className="flex items-baseline justify-between">
            <span className="text-sm text-slate-200">Onderhoud: af en toe helemaal vol</span>
            <span className="text-[11px] text-slate-500">{maint.enabled ? `elke ${every} dagen` : "uit"}</span>
          </div>
          {maint.enabled && (
            <>
              <div className="h-2 overflow-hidden rounded-full bg-white/5">
                <div className={`h-full rounded-full ${maint.due ? "bg-amber-400" : "bg-emerald-400/70"}`} style={{ width: `${pct}%` }} />
              </div>
              <p className="text-[11px] leading-snug text-slate-400">
                {maint.last_full ? <>Laatst vol: <b className="text-slate-200">{shortDate(maint.last_full, tz)}</b> ({since != null ? `${Math.round(since)} dagen geleden` : "?"})</> : "Nog niet vol gezien"}
                {maintPlan && maintPlan.kwh > 0.05 && maintPlan.reached_at
                  ? <> · <span className="text-amber-300">gepland: vol om {relDay(maintPlan.reached_at, tz)}</span>{maintPlan.avg_price != null && <> à gemiddeld {eur(maintPlan.avg_price, 2)}</>}</>
                  : maint.due_at && !maint.due ? <> · volgende uiterlijk {shortDate(maint.due_at, tz)}</> : null}
              </p>
              {s?.maintenance_note && <p className="text-[11px] text-slate-500">{s.maintenance_note}</p>}
            </>
          )}
          <p className="text-[11px] leading-snug text-slate-500">
            LiFePO4-cellen balanceren alleen bovenin. Was hij zo lang niet vol, dan laadt hij één keer tot 100%
            {maint?.max_price != null ? <> zodra dat gemiddeld onder {eur(maint.max_price, 2)} kan; lukt dat niet
            {maint.force_at ? <> vóór {shortDate(maint.force_at, tz)}</> : null}, dan in de goedkoopste uren</> : " in de goedkoopste uren"}.
            Daarna houdt hij hem een uur vol.
          </p>
        </div>
      )}

      {/* 3. Bodem */}
      {floor != null && (
        <div className="space-y-1 border-t border-white/5 pt-3">
          <div className="flex items-baseline justify-between">
            <span className="text-sm text-slate-200">Bodem</span>
            <span className="text-[11px] text-slate-500">
              nooit onder {Math.round(floor)}%{victronMin != null && Math.round(victronMin) !== Math.round(floor) ? ` (Victron staat nog op ${Math.round(victronMin)}%)` : ""}
            </span>
          </div>
          <p className="text-[11px] leading-snug text-slate-500">
            De add-on zet het ESS-minimum van de Victron hierop. Dan blijft er noodstroom over bij een storing en komt er
            geen low-battery alarm. Aanpassen onder Instellingen › Accu.
          </p>
        </div>
      )}
    </div>
  );
}
