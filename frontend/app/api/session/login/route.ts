import { backendPost, passError, sessionResponse, unavailable } from "@/lib/server/backend";

export async function POST(request: Request) {
  const body = await request.json().catch(() => null);
  if (!body || typeof body.email !== "string" || typeof body.password !== "string") {
    return Response.json({ detail: "Enter your email and password." }, { status: 422 });
  }
  const response = await backendPost("/auth/login", { email: body.email, password: body.password });
  if (!response) return unavailable();
  if (!response.ok) return passError(response);
  return sessionResponse(await response.json());
}
