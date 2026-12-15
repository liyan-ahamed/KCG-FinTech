"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { addDays } from "date-fns";
import { Plus, Trash2, UserPlus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { Controller, useFieldArray, useForm, useWatch } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { MoneyInput } from "@/components/common/money-input";
import { PageHeader } from "@/components/common/page-header";
import { PartyDialog } from "@/components/customers/customer-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { IconButton } from "@/components/ui/icon-button";
import { Switch } from "@/components/ui/switch";
import { useCustomers, useSuppliers } from "@/lib/api/customers";
import { errorMessage } from "@/lib/api/errors";
import { useCreateInvoice, useCreatePaymentLink, useInvoices, useIssueInvoice } from "@/lib/api/invoices";
import { useOrg } from "@/lib/api/org";
import { formatINR, isoDate } from "@/lib/format";

const GST = [0, 5, 12, 18, 28];

const item = z.object({
  description: z.string().trim().min(1, "Describe what you sold."),
  quantity: z.number({ error: "Enter a quantity." }).int("Use a whole number.").min(1, "At least 1."),
  unit_price_paise: z.number({ error: "Enter a price." }).int().min(1, "Enter a price above ₹0."),
  gst: z.number(),
});

const schema = z
  .object({
    party_id: z.string().min(1, "Choose who this invoice is for."),
    number: z.string().trim().min(1, "Give the invoice a number.").max(40),
    issue_date: z.string().min(1, "Pick the invoice date."),
    due_date: z.string().min(1, "Pick a due date."),
    items: z.array(item).min(1),
    notes: z.string().max(1000).optional(),
    accept_partial: z.boolean(),
  })
  .refine((v) => v.due_date >= v.issue_date, { path: ["due_date"], message: "The due date can't be before the invoice date." });

type Values = z.infer<typeof schema>;

function lineTotal(i: { quantity?: number; unit_price_paise?: number; gst?: number }) {
  const taxable = (i.quantity || 0) * (i.unit_price_paise || 0);
  const tax = Math.floor((taxable * (i.gst ?? 0) * 100 + 5_000) / 10_000);
  return { taxable, tax, total: taxable + tax };
}

function nextNumber(existing: string[], kind: "receivable" | "payable") {
  const prefix = kind === "receivable" ? `INV-${new Date().getFullYear()}-` : `BILL-${new Date().getFullYear()}-`;
  let max = 0;
  for (const n of existing) {
    const m = n.match(/(\d+)\s*$/);
    if (n.startsWith(prefix) && m) max = Math.max(max, Number(m[1]));
  }
  return `${prefix}${String(max + 1).padStart(3, "0")}`;
}

export function InvoiceForm({ kind = "receivable", onDone }: { kind?: "receivable" | "payable"; onDone?: (id: string) => void }) {
  const router = useRouter();
  const { orgId } = useOrg();
  const customers = useCustomers();
  const suppliers = useSuppliers();
  const parties = kind === "receivable" ? customers : suppliers;
  const invoices = useInvoices({ kind });
  const create = useCreateInvoice();
  const issue = useIssueInvoice();
  const link = useCreatePaymentLink();
  const [adding, setAdding] = useState(false);
  const draftKey = `cb.draft.${kind}.${orgId}`;
  const today = isoDate(new Date());

  const form = useForm<Values>({
    resolver: zodResolver(schema),
    mode: "onBlur",
    reValidateMode: "onChange",
    defaultValues: {
      party_id: "",
      number: "",
      issue_date: today,
      due_date: isoDate(addDays(new Date(), 30)),
      items: [{ description: "", quantity: 1, unit_price_paise: undefined as unknown as number, gst: 18 }],
      notes: "",
      accept_partial: true,
    },
  });
  const { fields, append, remove } = useFieldArray({ control: form.control, name: "items" });
  const { errors } = form.formState;

  // Restore a saved draft once, then keep saving as the user types.
  useEffect(() => {
    const raw = typeof window !== "undefined" ? localStorage.getItem(draftKey) : null;
    if (raw) {
      try {
        form.reset({ ...form.getValues(), ...JSON.parse(raw) });
        toast("Restored your unsaved invoice", { action: { label: "Start over", onClick: () => { localStorage.removeItem(draftKey); form.reset(); } } });
      } catch {
        localStorage.removeItem(draftKey);
      }
    }
    const sub = form.watch((values) => localStorage.setItem(draftKey, JSON.stringify(values)));
    return () => sub.unsubscribe();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey]);

  // Suggest the next invoice number once existing numbers are known.
  useEffect(() => {
    if (invoices.data && !form.getValues("number")) form.setValue("number", nextNumber(invoices.data.map((i) => i.number), kind));
  }, [invoices.data, form, kind]);

  const watched = useWatch({ control: form.control, name: "items" });
  const totals = useMemo(() => {
    const lines = (watched ?? []).map(lineTotal);
    return { subtotal: lines.reduce((s, l) => s + l.taxable, 0), tax: lines.reduce((s, l) => s + l.tax, 0), total: lines.reduce((s, l) => s + l.total, 0) };
  }, [watched]);

  const save = (andIssue: boolean) =>
    form.handleSubmit(async (v) => {
      try {
        const invoice = await create.mutateAsync({
          kind,
          number: v.number.trim(),
          customer_id: kind === "receivable" ? v.party_id : null,
          supplier_id: kind === "payable" ? v.party_id : null,
          issue_date: v.issue_date,
          due_date: v.due_date,
          notes: v.notes?.trim() || null,
          items: v.items.map((i) => ({ description: i.description.trim(), quantity: i.quantity, unit_price_paise: i.unit_price_paise, discount_paise: 0, tax_rate_bps: i.gst * 100 })),
        });
        localStorage.removeItem(draftKey);
        if (andIssue) {
          await issue.mutateAsync(invoice.id);
          if (kind === "receivable") {
            try {
              await link.mutateAsync({ id: invoice.id, accept_partial: v.accept_partial });
            } catch (error) {
              toast.warning(`Invoice issued, but the payment link wasn't created: ${errorMessage(error)}`);
            }
          }
          toast.success(`${invoice.number} issued`);
        } else {
          toast.success(`${invoice.number} saved as a draft`);
        }
        if (onDone) onDone(invoice.id);
        else router.push(`/invoices/${invoice.id}`);
      } catch (error) {
        toast.error(errorMessage(error));
      }
    });

  const busy = create.isPending || issue.isPending || link.isPending;
  const noun = kind === "receivable" ? "customer" : "supplier";

  return (
    <div className={onDone ? "" : "mx-auto max-w-3xl"}>
      {onDone ? null : <PageHeader title="New invoice" sub="Saved on this device as you type, until you save it." />}
      <form onSubmit={save(true)} noValidate className="flex flex-col gap-5">
        <Card>
          <CardHeader title="Details" />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label={kind === "receivable" ? "Customer" : "Supplier"} error={errors.party_id?.message} className="sm:col-span-2">
              {(p) => (
                <div className="flex gap-2">
                  <Select {...p} {...form.register("party_id")} className="flex-1">
                    <option value="">{parties.isLoading ? "Loading…" : `Choose a ${noun}`}</option>
                    {(parties.data ?? []).map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </Select>
                  <Button variant="secondary" onClick={() => setAdding(true)}>
                    <UserPlus /> <span className="hidden sm:inline">Add {noun}</span>
                    <span className="sr-only sm:hidden">Add {noun}</span>
                  </Button>
                </div>
              )}
            </Field>
            <Field label={kind === "receivable" ? "Invoice number" : "Bill number"} error={errors.number?.message}>
              {(p) => <Input {...p} {...form.register("number")} autoComplete="off" />}
            </Field>
            <Field label="Invoice date" error={errors.issue_date?.message}>
              {(p) => <Input {...p} type="date" {...form.register("issue_date")} />}
            </Field>
            <Field label="Due date" error={errors.due_date?.message} className="sm:col-span-2">
              {(p) => (
                <div className="flex flex-wrap items-center gap-2">
                  <Input {...p} type="date" {...form.register("due_date")} className="w-auto" />
                  {[15, 30, 45].map((d) => (
                    <Button
                      key={d}
                      size="sm"
                      variant="soft"
                      onClick={() => form.setValue("due_date", isoDate(addDays(new Date(form.getValues("issue_date") || today), d)), { shouldValidate: true })}
                    >
                      {d} days
                    </Button>
                  ))}
                </div>
              )}
            </Field>
          </div>
        </Card>

        <Card>
          <CardHeader title="Items" />
          <ul className="flex flex-col gap-4">
            {fields.map((f, index) => {
              const e = errors.items?.[index];
              return (
                <li key={f.id} className="grid grid-cols-1 gap-3 rounded-control border border-divider p-3 sm:grid-cols-[minmax(0,1fr)_80px_150px_96px_44px] sm:items-start sm:border-0 sm:p-0">
                  <Field label="Description" error={e?.description?.message}>
                    {(p) => <Input {...p} {...form.register(`items.${index}.description`)} placeholder="e.g. Cotton fabric, 50 m" />}
                  </Field>
                  <Field label="Qty" error={e?.quantity?.message}>
                    {(p) => <Input {...p} inputMode="numeric" type="number" min={1} {...form.register(`items.${index}.quantity`, { valueAsNumber: true })} />}
                  </Field>
                  <Field label="Price (each)" error={e?.unit_price_paise?.message}>
                    {(p) => (
                      <Controller
                        control={form.control}
                        name={`items.${index}.unit_price_paise`}
                        render={({ field }) => <MoneyInput {...p} value={field.value} onChange={(v) => field.onChange(v ?? undefined)} onBlur={field.onBlur} placeholder="0" />}
                      />
                    )}
                  </Field>
                  <Field label="GST">
                    {(p) => (
                      <Select {...p} {...form.register(`items.${index}.gst`, { valueAsNumber: true })}>
                        {GST.map((g) => (
                          <option key={g} value={g}>
                            {g}%
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                  <div className="flex items-end justify-between sm:block sm:pt-[26px]">
                    <span className="tabular text-sm text-muted sm:hidden">{formatINR(lineTotal(watched?.[index] ?? {}).total)}</span>
                    <IconButton label={`Remove item ${index + 1}`} onClick={() => remove(index)} disabled={fields.length === 1}>
                      <Trash2 />
                    </IconButton>
                  </div>
                </li>
              );
            })}
          </ul>
          <Button variant="soft" className="mt-4" onClick={() => append({ description: "", quantity: 1, unit_price_paise: undefined as unknown as number, gst: 18 })}>
            <Plus /> Add item
          </Button>
          <dl className="tabular mt-5 ml-auto flex max-w-xs flex-col gap-1.5 border-t border-divider pt-4 text-sm">
            <div className="flex justify-between">
              <dt className="text-muted">Subtotal</dt>
              <dd>{formatINR(totals.subtotal)}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-muted">GST</dt>
              <dd>{formatINR(totals.tax)}</dd>
            </div>
            <div className="flex justify-between text-base font-bold text-green-950" aria-live="polite">
              <dt>Total</dt>
              <dd>{formatINR(totals.total)}</dd>
            </div>
          </dl>
        </Card>

        <Card>
          <CardHeader title="Payment" />
          {kind === "receivable" ? (
            <Controller
              control={form.control}
              name="accept_partial"
              render={({ field }) => (
                <div className="flex items-start justify-between gap-4">
                  <label htmlFor="accept-partial" className="text-sm">
                    <span className="block font-semibold text-green-950">Allow part payments</span>
                    <span id="accept-partial-hint" className="text-muted">Customers can pay some now and the rest later through the same link.</span>
                  </label>
                  <Switch id="accept-partial" aria-describedby="accept-partial-hint" checked={field.value} onCheckedChange={field.onChange} />
                </div>
              )}
            />
          ) : null}
          <Field label="Notes (optional)" hint="Shown on the invoice" className="mt-4">
            {(p) => <Textarea {...p} rows={3} {...form.register("notes")} />}
          </Field>
        </Card>

        <div className="sticky bottom-[76px] z-10 flex flex-wrap items-center justify-between gap-3 rounded-card border border-border bg-surface p-3 shadow-sm md:bottom-4">
          <p className="tabular text-sm">
            Total <span className="font-bold text-green-950">{formatINR(totals.total)}</span>
          </p>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={save(false)} disabled={busy}>
              Save draft
            </Button>
            <Button type="submit" loading={busy}>
              {kind === "receivable" ? "Issue invoice" : "Record bill"}
            </Button>
          </div>
        </div>
      </form>
      <PartyDialog
        open={adding}
        onOpenChange={setAdding}
        kind={kind === "receivable" ? "customer" : "supplier"}
        onCreated={(c) => form.setValue("party_id", c.id, { shouldValidate: true })}
      />
    </div>
  );
}
