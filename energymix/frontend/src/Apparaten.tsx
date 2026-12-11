import { useCallback, useEffect, useState } from "react";
import { getAppliances, labelAppliance } from "./api";
import type { ApplianceItem, Appliances, Guess, Metered, UnknownPattern } from "./types";
import { Card } from "./ui";

const PHASE_COLORS = ["#38bdf8", "#a78bfa", "#f472b6"];

const kw = (w: number | null | undefined) =>
  w == null ? "–" : Math.abs(w) >= 1000 ? `${(w / 1000).toFixed(1).replace(".", ",")} kW` : `${Math.round(w)} W`;

function dur(s: number | null | undefined): string {
  if (s == null || s <= 0) return "";
  const m = Math.round(s / 60);
  if (m < 1) return `${Math.round(s)} s`;
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)}u${String(m % 60).padStart(2, "0")}`;
}

const num = (v: number, d = 1) => v.toFixed(d).replace(".", ",");

function clock(t: number, tz: string) {
  return new Date(t * 1000).toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit", timeZone: tz });
}

function whenLast(t: number | null, tz: string): string {
  if (!t) return "";
  const d = new Date(t * 1000);
  const now = new Date();
  const fmt = (x: Date) => x.toLocaleDateString("nl-NL", { timeZone: tz });
  const yest = new Date(now.getTime() - 86400_000);
  const day = fmt(d) === fmt(now) ? "vandaag" : fmt(d) === fmt(yest) ? "gisteren" : d.toLocaleDateString("nl-NL", { day: "numeric", month: "short", timeZone: tz });
  return `${day} ${clock(t, tz)}`;
}

const hoursText = (h: [number, number] | null) => (h ? `meestal ${String(h[0]).padStart(2, "0")}:00–${String(h[1]).padStart(2, "0")}:00` : "");

function phaseNote(m: Metered): string {
  const mates = m.same_as.length ? ` · zelfde fase als ${m.same_as.slice(0, 3).join(", ")}${m.same_as.length > 3 ? " …" : ""}` : "";
  if (m.phase) {
    const how = m.phase_how === "spanning" ? " · fase uit spanning" : m.phase_how?.startsWith("samen met") ? ` · fase via ${m.phase_how.slice(10)}` : "";
    return how + (m.phase_how?.startsWith("samen met") ? "" : mates);
  }
  return ` · fase nog onbekend${m.phase_n ? ` (${m.phase_n}× gemeten)` : ""}${mates}`;
}

function PhaseChip({ phases }: { phases: number[] }) {
  if (!phases.length) return null;
  const label = phases.length === 3 ? "L1–3" : phases.map((p) => `L${p}`).join("+");
  return (
    <span className="rounded-md px-1.5 py-0.5 text-[11px] font-medium" style={{ background: `${PHASE_COLORS[phases[0] - 1]}22`, color: PHASE_COLORS[phases[0] - 1] }}>
      {label}
    </span>
  );
}

/** Vorm van een gebeurtenis: inschakelpiek, vlak stuk, uit. */
function Shape({ watts, peak, color = "#facc15" }: { watts: number; peak: number; color?: string }) {
  const top = 6;
  const max = Math.max(watts, peak);
  const y = (w: number) => 40 - (w / max) * (40 - top);
  const spike = peak > watts * 1.25;
  const pts = spike
    ? `0,40 14,40 14,${y(peak)} 20,${y(watts)} 110,${y(watts)} 110,40 124,40`
    : `0,40 14,40 14,${y(watts)} 110,${y(watts)} 110,40 124,40`;
  return (
    <svg width="124" height="44" className="shrink-0">
      <polyline fill={`${color}18`} stroke={color} strokeWidth="2" strokeLinejoin="round" points={pts} />
    </svg>
  );
}

export default function Apparaten({ tz }: { tz: string }) {
  const [data, setData] = useState<Appliances | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(() => {
    getAppliances().then((d) => { setData(d); setErr(null); }).catch((e) => setErr(String(e)));
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(() => !document.hidden && load(), 5000);
    return () => clearInterval(t);
  }, [load]);

  const act = async (body: Record<string, unknown>) => {
    try {
      setData(await labelAppliance(body));
    } catch (e) {
      setErr(String(e));
    }
  };

  if (!data) return <Card>{err ?? "laden…"}</Card>;

  const big = data.metered.filter((m) => m.kwh_day >= 0.02 || (m.now_w ?? 0) >= 2);
  const small = data.metered.filter((m) => !big.includes(m));
  const known = data.appliances.reduce((s, a) => s + (a.kwh_day || 0), 0) + data.metered.reduce((s, m) => s + m.kwh_day, 0);
  const base = data.baseline.kwh_day ?? 0;
  const other = data.house_kwh_day != null ? Math.max(0, data.house_kwh_day - known - base) : null;
  // balkjes ten opzichte van de grootste regel
  const top = Math.max(0.01, base, other ?? 0, ...data.appliances.map((a) => a.kwh_day || 0), ...data.metered.map((m) => m.kwh_day));
  const share = (kwh: number) => Math.min(100, (kwh / top) * 100);
  const perMonth = (kwh: number) => (data.price != null ? `€${Math.round(kwh * 30 * data.price)}/mnd` : "");

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_340px]">
      <div className="grid content-start gap-4">
        {!data.victron_connected && (
          <div className="rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-2 text-sm text-amber-100">
            Geen verbinding met de Victron (MQTT). Apparaten herkennen werkt op het verbruik per fase van de GX; stel
            MQTT in onder Instellingen.
          </div>
        )}

        <Card title={<>Herkende apparaten <span className="text-slate-500">· gemiddeld per dag, afgelopen week · auto en accu niet meegeteld</span></>}>
          {data.appliances.length === 0 && data.metered.length === 0 && (
            <p className="py-2 text-sm text-slate-400">
              Nog niets benoemd. Hieronder bij <b className="text-amber-200">Wat was dit?</b> geef je een patroon een naam, of rechts bij
              <b className="text-slate-200"> Zojuist</b>: zet bijvoorbeeld de waterkoker aan en noem de stap die verschijnt.
            </p>
          )}
          <div className="divide-y divide-white/5">
            {big.map((m) => (
              <MeteredRow key={m.eid} m={m} pct={share(m.kwh_day)} money={perMonth(m.kwh_day)} onAct={act} />
            ))}
            {data.appliances.map((a) => (
              <ApplianceRow key={`${a.name}-${a.phase}`} a={a} tz={tz} pct={share(a.kwh_day)} money={perMonth(a.kwh_day)} onAct={act} />
            ))}
            {data.baseline.watts != null && (
              <Row icon="🌙" name="Sluipverbruik" sub={`wat 's nachts altijd aan staat · ${data.baseline.per_phase.map((w, i) => `L${i + 1} ${kw(w)}`).join(" · ")}`}
                phases={[1, 2, 3]} pct={share(base)} color="#94a3b8"
                value={`${kw(data.baseline.watts)} · ${num(base)} kWh`} money={perMonth(base)} />
            )}
            {other != null && (
              <Row icon="❔" name="Overig / nog niet herkend" sub="kleine dingen, regelende apparaten, wat nog geen naam heeft"
                phases={[]} pct={share(other)} color="#475569" value={`${num(other)} kWh`} money={perMonth(other)} />
            )}
          </div>
          {small.length > 0 && (
            <details className="mt-2 text-xs text-slate-500">
              <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">▸ en {small.length} meters met (bijna) geen verbruik</summary>
              <div className="mt-1 divide-y divide-white/5">
                {small.map((m) => <MeteredRow key={m.eid} m={m} pct={0} money="" onAct={act} />)}
              </div>
            </details>
          )}
          {data.house_kwh_day != null && (
            <p className="mt-3 text-xs text-slate-500">Huisverbruik zonder auto: gemiddeld {num(data.house_kwh_day)} kWh per dag{data.price != null ? `, gerekend met ${Math.round(data.price * 100)} ct/kWh (mediaan afgelopen week)` : ""}.</p>
          )}
        </Card>

        <Card title={<span className="text-amber-200">❓ Wat was dit?</span>} className="border-amber-300/20">
          {data.unknown.length === 0 && data.flicker.length > 0 ? null : data.unknown.length === 0 ? (
            <p className="text-sm text-slate-400">
              {data.events_total < 20
                ? `Nog aan het leren: ${data.events_total} keer iets aan en uit gezien. Na een dag of twee verschijnen hier de patronen die vaker terugkomen.`
                : "Alles wat vaker terugkomt heeft een naam. Nieuwe patronen verschijnen vanzelf."}
            </p>
          ) : (
            <div className="grid gap-3">
              {data.unknown.map((u) => (
                <UnknownCard key={`${u.key.phase}-${u.key.watts}-${u.key.dur_s}`} u={u} tz={tz} onAct={act} />
              ))}
              {data.unknown_total > data.unknown.length && (
                <p className="text-xs text-slate-500">en nog {data.unknown_total - data.unknown.length} kleinere patronen</p>
              )}
            </div>
          )}
          {data.flicker.length > 0 && (
            <div className="mt-4 grid gap-3">
              <div className="text-[13px] text-slate-300">
                Snel op en neer <span className="text-slate-500">· kort (minder dan een minuut), klein en heel vaak. Meestal iets dat bijregelt: pomp, ventilator, verwarming op thermostaat. Ook dat is iets, dus geef het gerust een naam.</span>
              </div>
              {data.flicker.map((u) => (
                <UnknownCard key={`f-${u.key.phase}-${u.key.watts}-${u.key.dur_s}`} u={u} tz={tz} onAct={act} />
              ))}
            </div>
          )}
        </Card>

        {data.ignored.length > 0 && (
          <details className="card">
            <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden text-[13px] text-slate-400">▸ Genegeerd ({data.ignored.length})</summary>
            <div className="mt-2 divide-y divide-white/5">
              {data.ignored.map((a) => (
                <div key={a.name + a.label_ids.join()} className="flex items-center gap-3 py-2 text-sm text-slate-400">
                  <span className="flex-1">{kw(a.watts)} {a.dur_s ? `· ${dur(a.dur_s)}` : ""} · {a.count}× gezien</span>
                  <button className="text-xs text-sky-300 hover:underline" onClick={() => act({ action: "delete", label_ids: a.label_ids })}>terugzetten</button>
                </div>
              ))}
            </div>
          </details>
        )}
      </div>

      <div className="grid content-start gap-4">
        <LiveCard data={data} tz={tz} onAct={act} />
        <details className="card text-sm text-slate-300">
          <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden text-[13px] text-slate-400">▸ Hoe herkent hij dit?</summary>
          <div className="mt-3 space-y-2 text-[13px] leading-relaxed text-slate-400">
            <p>De Victron meet het huisverbruik per fase (zonder accu). Elke keer dat dat in één keer verspringt naar een nieuw, rustig niveau is dat een <b className="text-slate-200">stap</b>, bijvoorbeeld +2,1 kW op L3.</p>
            <p>Een stap omhoog en later een even grote stap omlaag op dezelfde fase vormen samen één keer <b className="text-slate-200">aan en uit</b>: vermogen, duur, fase en tijdstip.</p>
            <p>Wat vaak terugkomt (zelfde fase, ±15% vermogen, vergelijkbare duur) wordt een <b className="text-slate-200">patroon</b>. Geef je het een naam, dan telt hij het voortaan als dat apparaat.</p>
            <p><b className="text-slate-200">Fase van een stekker:</b> elke minuut kijkt hij hoeveel de stekker veranderde en hoeveel elke fase. De juiste fase verandert steeds ongeveer even veel mee, de andere niet. Minuten waarin de auto op of neer ging, of iets veel groters schakelde, slaat hij over. Hij gebruikt daarvoor net + Multi's per fase, niet het "verbruik" van de Victron: dat wordt overdag met zon vaak op 0 afgekapt, waardoor kleine dingen onzichtbaar waren. Haast? Klik een stekker aan en gebruik "zoek fase nu"; bij kleine lampen tellen meerdere pogingen op. Stekkers die ook hun spanning melden gaan sneller: de spanning schommelt per fase anders, dus hij zoekt de fase die steeds hetzelfde doet. En stekkers die steeds op hetzelfde moment een nieuwe spanning melden, zitten samen op één fase.</p>
            <p><b className="text-slate-200">Zelf leren van stekkers:</b> verspringt een stroommeter in Home Assistant (slimme stekker, schakelaar met meting) op hetzelfde moment even veel als een stap op een fase, dan weet hij wat het was. Na 2 keer zet hij het apparaat met die naam in de lijst (📡). {data.plugs_learned ? `Tot nu toe ${data.plugs_learned} meter${data.plugs_learned === 1 ? "" : "s"} gekoppeld.` : ""}</p>
            <p>Gokken komen uit typische waarden (vermogen, duur, hoe vaak per dag) van gemeten huishoudens. Groen = waarschijnlijk.</p>
            <p>Stappen die samenvallen met een sprong van de Zappi zijn de auto en tellen niet mee. Onder ~30 W of heel geleidelijk regelende apparaten (warmtepomp, dimmers) ziet hij niet als apart apparaat: die vallen onder Overig.</p>
            <p>Meetsnelheid nu: {data.rate_hz.map((h, i) => `L${i + 1} ${h ? `${num(h)}×/s` : "–"}`).join(" · ")}. Totaal {data.events_total} keer aan/uit gezien.</p>
          </div>
        </details>
      </div>
    </div>
  );
}

function Row({ icon, name, sub, phases, pct, value, money, color = "#38bdf8", onClick }: {
  icon: string; name: string; sub: string; phases: number[]; pct: number; value: string; money?: string; color?: string; onClick?: () => void;
}) {
  return (
    <div className={`flex items-center gap-3 py-2.5 ${onClick ? "cursor-pointer" : ""}`} onClick={onClick}>
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-ink-800 text-base">{icon}</div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium text-slate-100">{name}</div>
        <div className="truncate text-xs text-slate-400">{sub}</div>
      </div>
      <PhaseChip phases={phases} />
      <div className="hidden w-24 sm:block">
        <div className="h-1.5 rounded-full bg-white/5">
          <div className="h-1.5 rounded-full" style={{ width: `${Math.max(pct, pct > 0 ? 2 : 0)}%`, background: color }} />
        </div>
      </div>
      <div className="w-28 text-right text-sm tabular-nums text-slate-200">
        {value}
        {money && <div className="text-[11px] text-slate-500">{money}</div>}
      </div>
    </div>
  );
}

const HOW: Record<string, string> = { minuten: "per minuut gemeten", stroom: "uit aan/uit-stappen", spanning: "uit spanning", test: "met zoek fase nu", hand: "zelf gekozen", stap: "uit stappen" };

function MeteredRow({ m, pct, money, onAct }: { m: Metered; pct: number; money: string; onAct: (b: Record<string, unknown>) => void }) {
  const [open, setOpen] = useState(false);
  const busy = m.probe?.busy;
  return (
    <div>
      <Row icon={m.icon} name={m.name}
        sub={`📡 eigen meter · nu ${kw(m.now_w)} · vandaag ${num(m.kwh_today, 2)} kWh${phaseNote(m)}${busy ? ` · 🔍 zoekt fase (${m.probe!.left} s)` : ""}`}
        phases={m.phase ? [m.phase] : []} pct={pct} color={m.phase ? PHASE_COLORS[m.phase - 1] : "#64748b"}
        value={`${num(m.kwh_day, m.kwh_day < 1 ? 2 : 1)} kWh`} money={money} onClick={() => setOpen(!open)} />
      {open && (
        <div className="mb-3 ml-11 space-y-2 text-xs text-slate-400">
          <div>
            <div className="mb-1">Hoeveel elke fase per minuut meeveranderde met deze stekker (juist ≈ 100%){m.phase_how ? ` · fase ${HOW[m.phase_how] ?? m.phase_how.replace("samen met", "via")}` : ""}</div>
            {[0, 1, 2].map((i) => {
              const b = m.corr ? m.corr[i] : null;
              const w = b == null ? 0 : Math.max(0, Math.min(1.2, b)) / 1.2 * 100;
              return (
                <div key={i} className="flex items-center gap-2">
                  <span className="w-5 font-medium" style={{ color: PHASE_COLORS[i] }}>L{i + 1}</span>
                  <div className="h-2 w-40 rounded bg-white/5"><div className="h-2 rounded" style={{ width: `${w}%`, background: PHASE_COLORS[i] }} /></div>
                  <span className="w-10 text-right">{b == null ? "–" : `${Math.round(b * 100)}%`}</span>
                </div>
              );
            })}
            <div className="mt-1">{m.corr ? `${m.phase_n}× gemeten · zekerheid ${Math.round(m.sure * 100)}%` : "nog geen minuten met verandering"}</div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button disabled={busy} className="rounded-md bg-sky-500/20 px-2 py-1 text-sky-200 hover:bg-sky-500/30 disabled:opacity-50"
              onClick={() => onAct({ action: "probe", eid: m.eid })}>🔍 Zoek fase nu</button>
            <span>{busy ? `Zet ${m.name.toLowerCase()} nu steeds ±20 s aan en ±20 s uit (niet sneller: de stekker meldt maar om de 10 s). Nog ${m.probe!.left} s.`
              : m.probe ? (m.probe.phase ? `Gevonden: L${m.probe.phase} ✓` : `Nog niet: ${m.probe.why}${m.probe.sure != null ? ` (zekerheid ${Math.round((m.probe.sure ?? 0) * 100)}%, ${m.probe.n}× gemeten)` : ""}. Druk nog een keer, het telt op.`)
              : "Druk, en zet het apparaat 3 minuten lang steeds ±20 s aan en ±20 s uit. Hij kijkt per seconde mee."}</span>
          </div>
        </div>
      )}
    </div>
  );
}

function ApplianceRow({ a, tz, pct, money, onAct }: { a: ApplianceItem; tz: string; pct: number; money: string; onAct: (b: Record<string, unknown>) => void }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(a.name);
  const sub = a.count
    ? [`~${kw(a.watts)}`, a.per_day >= 1 ? `${num(a.per_day)}× per dag` : `${a.count}× gezien`, a.dur_s ? `±${dur(a.dur_s)}` : "", hoursText(a.hours)].filter(Boolean).join(" · ")
    : "deze week niet gezien";
  const learned = a.source ? "📡 zelf geleerd van stekker · " : "";
  const phases = a.phase ? [a.phase] : a.phases;
  return (
    <div>
      <Row icon={a.icon} name={a.name} sub={learned + sub} phases={phases} pct={pct} color={PHASE_COLORS[(a.phases[0] ?? 1) - 1]} value={`${num(a.kwh_day, a.kwh_day < 1 ? 2 : 1)} kWh`} money={money} onClick={() => setOpen(!open)} />
      {a.phase_conflict && (
        <div className="-mt-1 mb-2 ml-11 text-xs text-amber-300">
          ⚠ Deze naam staat ook op een andere fase. Een apparaat zit op één fase, dus één van de twee klopt niet: klik en haal de verkeerde weg.
        </div>
      )}
      {open && (
        <div className="mb-2 ml-11 flex flex-wrap items-center gap-2 text-xs text-slate-400">
          {a.last && <span>laatst {whenLast(a.last, tz)} ·</span>}
          <input value={name} onChange={(e) => setName(e.target.value)} className="w-40 rounded-md border border-white/10 bg-ink-800 px-2 py-1 text-slate-100" />
          <button className="rounded-md bg-white/10 px-2 py-1 text-slate-100 hover:bg-white/15" onClick={() => onAct({ action: "rename", label_ids: a.label_ids, name })}>Hernoemen</button>
          <button className="rounded-md px-2 py-1 text-red-300 hover:bg-red-500/10" onClick={() => onAct({ action: "delete", label_ids: a.label_ids })}>Naam weghalen</button>
        </div>
      )}
    </div>
  );
}

function NameForm({ onSave, onIgnore, guesses = [] }: { onSave: (name: string) => void; onIgnore?: () => void; guesses?: Guess[] }) {
  const [name, setName] = useState("");
  return (
    <div className="space-y-2">
      {guesses.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {guesses.map((g) => (
            <button key={g.name} onClick={() => onSave(g.name)} title="klik om deze naam te geven"
              className={`rounded-full border px-2.5 py-1 text-xs hover:border-amber-300/50 hover:bg-amber-300/10 ${
                g.sure === "waarschijnlijk" ? "border-emerald-400/50 bg-emerald-400/10 text-emerald-100" : "border-white/10 text-slate-200"}`}>
              {g.icon} {g.name}{g.sure ? <span className="ml-1 text-[10px] text-slate-400">{g.sure}</span> : "?"}
            </button>
          ))}
        </div>
      )}
      <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) onSave(name.trim()); }}>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="eigen naam…"
          className="w-44 rounded-lg border border-white/10 bg-ink-800 px-2.5 py-1.5 text-sm text-slate-100 placeholder:text-slate-500" />
        <button type="submit" disabled={!name.trim()} className="rounded-lg bg-emerald-400 px-3 py-1.5 text-xs font-semibold text-ink-950 disabled:opacity-40">Opslaan</button>
        {onIgnore && <button type="button" onClick={onIgnore} className="text-xs text-slate-500 hover:text-slate-300">negeren</button>}
      </form>
    </div>
  );
}

function UnknownCard({ u, tz, onAct }: { u: UnknownPattern; tz: string; onAct: (b: Record<string, unknown>) => void }) {
  const color = PHASE_COLORS[u.phase - 1];
  return (
    <div className="rounded-xl border border-dashed border-amber-300/30 bg-amber-300/[0.03] p-3">
      <div className="mb-2 flex items-center gap-3">
        <Shape watts={u.watts} peak={u.peak} color={color} />
        <div className="min-w-0">
          <div className="text-sm font-semibold text-slate-100">
            ~{kw(u.watts)} op L{u.phase}, ±{dur(u.dur_s)} aan
            {u.peak > u.watts * 1.25 && <span className="font-normal text-slate-400"> (piek {kw(u.peak)} bij aanzetten)</span>}
          </div>
          <div className="text-xs text-slate-400">
            {[u.per_day >= 1 ? `${num(u.per_day)}× per dag` : `${u.count}× gezien`, hoursText(u.hours), `laatst ${whenLast(u.last, tz)}`, `${num(u.kwh_day, 2)} kWh/dag`].filter(Boolean).join(" · ")}
          </div>
        </div>
      </div>
      <NameForm guesses={u.guesses}
        onSave={(name) => onAct({ action: "add", name, ...u.key })}
        onIgnore={() => onAct({ action: "add", ignore: true, ...u.key })} />
    </div>
  );
}

function LiveCard({ data, tz, onAct }: { data: Appliances; tz: string; onAct: (b: Record<string, unknown>) => void }) {
  const [naming, setNaming] = useState<number | null>(null);
  const max = Math.max(500, ...data.live_w.map((w) => w ?? 0));
  return (
    <Card title="Nu per fase">
      <div className="space-y-2">
        {data.live_w.map((w, i) => (
          <div key={i} className="flex items-center gap-2 text-sm">
            <span className="w-6 text-xs font-medium" style={{ color: PHASE_COLORS[i] }}>L{i + 1}</span>
            <div className="h-2 flex-1 rounded-full bg-white/5">
              <div className="h-2 rounded-full transition-all" style={{ width: `${((w ?? 0) / max) * 100}%`, background: PHASE_COLORS[i] }} />
            </div>
            <span className="w-16 text-right tabular-nums text-slate-200">{kw(w)}</span>
          </div>
        ))}
      </div>
      <div className="mt-4 mb-1 text-[13px] text-slate-400">Zojuist</div>
      {data.recent.length === 0 && <p className="text-xs text-slate-500">Nog geen stappen gezien. Zet iets aan en kijk hier (na ~1,5 minuut).</p>}
      <div className="divide-y divide-white/5">
        {data.recent.slice(0, 10).map((r) => (
          <div key={`${r.t}-${r.phase}`} className="py-1.5 text-xs">
            <div className="flex items-center gap-2">
              <span className="w-10 tabular-nums text-slate-500">{clock(r.t, tz)}</span>
              <span className="w-5 font-medium" style={{ color: PHASE_COLORS[r.phase - 1] }}>L{r.phase}</span>
              <span className={`w-16 tabular-nums ${r.delta > 0 ? "text-slate-100" : "text-slate-400"}`}>{r.delta > 0 ? "+" : "−"}{kw(Math.abs(r.delta))}</span>
              <span className="flex-1 truncate text-slate-300">{r.car ? "🚗 auto" : r.source ? `📡 ${r.name}` : r.name ?? ""}</span>
              {!r.car && !r.name && r.delta > 0 && (
                <button className="text-amber-200 hover:underline" onClick={() => setNaming(naming === r.t ? null : r.t)}>wat was dit?</button>
              )}
            </div>
            {naming === r.t && (
              <div className="mt-2 pl-12">
                <NameForm onSave={(name) => { setNaming(null); onAct({ action: "add", name, phase: r.phase, watts: r.delta, dur_s: 0 }); }} />
              </div>
            )}
          </div>
        ))}
      </div>
    </Card>
  );
}
