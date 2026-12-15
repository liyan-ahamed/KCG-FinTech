"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Tooltip } from "@/components/ui/tooltip";
import { useOrg } from "@/lib/api/org";
import { cn } from "@/lib/cn";

import { isActive, visibleNav, type NavItem } from "./nav";

function Logo({ compact }: { compact?: boolean }) {
  return (
    <Link href="/" className="flex min-h-11 items-center gap-2.5 rounded-control px-2 text-white" aria-label="CashBridge home">
      <svg viewBox="0 0 32 32" className="size-8 shrink-0" aria-hidden>
        <rect width="32" height="32" rx="8" fill="#2A4E3A" />
        <path d="M8 19c3-6 13-6 16 0" stroke="#A8D8B5" strokeWidth="3" fill="none" strokeLinecap="round" />
        <path d="M8 23h16" stroke="#A8D8B5" strokeWidth="3" strokeLinecap="round" />
      </svg>
      {compact ? null : <span className="text-[17px] font-bold tracking-tight">CashBridge</span>}
    </Link>
  );
}

function Item({ item, active, compact }: { item: NavItem; active: boolean; compact?: boolean }) {
  const Icon = item.icon;
  const link = (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      aria-label={compact ? item.label : undefined}
      className={cn(
        "flex min-h-11 items-center gap-3 rounded-control px-3 text-sm font-medium transition-colors duration-150",
        compact && "justify-center px-0",
        active ? "bg-green-300 text-green-950" : "text-green-100 hover:bg-green-800 hover:text-white",
      )}
    >
      <Icon className="size-[18px] shrink-0" aria-hidden />
      {compact ? null : item.label}
    </Link>
  );
  return compact ? (
    <Tooltip content={item.label} side="right">
      {link}
    </Tooltip>
  ) : (
    link
  );
}

/** 248px sidebar on desktop, 72px icon rail on tablet; hidden on mobile (bottom nav instead). */
export function Sidebar() {
  const pathname = usePathname();
  const { role } = useOrg();
  const items = visibleNav(role);
  const render = (compact: boolean) => (
    <nav aria-label="Main" className="on-dark flex h-full flex-col gap-1 p-3">
      <div className="mb-4">
        <Logo compact={compact} />
      </div>
      {items
        .filter((i) => i.group === "main")
        .map((i) => (
          <Item key={i.href} item={i} active={isActive(pathname, i.href)} compact={compact} />
        ))}
      <p className={cn("caps mb-1 mt-5 px-3 text-green-300/80", compact && "sr-only")}>Insights</p>
      {items
        .filter((i) => i.group === "insights")
        .map((i) => (
          <Item key={i.href} item={i} active={isActive(pathname, i.href)} compact={compact} />
        ))}
      <div className="mt-auto">
        {items
          .filter((i) => i.group === "bottom")
          .map((i) => (
            <Item key={i.href} item={i} active={isActive(pathname, i.href)} compact={compact} />
          ))}
      </div>
    </nav>
  );
  return (
    <>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-[248px] bg-green-900 lg:block">{render(false)}</aside>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-[72px] bg-green-900 md:block lg:hidden">{render(true)}</aside>
    </>
  );
}
