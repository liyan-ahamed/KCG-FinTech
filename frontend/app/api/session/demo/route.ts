import { NextResponse } from "next/server";

import { DEMO_COOKIE, REFRESH_COOKIE, WEEK } from "@/lib/server/backend";

/** Demo mode: sample data served in the browser, no backend account needed. */
export async function POST() {
  const response = NextResponse.json({ mode: "demo" });
  response.cookies.set(DEMO_COOKIE, "1", { httpOnly: true, sameSite: "lax", path: "/", maxAge: WEEK });
  response.cookies.delete(REFRESH_COOKIE);
  return response;
}

export async function DELETE() {
  const response = new NextResponse(null, { status: 204 });
  response.cookies.delete(DEMO_COOKIE);
  return response;
}
