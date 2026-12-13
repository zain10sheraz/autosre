import type { Metadata } from "next";
import Link from "next/link";
import { AboutContent } from "@/components/about";
import { Logo } from "@/components/ui";

export const metadata: Metadata = {
  title: "About · AutoSRE",
  description: "AutoSRE is an open-source multi-agent AI SRE: what it is, how it works, how it is measured, and who built it.",
};

export default function About() {
  return (
    <div className="min-h-screen bg-white">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/85 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-6">
          <Logo />
          <nav className="flex items-center gap-6 text-sm font-medium text-slate-600">
            <Link href="/" className="hover:text-slate-900">Home</Link>
            <Link href="/about" className="text-slate-900">About</Link>
            <a href="https://github.com/zain10sheraz/autosre" className="hidden hover:text-slate-900 sm:block">GitHub</a>
            <Link href="/login" className="btn btn-primary">Sign in</Link>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-12"><AboutContent /></main>
      <footer className="border-t border-slate-200 py-8 text-center text-sm text-slate-500">
        MIT licensed · <a className="hover:text-slate-900" href="https://github.com/zain10sheraz/autosre">github.com/zain10sheraz/autosre</a>
      </footer>
    </div>
  );
}
