import { useState } from "react";
import { OctagonAlert, ShieldCheck, X } from "lucide-react";

interface KillSwitchModalProps {
  open: boolean;
  currentlyEnabled: boolean;
  onClose: () => void;
  onConfirm: (nextEnabled: boolean, reason: string) => Promise<void>;
}

export function KillSwitchModal({
  open,
  currentlyEnabled,
  onClose,
  onConfirm,
}: KillSwitchModalProps) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  if (!open) return null;

  const targetEnabled = !currentlyEnabled;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      await onConfirm(
        targetEnabled,
        reason.trim() ||
          (targetEnabled ? "Operator emergency halt" : "Operator resumed sandbox execution")
      );
      setReason("");
      onClose();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-200 px-5 py-4">
          <div className="flex items-center gap-2.5">
            {targetEnabled ? (
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-rose-100 text-rose-700">
                <OctagonAlert className="h-5 w-5" />
              </div>
            ) : (
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700">
                <ShieldCheck className="h-5 w-5" />
              </div>
            )}
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                {targetEnabled ? "Engage Global Kill Switch" : "Disengage Global Kill Switch"}
              </h2>
              <p className="text-xs text-slate-500">
                {targetEnabled
                  ? "Immediately blocks new orders and halts paused approvals before charge."
                  : "Restores normal deterministic policy evaluation."}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 px-5 py-4">
          {targetEnabled && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-800">
              Any order currently sitting in the Approval Queue will be blocked on resume and its
              spend reservation will be released automatically.
            </div>
          )}
          <div>
            <label className="mb-1.5 block text-xs font-medium text-slate-700">
              Reason (recorded in append-only audit log)
            </label>
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder={
                targetEnabled
                  ? "e.g., Suspicious price spike detected across FreshKart"
                  : "e.g., Incident resolved; resuming sandbox"
              }
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-1 focus:ring-slate-900"
            />
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy}
              className={`rounded-lg px-4 py-2 text-xs font-semibold text-white transition ${
                targetEnabled
                  ? "bg-rose-600 hover:bg-rose-700"
                  : "bg-emerald-600 hover:bg-emerald-700"
              } disabled:opacity-60`}
            >
              {busy
                ? "Applying..."
                : targetEnabled
                  ? "Confirm Kill Switch ON"
                  : "Confirm Resume Execution"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
