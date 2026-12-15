import type { Metadata } from "next";

import { DisputeDetailView } from "@/components/disputes/dispute-detail";

export const metadata: Metadata = { title: "Dispute" };
export const instant = false;

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <DisputeDetailView id={id} />;
}
