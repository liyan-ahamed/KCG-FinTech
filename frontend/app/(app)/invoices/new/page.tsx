import type { Metadata } from "next";

import { RequireRole } from "@/components/shell/require-role";
import { InvoiceForm } from "@/components/invoices/invoice-form";

export const metadata: Metadata = { title: "New invoice" };
export const instant = false;

export default function Page() {
  return (
    <RequireRole allow="write">
      <InvoiceForm />
    </RequireRole>
  );
}
