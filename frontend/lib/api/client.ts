import createClient, { type Middleware } from "openapi-fetch";

import { getAccessToken, getMode, refreshSession } from "@/lib/auth";

import { ApiError, toApiError } from "./errors";
import type { paths } from "./schema";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/**
 * Every request goes through here: demo sessions are answered by the in-browser sample
 * server; live sessions get a bearer token and one transparent retry after a 401.
 */
async function apiFetch(request: Request): Promise<Response> {
  if (getMode() === "demo") {
    const { handleMock } = await import("@/lib/mocks/server");
    return handleMock(request);
  }
  const attempt = async (retry: boolean): Promise<Response> => {
    const token = await getAccessToken();
    const headers = new Headers(request.headers);
    if (token) headers.set("authorization", `Bearer ${token}`);
    const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.clone().arrayBuffer();
    let response: Response;
    try {
      response = await fetch(request.url, { method: request.method, headers, body, credentials: "omit" });
    } catch {
      throw new ApiError("We couldn't reach CashBridge. Check your connection and try again.", 0);
    }
    if (response.status === 401 && retry) {
      await refreshSession();
      return attempt(false);
    }
    return response;
  };
  return attempt(true);
}

const correlation: Middleware = {
  onRequest({ request }) {
    request.headers.set("x-correlation-id", `web-${Date.now().toString(36)}`);
    return request;
  },
};

export const api = createClient<paths>({ baseUrl: API_URL, fetch: apiFetch });
api.use(correlation);

/** Turn an openapi-fetch result into data, throwing a friendly ApiError otherwise. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || !result.response.ok) throw toApiError(result.response, result.error);
  return result.data as T;
}
