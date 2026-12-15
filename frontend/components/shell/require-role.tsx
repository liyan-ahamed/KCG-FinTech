"use client";

import { Lock } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { EmptyState } from "@/components/common/empty-state";
import { Button } from "@/components/ui/button";
import { useOrg } from "@/lib/api/org";
import { can } from "@/lib/auth";

/** Owner-only pages are hidden from staff, and typing the URL lands here instead. */
export function RequireRole({ allow, children }: { allow: keyof typeof can; children: ReactNode }) {
  const { role } = useOrg();
  if (!can[allow](role)) {
    return (
      <EmptyState
        icon={Lock}
        title="This page isn't part of your role"
        body="Ask the business owner if you need access to it."
        action={
          <Button asChild variant="secondary">
            <Link href="/">Go to Home</Link>
          </Button>
        }
      />
    );
  }
  return <>{children}</>;
}
