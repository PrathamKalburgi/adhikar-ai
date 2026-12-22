import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-figtree)", "system-ui", "sans-serif"],
        display: ["var(--font-figtree)", "system-ui", "sans-serif"],
        mono: ["var(--font-ibm-mono)", "ui-monospace", "monospace"],
      },
      colors: {
        bg: {
          primary: "#080a0e",
          secondary: "#0c0f15",
          surface: "#10141c",
          elevated: "#161b25",
          border: "rgba(226, 232, 244, 0.08)",
          "border-light": "rgba(226, 232, 244, 0.16)",
        },
        amber: {
          glow: "#e89d24",
          dim: "#c27d12",
          muted: "rgba(232, 157, 36, 0.42)",
          subtle: "rgba(232, 157, 36, 0.11)",
        },
        verdict: {
          green: "#2dd4bf",
          yellow: "#e8b44c",
          red: "#f27474",
          blue: "#7ab8f5",
          "green-bg": "rgba(45, 212, 191, 0.10)",
          "yellow-bg": "rgba(232, 180, 76, 0.10)",
          "red-bg": "rgba(242, 116, 116, 0.10)",
          "blue-bg": "rgba(122, 184, 245, 0.10)",
        },
        ink: {
          primary: "#e8ecf2",
          secondary: "#9aa3b2",
          muted: "#6f7989",
          dim: "#4a5363",
        },
      },
      keyframes: {
        fadeIn: {
          "0%": { opacity: "0", transform: "translateY(4px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        shimmer: {
          "0%": { backgroundPosition: "-200% 0" },
          "100%": { backgroundPosition: "200% 0" },
        },
      },
      animation: {
        "fade-in": "fadeIn 0.22s cubic-bezier(0.23, 1, 0.32, 1) forwards",
        shimmer: "shimmer 1.8s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};

export default config;
