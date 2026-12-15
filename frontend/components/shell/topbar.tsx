"use client";

import { formatDistanceToNow } from "date-fns";
import { Bell, Bot, Check, ChevronDown, CircleHelp, LogOut, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { forwardRef, useState } from "react";

import { ChatPanel } from "@/components/assistant/chat-panel";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { Dialog, DialogContent, SheetContent } from "@/components/ui/dialog";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { Input } from "@/components/ui/field";
import { IconButton } from "@/components/ui/icon-button";
import { useMe } from "@/lib/api/admin";
import { useMarkNotificationRead, useNotifications } from "@/lib/api/notifications";
import { useOrg } from "@/lib/api/org";
import { can, getMode, logout, ROLE_LABEL } from "@/lib/auth";

export const SearchBox = forwardRef<HTMLInputElement, { compact?: boolean }>(({ compact }, ref) => {
  const router = useRouter();
  const [value, setValue] = useState("");
  return (
    <form
      role="search"
      className={compact ? "relative flex-1" : "relative w-full max-w-md"}
      onSubmit={(e) => {
        e.preventDefault();
        router.push(`/invoices?q=${encodeURIComponent(value.trim())}`);
      }}
    >
      <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
      <Input
        ref={ref}
        type="search"
        aria-label="Search invoices and customers"
        placeholder="Search invoices, customers…"
        className="bg-bg pl-9 pr-10"
        value={value}
        onChange={(e) => setValue(e.target.value)}
      />
      {compact ? null : (
        <kbd className="pointer-events-none absolute right-3 top-1/2 hidden -translate-y-1/2 rounded border border-border bg-surface px-1.5 text-[11px] text-muted sm:block">/</kbd>
      )}
    </form>
  );
});
SearchBox.displayName = "SearchBox";

export function Notifications() {
  const query = useNotifications();
  const markRead = useMarkNotificationRead();
  const unread = (query.data ?? []).filter((n) => !n.read_at).length;
  return (
    <Dropdown>
      <DropdownTrigger asChild>
        <IconButton label={unread ? `Notifications, ${unread} unread` : "Notifications"}>
          <Bell />
          {unread ? (
            <span className="absolute right-2 top-2 flex size-4 items-center justify-center rounded-full bg-danger-dot text-[10px] font-bold text-white" aria-hidden>
              {unread}
            </span>
          ) : null}
        </IconButton>
      </DropdownTrigger>
      <DropdownContent className="w-80">
        <DropdownLabel>Notifications</DropdownLabel>
        {(query.data ?? []).length === 0 ? <p className="px-3 py-4 text-sm text-muted">You&apos;re all caught up.</p> : null}
        {(query.data ?? []).slice(0, 8).map((n) => (
          <DropdownItem key={n.id} onSelect={() => !n.read_at && markRead.mutate(n.id)} className="items-start py-2.5">
            <span className={`mt-1.5 size-2 shrink-0 rounded-full ${n.read_at ? "bg-transparent" : "bg-green-500"}`} aria-hidden />
            <span className="min-w-0">
              <span className="block font-medium">{n.title}</span>
              <span className="block text-xs text-muted">{n.body}</span>
              <span className="block text-xs text-muted">
                {formatDistanceToNow(new Date(n.created_at), { addSuffix: true })}
                {n.read_at ? "" : " · Mark as read"}
              </span>
            </span>
          </DropdownItem>
        ))}
      </DropdownContent>
    </Dropdown>
  );
}

export function OrgSwitcher({ compact }: { compact?: boolean }) {
  const { orgs, org, role, switchOrg } = useOrg();
  const me = useMe();
  const router = useRouter();
  return (
    <Dropdown>
      <DropdownTrigger className="flex min-h-11 max-w-56 items-center gap-2 rounded-control px-2 text-left hover:bg-green-50">
        <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-green-100 text-xs font-bold text-green-900" aria-hidden>
          {(org?.name ?? "?").slice(0, 2).toUpperCase()}
        </span>
        <span className={compact ? "min-w-0" : "hidden min-w-0 sm:block"}>
          <span className="block truncate text-sm font-semibold">{org?.name ?? "No business"}</span>
          {role ? <span className="block text-xs text-muted">{ROLE_LABEL[role]}</span> : null}
        </span>
        <ChevronDown className="size-4 shrink-0 text-muted" aria-hidden />
        <span className="sr-only">Switch business or sign out</span>
      </DropdownTrigger>
      <DropdownContent>
        <DropdownLabel>Signed in as {me.data?.full_name ?? "…"}</DropdownLabel>
        {orgs.map((o) => (
          <DropdownItem key={o.id} onSelect={() => switchOrg(o.id)}>
            <span className="flex-1 truncate">{o.name}</span>
            {o.role ? <Chip tone={o.id === org?.id ? "dark" : "neutral"}>{ROLE_LABEL[o.role as keyof typeof ROLE_LABEL] ?? o.role}</Chip> : null}
            {o.id === org?.id ? <Check className="size-4 text-green-700" aria-label="Current" /> : null}
          </DropdownItem>
        ))}
        <DropdownSeparator />
        <DropdownItem
          onSelect={async () => {
            await logout();
            router.replace("/login");
          }}
        >
          <LogOut className="size-4" aria-hidden /> {getMode() === "demo" ? "Exit demo" : "Sign out"}
        </DropdownItem>
      </DropdownContent>
    </Dropdown>
  );
}

function HelpDialog() {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <IconButton label="Help and shortcuts" onClick={() => setOpen(true)}>
        <CircleHelp />
      </IconButton>
      <DialogContent title="Help and shortcuts">
        <dl className="grid grid-cols-[auto,1fr] gap-x-4 gap-y-2 text-sm">
          {[
            ["/", "Search invoices and customers"],
            ["N", "New invoice"],
            ["Esc", "Close dialogs and panels"],
          ].map(([key, text]) => (
            <div key={key} className="contents">
              <dt>
                <kbd className="rounded border border-border bg-bg px-2 py-0.5 font-sans text-xs">{key}</kbd>
              </dt>
              <dd className="text-muted">{text}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-5 text-sm text-muted">
          Payments run in Razorpay <strong>Test Mode</strong>: customers pay on Razorpay&apos;s hosted page and CashBridge never sees card or
          UPI details. Invoices update themselves when Razorpay&apos;s signed webhook arrives.
        </p>
      </DialogContent>
    </Dialog>
  );
}

function AssistantSlideOver() {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <IconButton label="Ask the assistant" onClick={() => setOpen(true)}>
        <Bot />
      </IconButton>
      {open ? (
        <SheetContent title="Assistant" description="Answers from your CashBridge data">
          <ChatPanel compact />
        </SheetContent>
      ) : null}
    </Dialog>
  );
}

export const Topbar = forwardRef<HTMLInputElement>((_, searchRef) => {
  const { role } = useOrg();
  return (
    <header className="sticky top-0 z-20 hidden h-16 items-center gap-3 border-b border-border bg-surface px-6 md:flex lg:px-8">
      <SearchBox ref={searchRef} />
      <div className="ml-auto flex items-center gap-1">
        {can.write(role) ? (
          <Button asChild className="mr-2">
            <Link href="/invoices/new" aria-keyshortcuts="n">
              <Plus /> New invoice
            </Link>
          </Button>
        ) : null}
        <Notifications />
        <AssistantSlideOver />
        <HelpDialog />
        <OrgSwitcher />
      </div>
    </header>
  );
});
Topbar.displayName = "Topbar";

/** Mobile header: org + search + bell. */
export function MobileHeader() {
  const [searching, setSearching] = useState(false);
  return (
    <header className="sticky top-0 z-20 flex h-14 items-center gap-1 border-b border-border bg-surface px-2 md:hidden">
      {searching ? (
        <SearchBox compact />
      ) : (
        <div className="min-w-0 flex-1">
          <OrgSwitcher compact />
        </div>
      )}
      <IconButton label={searching ? "Close search" : "Search"} onClick={() => setSearching((s) => !s)}>
        <Search />
      </IconButton>
      <Notifications />
    </header>
  );
}
