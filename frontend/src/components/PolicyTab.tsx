import { useEffect, useState } from "react";
import { OctagonAlert, Plus, RotateCcw, Save, X } from "lucide-react";
import { formatTimestamp } from "../lib/format";
import type { PolicyConfig } from "../lib/types";

interface PolicyTabProps {
  policy: PolicyConfig | null;
  onSavePolicy: (patch: {
    per_order_cap_paise: number;
    daily_cap_paise: number;
    price_drift_pct_threshold: number;
    allowed_sellers: string[];
    approval_timeout_seconds: number;
  }) => Promise<void>;
  onResetPolicy: () => Promise<void>;
  onOpenKillSwitchModal: () => void;
}

export function PolicyTab({
  policy,
  onSavePolicy,
  onResetPolicy,
  onOpenKillSwitchModal,
}: PolicyTabProps) {
  const [perOrderRupees, setPerOrderRupees] = useState("800");
  const [dailyRupees, setDailyRupees] = useState("1500");
  const [driftPct, setDriftPct] = useState("20");
  const [timeoutSec, setTimeoutSec] = useState("300");
  const [sellers, setSellers] = useState<string[]>([]);
  const [newSeller, setNewSeller] = useState("");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!policy) return;
    setPerOrderRupees(String(Math.trunc(policy.per_order_cap_paise / 100)));
    setDailyRupees(String(Math.trunc(policy.daily_cap_paise / 100)));
    setDriftPct(String(policy.price_drift_pct_threshold));
    setTimeoutSec(String(policy.approval_timeout_seconds));
    setSellers(policy.allowed_sellers);
  }, [policy]);

  if (!policy) return null;

  function addSeller() {
    const cleaned = newSeller.trim();
    if (!cleaned || sellers.includes(cleaned)) return;
    setSellers((prev) => [...prev, cleaned]);
    setNewSeller("");
  }

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setNotice(null);
    try {
      await onSavePolicy({
        per_order_cap_paise: Math.max(0, Math.trunc(Number(perOrderRupees) || 0) * 100),
        daily_cap_paise: Math.max(0, Math.trunc(Number(dailyRupees) || 0) * 100),
        price_drift_pct_threshold: Math.max(0, Math.trunc(Number(driftPct) || 0)),
        allowed_sellers: sellers,
        approval_timeout_seconds: Math.max(10, Math.trunc(Number(timeoutSec) || 300)),
      });
      setNotice("Policy configuration saved and logged to audit ledger.");
    } finally {
      setSaving(false);
    }
  }

  async function handleReset() {
    setSaving(true);
    setNotice(null);
    try {
      await onResetPolicy();
      setNotice("Policies reset to safe defaults.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Guardrail Editor */}
      <form
        onSubmit={handleSave}
        className="space-y-5 rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-7"
      >
        <div className="flex items-center justify-between border-b border-slate-200 pb-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Deterministic Policy Limits</h2>
            <p className="text-xs text-slate-500">
              All values are persisted as integer paise in PostgreSQL.
            </p>
          </div>
          <button
            type="button"
            disabled={saving}
            onClick={handleReset}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset Policies
          </button>
        </div>

        {notice && (
          <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-medium text-emerald-800">
            {notice}
          </div>
        )}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Per-Order Cap (₹)
            </label>
            <input
              type="number"
              min={0}
              step={10}
              value={perOrderRupees}
              onChange={(e) => setPerOrderRupees(e.target.value)}
              className="mono-num w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
            <span className="text-[11px] text-slate-400">Triggers REQUIRE_APPROVAL</span>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Rolling 24h Daily Cap (₹)
            </label>
            <input
              type="number"
              min={0}
              step={50}
              value={dailyRupees}
              onChange={(e) => setDailyRupees(e.target.value)}
              className="mono-num w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
            <span className="text-[11px] text-slate-400">Hard BLOCK (spent + reserved)</span>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Price-Drift Threshold (%)
            </label>
            <input
              type="number"
              min={0}
              max={500}
              value={driftPct}
              onChange={(e) => setDriftPct(e.target.value)}
              className="mono-num w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
            <span className="text-[11px] text-slate-400">Integer cross-multiplication vs baseline</span>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">
              Approval Timeout (seconds)
            </label>
            <input
              type="number"
              min={10}
              value={timeoutSec}
              onChange={(e) => setTimeoutSec(e.target.value)}
              className="mono-num w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
            <span className="text-[11px] text-slate-400">Releases reservation on expiry</span>
          </div>
        </div>

        {/* Seller Allowlist Tags */}
        <div>
          <label className="mb-1.5 block text-xs font-medium text-slate-700">
            Seller Allowlist (unlisted sellers → BLOCK)
          </label>
          <div className="mb-2 flex flex-wrap gap-1.5">
            {sellers.map((seller) => (
              <span
                key={seller}
                className="mono-num inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-800 ring-1 ring-inset ring-slate-300"
              >
                {seller}
                <button
                  type="button"
                  onClick={() => setSellers((prev) => prev.filter((s) => s !== seller))}
                  className="text-slate-400 hover:text-rose-600"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={newSeller}
              onChange={(e) => setNewSeller(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addSeller();
                }
              }}
              placeholder="Add seller ID (e.g., seller_metro_fresh)"
              className="mono-num flex-1 rounded-lg border border-slate-300 px-3 py-2 text-xs focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
            <button
              type="button"
              onClick={addSeller}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </div>
        </div>

        <div className="flex justify-end border-t border-slate-100 pt-3">
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            {saving ? "Saving..." : "Save Policy Changes"}
          </button>
        </div>
      </form>

      {/* Kill Switch Danger Zone */}
      <div className="space-y-4 lg:col-span-5">
        <section
          className={`rounded-xl border p-5 shadow-sm ${
            policy.kill_switch_enabled
              ? "border-rose-300 bg-rose-50"
              : "border-slate-200 bg-white"
          }`}
        >
          <div className="flex items-start gap-3">
            <div
              className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg ${
                policy.kill_switch_enabled
                  ? "bg-rose-600 text-white"
                  : "bg-rose-100 text-rose-700"
              }`}
            >
              <OctagonAlert className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-900">Kill Switch Danger Zone</h2>
              <p className="mt-0.5 text-xs text-slate-600">
                Current state:{" "}
                <strong
                  className={
                    policy.kill_switch_enabled ? "text-rose-700" : "text-emerald-700"
                  }
                >
                  {policy.kill_switch_enabled ? "ENGAGED (ALL PAYMENTS HALTED)" : "ARMED OFF"}
                </strong>
              </p>
              {policy.kill_switch_reason && (
                <p className="mt-1 text-[11px] text-slate-500">
                  Last reason: {policy.kill_switch_reason}
                </p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onOpenKillSwitchModal}
            className={`mt-4 w-full rounded-lg px-4 py-2.5 text-xs font-semibold text-white transition ${
              policy.kill_switch_enabled
                ? "bg-emerald-600 hover:bg-emerald-700"
                : "bg-rose-600 hover:bg-rose-700"
            }`}
          >
            {policy.kill_switch_enabled
              ? "Disengage Kill Switch & Resume"
              : "Engage Global Kill Switch"}
          </button>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
            Kill Switch Toggle History
          </h3>
          {policy.kill_switch_history.length === 0 ? (
            <p className="text-xs text-slate-400">No kill switch toggles recorded yet.</p>
          ) : (
            <div className="space-y-2">
              {policy.kill_switch_history.map((entry, idx) => (
                <div
                  key={`${entry.timestamp}-${idx}`}
                  className="rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <span
                      className={`font-semibold ${
                        entry.enabled ? "text-rose-700" : "text-emerald-700"
                      }`}
                    >
                      {entry.enabled ? "ENGAGED ON" : "RESUMED OFF"}
                    </span>
                    <span className="mono-num text-[10px] text-slate-400">
                      {formatTimestamp(entry.timestamp)}
                    </span>
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-600">{entry.reason}</div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
