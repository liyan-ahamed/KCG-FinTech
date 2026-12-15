import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

/** Explains the empty view and offers exactly one way forward (§5.8). */
export function EmptyState({ icon: Icon, title, body, action }: { icon?: LucideIcon; title: string; body: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-3 px-4 py-10 text-center">
      {Icon ? (
        <span className="flex size-12 items-center justify-center rounded-full bg-green-50 text-green-700">
          <Icon className="size-5" aria-hidden />
        </span>
      ) : null}
      <div className="max-w-sm">
        <p className="font-semibold text-green-950">{title}</p>
        <p className="mt-1 text-sm text-muted">{body}</p>
      </div>
      {action}
    </div>
  );
}
