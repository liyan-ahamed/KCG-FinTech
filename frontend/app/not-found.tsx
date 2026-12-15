import Link from "next/link";

export default function NotFound() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-bg px-6 text-center">
      <p className="caps text-muted">Page not found</p>
      <h1 className="text-2xl font-bold text-green-950">We couldn&apos;t find that page</h1>
      <p className="max-w-sm text-sm text-muted">The link may be old, or the page may have moved. Your data is safe.</p>
      <Link href="/" className="inline-flex min-h-11 items-center rounded-control bg-green-700 px-4 text-sm font-semibold text-white hover:bg-green-600">
        Go to Home
      </Link>
    </main>
  );
}
