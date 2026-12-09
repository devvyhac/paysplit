import React, { useState } from 'react';
import { ChevronRight, Eye, EyeOff } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo } from '../../lib/money';

interface KpiRowProps {
  onOpenAccountDetails: () => void;
}

export const KpiRow: React.FC<KpiRowProps> = ({ onOpenAccountDetails }) => {
  const { state, totalInWalletsKobo, plannedAllocation, salaryBalanceStatus } = useAppState();
  const balanceUnavailable = !state.isDemoSession && salaryBalanceStatus === 'unavailable';
  const [hideBalance, setHideBalance] = useState(false);

  const activeRulesCount = state.rules.filter((r) => r.status === 'ACTIVE').length;
  const baselineSalary =
    state.user.monthlySalaryKobo > 0 ? state.user.monthlySalaryKobo : state.salaryBalanceKobo;

  const allocationPercent =
    baselineSalary > 0
      ? Math.min(100, Math.round((plannedAllocation.totalAllocatedKobo * 100) / baselineSalary))
      : 0;

  const nextPaydayLabel =
    state.user.kycStatus === 'VERIFIED'
      ? (() => {
          const d = new Date();
          const day = state.user.expectedPaydayDay || 25;
          if (d.getDate() > day) d.setMonth(d.getMonth() + 1);
          d.setDate(day);
          return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
        })()
      : '-';

  const fundStatusReady = state.salaryBalanceKobo > 0;

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      {/* Salary Account Balance (Left primary metric) */}
      <div className="flex flex-col justify-between rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card lg:col-span-4">
        <div>
          <p className="text-xs font-medium text-slate-600">Salary Account Balance</p>
          <div className="mt-2.5 flex items-center gap-3">
            <span className="text-3xl font-bold tracking-tight text-slate-900">
              {balanceUnavailable
                ? 'Balance unavailable'
                : hideBalance ? '₦••••••' : formatKobo(state.salaryBalanceKobo)}
            </span>
            <button
              type="button"
              onClick={() => setHideBalance((v) => !v)}
              aria-label="Toggle balance visibility"
              className="rounded-full p-1 text-slate-500 hover:bg-slate-100"
            >
              {hideBalance ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            </button>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-slate-500">
          <button
            type="button"
            onClick={onOpenAccountDetails}
            className="font-medium text-[#24A0ED] hover:underline"
          >
            Salary Account Setup
          </button>
        </div>
      </div>

      {/* Three Ice-Blue KPI Cards matching dashboard.png */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3 lg:col-span-8">
        <Link to="/split-rules" className="ice-card group flex flex-col justify-between rounded-2xl p-5 transition hover:border-[#24A0ED]/40">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Split Allocation</span>
            <ChevronRight className="h-4 w-4 text-slate-400 group-hover:text-[#24A0ED]" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">
            {formatKobo(plannedAllocation.totalAllocatedKobo)}
          </p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">
              {activeRulesCount > 0 ? `${activeRulesCount} Split running` : 'No set rule'}
            </span>
            <span className="font-medium text-emerald-600">
              {allocationPercent > 0 ? `↑ ${allocationPercent}% of Salary` : '↑ -'}
            </span>
          </div>
        </Link>

        <Link to="/destinations" className="ice-card group flex flex-col justify-between rounded-2xl p-5 transition hover:border-[#24A0ED]/40">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Total in Wallets</span>
            <ChevronRight className="h-4 w-4 text-slate-400 group-hover:text-[#24A0ED]" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">{formatKobo(totalInWalletsKobo)}</p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">Active wallets</span>
            <span className="font-medium text-slate-800">
              {state.wallets.length > 0 ? `${state.wallets.length} Target wallets` : 'No wallet created'}
            </span>
          </div>
        </Link>

        <Link to="/split-rules" className="ice-card group flex flex-col justify-between rounded-2xl p-5 transition hover:border-[#24A0ED]/40">
          <div className="flex items-center justify-between text-xs font-medium text-slate-600">
            <span>Expected Next Split Run</span>
            <ChevronRight className="h-4 w-4 text-slate-400 group-hover:text-[#24A0ED]" />
          </div>
          <p className="mt-3 text-2xl font-bold text-slate-900">{nextPaydayLabel}</p>
          <div className="mt-3 flex items-center justify-between text-xs">
            <span className="text-slate-500">Fund Status:</span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                fundStatusReady
                  ? 'bg-emerald-50 text-emerald-700'
                  : 'bg-rose-50 text-rose-600'
              }`}
            >
              {fundStatusReady ? 'Ready' : 'Unavailable'}
            </span>
          </div>
        </Link>
      </div>
    </div>
  );
};
