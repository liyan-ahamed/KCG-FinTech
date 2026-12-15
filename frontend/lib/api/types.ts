import type { components } from "./schema";

/** Aliases over the generated OpenAPI types (never hand-write response shapes). */
type S = components["schemas"];
export type Organization = S["OrganizationResponse"];
export type User = S["UserResponse"];
export type Invoice = S["InvoiceResponse"];
export type InvoiceDetail = S["InvoiceDetailResponse"];
export type InvoiceCreate = S["InvoiceCreate"];
export type Customer = S["CustomerResponse"];
export type CustomerCreate = S["CustomerCreate"];
export type PartyDetail = S["PartyDetailResponse"];
export type Supplier = S["SupplierResponse"];
export type Payment = S["PaymentOut"];
export type PaymentLink = S["PaymentLinkOut"];
export type PortalToken = S["PortalTokenIssued"];
export type Obligation = S["ObligationResponse"];
export type ObligationCreate = S["ObligationCreate"];
export type Dispute = S["StaffDisputeResponse"];
export type DisputeDetail = S["StaffDisputeDetail"];
export type Notification = S["NotificationResponse"];
export type AuditLog = S["AuditLogResponse"];
export type Membership = S["MembershipResponse"];
export type CashBalance = S["CashBalanceResponse"];
export type CashBalanceCreate = S["CashBalanceCreate"];
export type BankTransaction = S["BankTransactionOut"];
export type TransactionDetail = S["TransactionDetail"];
export type Recommendation = S["RecommendationOut"];
export type SimulationRequest = S["SimulationRequest"];

/** Display status the UI derives from the backend's lifecycle, payment and dispute fields. */
export type DisplayStatus =
  | "draft"
  | "issued"
  | "link_sent"
  | "partially_paid"
  | "paid"
  | "overdue"
  | "disputed"
  | "cancelled";

export function displayStatus(invoice: Invoice, opts: { hasLink?: boolean } = {}): DisplayStatus {
  if (invoice.status === "void") return "cancelled";
  if (invoice.status === "draft") return "draft";
  if (invoice.payment_status === "paid") return "paid";
  if (invoice.dispute_status === "open" || invoice.dispute_status === "reviewing") return "disputed";
  if (invoice.is_overdue) return "overdue";
  if (invoice.payment_status === "partially_paid") return "partially_paid";
  return opts.hasLink ? "link_sent" : "issued";
}
