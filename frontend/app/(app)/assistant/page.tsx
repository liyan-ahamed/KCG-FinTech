import type { Metadata } from "next";

import { AssistantPage } from "@/components/assistant/assistant-page";

export const metadata: Metadata = { title: "Assistant" };
export const instant = false;

export default function Page() {
  return <AssistantPage />;
}
