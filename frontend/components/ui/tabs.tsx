"use client";

import * as T from "@radix-ui/react-tabs";

import { cn } from "@/lib/cn";

export const Tabs = T.Root;
export const TabsContent = T.Content;

export function TabsList({ tabs, className }: { tabs: { value: string; label: string }[]; className?: string }) {
  return (
    <T.List className={cn("flex gap-1 border-b border-divider", className)}>
      {tabs.map((tab) => (
        <T.Trigger
          key={tab.value}
          value={tab.value}
          className="-mb-px min-h-11 border-b-2 border-transparent px-3 text-sm font-medium text-muted transition-colors hover:text-text data-[state=active]:border-green-700 data-[state=active]:text-green-950"
        >
          {tab.label}
        </T.Trigger>
      ))}
    </T.List>
  );
}
