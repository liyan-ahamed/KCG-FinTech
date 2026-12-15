"use client";

import { PageHeader } from "@/components/common/page-header";
import { Card } from "@/components/ui/card";

import { ChatPanel } from "./chat-panel";

export function AssistantPage() {
  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader title="Assistant" sub="Ask about who owes you, your cash runway, or whether you can afford something." />
      <Card className="p-0 md:p-0">
        <ChatPanel />
      </Card>
    </div>
  );
}
