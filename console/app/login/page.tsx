"use client";
import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { Icon, Logo } from "@/components/ui";
import { authOptions, getSession, login, loginAsGuest } from "@/lib/api";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [guests, setGuests] = useState(false);

  useEffect(() => {
    if (getSession()) window.location.replace("/dashboard");
    authOptions().then((o) => setGuests(o.guests)).catch(() => undefined);
  }, []);

  async function asGuest() {
    setBusy(true);
    setError("");
    try {
      await loginAsGuest();
      window.location.href = "/dashboard";
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Could not reach the API");
      setBusy(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await login(email, password);
      window.location.href = "/dashboard";
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Could not reach the API");
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen lg:grid-cols-2">
      <section className="relative hidden flex-col justify-between overflow-hidden bg-gradient-to-br from-brand-600 via-brand-700 to-indigo-800 p-12 text-white lg:flex">
        <div className="pointer-events-none absolute -right-24 -top-24 h-96 w-96 rounded-full bg-white/10 blur-2xl" />
        <div className="pointer-events-none absolute -bottom-32 -left-16 h-96 w-96 rounded-full bg-sky-300/20 blur-3xl" />
        <Logo dark />
        <div className="relative">
          <h1 className="text-4xl font-extrabold leading-tight tracking-tight">Hello, welcome back!</h1>
          <p className="mt-4 max-w-md text-brand-100">Your AI on-call engineer has been busy. Review diagnoses, approve fixes and read the postmortems.</p>
          <ul className="mt-8 space-y-3 text-sm text-brand-50">
            {["Live agent traces for every incident", "One-click approve or reject, fully audited", "Benchmark results you can verify"].map((t) => (
              <li key={t} className="flex items-center gap-3"><span className="grid h-6 w-6 place-items-center rounded-full bg-white/20"><Icon name="check" className="h-3.5 w-3.5" /></span>{t}</li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-brand-100">© AutoSRE · open source</p>
      </section>

      <section className="flex items-center justify-center bg-slate-50 px-6 py-12">
        <div className="w-full max-w-md">
          <div className="mb-8 lg:hidden"><Logo /></div>
          <h2 className="text-3xl font-bold tracking-tight text-slate-900">Sign in</h2>
          <p className="mt-2 text-sm text-slate-500">Use the admin account configured for this deployment.</p>
          <form onSubmit={submit} className="card mt-8 space-y-5 p-7">
            <label className="block">
              <span className="mb-1.5 block text-sm font-medium text-slate-700">Email</span>
              <span className="relative block">
                <Icon name="mail" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input className="input pl-9" type="email" required autoComplete="username" placeholder="you@company.com" value={email} onChange={(e) => setEmail(e.target.value)} />
              </span>
            </label>
            <label className="block">
              <span className="mb-1.5 block text-sm font-medium text-slate-700">Password</span>
              <span className="relative block">
                <Icon name="lock" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input className="input pl-9" type="password" required autoComplete="current-password" placeholder="••••••••" value={password} onChange={(e) => setPassword(e.target.value)} />
              </span>
            </label>
            {error && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 ring-1 ring-red-600/20">{error}</p>}
            <button className="btn btn-primary w-full py-2.5" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
          </form>
          {guests && (
            <button onClick={asGuest} disabled={busy} className="btn btn-outline mt-4 w-full py-2.5">
              Explore as a guest (read-only)
            </button>
          )}
          <p className="mt-6 text-center text-sm text-slate-500"><Link href="/" className="font-medium text-brand-600 hover:underline">← Back to home</Link></p>
        </div>
      </section>
    </main>
  );
}
