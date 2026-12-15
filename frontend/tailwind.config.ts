import type { Config } from "tailwindcss";

// Tokens live as CSS variables in styles/globals.css (frontend.md §3); this maps them.
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        green: {
          950: "var(--green-950)", 900: "var(--green-900)", 800: "var(--green-800)",
          700: "var(--green-700)", 600: "var(--green-600)", 500: "var(--green-500)",
          300: "var(--green-300)", 200: "var(--green-200)", 100: "var(--green-100)",
          50: "var(--green-50)",
        },
        bg: "var(--bg)",
        surface: "var(--surface)",
        border: "var(--border)",
        divider: "var(--divider)",
        text: "var(--text)",
        muted: "var(--text-muted)",
        warn: { bg: "var(--warn-bg)", fg: "var(--warn-fg)" },
        danger: { bg: "var(--danger-bg)", fg: "var(--danger-fg)", dot: "var(--danger-dot)" },
        overdue: "var(--overdue-bar)",
      },
      borderRadius: { card: "16px", control: "10px" },
      fontFamily: { sans: ["Inter Variable", "Inter", "system-ui", "sans-serif"] },
      maxWidth: { content: "1240px" },
    },
  },
};

export default config;
