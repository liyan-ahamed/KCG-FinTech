"use client";

import { forwardRef, useEffect, useState } from "react";

import { Input } from "@/components/ui/field";
import { parseRupeesToPaise } from "@/lib/format";

const grouped = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });

/** INR input: the user types rupees, the form stores integer paise; formats on blur. */
export const MoneyInput = forwardRef<
  HTMLInputElement,
  {
    id?: string;
    value: number | null | undefined;
    onChange: (paise: number | null) => void;
    onBlur?: () => void;
    "aria-invalid"?: boolean;
    "aria-describedby"?: string;
    placeholder?: string;
  }
>(({ value, onChange, onBlur, placeholder = "e.g. 1,50,000", ...props }, ref) => {
  const [text, setText] = useState(value != null ? grouped.format(value / 100) : "");
  useEffect(() => {
    const parsed = parseRupeesToPaise(text);
    if (value == null && text !== "" && parsed !== null) setText("");
    else if (value != null && parsed !== value) setText(grouped.format(value / 100));
    // Only react to external value changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);
  return (
    <div className="relative">
      <span aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-muted">
        ₹
      </span>
      <Input
        ref={ref}
        inputMode="decimal"
        autoComplete="off"
        className="tabular pl-7"
        placeholder={placeholder}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          onChange(e.target.value.trim() === "" ? null : parseRupeesToPaise(e.target.value));
        }}
        onBlur={() => {
          const parsed = parseRupeesToPaise(text);
          if (parsed !== null) setText(grouped.format(parsed / 100));
          onBlur?.();
        }}
        {...props}
      />
    </div>
  );
});
MoneyInput.displayName = "MoneyInput";
