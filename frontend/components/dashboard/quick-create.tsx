import { FilePlus2, Receipt, SlidersHorizontal, UserPlus } from "lucide-react";
import Link from "next/link";

import { Card, CardHeader } from "@/components/ui/card";
import { can, type Role } from "@/lib/auth";

export function QuickCreate({ role }: { role: Role | null }) {
  const items = [
    { href: "/invoices/new", label: "New invoice", icon: FilePlus2, show: can.write(role) },
    { href: "/customers?new=1", label: "Add customer", icon: UserPlus, show: can.write(role) },
    { href: "/payables?new=1", label: "Record a bill", icon: Receipt, show: can.finance(role) },
    { href: "/simulator", label: "Try a what-if", icon: SlidersHorizontal, show: can.simulate(role) },
  ].filter((i) => i.show);
  if (!items.length) return null;
  return (
    <Card>
      <CardHeader title="Quick create" />
      <div className="grid grid-cols-2 gap-2">
        {items.map(({ href, label, icon: Icon }) => (
          <Link
            key={href}
            href={href}
            className="flex min-h-11 items-center gap-2 rounded-control border border-divider px-3 py-3 text-sm font-semibold text-green-950 transition-colors hover:border-green-300 hover:bg-green-50"
          >
            <Icon className="size-4 text-green-700" aria-hidden /> {label}
          </Link>
        ))}
      </div>
    </Card>
  );
}
