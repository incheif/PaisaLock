import { useMemo, useState } from "react";
import { Filter, Search, X } from "lucide-react";
import { formatInrFromPaise, formatTimestamp } from "../lib/format";
import type { AuditEvent, OrderRecord, SummaryStats } from "../lib/types";
import { StatusPill, VerdictBadge } from "./VerdictBadge";

interface AuditLogTabProps {
  events: AuditEvent[];
  orders: OrderRecord[];
  summary: SummaryStats | null;
}

export function AuditLogTab({ events, orders, summary }: AuditLogTabProps) {
  const [eventFilter, setEventFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<AuditEvent | null>(null);

  const eventTypes = useMemo(
    () => Array.from(new Set(events.map((e) => e.event_type))).sort(),
    [events]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return events.filter((ev) => {
      if (eventFilter !== "all" && ev.event_type !== eventFilter) return false;
      if (!q) return true;
      return (
        (ev.workflow_id ?? "").toLowerCase().includes(q) ||
        ev.event_type.toLowerCase().includes(q) ||
        ev.actor.toLowerCase().includes(q)
      );
    });
  }, [events, eventFilter, search]);

  const linkedOrder = selected?.order_id
    ? orders.find((o) => o.id === selected.order_id) ?? null
    : null;

  return (
    <div className="space-y-4">
      {/* Summary metrics strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[
          { label: "Total Orders", value: summary?.total_orders ?? 0 },
          { label: "Paid", value: summary?.paid_orders ?? 0, tone: "text-emerald-700" },
          { label: "Pending", value: summary?.pending_approvals ?? 0, tone: "text-amber-700" },
          { label: "Blocked", value: summary?.blocked_orders ?? 0, tone: "text-rose-700" },
          { label: "Rejected / Timeout", value: summary?.rejected_or_timed_out ?? 0 },
          { label: "Audit Events", value: summary?.total_audit_events ?? events.length },
        ].map((metric) => (
          <div
            key={metric.label}
            className="rounded-xl border border-slate-200 bg-white px-3.5 py-3 shadow-sm"
          >
            <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              {metric.label}
            </div>
            <div className={`mono-num mt-1 text-xl font-bold ${metric.tone ?? "text-slate-900"}`}>
              {metric.value}
            </div>
          </div>
        ))}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by Workflow ID, actor, or event..."
            className="w-full rounded-lg border border-slate-300 py-1.5 pl-8 pr-3 text-xs focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
          />
        </div>
        <div className="flex items-center gap-1.5">
          <Filter className="h-3.5 w-3.5 text-slate-500" />
          <select
            value={eventFilter}
            onChange={(e) => setEventFilter(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-800 focus:border-slate-900 focus:outline-none"
          >
            <option value="all">All Event Types ({events.length})</option>
            {eventTypes.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Read-only ledger table */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50">
              <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-500">
                <th className="px-4 py-2.5 font-semibold">ID</th>
                <th className="px-4 py-2.5 font-semibold">Timestamp (UTC)</th>
                <th className="px-4 py-2.5 font-semibold">Event Type</th>
                <th className="px-4 py-2.5 font-semibold">Workflow ID</th>
                <th className="px-4 py-2.5 font-semibold">Actor</th>
                <th className="px-4 py-2.5 font-semibold">Preview</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-10 text-center text-xs text-slate-400">
                    No matching audit events found.
                  </td>
                </tr>
              ) : (
                filtered.map((ev) => (
                  <tr
                    key={ev.id}
                    onClick={() => setSelected(ev)}
                    className="cursor-pointer hover:bg-slate-50"
                  >
                    <td className="mono-num px-4 py-2.5 text-slate-500">#{ev.id}</td>
                    <td className="mono-num px-4 py-2.5 text-[11px] text-slate-600">
                      {formatTimestamp(ev.created_at)}
                    </td>
                    <td className="px-4 py-2.5">
                      <span className="mono-num rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-800">
                        {ev.event_type}
                      </span>
                    </td>
                    <td className="mono-num px-4 py-2.5 text-[11px] text-slate-700">
                      {ev.workflow_id ?? "—"}
                    </td>
                    <td className="px-4 py-2.5 text-[11px] text-slate-600">{ev.actor}</td>
                    <td className="mono-num max-w-[260px] truncate px-4 py-2.5 text-[11px] text-slate-500">
                      {JSON.stringify(ev.payload)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Slide-over detail drawer */}
      {selected && (
        <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/40 backdrop-blur-[1px]">
          <div className="flex h-full w-full max-w-lg flex-col bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
              <div>
                <div className="mono-num text-xs font-semibold text-slate-500">
                  Audit Event #{selected.id}
                </div>
                <h3 className="mono-num text-sm font-bold text-slate-900">{selected.event_type}</h3>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-4 overflow-y-auto p-5 text-xs">
              <div className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div>
                  <div className="text-[10px] font-semibold uppercase text-slate-400">Actor</div>
                  <div className="mt-0.5 font-medium text-slate-800">{selected.actor}</div>
                </div>
                <div>
                  <div className="text-[10px] font-semibold uppercase text-slate-400">Timestamp</div>
                  <div className="mono-num mt-0.5 text-[11px] text-slate-800">
                    {formatTimestamp(selected.created_at)}
                  </div>
                </div>
                <div className="col-span-2">
                  <div className="text-[10px] font-semibold uppercase text-slate-400">
                    Workflow ID
                  </div>
                  <div className="mono-num mt-0.5 text-[11px] font-semibold text-slate-900">
                    {selected.workflow_id ?? "—"}
                  </div>
                </div>
              </div>

              {linkedOrder && (
                <div className="space-y-2 rounded-lg border border-slate-200 p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                      Linked Order
                    </span>
                    <div className="flex items-center gap-1.5">
                      <VerdictBadge verdict={linkedOrder.verdict} />
                      <StatusPill status={linkedOrder.status} />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-2 pt-1 text-[11px]">
                    <div>
                      <span className="text-slate-500">Total: </span>
                      <span className="mono-num font-semibold">
                        {formatInrFromPaise(linkedOrder.total_paise)}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">Payment Ref: </span>
                      <span className="mono-num font-semibold">
                        {linkedOrder.payment_reference_id ?? "—"}
                      </span>
                    </div>
                    {linkedOrder.approval_reason && (
                      <div className="col-span-2">
                        <span className="text-slate-500">Approval Decision: </span>
                        <span className="text-slate-800">{linkedOrder.approval_reason}</span>
                      </div>
                    )}
                  </div>
                </div>
              )}

              <div>
                <h4 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  Full JSON Payload
                </h4>
                <pre className="mono-num overflow-x-auto rounded-lg bg-slate-950 p-3 text-[11px] leading-relaxed text-emerald-300">
                  {JSON.stringify(selected.payload, null, 2)}
                </pre>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
