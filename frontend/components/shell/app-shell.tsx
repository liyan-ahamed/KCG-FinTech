"use client";

import { Loader2 } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { CreateBusiness } from "@/components/shell/create-business";
import { useQueryClient } from "@tanstack/react-query";
import { OrgProvider, useOrg } from "@/lib/api/org";
import { onSessionChange, refreshSession, type SessionMode } from "@/lib/auth";

import { DemoBanner, TestModeBanner } from "./banners";
import { BottomNav } from "./bottom-nav";
import { Sidebar } from "./sidebar";
import { MobileHeader, Topbar } from "./topbar";

function isTyping(target: EventTarget | null) {
  const el = target as HTMLElement | null;
  return !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
}

/** Boots the session from the httpOnly cookie; no session → /login. */
function SessionGate({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<SessionMode | null | undefined>(undefined);
  useEffect(() => {
    let alive = true;
    refreshSession().then((m) => {
      if (!alive) return;
      if (!m) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
      setMode(m);
    });
    const off = onSessionChange(() => queryClient.clear());
    return () => {
      alive = false;
      off();
    };
    // Boot once per mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  if (!mode) {
    return (
      <div className="flex min-h-dvh items-center justify-center" aria-busy="true">
        <Loader2 className="size-6 animate-spin text-green-700" aria-label="Loading CashBridge" />
      </div>
    );
  }
  return <>{children}</>;
}

function Frame({ children }: { children: ReactNode }) {
  const router = useRouter();
  const search = useRef<HTMLInputElement>(null);
  const { org, isLoading, error } = useOrg();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey || isTyping(event.target)) return;
      if (event.key === "/") {
        event.preventDefault();
        search.current?.focus();
      } else if (event.key === "n" || event.key === "N") {
        event.preventDefault();
        router.push("/invoices/new");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router]);

  return (
    <div className="min-h-dvh">
      <a href="#main" className="sr-only z-50 rounded-control bg-surface px-4 py-2 focus:not-sr-only focus:fixed focus:left-4 focus:top-4">
        Skip to content
      </a>
      <Sidebar />
      <div className="md:pl-[72px] lg:pl-[248px]">
        <TestModeBanner />
        <DemoBanner />
        <Topbar ref={search} />
        <MobileHeader />
        <main id="main" className="mx-auto w-full max-w-content px-4 pb-28 pt-5 md:px-8 md:pb-12 md:pt-8">
          {isLoading ? (
            <div className="flex min-h-64 items-center justify-center" aria-busy="true">
              <Loader2 className="size-5 animate-spin text-green-700" aria-label="Loading" />
            </div>
          ) : !org && !error ? (
            <CreateBusiness />
          ) : (
            children
          )}
        </main>
      </div>
      <BottomNav />
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <SessionGate>
      <OrgProvider>
        <Frame>{children}</Frame>
      </OrgProvider>
    </SessionGate>
  );
}
