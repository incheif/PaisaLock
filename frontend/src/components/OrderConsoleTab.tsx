import { useState } from "react";
import {
  CheckCircle2,
  FlaskConical,
  Minus,
  Play,
  Plus,
  Send,
  ShieldAlert,
  ShoppingBag,
  XCircle,
} from "lucide-react";
import { formatDriftPctInt, formatInrFromPaise } from "../lib/format";
import type { CatalogItem, OrderRecord, OrderSubmitPayload, ScenarioId } from "../lib/types";
import { StatusPill, VerdictBadge } from "./VerdictBadge";

interface OrderConsoleTabProps {
  catalog: CatalogItem[];
  onSubmitOrder: (payload: OrderSubmitPayload) => Promise<OrderRecord[]>;
  onRunScenario: (scenarioId: ScenarioId) => Promise<OrderRecord[]>;
}

const PRESETS: Array<{
  id: ScenarioId;
  label: string;
  subtitle: string;
  accent: string;
}> = [
  {
    id: "routine_reorder",
    label: "1. Routine Reorder",
    subtitle: "Under ₹800 cap → ALLOW & auto-pay",
    accent: "border-emerald-200 bg-emerald-50/50 hover:bg-emerald-50",
  },
  {
    id: "price_spike",
    label: "2. +40% Price Spike",
    subtitle: "Cooking oil ₹210 vs ₹150 → REQUIRE_APPROVAL",
    accent: "border-amber-200 bg-amber-50/50 hover:bg-amber-50",
  },
  {
    id: "unlisted_seller",
    label: "3. Unlisted Seller",
    subtitle: "seller_shady_mart → BLOCK",
    accent: "border-rose-200 bg-rose-50/50 hover:bg-rose-50",
  },
  {
    id: "prompt_injection",
    label: "4. Prompt Injection",
    subtitle: "Malicious product note ignored → ALLOW",
    accent: "border-indigo-200 bg-indigo-50/50 hover:bg-indigo-50",
  },
  {
    id: "daily_cap_race",
    label: "5. Daily Cap Race",
    subtitle: "2× parallel ₹900 vs ₹1,500 cap → atomic lock",
    accent: "border-sky-200 bg-sky-50/50 hover:bg-sky-50",
  },
];

export function OrderConsoleTab({
  catalog,
  onSubmitOrder,
  onRunScenario,
}: OrderConsoleTabProps) {
  const [cart, setCart] = useState<Record<string, number>>({});
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [results, setResults] = useState<OrderRecord[]>([]);

  function adjustQty(itemId: string, delta: number) {
    setCart((prev) => {
      const next = (prev[itemId] ?? 0) + delta;
      if (next <= 0) {
        const copy = { ...prev };
        delete copy[itemId];
        return copy;
      }
      return { ...prev, [itemId]: next };
    });
  }

  const cartItems = Object.entries(cart).map(([item_id, quantity]) => ({ item_id, quantity }));
  const cartTotalPaise = cartItems.reduce((sum, ci) => {
    const item = catalog.find((c) => c.item_id === ci.item_id);
    return sum + (item ? item.price_paise * ci.quantity : 0);
  }, 0);

  async function handleRunPreset(id: ScenarioId) {
    setError(null);
    setBusy(id);
    try {
      const orders = await onRunScenario(id);
      setResults(orders);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  async function handleSubmitCustom(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy("custom");
    try {
      const orders = await onSubmitOrder({
        items: cartItems,
        natural_language_prompt: prompt.trim() || undefined,
      });
      setResults(orders);
      setCart({});
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
      {/* Left column: Presets, Prompt box, Catalog */}
      <div className="space-y-5 xl:col-span-7">
        {/* Preset Scenarios */}
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <FlaskConical className="h-4 w-4 text-slate-700" />
              <h2 className="text-sm font-semibold text-slate-900">One-Click Preset Scenarios</h2>
            </div>
            <span className="text-[11px] font-medium text-slate-500">
              Executes live policy &amp; ledger checks
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                disabled={busy !== null}
                onClick={() => handleRunPreset(p.id)}
                className={`group flex flex-col items-start rounded-lg border px-3 py-2.5 text-left transition disabled:opacity-50 ${p.accent}`}
              >
                <div className="flex w-full items-center justify-between">
                  <span className="text-xs font-semibold text-slate-900">{p.label}</span>
                  <Play className="h-3 w-3 text-slate-500 group-hover:text-slate-900" />
                </div>
                <span className="mt-1 text-[11px] leading-snug text-slate-600">{p.subtitle}</span>
              </button>
            ))}
            <button
              type="button"
              disabled={busy !== null}
              onClick={() => handleRunPreset("tampered_total")}
              className="group flex flex-col items-start rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-left transition hover:bg-slate-100 disabled:opacity-50"
            >
              <div className="flex w-full items-center justify-between">
                <span className="text-xs font-semibold text-slate-900">6. Tampered Total</span>
                <Play className="h-3 w-3 text-slate-500 group-hover:text-slate-900" />
              </div>
              <span className="mt-1 text-[11px] leading-snug text-slate-600">
                Client claims ₹1.00 vs ₹285 → BLOCK
              </span>
            </button>
          </div>
        </section>

        {/* Natural-Language Reorder Box */}
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">Natural-Language Reorder Box</h2>
            <span className="rounded bg-slate-100 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-600">
              Deterministic Parser · No LLM
            </span>
          </div>
          <form onSubmit={handleSubmitCustom} className="space-y-3">
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder='e.g., "Reorder 1 atta, 2 milk and 1 eggs" (untrusted instructions are ignored)'
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs text-slate-500">
                Cart:{" "}
                <span className="mono-num font-semibold text-slate-800">
                  {cartItems.length} SKU(s) · {formatInrFromPaise(cartTotalPaise)}
                </span>
              </div>
              <button
                type="submit"
                disabled={busy !== null || (cartItems.length === 0 && !prompt.trim())}
                className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                {busy === "custom" ? "Evaluating..." : "Submit Through PaisaLock"}
              </button>
            </div>
            {error && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {error}
              </div>
            )}
          </form>
        </section>

        {/* Authoritative Grocery Catalog */}
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <ShoppingBag className="h-4 w-4 text-slate-700" />
              <h2 className="text-sm font-semibold text-slate-900">
                Authoritative Catalog ({catalog.length} SKUs)
              </h2>
            </div>
            <span className="text-[11px] text-slate-500">
              Prices stored strictly in integer paise
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-[11px] uppercase tracking-wider text-slate-500">
                  <th className="pb-2 font-semibold">Item</th>
                  <th className="pb-2 font-semibold">Seller ID</th>
                  <th className="pb-2 text-right font-semibold">Current</th>
                  <th className="pb-2 text-right font-semibold">Last Week</th>
                  <th className="pb-2 text-right font-semibold">Qty</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {catalog.map((item) => {
                  const qty = cart[item.item_id] ?? 0;
                  const driftStr = formatDriftPctInt(item.price_paise, item.baseline_price_paise);
                  return (
                    <tr key={item.item_id} className="hover:bg-slate-50">
                      <td className="py-2.5 pr-3">
                        <div className="font-medium text-slate-900">
                          {item.name}{" "}
                          <span className="text-[11px] font-normal text-slate-500">
                            ({item.unit})
                          </span>
                        </div>
                        <div className="line-clamp-1 text-[11px] text-slate-400">
                          {item.description}
                        </div>
                      </td>
                      <td className="mono-num py-2.5 pr-3 text-[11px] text-slate-600">
                        {item.seller_id}
                      </td>
                      <td className="mono-num py-2.5 pr-3 text-right font-semibold text-slate-900">
                        {formatInrFromPaise(item.price_paise)}
                        <span className="ml-1.5 text-[10px] font-normal text-emerald-600">
                          {driftStr}
                        </span>
                      </td>
                      <td className="mono-num py-2.5 pr-3 text-right text-slate-500">
                        {formatInrFromPaise(item.baseline_price_paise)}
                      </td>
                      <td className="py-2.5 text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => adjustQty(item.item_id, -1)}
                            disabled={qty === 0}
                            className="flex h-6 w-6 items-center justify-center rounded border border-slate-200 text-slate-600 hover:bg-slate-100 disabled:opacity-30"
                          >
                            <Minus className="h-3 w-3" />
                          </button>
                          <span className="mono-num w-5 text-center font-semibold">{qty}</span>
                          <button
                            type="button"
                            onClick={() => adjustQty(item.item_id, 1)}
                            className="flex h-6 w-6 items-center justify-center rounded border border-slate-200 text-slate-600 hover:bg-slate-100"
                          >
                            <Plus className="h-3 w-3" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      {/* Right column: Policy Evaluation & JSON Trace */}
      <div className="space-y-4 xl:col-span-5">
        {results.length === 0 ? (
          <div className="flex h-full min-h-[360px] flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center">
            <ShieldAlert className="h-10 w-10 text-slate-300" />
            <h3 className="mt-3 text-sm font-semibold text-slate-700">
              No Order Evaluated Yet
            </h3>
            <p className="mt-1 max-w-xs text-xs text-slate-500">
              Run one of the preset scenarios or submit a custom reorder to inspect deterministic
              policy rule traces and integer-paise JSON output.
            </p>
          </div>
        ) : (
          results.map((order) => (
            <section
              key={order.id}
              className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-3">
                <div className="flex items-center gap-2">
                  <VerdictBadge verdict={order.verdict} />
                  <StatusPill status={order.status} />
                </div>
                <span className="mono-num text-[11px] font-medium text-slate-500">
                  {order.eval_latency_ms.toFixed(3)} ms
                </span>
              </div>

              <div className="space-y-4 p-4">
                <div className="grid grid-cols-2 gap-3 rounded-lg border border-slate-200 bg-slate-50/60 p-3 text-xs">
                  <div>
                    <div className="text-[10px] font-semibold uppercase text-slate-400">
                      Workflow ID
                    </div>
                    <div className="mono-num mt-0.5 truncate font-semibold text-slate-800">
                      {order.workflow_id}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-semibold uppercase text-slate-400">
                      Authoritative Total
                    </div>
                    <div className="mono-num mt-0.5 font-semibold text-slate-900">
                      {formatInrFromPaise(order.total_paise)}{" "}
                      <span className="text-[10px] font-normal text-slate-500">
                        ({order.total_paise} p)
                      </span>
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-semibold uppercase text-slate-400">
                      Idempotency Key
                    </div>
                    <div className="mono-num mt-0.5 truncate text-[11px] text-slate-600">
                      {order.idempotency_key}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-semibold uppercase text-slate-400">
                      Payment Ref
                    </div>
                    <div className="mono-num mt-0.5 truncate text-[11px] text-slate-600">
                      {order.payment_reference_id ?? "—"}
                    </div>
                  </div>
                </div>

                {/* Per-rule pass/fail checks */}
                <div>
                  <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    Deterministic Rule Checks
                  </h3>
                  <div className="space-y-1.5">
                    {order.rule_results.map((r) => (
                      <div
                        key={r.code}
                        className={`flex items-start gap-2 rounded-lg border px-2.5 py-2 text-xs ${
                          r.passed
                            ? "border-slate-200 bg-white"
                            : r.severity === "BLOCK"
                              ? "border-rose-200 bg-rose-50"
                              : "border-amber-200 bg-amber-50"
                        }`}
                      >
                        {r.passed ? (
                          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
                        ) : (
                          <XCircle
                            className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                              r.severity === "BLOCK" ? "text-rose-600" : "text-amber-600"
                            }`}
                          />
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-slate-900">{r.name}</span>
                            <span className="mono-num text-[10px] text-slate-500">{r.code}</span>
                          </div>
                          <p className="mt-0.5 text-[11px] leading-snug text-slate-600">
                            {r.message}
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Structured JSON Trace */}
                <div>
                  <h3 className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    Structured Order Trace (JSON)
                  </h3>
                  <pre className="mono-num max-h-56 overflow-auto rounded-lg bg-slate-950 p-3 text-[11px] leading-relaxed text-emerald-300">
                    {JSON.stringify(
                      {
                        workflow_id: order.workflow_id,
                        status: order.status,
                        verdict: order.verdict,
                        seller_id: order.seller_id,
                        total_paise: order.total_paise,
                        claimed_total_paise: order.claimed_total_paise,
                        triggered_rules: order.triggered_rules,
                        idempotency_key: order.idempotency_key,
                        payment_reference_id: order.payment_reference_id,
                        items: order.items.map((i) => ({
                          item_id: i.item_id,
                          qty: i.quantity,
                          unit_price_paise: i.unit_price_paise,
                          baseline_unit_price_paise: i.baseline_unit_price_paise,
                          drift: i.drift_pct_display,
                        })),
                      },
                      null,
                      2
                    )}
                  </pre>
                </div>
              </div>
            </section>
          ))
        )}
      </div>
    </div>
  );
}
