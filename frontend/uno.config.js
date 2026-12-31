import { defineConfig, presetAttributify, presetUno } from "unocss";

export default defineConfig({
  presets: [presetUno(), presetAttributify()],
  shortcuts: {
    "mold-card":
      "bg-[var(--mold-surface)] border border-[var(--mold-border)] rounded-[var(--mold-radius-lg)] shadow-[var(--mold-shadow-xs)]",
    "mold-flex-between": "flex items-center justify-between gap-3",
  },
});
