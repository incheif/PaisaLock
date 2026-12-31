/** Presentation-only formatters for integer paise amounts and timestamps. */

export function formatInrFromPaise(paise: number): string {
  const safe = Math.trunc(paise);
  const sign = safe < 0 ? "-" : "";
  const abs = Math.abs(safe);
  const rupees = Math.floor(abs / 100);
  const rem = abs % 100;
  return `${sign}₹${rupees.toLocaleString("en-IN")}.${rem.toString().padStart(2, "0")}`;
}

export function formatDriftPctInt(pricePaise: number, baselinePaise: number): string {
  const diff = pricePaise - baselinePaise;
  const sign = diff >= 0 ? "+" : "-";
  const absDiff = Math.abs(diff);
  const tenths = Math.floor((absDiff * 1000 + Math.floor(baselinePaise / 2)) / baselinePaise);
  const whole = Math.floor(tenths / 10);
  const frac = tenths % 10;
  return `${sign}${whole}.${frac}%`;
}

export function formatTimestamp(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + "Z";
}

export function formatCountdown(deadlineIso: string | null, nowMs: number): string {
  if (!deadlineIso) return "—";
  const diffSec = Math.max(0, Math.floor((new Date(deadlineIso).getTime() - nowMs) / 1000));
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}
