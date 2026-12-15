import type { Metadata } from "next";

import { RequireRole } from "@/components/shell/require-role";
import { SettingsPage } from "@/components/settings/settings-page";

export const metadata: Metadata = { title: "Settings" };
export const instant = false;

export default function Page() {
  return (
    <RequireRole allow="manageSettings">
      <SettingsPage />
    </RequireRole>
  );
}
