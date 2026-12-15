import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import {
  DEMO_COOKIE,
  REFRESH_COOKIE,
  backendPost,
  clearSession,
  sessionResponse,
  unavailable,
} from "@/lib/server/backend";

/** Exchange the httpOnly refresh cookie for a new access token (refresh tokens rotate). */
export async function POST() {
  const jar = await cookies();
  if (jar.has(DEMO_COOKIE) && !jar.has(REFRESH_COOKIE)) {
    return NextResponse.json({ mode: "demo" });
  }
  const refresh = jar.get(REFRESH_COOKIE)?.value;
  if (!refresh) return NextResponse.json({ detail: "Not signed in" }, { status: 401 });
  const response = await backendPost("/auth/refresh", { refresh_token: refresh });
  if (!response) return unavailable();
  if (!response.ok) {
    return clearSession(NextResponse.json({ detail: "Your session has ended. Sign in again." }, { status: 401 }));
  }
  return sessionResponse(await response.json());
}
