import React from 'react';
import { ChevronRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAppState } from '../../context/AppStateContext';
import { formatKobo } from '../../lib/money';

export const PartitionRing: React.FC = () => {
  const { state, plannedAllocation } = useAppState();

  const walletPlannedKobo = plannedAllocation.allocated
    .filter((i) => i.destinationType === 'WALLET')
    .reduce((acc, i) => acc + i.amountKobo, 0);

  const beneficiaryPlannedKobo = plannedAllocation.allocated
    .filter((i) => i.destinationType === 'BENEFICIARY')
    .reduce((acc, i) => acc + i.amountKobo, 0);

  const baseline =
    state.user.monthlySalaryKobo > 0 ? state.user.monthlySalaryKobo : state.salaryBalanceKobo;

  const walletPct = baseline > 0 ? Math.round((walletPlannedKobo * 100) / baseline) : 0;
  const benPct = baseline > 0 ? Math.round((beneficiaryPlannedKobo * 100) / baseline) : 0;
  const remainingPct = Math.max(0, 100 - walletPct - benPct);

  const radius = 64;
  const circumference = 2 * Math.PI * radius;
  const walletArc = (walletPct / 100) * circumference;
  const benArc = (benPct / 100) * circumference;

  return (
    <div className="flex flex-col justify-between rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card">
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium text-slate-800">Salary Partition</p>
        <Link to="/split-rules" className="inline-flex items-center gap-0.5 text-xs font-medium text-[#24A0ED] hover:underline">
          See rules <ChevronRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      <div className="my-5 flex items-center justify-center rounded-2xl border border-slate-100 bg-[#FBFDFF] py-5">
        <div className="relative flex h-44 w-44 items-center justify-center">
          <svg className="h-full w-full -rotate-90" viewBox="0 0 160 160">
            <circle
              cx="80"
              cy="80"
              r={radius}
              fill="none"
              stroke="#E5E7EB"
              strokeWidth="12"
            />
            {benArc > 0 && (
              <circle
                cx="80"
                cy="80"
                r={radius}
                fill="none"
                stroke="#111827"
                strokeWidth="12"
                strokeDasharray={`${benArc} ${circumference}`}
                strokeLinecap="round"
              />
            )}
            {walletArc > 0 && (
              <circle
                cx="80"
                cy="80"
                r={radius}
                fill="none"
                stroke="#24A0ED"
                strokeWidth="12"
                strokeDasharray={`${walletArc} ${circumference}`}
                strokeDashoffset={-benArc}
                strokeLinecap="round"
              />
            )}
          </svg>
          <div className="absolute text-center">
            <p className="text-[11px] text-slate-500">Salary Remaining</p>
            <p className="mt-0.5 text-lg font-bold text-slate-900">
              {formatKobo(plannedAllocation.remainingKobo)}
            </p>
            <p className="text-[11px] font-medium text-emerald-600">
              {baseline > 0 ? `${remainingPct}% Left` : '-% Left'}
            </p>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 pt-1">
        <Link to="/destinations" className="flex items-center justify-between border-l-[3px] border-[#24A0ED] pl-2.5 hover:opacity-80">
          <div>
            <p className="text-sm font-bold text-slate-900">{formatKobo(walletPlannedKobo)}</p>
            <p className="text-[11px] text-slate-500">Wallets</p>
          </div>
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
        </Link>

        <Link to="/destinations?tab=beneficiary" className="flex items-center justify-between border-l-[3px] border-slate-900 pl-2.5 hover:opacity-80">
          <div>
            <p className="text-sm font-bold text-slate-900">{formatKobo(beneficiaryPlannedKobo)}</p>
            <p className="text-[11px] text-slate-500">Beneficiaries</p>
          </div>
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
        </Link>
      </div>
    </div>
  );
};
