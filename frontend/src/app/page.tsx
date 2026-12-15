"use client";

import { useCallback, useEffect, useState } from "react";
import { isHealthy } from "../lib/health";

const api = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Status = "Checking" | "Connected" | "Unavailable";

export default function Home() {
  const [app, setApp] = useState<Status>("Checking");
  const [database, setDatabase] = useState<Status>("Checking");
  const refresh = useCallback(async () => {
    const check = async (path: string, update: (status: Status) => void) => {
      try {
        const response = await fetch(`${api}${path}`, { cache: "no-store", signal: AbortSignal.timeout(5000) });
        const body = await response.json();
        update(isHealthy(response.status, body) ? "Connected" : "Unavailable");
      } catch {
        update("Unavailable");
      }
    };
    await Promise.all([check("/health", setApp), check("/health/db", setDatabase)]);
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center gap-8 px-6">
      <div><p className="text-sm font-semibold uppercase tracking-widest text-teal-700">CashBridge</p>
        <h1 className="mt-3 text-4xl font-semibold tracking-tight">Development status</h1>
        <p className="mt-3 text-zinc-600">Live connectivity checks for the project infrastructure.</p></div>
      <div className="rounded-xl border border-zinc-200 bg-white p-6 shadow-sm">
        {[["API", app], ["Database", database]].map(([name, status]) => (
          <div key={name} className="flex justify-between border-b border-zinc-100 py-4 last:border-0">
            <span>{name}</span><span className={status === "Connected" ? "text-teal-700" : "text-zinc-600"}>{status}</span>
          </div>
        ))}
      </div>
      <button onClick={() => { setApp("Checking"); setDatabase("Checking"); void refresh(); }} className="w-fit rounded-lg bg-zinc-900 px-5 py-3 text-sm font-medium text-white hover:bg-zinc-700">Refresh status</button>
    </main>
  );
}
