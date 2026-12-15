"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Sparkles } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { registerUser } from "@/lib/api/admin";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { login, startDemo } from "@/lib/auth";

const loginSchema = z.object({
  email: z.string().trim().email("Enter an email like name@business.in"),
  password: z.string().min(1, "Enter your password"),
});
const signupSchema = z.object({
  full_name: z.string().trim().min(2, "Enter your name"),
  email: z.string().trim().email("Enter an email like name@business.in"),
  password: z.string().min(12, "Use at least 12 characters").max(128, "Use at most 128 characters"),
});

function safeNext(next: string | null) {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const params = useSearchParams();
  const [serverError, setServerError] = useState<string>();
  const [demoBusy, setDemoBusy] = useState(false);
  const signup = mode === "signup";
  const form = useForm<z.infer<typeof signupSchema>>({
    // Validate on blur, re-validate as soon as the user fixes a field (§5.5).
    mode: "onBlur",
    reValidateMode: "onChange",
    resolver: zodResolver((signup ? signupSchema : loginSchema) as typeof signupSchema),
    defaultValues: { full_name: "", email: "", password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  const onSubmit = form.handleSubmit(async (values) => {
    setServerError(undefined);
    try {
      if (signup) await registerUser({ email: values.email, full_name: values.full_name, password: values.password });
      await login(values.email, values.password);
      router.replace(safeNext(params.get("next")));
    } catch (error) {
      setServerError(
        signup && error instanceof ApiError && error.status === 409
          ? "An account with this email already exists. Sign in instead."
          : errorMessage(error),
      );
    }
  });

  return (
    <div className="w-full max-w-sm">
      <h1 className="text-[26px] font-bold text-green-950">{signup ? "Create your account" : "Welcome back"}</h1>
      <p className="mt-1 text-sm text-muted">{signup ? "Start invoicing and forecasting in minutes." : "Sign in to see your cash position."}</p>
      <form className="mt-7 flex flex-col gap-4" onSubmit={onSubmit} noValidate>
        {signup ? (
          <Field label="Your name" error={errors.full_name?.message}>
            {(a) => <Input {...a} autoComplete="name" {...form.register("full_name")} />}
          </Field>
        ) : null}
        <Field label="Email" error={errors.email?.message}>
          {(a) => <Input {...a} type="email" autoComplete="email" {...form.register("email")} />}
        </Field>
        <Field label="Password" hint={signup ? "At least 12 characters" : undefined} error={errors.password?.message}>
          {(a) => <Input {...a} type="password" autoComplete={signup ? "new-password" : "current-password"} {...form.register("password")} />}
        </Field>
        {serverError ? (
          <p role="alert" className="rounded-control bg-danger-bg px-3 py-2.5 text-sm text-danger-fg">
            {serverError}
          </p>
        ) : null}
        <Button type="submit" loading={isSubmitting}>
          {signup ? "Create account" : "Sign in"}
        </Button>
      </form>
      <div className="my-6 flex items-center gap-3 text-xs text-muted">
        <span className="h-px flex-1 bg-divider" /> or <span className="h-px flex-1 bg-divider" />
      </div>
      <Button
        variant="soft"
        className="w-full"
        loading={demoBusy}
        onClick={async () => {
          setDemoBusy(true);
          try {
            await startDemo();
            router.replace("/");
          } catch (error) {
            setServerError(errorMessage(error));
            setDemoBusy(false);
          }
        }}
      >
        <Sparkles /> Explore with demo data
      </Button>
      <p className="mt-6 text-center text-sm text-muted">
        {signup ? "Already have an account? " : "New to CashBridge? "}
        <Link href={signup ? "/login" : "/signup"} className="font-semibold text-green-700 hover:underline">
          {signup ? "Sign in" : "Create an account"}
        </Link>
      </p>
    </div>
  );
}
