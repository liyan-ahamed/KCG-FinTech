/** Demo-only helper: pretend the customer paid on Razorpay's Test Mode page (no real call). */
export async function simulateDemoPayment(invoiceId: string, amountPaise: number): Promise<void> {
  const { handleMock } = await import("./server");
  const response = await handleMock(
    new Request(`http://demo.local/api/v1/__demo/pay/${invoiceId}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ amount_paise: amountPaise }),
    }),
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? "Demo payment failed");
  }
}
