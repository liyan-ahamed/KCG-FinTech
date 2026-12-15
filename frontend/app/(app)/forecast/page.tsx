import type { Metadata } from "next";

import { ForecastPage } from "@/components/forecast/forecast-page";

export const metadata: Metadata = { title: "Cash forecast" };
export const instant = false;

export default function Page() {
  return <ForecastPage />;
}
