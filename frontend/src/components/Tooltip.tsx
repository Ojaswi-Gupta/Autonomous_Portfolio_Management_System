import type { ReactNode } from "react";

interface TooltipProps {
  text: string;
  position?: "top" | "bottom";
  align?: "center" | "right" | "left";
  children: ReactNode;
}

export function Tooltip({
  text,
  position = "top",
  align = "center",
  children,
}: TooltipProps) {
  const verticalCls = position === "bottom" ? "top-full mt-2" : "bottom-full mb-2";
  const alignCls =
    align === "right"
      ? "right-0"
      : align === "left"
        ? "left-0"
        : "left-1/2 -translate-x-1/2";

  return (
    <span className="group/tip relative inline-flex">
      {children}
      <span
        role="tooltip"
        className={`pointer-events-none absolute z-50 w-56 rounded-lg border border-[var(--border)] bg-[var(--accent-bg)] px-2.5 py-1.5 text-left text-[11px] leading-snug font-medium text-[var(--accent-fg)] opacity-0 shadow-xl transition-opacity duration-100 group-hover/tip:opacity-100 group-focus-within/tip:opacity-100 ${verticalCls} ${alignCls}`}
      >
        {text}
      </span>
    </span>
  );
}
