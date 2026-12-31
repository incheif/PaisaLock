import { AlertTriangle, CheckCircle2, ShieldAlert, XCircle } from "lucide-react";
import type { PolicyVerdict } from "../lib/types";

export function VerdictBadge({ verdict }: { verdict: PolicyVerdict | null | undefined }) {
  if (verdict === "ALLOW") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700 ring-1 ring-inset ring-emerald-600/25">
        <CheckCircle2 className="h-3.5 w-3.5" />
        ALLOW
      </span>
    );
  }
  if (verdict === "REQUIRE_APPROVAL") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800 ring-1 ring-inset ring-amber-600/25">
        <AlertTriangle className="h-3.5 w-3.5" />
        REQUIRE_APPROVAL
      </span>
    );
  }
  if (verdict === "BLOCK") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700 ring-1 ring-inset ring-rose-600/25">
        <ShieldAlert className="h-3.5 w-3.5" />
        BLOCK
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600">
      <XCircle className="h-3.5 w-3.5" />
      UNKNOWN
    </span>
  );
}

export function StatusPill({ status }: { status: string }) {
  const styles: Record<string, string> = {
    PAID: "bg-emerald-50 text-emerald-700 ring-emerald-600/25",
    APPROVED: "bg-emerald-50 text-emerald-700 ring-emerald-600/25",
    PAUSED_FOR_APPROVAL: "bg-amber-50 text-amber-800 ring-amber-600/25",
    RESERVED: "bg-sky-50 text-sky-700 ring-sky-600/25",
    PAYMENT_ATTEMPTED: "bg-sky-50 text-sky-700 ring-sky-600/25",
    BLOCKED: "bg-rose-50 text-rose-700 ring-rose-600/25",
    BLOCKED_BY_KILL_SWITCH: "bg-rose-100 text-rose-800 ring-rose-600/40",
    REJECTED: "bg-slate-100 text-slate-700 ring-slate-500/25",
    TIMED_OUT: "bg-orange-50 text-orange-700 ring-orange-600/25",
    PAYMENT_FAILED: "bg-rose-50 text-rose-700 ring-rose-600/25",
  };
  const cls = styles[status] ?? "bg-slate-100 text-slate-700 ring-slate-500/20";
  return (
    <span
      className={`mono-num inline-flex items-center rounded px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${cls}`}
    >
      {status}
    </span>
  );
}
