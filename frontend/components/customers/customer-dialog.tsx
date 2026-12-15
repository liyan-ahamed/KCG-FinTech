"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/field";
import { errorMessage } from "@/lib/api/errors";
import { useCreateCustomer, useCreateSupplier } from "@/lib/api/customers";

const schema = z.object({
  name: z.string().trim().min(2, "Enter the business or person's name."),
  phone: z
    .string()
    .trim()
    .regex(/^(\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}$/, "Enter a 10-digit mobile number, like 98765 43210.")
    .or(z.literal("")),
  email: z.email("Enter an email like name@business.com.").or(z.literal("")),
  gstin: z
    .string()
    .trim()
    .toUpperCase()
    .regex(/^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]$/, "GSTIN is 15 characters, like 29ABCDE1234F1Z5.")
    .or(z.literal("")),
});
type Values = z.infer<typeof schema>;

/** Add a customer (or supplier) with only the fields that matter; name is the one required field. */
export function PartyDialog({
  open,
  onOpenChange,
  kind = "customer",
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  kind?: "customer" | "supplier";
  onCreated?: (party: { id: string; name: string }) => void;
}) {
  const createCustomer = useCreateCustomer();
  const createSupplier = useCreateSupplier();
  const mutation = kind === "customer" ? createCustomer : createSupplier;
  const form = useForm<Values>({ resolver: zodResolver(schema), mode: "onBlur", reValidateMode: "onChange", defaultValues: { name: "", phone: "", email: "", gstin: "" } });
  const { errors } = form.formState;
  const submit = form.handleSubmit(async (v) => {
    try {
      const party = await mutation.mutateAsync({ name: v.name, phone: v.phone || null, email: v.email || null, gstin: v.gstin || null });
      toast.success(`${party.name} added`);
      onCreated?.(party);
      form.reset();
      onOpenChange(false);
    } catch (error) {
      toast.error(errorMessage(error));
    }
  });
  const noun = kind === "customer" ? "customer" : "supplier";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title={`Add ${noun}`} description="Only the name is required. You can add the rest later.">
        <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
          <Field label="Name" error={errors.name?.message}>
            {(p) => <Input {...p} {...form.register("name")} autoFocus autoComplete="organization" />}
          </Field>
          <Field label="Mobile number" hint="Used for WhatsApp reminders" error={errors.phone?.message}>
            {(p) => <Input {...p} {...form.register("phone")} inputMode="tel" autoComplete="tel" placeholder="98765 43210" />}
          </Field>
          <Field label="Email (optional)" error={errors.email?.message}>
            {(p) => <Input {...p} {...form.register("email")} type="email" autoComplete="email" />}
          </Field>
          <Field label="GSTIN (optional)" error={errors.gstin?.message}>
            {(p) => <Input {...p} {...form.register("gstin")} autoCapitalize="characters" placeholder="29ABCDE1234F1Z5" />}
          </Field>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={mutation.isPending}>
              Add {noun}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
