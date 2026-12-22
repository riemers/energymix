export type Reasons = Partial<Record<"pv" | "ess" | "dvcc" | "zappi" | "feed_in" | "setpoint", string>>;

export interface SlotPlan {
  start: string;
  end: string;
  price: number;
  sell_price: number;
  level: string | null;
  pv_on: boolean | null;
  ess_state: number | null;
  dvcc_current: number | null;
  setpoint_w: number | null;
  zappi_mode: string | null;
  feed_in_disabled: number | null;
  soc: number | null;
  pv_kwh: number;
  house_kwh: number;
  car_kwh: number;
  grid_charge_kwh: number;
  export_kwh: number;
  import_kwh: number;
  car_range_km: number | null;
  reasons: Reasons;
}

export interface CarSession {
  mode: "Fast" | "Eco";
  kinds: string[];
  start: string;
  end: string;
  kwh: number;
  cost: number;
  avg_price: number | null;
  range_start_km: number | null;
  range_end_km: number | null;
  reason: string;
}

export interface BatterySession {
  kind: "charge" | "hold" | "export";
  start: string;
  end: string;
  kwh: number;
  soc_end: number | null;
  reason: string;
  /** Laadblok: waar de geladen stroom heen gaat (eigen verbruik, terugleveren, na de bekende prijzen) */
  use?: ChargeUse;
  /** Bewaarblok: prijs nu tegen wat dezelfde kWh later in de accu waard zijn */
  hold?: HoldUse;
  /** Na de volgende prijsupdate (±13:00): kan nog veranderen */
  provisional?: boolean;
}

export interface ChargeUse {
  start: string;
  own_kwh: number;
  own_avg_price: number | null;
  own_at: string | null;
  export_kwh: number;
  export_avg_price: number | null;
  export_at: string | null;
  end_kwh: number;
  end_value: number;
  end_why: string;
  cost_eur: number;
  gain_eur: number;
  why: string;
}

export interface HoldUse {
  start: string;
  grid_kwh: number;
  grid_avg_price: number;
  grid_cost_eur: number;
  own_kwh: number;
  own_avg_price: number | null;
  own_at: string | null;
  export_kwh: number;
  export_avg_price: number | null;
  export_at: string | null;
  end_kwh: number;
  end_value: number;
  end_why: string;
  later_avg_price: number | null;
  paid_price: number | null;
  gain_eur: number;
  why: string;
}

export interface CarPlan {
  name: string | null;
  range_km: number | null;
  need_min_kwh: number;
  need_full_kwh: number;
  planned_kwh: number;
  deadline: string | null;
  full_at: string | null;
  max_range_km: number | null;
  kwh_per_km: number;
  need_km: number;
  need_minutes: number;
  eco_km: number;
  eco_reason: string;
  boost: boolean;
  off: boolean;
  max_source: string;
  charge_limit: number | null;
  speed_kmh: number | null;
  speed_source: string;
  time_source: string;
  window_mode: string;
  window_options: { kind: "night" | "day"; start: string; end: string; avg_price: number }[];
}

export interface Season {
  detected: "day" | "night" | "neutral" | "unknown";
  effective: "day" | "night" | "neutral" | "unknown";
  mode: "auto" | "day" | "night";
  day_avg: number | null;
  night_avg: number | null;
}

export interface PassthroughSlot {
  start: string;
  end: string;
  price: number;
  kwh: number;
  gain_eur: number;
  kind: "hold" | "full";
}

export interface Passthrough {
  value_eur: number;
  kwh: number;
  later_eur_kwh?: number;
  slots: PassthroughSlot[];
}

export interface ExactBlock {
  kind: "charge" | "hold" | "export";
  start: string;
  end: string;
  kwh: number;
  avg_price: number | null;
}

export interface Exact {
  ok: boolean;
  solve_ms: number;
  plan_eur?: number;
  exact_eur?: number;
  gain_eur?: number;
  adopted?: boolean;
  mode?: string;
  kept_reason?: string;
  reserve_pct?: number;
  reserve_user_pct?: number;
  reserve_best_pct?: number;
  reserves?: { pct: number; gain_eur: number }[];
  plan_blocks?: ExactBlock[];
  exact_blocks?: ExactBlock[];
  export_kwh?: { plan: number; exact: number };
  charge_kwh?: { plan: number; exact: number };
}

export interface ForcedCharge {
  kind: "boost" | "maintenance";
  goal_pct: number;
  kwh: number;
  why: string;
  reached_at: string | null;
  avg_price: number | null;
  from: string | null;
}

export interface Maintenance {
  enabled: boolean;
  every_days: number;
  last_full: string | null;
  days_since: number | null;
  due_at?: string;
  due?: boolean;
  force_at?: string;
  forced?: boolean;
  max_price?: number;
}

export interface BatteryBoost {
  kwh: number;
  goal_soc: number;
  soc_start: number;
  deadline: string;
  created: string;
  now: boolean;
}

export interface Summary {
  forced?: ForcedCharge[];
  maintenance?: Maintenance;
  maintenance_note?: string;
  floor_pct?: number;
  cost_eur?: number;
  baseline_cost_eur?: number;
  saving_eur?: number;
  grid_charge_kwh?: number;
  export_kwh?: number;
  soc_end?: number;
  soc_min?: number;
  soc_min_at?: string;
  target_reached_at?: string | null;
  hold_slots?: number;
  empty_at?: string | null;
  empty_why?: string;
  house_kwh_24h?: number;
  pv_kwh_24h?: number;
  hold_value_eur?: number;
  hold_windows?: { start: string; end: string }[];
  passthrough?: Passthrough;
  exact?: Exact | null;
  provisional_from?: string | null;
  end_value_eur_kwh?: number;
  end_value_why?: string;
  runway?: { expected?: string | null; early?: string | null; late?: string | null; basis_until?: string };
}

export interface Plan {
  created_at: string;
  car: CarPlan;
  active_car: string | null;
  charge_window: [string, string] | null;
  season: Season;
  summary: Summary;
  notes: string[];
  car_sessions: CarSession[];
  battery_sessions: BatterySession[];
  slots: SlotPlan[];
}

export interface LiveCar {
  name: string;
  range_km: number | null;
  max_range_km: number;
  configured_max_km: number;
  learned_max_km: number | null;
  learned_speed_kmh: number | null;
  soc: number | null;
  charge_limit: number | null;
  time_to_full_min: number | null;
  charge_rate_kmh: number | null;
  connected: boolean;
  home: boolean;
  entities: Record<string, string>;
}

export interface Live {
  ts: string;
  state_at?: string | null;
  soc: number | null;
  pv_w: number | null;
  grid_w: number | null;
  battery_w: number | null;
  house_w: number | null;
  zappi_w: number | null;
  zappi_mode: string;
  zappi_status: string;
  zappi_plug: string;
  cars: LiveCar[];
  price: number | null;
  phase_a: (number | null)[];
  phase_max_a: number;
  victron_phases: number[];
  sources: Record<string, string>;
  victron_connected: boolean;
  victron_ess?: number | null;
  victron_overrides?: { ts: number; component: string; found: number; desired: number | string }[];
  zappi_stuck?: { since: number; desired: string; shown: string; count: number } | null;
  battery?: {
    capacity_kwh: number;
    capacity_source: "gemeten" | "ingesteld";
    configured_kwh: number;
    measured_kwh: number | null;
    measured_runs: number;
    stored_kwh: number | null;
    usable_kwh: number | null;
    floor_pct: number;
  };
  regulator: {
    current_a: number | null;
    target_a: number | null;
    headroom_w: number | null;
    car_throttled: boolean;
    phase_free_a: number[];
    basis: string;
    reason: string;
  };
}

export interface Action {
  component: string;
  desired: string | number;
  actual: string | number | null;
  reason: string;
  live: boolean;
  executed: boolean;
  error: string | null;
}

export interface HelperInfo {
  key: string;
  entity_id: string;
  label: string;
  exists: boolean;
  value: boolean | number | string | null;
  min: number | null;
  max: number | null;
  step: number | null;
}

export interface Status {
  shadow: boolean;
  master: boolean;
  control: Record<string, boolean>;
  timezone: string;
  cheap_price: number;
  force_fast_price: number;
  battery_capacity_kwh: number;
  battery_capacity_kwh_set?: number;
  battery_capacity_mode?: string;
  battery_target_soc: number;
  battery_reserve_soc: number;
  ha_connected: boolean;
  errors: string[];
  story: string[];
  helpers: HelperInfo[];
  plan: Plan | null;
  actions: Action[];
  live: Live;
  today: Today;
  state: { vannacht: boolean; soc: number | null; min_soc: number | null; boost: BatteryBoost | null } | null;
}

export interface Today {
  house: number;
  pv: number;
  car: number;
  battery_in: number;
  battery_out: number;
  battery_net: number;
  grid_in: number;
  grid_out: number;
  /** Wat de afname vandaag tot nu toe kostte en de teruglevering opleverde (€) */
  grid_in_eur?: number;
  grid_out_eur?: number;
  samples: number;
}

export interface Decision {
  id: number;
  ts: string;
  component: string;
  value: string;
  previous: string;
  reason: string;
  executed: number;
}

export interface StatsDay {
  date: string;
  soc_min: number | null;
  soc_max: number | null;
  charged_kwh: number;
  discharged_kwh: number;
}

export interface Stats {
  days: StatsDay[];
  lowest_soc: number | null;
  median_daily_min_soc: number | null;
  learned_charge_w: number | null;
  charge_w_used: number;
  charge_w_source: string;
  to_target_kwh?: number;
  to_target_hours?: number | null;
  samples: number;
  efficiency: {
    days: EfficiencyDay[];
    overall: number | null;
    checked?: EfficiencyCheck[];
    cycles?: { list: EfficiencyCycle[]; count: number; overall: number | null };
    power_curve?: { bins: PowerBin[]; standby_w: number | null; standby_samples: number };
  };
  house_profile?: {
    hours_measured?: number; samples?: number; skipped_no_value?: number; skipped_car?: number;
    avg_w?: number | null; default_w: number;
  };
  capacity?: { kwh: number | null; runs: number; charge_kwh?: number | null; discharge_kwh?: number | null };
  roundtrip_setting: number;
  victron_spec?: VictronSpec;
}

export interface VictronSpec {
  model: string;
  units: number;
  max_eff: number;
  zero_load_w: number;
  standby_w: number;
  curve: { kw: number; efficiency: number }[];
}

export interface EfficiencyCycle {
  start: string;
  end: string;
  soc: number;
  soc_min: number;
  soc_max: number;
  efficiency: number;
  in_kwh: number;
  out_kwh: number;
  source: string;
}

export interface PowerBin {
  kw: number;
  charge: number | null;
  discharge: number | null;
  roundtrip: number | null;
  n_charge: number;
  n_discharge: number;
}

export interface EfficiencyCheck {
  date: string;
  source: string | null;
  hours: number;
  in_kwh: number;
  out_kwh: number;
  stored_kwh: number | null;
  efficiency: number | null;
  reason: string;
}

export interface EfficiencyDay {
  date: string;
  efficiency: number;
  in_kwh: number;
  out_kwh: number;
}

export interface SettingField {
  key: string;
  label: string;
  kind: string;
  group: string;
  value: string | number | boolean;
  state: string | null;
  unit: string | null;
  suggestion: { entity_id: string; state: string; unit: string | null } | null;
  fallback: { label: string; active: boolean } | null;
  age_s: number | null;
  options: { source: string; name: string; soc: number | null; power_w: number | null; active: boolean }[] | null;
}

export interface Settings {
  fields: SettingField[];
  control: Record<string, boolean>;
  cars: { name: string; max_range_km: number; cable_entity: string; location_entity: string; range_entity: string; kwh_per_km: number }[];
}

export interface EntityOption {
  entity_id: string;
  name: string;
  state: string;
  unit: string | null;
}

export interface ReviewSlot {
  start: string;
  end: string;
  price: number | null;
  soc: number | null;
  grid_kwh: number | null;
  battery_kwh: number | null;
  plan_soc: number | null;
  plan_kind: "charge" | "hold" | "export" | null;
}

export interface Review {
  day: string;
  today: string;
  slots: ReviewSlot[];
  plan: { created_at: string; saving_eur: number | null } | null;
  measured_minutes: number;
  money: {
    cost_with_eur: number;
    cost_without_eur: number;
    battery_eur: number;
    stored_eur: number;
    total_eur: number;
    charged_kwh: number;
    charged_avg: number | null;
    discharged_kwh: number;
    discharged_avg: number | null;
    soc_start: number | null;
    soc_end: number | null;
    median_price: number | null;
  };
}

export type HindsightHintKind =
  | "more_grid_charge" | "less_grid_charge" | "more_export" | "less_export" | "more_solar_in" | "less_solar_in";

export interface HindsightHint {
  kind: HindsightHintKind;
  start: string;
  end: string;
  kwh: number;
  avg_price: number;
}

export interface HindsightDay {
  day: string;
  ok: boolean;
  reason?: string;
  measured_minutes: number;
  pv_kwh: number;
  pv_forecast_kwh: number | null;
  house_kwh: number;
  car_kwh: number;
  price_min?: number;
  price_max?: number;
  price_avg?: number;
  actual?: { total_eur: number; grid_charge_kwh: number; solar_in_kwh: number; export_kwh: number; soc_start: number; soc_end: number };
  best?: { total_eur: number; grid_charge_kwh: number; solar_in_kwh: number; export_kwh: number; soc_end: number };
  missed_eur?: number;
  hints?: HindsightHint[];
  slots?: { start: string; price: number; soc: number | null; best_soc: number; batt_kwh: number; best_batt_kwh: number; pv_kwh: number; use_kwh: number }[];
  today?: string;
}

export interface HindsightList {
  today: string;
  days: HindsightDay[];
  pending: number;
}

export interface ApplianceItem {
  name: string;
  icon: string;
  ignore: boolean;
  label_ids: number[];
  watts: number | null;
  peak: number | null;
  dur_s: number | null;
  count: number;
  per_day: number;
  kwh_day: number;
  hours: [number, number] | null;
  last: number | null;
  phases: number[];
  source: string | null;
  phase: number | null;
  phase_conflict: boolean;
}

export interface UnknownPattern {
  phase: number;
  key: { phase: number; watts: number; dur_s: number };
  watts: number;
  peak: number;
  dur_s: number;
  count: number;
  per_day: number;
  kwh_day: number;
  hours: [number, number] | null;
  last: number;
  guesses: Guess[];
}

export interface Guess {
  name: string;
  icon: string;
  score?: number;
  sure?: "waarschijnlijk" | "misschien" | "gok";
}

export interface Appliances {
  appliances: ApplianceItem[];
  ignored: ApplianceItem[];
  unknown: UnknownPattern[];
  unknown_total: number;
  flicker: UnknownPattern[];
  metered: Metered[];
  plugs_learned: number;
  events_total: number;
  first_event: number | null;
  days_seen: number;
  house_kwh_day: number | null;
  baseline: { watts: number | null; per_phase: (number | null)[]; kwh_day: number | null };
  live_w: (number | null)[];
  rate_hz: (number | null)[];
  recent: { t: number; phase: number; delta: number; car: boolean; name: string | null; source: string | null }[];
  open: { phase: number; t: number; watts: number }[];
  price: number | null;
  victron_connected: boolean;
}

export interface Metered {
  eid: string;
  name: string;
  icon: string;
  now_w: number | null;
  kwh_today: number;
  kwh_day: number;
  phase: number | null;
  days: number;
  phase_n: number;
  phase_how: string | null;
  same_as: string[];
  corr: number[] | null;
  sure: number;
  probe: { busy: boolean; left?: number; phase?: number | null; why?: string | null; r?: number[] | null; sure?: number; n?: number } | null;
}
