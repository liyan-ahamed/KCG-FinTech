"use client";

import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

import { cn } from "@/lib/cn";

import { Tooltip } from "./tooltip";

/** Icon-only button: always has an aria-label and a tooltip (with optional shortcut hint). */
export const IconButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { label: string; shortcut?: string; children: ReactNode; tone?: "light" | "dark" }
>(({ label, shortcut, children, className, tone = "light", ...props }, ref) => (
  <Tooltip
    content={
      <span>
        {label}
        {shortcut ? <kbd className="ml-2 rounded bg-white/15 px-1.5 py-0.5 font-sans text-[11px]">{shortcut}</kbd> : null}
      </span>
    }
  >
    <button
      ref={ref}
      type="button"
      aria-label={label}
      className={cn(
        "relative inline-flex size-11 shrink-0 items-center justify-center rounded-control transition-colors duration-150 [&_svg]:size-5",
        tone === "light" ? "text-text hover:bg-green-50" : "text-green-100 hover:bg-green-800",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  </Tooltip>
));
IconButton.displayName = "IconButton";
