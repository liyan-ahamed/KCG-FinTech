import { Suspense, type ReactNode } from "react";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid grid-cols-1 min-h-dvh lg:grid-cols-[1fr_480px]">
      <section className="on-dark hidden flex-col justify-between bg-green-900 p-12 text-white lg:flex" aria-hidden>
        <div className="flex items-center gap-2.5 text-lg font-bold">
          <svg viewBox="0 0 32 32" className="size-9">
            <rect width="32" height="32" rx="8" fill="#2A4E3A" />
            <path d="M8 19c3-6 13-6 16 0" stroke="#A8D8B5" strokeWidth="3" fill="none" strokeLinecap="round" />
            <path d="M8 23h16" stroke="#A8D8B5" strokeWidth="3" strokeLinecap="round" />
          </svg>
          CashBridge
        </div>
        <div className="max-w-md">
          <p className="text-[34px] font-bold leading-tight">Get paid, see ahead and decide safely.</p>
          <p className="mt-4 text-green-100">
            Invoices with payment links, automatic reconciliation, a cash forecast that tells you how many days of cash you have left, and a
            simulator for the big decisions.
          </p>
        </div>
        <p className="text-sm text-green-300">Payments run in Razorpay Test Mode — no real money moves.</p>
      </section>
      <main className="flex items-center justify-center bg-surface px-5 py-10">
        <Suspense fallback={null}>{children}</Suspense>
      </main>
    </div>
  );
}
