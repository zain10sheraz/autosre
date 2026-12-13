import { ReactNode } from "react";

// Small dependency-free charts (SVG and CSS only). Every chart has a text fallback via title/aria-label.

export const COLORS = {
  blue: { bar: "bg-brand-500", hex: "#0ea5e9" },
  indigo: { bar: "bg-indigo-500", hex: "#6366f1" },
  green: { bar: "bg-emerald-500", hex: "#10b981" },
  amber: { bar: "bg-amber-500", hex: "#f59e0b" },
  red: { bar: "bg-red-500", hex: "#ef4444" },
  slate: { bar: "bg-slate-400", hex: "#94a3b8" },
} as const;
export type Tone = keyof typeof COLORS;
const ORDER: Tone[] = ["blue", "indigo", "green", "amber", "red", "slate"];

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-8 text-center text-sm text-slate-500">{children}</p>;
}

/** Vertical columns, e.g. incidents per day. */
export function Columns({ data, height = 140 }: { data: { label: string; value: number }[]; height?: number }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  return (
    <div role="img" aria-label={data.map((d) => `${d.label}: ${d.value}`).join(", ")}>
      <div className="flex items-end gap-1.5" style={{ height }}>
        {data.map((d) => (
          <div key={d.label} className="group flex h-full flex-1 flex-col justify-end" title={`${d.label}: ${d.value}`}>
            <span className="mb-1 text-center text-[10px] font-medium text-slate-500 opacity-0 transition group-hover:opacity-100">{d.value}</span>
            <div
              className="w-full rounded-t-md bg-gradient-to-t from-brand-600 to-brand-400 transition-all group-hover:from-indigo-600 group-hover:to-indigo-400"
              style={{ height: `${d.value ? Math.max(4, (100 * d.value) / max) : 0}%` }}
            />
            {!d.value && <div className="h-0.5 w-full rounded bg-slate-200" />}
          </div>
        ))}
      </div>
      <div className="mt-2 flex gap-1.5">
        {data.map((d, i) => (
          <span key={d.label} className="flex-1 truncate text-center text-[10px] text-slate-400">{i % 2 === 0 || data.length <= 8 ? d.label.slice(5) : ""}</span>
        ))}
      </div>
    </div>
  );
}

/** Horizontal labelled bars (counts or percentages). */
export function HBars({
  data, max, format = (v: number) => String(v), tone = "blue",
}: { data: { label: string; value: number; hint?: string }[]; max?: number; format?: (v: number) => string; tone?: Tone }) {
  const top = max ?? Math.max(1, ...data.map((d) => d.value));
  return (
    <ul className="space-y-3">
      {data.map((d) => (
        <li key={d.label}>
          <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
            <span className="truncate font-medium text-slate-700">{d.label}</span>
            <span className="shrink-0 tabular-nums text-slate-600">{format(d.value)}{d.hint && <span className="ml-1 text-xs text-slate-400">{d.hint}</span>}</span>
          </div>
          <div className="h-2.5 overflow-hidden rounded-full bg-slate-100">
            <div className={`h-full rounded-full ${COLORS[tone].bar} transition-all`} style={{ width: `${Math.min(100, (100 * d.value) / top)}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Donut with a legend. */
export function Donut({ data, center }: { data: { label: string; value: number }[]; center?: string }) {
  const total = data.reduce((a, d) => a + d.value, 0);
  const r = 52, c = 2 * Math.PI * r;
  let offset = 0;
  return (
    <div className="flex flex-wrap items-center gap-6">
      <svg viewBox="0 0 140 140" className="h-36 w-36 shrink-0 -rotate-90" role="img" aria-label={data.map((d) => `${d.label}: ${d.value}`).join(", ")}>
        <circle cx="70" cy="70" r={r} fill="none" stroke="#f1f5f9" strokeWidth="18" />
        {total > 0 && data.map((d, i) => {
          const len = (d.value / total) * c;
          const el = (
            <circle key={d.label} cx="70" cy="70" r={r} fill="none" stroke={COLORS[ORDER[i % ORDER.length]].hex} strokeWidth="18"
              strokeDasharray={`${len} ${c - len}`} strokeDashoffset={-offset}><title>{`${d.label}: ${d.value}`}</title></circle>
          );
          offset += len;
          return el;
        })}
        <g className="rotate-90" style={{ transformOrigin: "70px 70px" }}>
          <text x="70" y="68" textAnchor="middle" className="fill-slate-900 text-[22px] font-bold">{center ?? total}</text>
          <text x="70" y="86" textAnchor="middle" className="fill-slate-500 text-[9px] uppercase tracking-wide">total</text>
        </g>
      </svg>
      <ul className="min-w-[8rem] flex-1 space-y-1.5 text-sm">
        {data.map((d, i) => (
          <li key={d.label} className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-2 text-slate-700"><span className="h-2.5 w-2.5 rounded-full" style={{ background: COLORS[ORDER[i % ORDER.length]].hex }} />{d.label}</span>
            <span className="tabular-nums text-slate-500">{d.value}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Grouped bars: one group per metric, one bar per condition (values are 0-100). */
export function GroupedBars({
  groups, series,
}: { groups: { label: string; values: (number | null)[] }[]; series: { name: string; tone: Tone }[] }) {
  return (
    <div>
      <div className="mb-4 flex flex-wrap gap-4 text-xs text-slate-600">
        {series.map((s) => (
          <span key={s.name} className="flex items-center gap-1.5"><span className={`h-2.5 w-2.5 rounded-sm ${COLORS[s.tone].bar}`} />{s.name}</span>
        ))}
      </div>
      <div className="space-y-5">
        {groups.map((g) => (
          <div key={g.label}>
            <p className="mb-2 text-sm font-medium text-slate-800">{g.label}</p>
            <div className="space-y-1.5">
              {g.values.map((v, i) => (
                <div key={series[i].name} className="flex items-center gap-3" title={`${series[i].name}: ${v ?? "n/a"}%`}>
                  <div className="h-3 flex-1 overflow-hidden rounded-full bg-slate-100">
                    <div className={`h-full rounded-full ${COLORS[series[i].tone].bar}`} style={{ width: `${v ?? 0}%` }} />
                  </div>
                  <span className="w-10 shrink-0 text-right text-xs tabular-nums text-slate-600">{v === null ? "n/a" : `${v}%`}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
