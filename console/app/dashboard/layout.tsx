"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import { Icon, Logo } from "@/components/ui";
import { Role, api, getSession, signOut } from "@/lib/api";

const nav = [
  { href: "/dashboard", label: "Incidents", icon: "inbox" },
  { href: "/dashboard/overview", label: "Overview", icon: "chart" },
  { href: "/dashboard/benchmark", label: "Benchmark", icon: "flask" },
  { href: "/dashboard/about", label: "About", icon: "info" },
];

export default function DashboardLayout({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [email, setEmail] = useState<string | null>(null);
  const [role, setRole] = useState<Role>("admin");

  useEffect(() => {
    const s = getSession();
    if (!s) {
      window.location.replace("/login");
      return;
    }
    setEmail(s.email);
    setRole(s.role);
    // Validate the stored session; an expired one is cleared and sent to /login by api().
    api("/auth/me").catch(() => undefined);
  }, []);

  if (!email) return <div className="grid min-h-screen place-items-center text-sm text-slate-500">Loading…</div>;

  return (
    <div className="min-h-screen lg:flex">
      <aside className="border-b border-slate-200 bg-white lg:sticky lg:top-0 lg:h-screen lg:w-64 lg:shrink-0 lg:border-b-0 lg:border-r">
        <div className="flex items-center justify-between px-6 py-5 lg:block"><Logo href="/dashboard" />
          <button onClick={signOut} className="text-sm font-medium text-slate-500 hover:text-slate-900 lg:hidden">Sign out</button>
        </div>
        <nav className="flex gap-1 overflow-x-auto px-4 pb-3 lg:flex-col lg:overflow-visible lg:pb-0">
          {nav.map((n) => {
            const active = n.href === "/dashboard" ? path === n.href || path.startsWith("/dashboard/incidents") : path.startsWith(n.href);
            return (
              <Link key={n.href} href={n.href}
                className={`flex shrink-0 items-center gap-3 whitespace-nowrap rounded-lg px-3 py-2.5 text-sm font-medium transition ${active ? "bg-brand-50 text-brand-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"}`}>
                <Icon name={n.icon} className="h-[18px] w-[18px]" />{n.label}
              </Link>
            );
          })}
        </nav>
        <div className="absolute bottom-0 hidden w-64 border-t border-slate-200 p-4 lg:block">
          <div className="flex items-center gap-3">
            <span className="grid h-9 w-9 place-items-center rounded-full bg-gradient-to-br from-brand-500 to-indigo-600 text-sm font-bold uppercase text-white">{email[0]}</span>
            <div className="min-w-0 flex-1"><p className="truncate text-sm font-medium text-slate-900">{email}</p><p className="text-xs text-slate-500">{role === "guest" ? "Guest (read-only)" : "Administrator"}</p></div>
            <button onClick={signOut} title="Sign out" className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900"><Icon name="logout" className="h-[18px] w-[18px]" /></button>
          </div>
        </div>
      </aside>
      <main className="min-w-0 flex-1 bg-slate-50 lg:pb-0">
        {role === "guest" && (
          <div className="border-b border-amber-200 bg-amber-50 px-6 py-2.5 text-center text-sm text-amber-900">
            You are browsing as a guest: everything is read-only. <button onClick={signOut} className="font-semibold underline">Sign in as admin</button> to start investigations or approve fixes.
          </div>
        )}
        <div className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6 sm:py-8">{children}</div>
      </main>
    </div>
  );
}
