"use client";

import * as S from "@radix-ui/react-switch";

export function Switch({ id, checked, onCheckedChange, ...props }: { id?: string; checked: boolean; onCheckedChange: (v: boolean) => void; "aria-describedby"?: string }) {
  return (
    <S.Root
      id={id}
      checked={checked}
      onCheckedChange={onCheckedChange}
      className="relative inline-flex h-6 w-11 shrink-0 items-center rounded-full bg-border transition-colors data-[state=checked]:bg-green-700"
      {...props}
    >
      <S.Thumb className="block size-5 translate-x-0.5 rounded-full bg-white transition-transform data-[state=checked]:translate-x-[22px]" />
    </S.Root>
  );
}
