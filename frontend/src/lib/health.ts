export function isHealthy(status: number, body: unknown): boolean {
  return status >= 200 && status < 300 && typeof body === "object" && body !== null
    && "status" in body && body.status === "ok";
}
