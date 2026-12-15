"use client";

import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/field";

/** Destructive confirmation that names the item (§5.10). Optional required reason. */
export function ConfirmDialog({
  trigger,
  itemName,
  verb,
  consequence,
  reasonLabel,
  onConfirm,
}: {
  trigger: ReactNode;
  itemName: string;
  verb: string;
  consequence: string;
  reasonLabel?: string;
  onConfirm: (reason: string) => Promise<unknown>;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <span onClick={() => setOpen(true)}>{trigger}</span>
      <DialogContent title={`${verb} ${itemName}?`} description={consequence}>
        <form
          className="flex flex-col gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            if (reasonLabel && !reason.trim()) {
              setError("Add a short reason so the audit log explains this.");
              return;
            }
            setBusy(true);
            try {
              await onConfirm(reason.trim());
              setOpen(false);
            } catch {
              /* the caller shows the error toast */
            } finally {
              setBusy(false);
            }
          }}
        >
          {reasonLabel ? (
            <Field label={reasonLabel} error={error}>
              {(a) => (
                <Input
                  {...a}
                  value={reason}
                  onChange={(e) => {
                    setReason(e.target.value);
                    if (e.target.value.trim()) setError(undefined);
                  }}
                />
              )}
            </Field>
          ) : null}
          <div className="flex justify-end gap-2">
            <DialogClose asChild>
              <Button variant="secondary">Keep {itemName}</Button>
            </DialogClose>
            <Button type="submit" variant="danger" loading={busy}>
              {verb} {itemName}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
