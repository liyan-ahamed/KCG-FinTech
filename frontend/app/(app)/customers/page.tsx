import type { Metadata } from "next";

import { CustomersPage } from "@/components/customers/customers-page";

export const metadata: Metadata = { title: "Customers" };
export const instant = false;

export default function Page() {
  return <CustomersPage />;
}
