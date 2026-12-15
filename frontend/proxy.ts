import { NextResponse, type NextRequest } from "next/server";

import { DEMO_COOKIE, REFRESH_COOKIE } from "@/lib/session-cookies";

const PUBLIC = ["/login", "/signup"];

/** Route guard: no session cookie → /login. Authorization itself is enforced by the API. */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const hasSession = request.cookies.has(REFRESH_COOKIE) || request.cookies.has(DEMO_COOKIE);
  if (PUBLIC.includes(pathname)) {
    return hasSession ? NextResponse.redirect(new URL("/", request.url)) : NextResponse.next();
  }
  if (!hasSession) {
    const url = new URL("/login", request.url);
    if (pathname !== "/") url.searchParams.set("next", pathname + search);
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|icon.svg|robots.txt).*)"],
};
