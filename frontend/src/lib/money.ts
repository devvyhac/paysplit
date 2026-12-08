/**
 * Integer-kobo monetary helpers (1 NGN = 100 kobo).
 * All internal balances and calculations remain integer kobo to avoid floating-point drift.
 */

export function nairaToKobo(nairaInput: string | number): number {
  const cleaned =
    typeof nairaInput === 'number'
      ? String(nairaInput)
      : nairaInput.replace(/[₦,\s]/g, '').trim();
  if (!cleaned) return 0;

  const match = cleaned.match(/^(-)?(\d+)(?:\.(\d+))?$/);
  if (!match) return 0;

  const sign = match[1] ? -1 : 1;
  const whole = parseInt(match[2], 10);
  const fracRaw = (match[3] ?? '').padEnd(2, '0').slice(0, 2);
  const frac = fracRaw ? parseInt(fracRaw, 10) : 0;

  return sign * (whole * 100 + frac);
}

export function koboToNairaString(kobo: number): string {
  const abs = Math.abs(Math.trunc(kobo));
  const whole = Math.floor(abs / 100);
  const frac = abs % 100;
  if (frac === 0) return whole.toLocaleString('en-NG');
  return `${whole.toLocaleString('en-NG')}.${String(frac).padStart(2, '0')}`;
}

export function formatKobo(kobo: number, options?: { showPlus?: boolean; showZeroDecimals?: boolean }): string {
  const intKobo = Math.trunc(kobo);
  const abs = Math.abs(intKobo);
  const whole = Math.floor(abs / 100);
  const frac = abs % 100;

  const prefix = intKobo < 0 ? '-' : options?.showPlus && intKobo > 0 ? '+' : '';
  if (frac === 0 && !options?.showZeroDecimals) {
    return `${prefix}₦${whole.toLocaleString('en-NG')}`;
  }
  return `${prefix}₦${whole.toLocaleString('en-NG')}.${String(frac).padStart(2, '0')}`;
}

export function maskAccountNumber(accountNumber: string): string {
  const trimmed = accountNumber.trim();
  if (trimmed.length <= 4) return trimmed;
  return `*****${trimmed.slice(-4)}`;
}

export function formatDateShort(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('en-US', { month: 'short', day: '2-digit', year: 'numeric' });
}

export function formatDateTimeBadge(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const datePart = d.toLocaleDateString('en-US', { month: 'short', day: '2-digit', year: 'numeric' });
  const timePart = d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: true }).replace(' ', '');
  return `${datePart} | ${timePart}`;
}
