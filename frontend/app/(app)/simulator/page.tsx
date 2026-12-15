import type { Metadata } from "next";

import { RequireRole } from "@/components/shell/require-role";
import { Simulator } from "@/components/simulator/simulator";

export const metadata: Metadata = { title: "What-if simulator" };
export const instant = false;

export default function Page() {
  return (
    <RequireRole allow="simulate">
      <Simulator />
    </RequireRole>
  );
}
