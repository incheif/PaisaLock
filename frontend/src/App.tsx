import { useCallback, useEffect, useState } from "react";
import {
  Clock3,
  FileText,
  Lock,
  OctagonAlert,
  RefreshCw,
  SlidersHorizontal,
  TerminalSquare,
} from "lucide-react";
import { ApprovalQueueTab } from "./components/ApprovalQueueTab";
import { AuditLogTab } from "./components/AuditLogTab";
import { KillSwitchModal } from "./components/KillSwitchModal";
import { OrderConsoleTab } from "./components/OrderConsoleTab";
import { PolicyTab } from "./components/PolicyTab";
import { API_MODE, api } from "./lib/api";
import { formatInrFromPaise } from "./lib/format";
import type {
  AuditEvent,
  CatalogItem,
  HealthInfo,
  OrderRecord,
  OrderSubmitPayload,
  PolicyConfig,
  ScenarioId,
  SummaryStats,
} from "./lib/types";

type TabKey = "orders" | "approvals" | "policy" | "audit";

export default function App() {
  const [activeTab, setActiveTab] = useState<TabKey>("orders");
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [policy, setPolicy] = useState<PolicyConfig | null>(null);
  const [summary, setSummary] = useState<SummaryStats | null>(null);
  const [approvals, setApprovals] = useState<OrderRecord[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [killModalOpen, setKillModalOpen] = useState(false);

  const refreshAll = useCallback(async () => {
    try {
      const [h, cat, sum, apps, aud, ords] = await Promise.all([
        api.health(),
        api.getCatalog(),
        api.getSummary(),
        api.listApprovals(),
        api.listAudit(),
        api.listOrders(),
      ]);
      setHealth(h);
      setCatalog(cat);
      setSummary(sum.summary);
      setPolicy(sum.policy);
      setApprovals(apps);
      setAuditEvents(aud);
      setOrders(ords);
      setLoadError(null);
    } catch (err) {
      setLoadError(
        err instanceof Error
          ? err.message
          : "Unable to connect to PaisaLock backend. Switch to VITE_API_MODE=mock or start FastAPI."
      );
    }
  }, []);

  useEffect(() => {
    void refreshAll();
    const timer = window.setInterval(() => {
      void refreshAll();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [refreshAll]);

  async function handleSubmitOrder(payload: OrderSubmitPayload): Promise<OrderRecord[]> {
    const res = await api.submitOrder(payload);
    await refreshAll();
    return [res.order];
  }

  async function handleRunScenario(scenarioId: ScenarioId): Promise<OrderRecord[]> {
    const res = await api.runScenario(scenarioId);
    await refreshAll();
    return res.orders;
  }

  async function handleDecideApproval(orderId: string, approved: boolean, reason: string) {
    await api.decideApproval(orderId, approved, reason);
    await refreshAll();
  }

  async function handleSavePolicy(patch: {
    per_order_cap_paise: number;
    daily_cap_paise: number;
    price_drift_pct_threshold: number;
    allowed_sellers: string[];
    approval_timeout_seconds: number;
  }) {
    const res = await api.updatePolicy(patch);
    setPolicy(res.policy);
    setSummary(res.summary);
    await refreshAll();
  }

  async function handleResetPolicy() {
    const res = await api.resetPolicy();
    setPolicy(res.policy);
    setSummary(res.summary);
    await refreshAll();
  }

  async function handleKillSwitchConfirm(nextEnabled: boolean, reason: string) {
    const res = await api.toggleKillSwitch(nextEnabled, reason);
    setPolicy(res.policy);
    setSummary(res.summary);
    await refreshAll();
  }

  const dailyCap = summary?.daily_cap_paise ?? policy?.daily_cap_paise ?? 150000;
  const spent = summary?.spent_24h_paise ?? 0;
  const reserved = summary?.reserved_24h_paise ?? 0;
  const usedPct = dailyCap > 0 ? Math.min(100, (spent / dailyCap) * 100) : 0;
  const reservedPct = dailyCap > 0 ? Math.min(100 - usedPct, (reserved / dailyCap) * 100) : 0;
  const killOn = Boolean(policy?.kill_switch_enabled);

  const navItems: Array<{ key: TabKey; label: string; icon: typeof TerminalSquare; badge?: number }> = [
    { key: "orders", label: "Order Console", icon: TerminalSquare },
    { key: "approvals", label: "Approval Queue", icon: Clock3, badge: approvals.length },
    { key: "policy", label: "Policy & Kill Switch", icon: SlidersHorizontal },
    { key: "audit", label: "Audit Log", icon: FileText },
  ];

  return (
    <div className="flex min-h-screen bg-slate-100 text-slate-900">
      {/* Fixed Left Sidebar */}
      <aside className="fixed inset-y-0 left-0 z-30 flex w-60 flex-col bg-slate-950 text-slate-200">
        <div className="flex items-center gap-2.5 border-b border-slate-800 px-5 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500 text-slate-950">
            <Lock className="h-4 w-4 stroke-[2.5]" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-white">PaisaLock</div>
            <div className="mono-num text-[10px] text-slate-400">CONTROL PLANE v0.1</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setActiveTab(item.key)}
                className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-xs font-medium transition ${
                  active
                    ? "bg-slate-800 text-white shadow-inner"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4" />
                  {item.label}
                </span>
                {item.badge !== undefined && item.badge > 0 && (
                  <span className="mono-num rounded-full bg-amber-500 px-2 py-0.5 text-[10px] font-bold text-slate-950">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="border-t border-slate-800 p-4 text-[11px] text-slate-400">
          <div className="flex items-center justify-between">
            <span>API Mode</span>
            <span className="mono-num font-semibold uppercase text-emerald-400">{API_MODE}</span>
          </div>
          <div className="mt-1 flex items-center justify-between">
            <span>Payment</span>
            <span className="mono-num text-slate-300">
              {health?.payment_provider ?? "—"}
            </span>
          </div>
          <div className="mt-1 flex items-center justify-between">
            <span>Engine</span>
            <span className="mono-num text-slate-300">
              {health?.temporal_mode ?? "—"}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex flex-1 flex-col pl-60">
        {/* Top Header Bar */}
        <header className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 bg-white px-6 py-3 shadow-sm">
          <div className="flex min-w-[260px] flex-1 items-center gap-4">
            <div className="w-full max-w-sm">
              <div className="mb-1 flex items-center justify-between text-[11px]">
                <span className="font-semibold text-slate-600">Rolling 24h Daily Spend</span>
                <span className="mono-num text-slate-800">
                  <strong>{formatInrFromPaise(spent + reserved)}</strong> /{" "}
                  {formatInrFromPaise(dailyCap)}
                </span>
              </div>
              <div className="flex h-2 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className="bg-emerald-600 transition-all"
                  style={{ width: `${usedPct}%` }}
                  title={`Settled: ${formatInrFromPaise(spent)}`}
                />
                <div
                  className="bg-amber-500 transition-all"
                  style={{ width: `${reservedPct}%` }}
                  title={`Reserved: ${formatInrFromPaise(reserved)}`}
                />
              </div>
              <div className="mono-num mt-1 flex gap-3 text-[10px] text-slate-500">
                <span className="flex items-center gap-1">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" />
                  Paid {formatInrFromPaise(spent)}
                </span>
                <span className="flex items-center gap-1">
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                  Reserved {formatInrFromPaise(reserved)}
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => void refreshAll()}
              className="rounded-lg border border-slate-200 p-2 text-slate-500 hover:bg-slate-50 hover:text-slate-800"
              title="Refresh state"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>

            <span className="mono-num rounded-full border border-sky-200 bg-sky-50 px-2.5 py-1 text-[10px] font-bold tracking-wide text-sky-800">
              TEST SANDBOX
            </span>

            <button
              type="button"
              onClick={() => setKillModalOpen(true)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-bold transition ${
                killOn
                  ? "bg-rose-600 text-white shadow-sm ring-2 ring-rose-300 hover:bg-rose-700"
                  : "border border-rose-300 bg-rose-50 text-rose-700 hover:bg-rose-100"
              }`}
            >
              <OctagonAlert className="h-3.5 w-3.5" />
              {killOn ? "KILL SWITCH: ON" : "Kill Switch: OFF"}
            </button>
          </div>
        </header>

        {/* Page Body */}
        <main className="mx-auto w-full max-w-7xl flex-1 p-6">
          {killOn && (
            <div className="mb-4 flex items-center justify-between rounded-xl border border-rose-300 bg-rose-600 px-4 py-2.5 text-xs font-semibold text-white shadow-sm">
              <span className="flex items-center gap-2">
                <OctagonAlert className="h-4 w-4" />
                GLOBAL KILL SWITCH ENGAGED — All new orders and resuming approvals are blocked.
                {policy?.kill_switch_reason ? ` Reason: ${policy.kill_switch_reason}` : ""}
              </span>
              <button
                type="button"
                onClick={() => setKillModalOpen(true)}
                className="rounded bg-white/20 px-2.5 py-1 text-[11px] hover:bg-white/30"
              >
                Resume
              </button>
            </div>
          )}

          {loadError && (
            <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              <strong>Backend Connection Error:</strong> {loadError}
            </div>
          )}

          <div className="mb-5">
            <h1 className="text-lg font-bold tracking-tight text-slate-900">
              {navItems.find((n) => n.key === activeTab)?.label}
            </h1>
            <p className="text-xs text-slate-500">
              {activeTab === "orders" &&
                "Submit grocery reorders or run adversarial scenarios through the deterministic policy engine."}
              {activeTab === "approvals" &&
                "Review paused Temporal workflows requiring human sign-off before execution."}
              {activeTab === "policy" &&
                "Configure integer-paise spend guardrails, allowlisted sellers, and the emergency kill switch."}
              {activeTab === "audit" &&
                "Immutable append-only ledger tracking every evaluation, reservation, signal, payment, and webhook."}
            </p>
          </div>

          {activeTab === "orders" && (
            <OrderConsoleTab
              catalog={catalog}
              onSubmitOrder={handleSubmitOrder}
              onRunScenario={handleRunScenario}
            />
          )}
          {activeTab === "approvals" && (
            <ApprovalQueueTab approvals={approvals} onDecide={handleDecideApproval} />
          )}
          {activeTab === "policy" && (
            <PolicyTab
              policy={policy}
              onSavePolicy={handleSavePolicy}
              onResetPolicy={handleResetPolicy}
              onOpenKillSwitchModal={() => setKillModalOpen(true)}
            />
          )}
          {activeTab === "audit" && (
            <AuditLogTab events={auditEvents} orders={orders} summary={summary} />
          )}
        </main>
      </div>

      <KillSwitchModal
        open={killModalOpen}
        currentlyEnabled={killOn}
        onClose={() => setKillModalOpen(false)}
        onConfirm={handleKillSwitchConfirm}
      />
    </div>
  );
}
