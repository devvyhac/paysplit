import React from 'react';
import { Activity, Briefcase, Plane, Shield, Sparkles } from 'lucide-react';
import { formatDateShort, formatKobo } from '../lib/money';
import { Wallet, WalletColor } from '../types/paysplit';

export const WALLET_STYLE_MAP: Record<
  WalletColor,
  { bg: string; iconBg: string; border: string }
> = {
  green: {
    bg: 'bg-gradient-to-br from-[#EAFDF0] via-[#F4FEF7] to-white',
    iconBg: 'bg-emerald-500',
    border: 'border-emerald-100',
  },
  red: {
    bg: 'bg-gradient-to-br from-[#FFF0EE] via-[#FFF8F7] to-white',
    iconBg: 'bg-rose-500',
    border: 'border-rose-100',
  },
  purple: {
    bg: 'bg-gradient-to-br from-[#F4EEFF] via-[#FAF7FF] to-white',
    iconBg: 'bg-violet-500',
    border: 'border-violet-100',
  },
  blue: {
    bg: 'bg-gradient-to-br from-[#EAF6FF] via-[#F4FAFF] to-white',
    iconBg: 'bg-[#24A0ED]',
    border: 'border-sky-100',
  },
  amber: {
    bg: 'bg-gradient-to-br from-[#FFF7E6] via-[#FFFCF4] to-white',
    iconBg: 'bg-amber-500',
    border: 'border-amber-100',
  },
};

export function getWalletCategoryIcon(category: string) {
  const lower = category.toLowerCase();
  if (lower.includes('vacat') || lower.includes('trip')) return Plane;
  if (lower.includes('emerg')) return Activity;
  if (lower.includes('invest') || lower.includes('wealth')) return Briefcase;
  if (lower.includes('rent') || lower.includes('hous')) return Shield;
  return Sparkles;
}

interface WalletCompactRowProps {
  wallet: Wallet;
  onClick: () => void;
}

export const WalletCompactRow: React.FC<WalletCompactRowProps> = ({ wallet, onClick }) => {
  const styles = WALLET_STYLE_MAP[wallet.color] ?? WALLET_STYLE_MAP.blue;
  const Icon = getWalletCategoryIcon(wallet.category);

  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex w-full items-center justify-between rounded-2xl border p-3.5 text-left transition hover:shadow-sm ${styles.bg} ${styles.border}`}
    >
      <div className="flex items-center gap-3">
        <div className={`flex h-10 w-10 items-center justify-center rounded-xl text-white ${styles.iconBg}`}>
          <Icon className="h-5 w-5" />
        </div>
        <div>
          <p className="text-sm font-semibold text-slate-900">{wallet.name}</p>
          <p className="text-xs text-slate-500">{wallet.category}</p>
        </div>
      </div>
      <span className="text-sm font-bold text-slate-900">{formatKobo(wallet.balanceKobo)}</span>
    </button>
  );
};

interface WalletGoalCardProps {
  wallet: Wallet;
  onView: () => void;
}

export const WalletGoalCard: React.FC<WalletGoalCardProps> = ({ wallet, onView }) => {
  const styles = WALLET_STYLE_MAP[wallet.color] ?? WALLET_STYLE_MAP.blue;
  const Icon = getWalletCategoryIcon(wallet.category);

  const pct =
    wallet.targetKobo && wallet.targetKobo > 0
      ? Math.min(100, Math.round((wallet.balanceKobo * 100) / wallet.targetKobo))
      : 100;

  return (
    <div className={`flex flex-col justify-between rounded-2xl border p-5 transition hover:shadow-sm ${styles.bg} ${styles.border}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className={`flex h-11 w-11 items-center justify-center rounded-xl text-white ${styles.iconBg}`}>
            <Icon className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-semibold text-slate-900">{wallet.name}</p>
            <p className="text-xs text-slate-500">{wallet.category}</p>
          </div>
        </div>
        <span className="text-lg font-bold text-slate-900">{formatKobo(wallet.balanceKobo)}</span>
      </div>

      <div className="mt-5">
        <div className="mb-1.5 flex items-center justify-between text-xs">
          <span className="text-slate-500">
            Target: {wallet.targetKobo ? formatKobo(wallet.targetKobo) : 'No limit'}
          </span>
          <span className="font-semibold text-slate-900">{pct}%</span>
        </div>
        <div className="relative h-2.5 w-full overflow-hidden rounded-full bg-slate-200/70">
          <div
            className="striped-progress h-full rounded-full bg-slate-900 transition-all"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>

      <div className="mt-5 flex items-center justify-between text-xs">
        <span className="text-slate-400">Created: {formatDateShort(wallet.createdAt)}</span>
        <button
          type="button"
          onClick={onView}
          className="font-semibold text-slate-900 hover:text-[#24A0ED]"
        >
          View wallet →
        </button>
      </div>
    </div>
  );
};
