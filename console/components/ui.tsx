import { ReactNode } from "react";

const tones: Record<string, string> = {
  green: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  red: "bg-red-500/15 text-red-300 ring-red-500/30",
  amber: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  blue: "bg-sky-500/15 text-sky-300 ring-sky-500/30",
  gray: "bg-slate-500/15 text-slate-300 ring-slate-500/30",
};

export function Badge({ tone = "gray", children }: { tone?: keyof typeof tones | string; children: ReactNode }) {
  return <span className={`inline-block rounded-full px-2 py-0.5 text-xs ring-1 ${tones[tone] ?? tones.gray}`}>{children}</span>;
}

export function Card({ title, children, right }: { title?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="rounded-lg border border-slate-800 bg-slate-900/60 p-4">
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-400">{title}</h2>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

export function statusTone(status: string | null | undefined): string {
  if (!status) return "gray";
  if (["pr_opened", "fix_ready"].includes(status)) return "green";
  if (["needs_approval", "diagnosed"].includes(status)) return "amber";
  if (["fix_failed", "inconclusive", "failed"].includes(status)) return "red";
  return "blue";
}

export const btn =
  "rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-40 disabled:cursor-not-allowed";
