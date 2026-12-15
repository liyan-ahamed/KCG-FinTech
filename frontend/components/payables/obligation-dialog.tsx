"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { addDays } from "date-fns";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { MoneyInput } from "@/components/common/money-input";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/field";
import { Switch } from "@/components/ui/switch";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useCreateObligation } from "@/lib/api/finance";
import type { ObligationCreate } from "@/lib/api/types";
import { isoDate } from "@/lib/format";

const CATEGORIES: { value: ObligationCreate["category"]; label: string }[] = [
  { value: "salary", label: "Salaries" },
  { value: "rent", label: "Rent" },
  { value: "supplier", label: "Supplier payment" },
  { value: "utility", label: "Electricity & utilities" },
  { value: "loan_repayment", label: "Loan EMI" },
  { value: "tax", label: "GST / tax" },
  { value: "other", label: "Other" },
];

const schema = z.object({
  description: z.string().trim().min(2, "Say what this payment is for."),
  category: z.enum(["salary", "rent", "supplier", "utility", "loan_repayment", "tax", "other"]),
  amount_paise: z.number({ error: "Enter the amount." }).int().min(100, "Enter at least ₹1."),
  due_date: z.string().min(1, "Pick the date it's due."),
  recurrence: z.enum(["none", "weekly", "monthly"]),
  is_deferrable: z.boolean(),
});
type Values = z.infer<typeof schema>;

/** A planned outgoing payment (salary, rent, EMI…) that feeds the cash forecast. */
export function ObligationDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const create = useCreateObligation();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    mode: "onBlur",
    reValidateMode: "onChange",
    defaultValues: { description: "", category: "rent", amount_paise: undefined as unknown as number, due_date: isoDate(addDays(new Date(), 7)), recurrence: "monthly", is_deferrable: false },
  });
  const { errors } = form.formState;
  const send = async (v: Values, confirmDuplicate = false) => {
    try {
      await create.mutateAsync({ ...v, max_deferral_days: v.is_deferrable ? 15 : 0, confirm_not_duplicate: confirmDuplicate });
      toast.success(`${v.description} added to upcoming payments`);
      form.reset();
      onOpenChange(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && !confirmDuplicate) {
        toast.warning("A similar payment already exists.", { action: { label: "Add anyway", onClick: () => void send(v, true) } });
        return;
      }
      toast.error(errorMessage(error));
    }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Add upcoming payment" description="Salaries, rent, EMIs and other bills you know are coming.">
        <form onSubmit={form.handleSubmit((v) => send(v))} className="flex flex-col gap-4" noValidate>
          <Field label="What is it for?" error={errors.description?.message}>
            {(p) => <Input {...p} {...form.register("description")} placeholder="e.g. Warehouse rent" autoFocus />}
          </Field>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field label="Type">
              {(p) => (
                <Select {...p} {...form.register("category")}>
                  {CATEGORIES.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.label}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Amount" error={errors.amount_paise?.message}>
              {(p) => (
                <Controller
                  control={form.control}
                  name="amount_paise"
                  render={({ field }) => <MoneyInput {...p} value={field.value} onChange={(v) => field.onChange(v ?? undefined)} onBlur={field.onBlur} />}
                />
              )}
            </Field>
            <Field label="Due on" error={errors.due_date?.message}>
              {(p) => <Input {...p} type="date" {...form.register("due_date")} />}
            </Field>
            <Field label="Repeats">
              {(p) => (
                <Select {...p} {...form.register("recurrence")}>
                  <option value="none">Just once</option>
                  <option value="weekly">Every week</option>
                  <option value="monthly">Every month</option>
                </Select>
              )}
            </Field>
          </div>
          <Controller
            control={form.control}
            name="is_deferrable"
            render={({ field }) => (
              <div className="flex items-start justify-between gap-4">
                <label htmlFor="deferrable" className="text-sm">
                  <span className="block font-semibold text-green-950">Can be paid a little late</span>
                  <span className="text-muted">Lets the forecast suggest moving it by up to 15 days if cash is tight.</span>
                </label>
                <Switch id="deferrable" checked={field.value} onCheckedChange={field.onChange} />
              </div>
            )}
          />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Add payment
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export const CATEGORY_LABEL = Object.fromEntries(CATEGORIES.map((c) => [c.value, c.label])) as Record<string, string>;
