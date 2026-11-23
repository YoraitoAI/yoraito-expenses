/** @type {import('tailwindcss').Config} */
// Colours come from the CSS variables in src/index.css, so light and dark are one definition.
const token = (name) => `var(--${name})`;

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: Object.fromEntries(
        ["ground", "surface", "ink", "muted", "rule", "faint", "action", "action-soft", "action-ink", "mark", "mark-ink", "ok", "ok-soft", "warn", "warn-soft", "bad", "bad-soft"].map((n) => [n, token(n)]),
      ),
      fontFamily: {
        sans: ['"Geist Variable"', "system-ui", "-apple-system", '"Segoe UI"', "sans-serif"],
        mono: ['"Geist Mono Variable"', "ui-monospace", "Menlo", "Consolas", "monospace"],
      },
      borderRadius: { card: "12px" },
    },
  },
  plugins: [],
};
