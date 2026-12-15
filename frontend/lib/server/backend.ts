import "server-only";

import { NextResponse } from "next/server";

import { DEMO_COOKIE, REFRESH_COOKIE } from "@/lib/session-cookies";

/** Backend base URL as seen from the Next.js server (may differ from the browser's URL). */
export const BACKEND_URL =
  process.env.API_INTERNAL_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const WEEK = 60 * 60 * 24 * 7;

export async function backendPost(
  path: string,
  body: unknown,
  headers: Record<string, string> = {},
): Promise<Response | null> {
  try {
    return await fetch(`${BACKEND_URL}/api/v1${path}`, {
      method: "POST",
      headers: { "content-type": "application/json", ...headers },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    return null;
  }
}

interface TokenPair {
  access_token: string;
  refresh_token: string;
  expires_in: number;
}

/** Keep the refresh token in an httpOnly cookie; hand only the short-lived access token to JS. */
export function sessionResponse(tokens: TokenPair): NextResponse {
  const response = NextResponse.json({
    mode: "live",
    access_token: tokens.access_token,
    expires_in: tokens.expires_in,
  });
  response.cookies.set(REFRESH_COOKIE, tokens.refresh_token, {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: WEEK,
  });
  response.cookies.delete(DEMO_COOKIE);
  return response;
}

export function clearSession(response: NextResponse): NextResponse {
  response.cookies.delete(REFRESH_COOKIE);
  response.cookies.delete(DEMO_COOKIE);
  return response;
}

export function unavailable(): NextResponse {
  return NextResponse.json(
    { detail: "We couldn't reach the CashBridge server. Check your connection and try again." },
    { status: 503 },
  );
}

export async function passError(response: Response): Promise<NextResponse> {
  const body = await response.json().catch(() => ({ detail: "Request failed" }));
  return NextResponse.json(body, { status: response.status });
}

export { DEMO_COOKIE, REFRESH_COOKIE, WEEK };
