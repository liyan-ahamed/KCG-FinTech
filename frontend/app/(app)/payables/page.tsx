import type { Metadata } from "next";

import { PayablesPage } from "@/components/payables/payables-page";

export const metadata: Metadata = { title: "Payables" };
export const instant = false;

export default function Page() {
  return <PayablesPage />;
}
