/** API failures mapped to copy that never blames the user and always suggests a way forward. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function detailText(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: string; loc?: unknown[] };
    const field = Array.isArray(first.loc) ? String(first.loc[first.loc.length - 1]) : null;
    return first.msg ? `${field ? `${field.replace(/_/g, " ")}: ` : ""}${first.msg}` : null;
  }
  return null;
}

export function friendlyMessage(status: number, detail: unknown): string {
  const text = detailText(detail);
  switch (status) {
    case 0:
      return "We couldn't reach CashBridge. Check your connection and try again.";
    case 401:
      return "Your session has ended. Sign in again to continue.";
    case 403:
      return "Your role doesn't include this action. Ask an owner if you need access.";
    case 404:
      return "We couldn't find that. It may have been removed or belong to another business.";
    case 409:
      return text ?? "This changed since you opened it. Refresh and try again.";
    case 422:
    case 400:
      return text ? `Please check this: ${text}` : "Some details need another look.";
    case 502:
      return "Razorpay didn't respond as expected. Your data is saved — try again in a moment.";
    case 503:
      return text?.toLowerCase().includes("razorpay")
        ? "Payment links aren't set up on the server yet (Razorpay Test Mode keys missing)."
        : "This service is starting up or unavailable. Try again in a moment.";
    default:
      return status >= 500 ? "Something went wrong on our side. Your data is safe — try again." : (text ?? "Request failed.");
  }
}

export function toApiError(response: Response | undefined, body: unknown): ApiError {
  const status = response?.status ?? 0;
  const detail = body && typeof body === "object" && "detail" in body ? (body as { detail: unknown }).detail : body;
  return new ApiError(friendlyMessage(status, detail), status, detail);
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message) return error.message;
  return "Something went wrong. Try again.";
}
