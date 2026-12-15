import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  // Playwright loads the dev server via 127.0.0.1; Next.js blocks dev resources from
  // other origins, which stops the page from hydrating in e2e tests.
  allowedDevOrigins: ["127.0.0.1"],
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
