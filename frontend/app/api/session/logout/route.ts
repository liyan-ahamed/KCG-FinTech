import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { REFRESH_COOKIE, backendPost, clearSession } from "@/lib/server/backend";

export async function POST(request: Request) {
  const jar = await cookies();
  const refresh = jar.get(REFRESH_COOKIE)?.value;
  const authorization = request.headers.get("authorization");
  if (refresh && authorization) {
    // Revokes the refresh-token family server side; failures still clear the browser session.
    await backendPost("/auth/logout", { refresh_token: refresh }, { authorization });
  }
  return clearSession(new NextResponse(null, { status: 204 }));
}
