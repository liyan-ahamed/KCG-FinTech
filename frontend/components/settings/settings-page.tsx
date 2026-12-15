"use client";

import { Cpu, LogOut, Sparkles } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { Async } from "@/components/common/async";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonCard, SkeletonTable } from "@/components/common/skeletons";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Input } from "@/components/ui/field";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList } from "@/components/ui/tabs";
import { useAuditLogs, useMe, useMemberships } from "@/lib/api/admin";
import { errorMessage } from "@/lib/api/errors";
import { useOrg } from "@/lib/api/org";
import { useEngineStatus } from "@/lib/api/reconciliation";
import { can, getMode, logout, ROLE_LABEL, startDemo } from "@/lib/auth";
import { formatDate } from "@/lib/format";

export function SettingsPage() {
  const { role } = useOrg();
  const tabs = [
    { value: "business", label: "Business" },
    { value: "team", label: "Team" },
    ...(can.readAudit(role) ? [{ value: "audit", label: "Activity log" }] : []),
    { value: "engines", label: "Smart matching" },
  ];
  return (
    <>
      <PageHeader title="Settings" />
      <Tabs defaultValue="business">
        <TabsList tabs={tabs} className="mb-5 overflow-x-auto" />
        <TabsContent value="business">
          <Business />
        </TabsContent>
        <TabsContent value="team">
          <Team />
        </TabsContent>
        <TabsContent value="audit">
          <Audit />
        </TabsContent>
        <TabsContent value="engines">
          <Engines />
        </TabsContent>
      </Tabs>
    </>
  );
}

function Business() {
  const { org, role } = useOrg();
  const me = useMe();
  const router = useRouter();
  const demo = getMode() === "demo";
  const [busy, setBusy] = useState(false);
  return (
    <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-2">
      <Card>
        <CardHeader title="Business" />
        <dl className="flex flex-col gap-3 text-sm">
          <div className="flex justify-between gap-3"><dt className="text-muted">Name</dt><dd className="font-medium">{org?.name}</dd></div>
          <div className="flex justify-between gap-3"><dt className="text-muted">Your role</dt><dd>{role ? <Chip tone="green">{ROLE_LABEL[role]}</Chip> : "—"}</dd></div>
          <div className="flex justify-between gap-3"><dt className="text-muted">Signed in as</dt><dd className="truncate font-medium">{me.data?.email}</dd></div>
          <div className="flex justify-between gap-3"><dt className="text-muted">Payments</dt><dd><Chip tone="dark">Razorpay Test Mode</Chip></dd></div>
        </dl>
      </Card>
      <Card>
        <CardHeader title="Demo mode" sub="Explore CashBridge with a fictional business. Nothing you do in demo mode is saved." />
        <div className="flex items-start justify-between gap-4">
          <label htmlFor="demo-mode" className="text-sm">
            <span className="flex items-center gap-1.5 font-semibold text-green-950">
              <Sparkles className="size-4 text-green-700" aria-hidden /> Use demo data
            </span>
            <span className="text-muted">{demo ? "On — switching off signs you out of the demo." : "Off — switching on signs you out of your account."}</span>
          </label>
          <Switch
            id="demo-mode"
            checked={demo}
            onCheckedChange={async (on) => {
              setBusy(true);
              try {
                await logout();
                if (on) {
                  await startDemo();
                  window.location.assign("/");
                } else {
                  router.replace("/login");
                }
              } catch (error) {
                toast.error(errorMessage(error));
              } finally {
                setBusy(false);
              }
            }}
          />
        </div>
        {busy ? <p className="mt-2 text-xs text-muted">Switching…</p> : null}
        <Button
          variant="secondary"
          className="mt-5"
          onClick={async () => {
            await logout();
            router.replace("/login");
          }}
        >
          <LogOut /> Sign out
        </Button>
      </Card>
    </div>
  );
}

function Team() {
  const members = useMemberships();
  return (
    <Card>
      <CardHeader title="Team" sub="Staff see invoices and payments but not settings, the simulator or the activity log." />
      <Async query={members} skeleton={<SkeletonTable rows={3} />}>
        {() => (
          <ul className="divide-y divide-divider">
            {members.data!.map((m) => (
              <li key={m.id} className="flex flex-wrap items-center gap-3 py-3">
                <span className="flex size-9 items-center justify-center rounded-full bg-green-100 text-xs font-semibold text-green-900" aria-hidden>
                  {(m.full_name ?? m.email ?? "?").slice(0, 2).toUpperCase()}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-green-950">{m.full_name ?? m.email ?? "Team member"}</p>
                  <p className="truncate text-xs text-muted">{m.email}</p>
                </div>
                <Chip tone={m.role === "owner" ? "dark" : "green"}>{ROLE_LABEL[m.role]}</Chip>
                {!m.is_active ? <Chip>Inactive</Chip> : null}
              </li>
            ))}
          </ul>
        )}
      </Async>
    </Card>
  );
}

function describe(action: string) {
  const [entity, verb] = action.split(".");
  return `${(verb ?? action).replace(/_/g, " ")} ${entity?.replace(/_/g, " ") ?? ""}`.trim();
}

function Audit() {
  const logs = useAuditLogs();
  const members = useMemberships();
  const [term, setTerm] = useState("");
  const names = useMemo(() => new Map((members.data ?? []).map((m) => [m.user_id, m.full_name ?? m.email ?? "Team member"])), [members.data]);
  const rows = (logs.data ?? []).filter((l) => !term || `${l.action} ${l.entity_type}`.toLowerCase().includes(term.toLowerCase()));
  return (
    <Card>
      <CardHeader
        title="Activity log"
        sub="Every change to money, invoices and settings, newest first. It can't be edited."
        action={<Input aria-label="Filter activity" placeholder="Filter activity" value={term} onChange={(e) => setTerm(e.target.value)} className="w-44" />}
      />
      <Async query={logs} skeleton={<SkeletonTable rows={6} />}>
        {() =>
          rows.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted">No activity matches.</p>
          ) : (
            <ol className="divide-y divide-divider">
              {rows.map((l) => (
                <li key={l.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2.5 text-sm">
                  <span className="tabular w-32 shrink-0 text-xs text-muted">{formatDate(l.created_at, "d MMM, h:mm a")}</span>
                  <span className="font-medium capitalize text-green-950">{describe(l.action)}</span>
                  <span className="text-muted">by {l.actor_id ? (names.get(l.actor_id) ?? "a team member") : "the system"}</span>
                </li>
              ))}
            </ol>
          )
        }
      </Async>
    </Card>
  );
}

const ENGINES: Record<string, { title: string; body: string }> = {
  reconciliation_model: { title: "Payment matching", body: "Suggests which invoice a bank credit pays. Suggestions always wait for a person to approve." },
  document_extractor: { title: "Document reading", body: "Reads uploaded invoices and receipts to pre-fill fields for review." },
  duplicate_detector: { title: "Duplicate check", body: "Flags invoices that look like ones you already have." },
};

function Engines() {
  const status = useEngineStatus();
  return (
    <Card>
      <CardHeader title="Smart matching" sub="Machine-learning helpers, and what CashBridge falls back to when one isn't available." />
      <Async query={status} skeleton={<SkeletonCard lines={4} />}>
        {() => (
          <ul className="flex flex-col gap-3">
            {Object.entries(status.data!).map(([key, s]) => (
              <li key={key} className="flex gap-3 rounded-control border border-divider p-4">
                <Cpu className="mt-0.5 size-5 shrink-0 text-green-700" aria-hidden />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="font-semibold text-green-950">{ENGINES[key]?.title ?? key}</p>
                    <Chip tone={s.available ? "paid" : "warn"} dot={!s.available}>
                      {s.available ? "Machine learning on" : "Using rule-based fallback"}
                    </Chip>
                  </div>
                  <p className="mt-1 text-[13px] text-muted">{ENGINES[key]?.body}</p>
                  <p className="mt-1 text-xs text-muted">
                    {s.available ? `Version ${s.model_version ?? s.version ?? "unknown"}` : s.configured ? `Not loaded: ${s.reason ?? "unknown reason"}` : "Not configured on this server."}
                    {key === "reconciliation_model" && s.available && !s.calibration_verified ? " · Scores rank candidates; they aren't calibrated probabilities." : ""}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Async>
    </Card>
  );
}
