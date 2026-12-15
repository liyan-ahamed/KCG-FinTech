"use client";

import { MoreHorizontal } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { Dialog, SheetContent } from "@/components/ui/dialog";
import { useOrg } from "@/lib/api/org";
import { cn } from "@/lib/cn";

import { isActive, visibleNav } from "./nav";

const PRIMARY = ["/", "/invoices", "/payments", "/forecast"];

/** Mobile (<768px): Home · Invoices · Payments · Forecast · More. */
export function BottomNav() {
  const pathname = usePathname();
  const { role } = useOrg();
  const [open, setOpen] = useState(false);
  const items = visibleNav(role);
  const primary = PRIMARY.map((href) => items.find((i) => i.href === href)!).filter(Boolean);
  const more = items.filter((i) => !PRIMARY.includes(i.href));
  const moreActive = more.some((i) => isActive(pathname, i.href));
  const tab = "flex min-h-14 flex-1 flex-col items-center justify-center gap-0.5 text-[11px] font-medium";
  return (
    <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-30 flex border-t border-border bg-surface pb-[env(safe-area-inset-bottom)] md:hidden">
      {primary.map((item) => {
        const Icon = item.icon;
        const active = isActive(pathname, item.href);
        return (
          <Link key={item.href} href={item.href} aria-current={active ? "page" : undefined} className={cn(tab, active ? "text-green-700" : "text-muted")}>
            <Icon className="size-5" aria-hidden />
            {item.label === "Cash forecast" ? "Forecast" : item.label}
          </Link>
        );
      })}
      <Dialog open={open} onOpenChange={setOpen}>
        <button type="button" onClick={() => setOpen(true)} className={cn(tab, moreActive ? "text-green-700" : "text-muted")}>
          <MoreHorizontal className="size-5" aria-hidden />
          More
        </button>
        <SheetContent title="More">
          <ul className="flex flex-col gap-1">
            {more.map((item) => {
              const Icon = item.icon;
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    onClick={() => setOpen(false)}
                    aria-current={isActive(pathname, item.href) ? "page" : undefined}
                    className="flex min-h-12 items-center gap-3 rounded-control px-3 text-sm font-medium hover:bg-green-50 aria-[current=page]:bg-green-50 aria-[current=page]:text-green-900"
                  >
                    <Icon className="size-5 text-green-700" aria-hidden />
                    {item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        </SheetContent>
      </Dialog>
    </nav>
  );
}
