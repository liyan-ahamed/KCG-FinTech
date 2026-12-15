import "@fontsource-variable/inter";
import "@/styles/globals.css";

import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { Providers } from "./providers";

export const metadata: Metadata = {
  title: { default: "CashBridge", template: "%s · CashBridge" },
  description: "Get paid, see ahead and decide safely.",
};

export const viewport: Viewport = { themeColor: "#1e3b2c" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en-IN">
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
