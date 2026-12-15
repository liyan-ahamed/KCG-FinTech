import type { Metadata } from "next";

import { PaymentsPage } from "@/components/payments/payments-page";

export const metadata: Metadata = { title: "Payments" };
export const instant = false;

export default function Page() {
  return <PaymentsPage />;
}
