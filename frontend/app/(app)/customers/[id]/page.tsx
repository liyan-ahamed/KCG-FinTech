import type { Metadata } from "next";

import { CustomerDetailView } from "@/components/customers/customer-detail";

export const metadata: Metadata = { title: "Customer" };
export const instant = false;

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CustomerDetailView id={id} />;
}
