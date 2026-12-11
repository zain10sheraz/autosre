import "./globals.css";
import Link from "next/link";
import type { ReactNode } from "react";
import { TokenBox } from "@/components/token-box";

export const metadata = { title: "AutoSRE console", description: "Incidents, live agent traces, approvals, benchmark" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="border-b border-slate-800 bg-slate-900/80">
          <div className="mx-auto flex max-w-6xl items-center gap-6 px-4 py-3">
            <Link href="/" className="text-lg font-bold">Auto<span className="text-sky-400">SRE</span></Link>
            <nav className="flex gap-4 text-sm text-slate-300">
              <Link href="/" className="hover:text-white">Incidents</Link>
              <Link href="/benchmark" className="hover:text-white">Benchmark</Link>
            </nav>
            <div className="ml-auto"><TokenBox /></div>
          </div>
        </header>
        <main className="mx-auto max-w-6xl space-y-4 px-4 py-6">{children}</main>
      </body>
    </html>
  );
}
