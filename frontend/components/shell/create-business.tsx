"use client";

import { Building2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/field";
import { useCreateOrganization } from "@/lib/api/admin";
import { errorMessage } from "@/lib/api/errors";

const slugify = (s: string) =>
  s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 60);

/** First-run: a signed-in user with no business yet. */
export function CreateBusiness() {
  const create = useCreateOrganization();
  const [name, setName] = useState("");
  const [error, setError] = useState<string>();
  return (
    <Card className="mx-auto mt-8 max-w-md">
      <span className="mb-4 flex size-12 items-center justify-center rounded-full bg-green-50 text-green-700">
        <Building2 className="size-5" aria-hidden />
      </span>
      <h1 className="text-xl font-bold text-green-950">Set up your business</h1>
      <p className="mt-1 text-sm text-muted">Name the business you invoice from. You&apos;ll be its owner and can invite your team later.</p>
      <form
        className="mt-5 flex flex-col gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          if (name.trim().length < 2) return setError("Enter your business name (at least 2 characters).");
          try {
            await create.mutateAsync({ name: name.trim(), slug: `${slugify(name)}-${Date.now().toString(36).slice(-4)}` });
            toast.success(`${name.trim()} is ready`);
          } catch (err) {
            toast.error(errorMessage(err));
          }
        }}
      >
        <Field label="Business name" error={error}>
          {(a) => (
            <Input
              {...a}
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                if (e.target.value.trim().length >= 2) setError(undefined);
              }}
              onBlur={() => name && name.trim().length < 2 && setError("Enter your business name (at least 2 characters).")}
            />
          )}
        </Field>
        <Button type="submit" loading={create.isPending}>
          Create business
        </Button>
      </form>
    </Card>
  );
}
