import { useEffect, useState } from "react";
import { Check, Clock, ShieldCheck, X } from "lucide-react";
import { formatCountdown, formatInrFromPaise } from "../lib/format";
import type { OrderRecord } from "../lib/types";
import { VerdictBadge } from "./VerdictBadge";

interface ApprovalQueueTabProps {
  approvals: OrderRecord[];
  onDecide: (orderId: string, approved: boolean, reason: string) => Promise<void>;
}

export function ApprovalQueueTab({ approvals, onDecide }: ApprovalQueueTabProps) {
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(Date.now());
  const [feedback, setFeedback] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  async function handleAction(orderId: string, approved: boolean) {
    setBusyId(orderId);
    setFeedback(null);
    try {
      await onDecide(orderId, approved, reasons[orderId] ?? "");
      setFeedback(
        approved
          ? "Approval signal dispatched. Kill switch was re-checked before execution."
          : "Rejection signal dispatched. Spend reservation released."
      );
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
        <div>
          <span className="font-semibold">Pre-charge Kill Switch Re-check Active:</span> When you
          approve an order below, Temporal resumes the paused workflow and the payment activity
          re-checks the global kill switch under lock <em>before</em> charging. Toggling the kill
          switch while an order waits here still stops payment and releases the reservation.
        </div>
      </div>

      {feedback && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-800">
          {feedback}
        </div>
      )}

      {approvals.length === 0 ? (
        <div className="flex min-h-[260px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
          <Check className="h-9 w-9 text-emerald-500" />
          <h3 className="mt-2 text-sm font-semibold text-slate-800">Approval Queue Clear</h3>
          <p className="mt-1 max-w-sm text-xs text-slate-500">
            No orders are currently paused awaiting human sign-off. Run the{" "}
            <span className="font-semibold">+40% Price Spike</span> or{" "}
            <span className="font-semibold">Daily Cap Race</span> scenario in the Order Console to
            queue a live approval.
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          {approvals.map((order) => (
            <div
              key={order.id}
              className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-5 py-3">
                <div className="flex flex-wrap items-center gap-2.5">
                  <VerdictBadge verdict={order.verdict} />
                  <span className="mono-num text-xs font-semibold text-slate-800">
                    {order.workflow_id}
                  </span>
                  {order.triggered_rules.map((rule) => (
                    <span
                      key={rule}
                      className="mono-num rounded bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800"
                    >
                      {rule}
                    </span>
                  ))}
                </div>
                <div className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
                  <Clock className="h-3.5 w-3.5 text-amber-600" />
                  <span className="mono-num">
                    Expires in {formatCountdown(order.approval_deadline_at, nowMs)}
                  </span>
                </div>
              </div>

              <div className="space-y-4 p-5">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-500">
                        <th className="pb-2 font-semibold">Item</th>
                        <th className="pb-2 text-right font-semibold">Qty</th>
                        <th className="pb-2 text-right font-semibold">Unit Price</th>
                        <th className="pb-2 text-right font-semibold">Last Week</th>
                        <th className="pb-2 text-right font-semibold">Diff</th>
                        <th className="pb-2 text-right font-semibold">Line Total</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {order.items.map((item) => (
                        <tr key={item.item_id}>
                          <td className="py-2 font-medium text-slate-900">
                            {item.name} ({item.unit})
                          </td>
                          <td className="mono-num py-2 text-right">{item.quantity}</td>
                          <td className="mono-num py-2 text-right font-semibold text-slate-900">
                            {formatInrFromPaise(item.unit_price_paise)}
                          </td>
                          <td className="mono-num py-2 text-right text-slate-500">
                            {formatInrFromPaise(item.baseline_unit_price_paise)}
                          </td>
                          <td className="mono-num py-2 text-right">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                                item.drift_exceeds_threshold
                                  ? "bg-amber-100 text-amber-800"
                                  : "text-emerald-700"
                              }`}
                            >
                              {item.drift_pct_display}
                            </span>
                          </td>
                          <td className="mono-num py-2 text-right font-semibold">
                            {formatInrFromPaise(item.line_total_paise)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
                  <div className="text-xs text-slate-600">
                    Reserved Amount:{" "}
                    <span className="mono-num text-sm font-bold text-slate-900">
                      {formatInrFromPaise(order.total_paise)}
                    </span>{" "}
                    <span className="text-slate-400">
                      (baseline {formatInrFromPaise(order.baseline_total_paise)})
                    </span>
                  </div>
                </div>

                <div className="flex flex-col gap-2 sm:flex-row">
                  <input
                    type="text"
                    value={reasons[order.id] ?? ""}
                    onChange={(e) =>
                      setReasons((prev) => ({ ...prev, [order.id]: e.target.value }))
                    }
                    placeholder="Reason for approval or rejection (audit logged)..."
                    className="flex-1 rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
                  />
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={busyId === order.id}
                      onClick={() => handleAction(order.id, false)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-4 py-2 text-xs font-semibold text-rose-700 hover:bg-rose-100 disabled:opacity-50"
                    >
                      <X className="h-3.5 w-3.5" />
                      Reject
                    </button>
                    <button
                      type="button"
                      disabled={busyId === order.id}
                      onClick={() => handleAction(order.id, true)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                    >
                      <Check className="h-3.5 w-3.5" />
                      Approve &amp; Execute
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
