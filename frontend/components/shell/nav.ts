import {
  ArrowLeftRight,
  Bot,
  FileText,
  Home,
  LineChart,
  MessageSquareWarning,
  Receipt,
  Settings,
  SlidersHorizontal,
  Users,
  type LucideIcon,
} from "lucide-react";

import { can, type Role } from "@/lib/auth";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  group: "main" | "insights" | "bottom";
  visible?: (role: Role | null) => boolean;
}

export const NAV: NavItem[] = [
  { href: "/", label: "Home", icon: Home, group: "main" },
  { href: "/invoices", label: "Invoices", icon: FileText, group: "main" },
  { href: "/payments", label: "Payments", icon: ArrowLeftRight, group: "main" },
  { href: "/customers", label: "Customers", icon: Users, group: "main" },
  { href: "/payables", label: "Payables", icon: Receipt, group: "main" },
  { href: "/forecast", label: "Cash forecast", icon: LineChart, group: "insights" },
  { href: "/simulator", label: "What-if simulator", icon: SlidersHorizontal, group: "insights", visible: can.simulate },
  { href: "/disputes", label: "Disputes", icon: MessageSquareWarning, group: "insights" },
  { href: "/assistant", label: "Assistant", icon: Bot, group: "insights" },
  { href: "/settings", label: "Settings", icon: Settings, group: "bottom", visible: can.manageSettings },
];

export function visibleNav(role: Role | null) {
  return NAV.filter((item) => !item.visible || item.visible(role));
}

export function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}
