"use client";

import * as M from "@radix-ui/react-dropdown-menu";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

export const Dropdown = M.Root;
export const DropdownTrigger = M.Trigger;

export function DropdownContent({ children, className, align = "end" }: { children: ReactNode; className?: string; align?: "start" | "end" }) {
  return (
    <M.Portal>
      <M.Content align={align} sideOffset={6} className={cn("anim-pop z-50 min-w-56 rounded-card border border-border bg-surface p-1.5", className)}>
        {children}
      </M.Content>
    </M.Portal>
  );
}

export function DropdownItem({ children, onSelect, className }: { children: ReactNode; onSelect?: () => void; className?: string }) {
  return (
    <M.Item onSelect={onSelect} className={cn("flex min-h-11 cursor-pointer items-center gap-2 rounded-control px-3 text-sm outline-none data-[highlighted]:bg-green-50", className)}>
      {children}
    </M.Item>
  );
}

export const DropdownLabel = ({ children }: { children: ReactNode }) => <M.Label className="caps px-3 pb-1 pt-2 text-muted">{children}</M.Label>;
export const DropdownSeparator = () => <M.Separator className="my-1 h-px bg-divider" />;
