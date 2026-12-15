import { Suspense, type ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";

// Every page here waits for the session (held in memory, refreshed from an httpOnly cookie)
// and loads its data on the client, so there is no server-rendered shell to validate.
export const instant = false;

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={null}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
