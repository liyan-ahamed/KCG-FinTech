import type { Metadata } from "next";

import { InvoiceDetailView } from "@/components/invoices/invoice-detail";

export const metadata: Metadata = { title: "Invoice" };
export const instant = false;

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <InvoiceDetailView id={id} />;
}
