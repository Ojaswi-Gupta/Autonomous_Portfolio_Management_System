import { X } from "lucide-react";

export type ToastTone = "success" | "info" | "error";

export interface ToastMessage {
  id: number;
  tone: ToastTone;
  title: string;
  detail?: string;
}

interface ToastBannerProps {
  toasts: ToastMessage[];
  onDismiss: (id: number) => void;
}

export function ToastBanner({ toasts, onDismiss }: ToastBannerProps) {
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed top-[4.5rem] left-1/2 z-50 flex w-full max-w-md -translate-x-1/2 flex-col gap-2 px-4"
    >
      {toasts.map((t) => {
        const dotCls =
          t.tone === "success"
            ? "bg-emerald-500"
            : t.tone === "error"
              ? "bg-rose-500"
              : "bg-amber-400";
        return (
          <div
            key={t.id}
            role="status"
            className="pointer-events-auto flex items-start justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)]/95 px-4 py-3 shadow-2xl backdrop-blur"
          >
            <div className="flex items-start gap-2.5">
              <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${dotCls}`} />
              <div>
                <div className="text-xs font-semibold text-[var(--text-primary)]">{t.title}</div>
                {t.detail && (
                  <div className="mt-0.5 text-[11px] leading-snug text-[var(--text-muted)]">
                    {t.detail}
                  </div>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={() => onDismiss(t.id)}
              aria-label="Dismiss notification"
              className="shrink-0 rounded p-0.5 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        );
      })}
    </div>
  );
}
