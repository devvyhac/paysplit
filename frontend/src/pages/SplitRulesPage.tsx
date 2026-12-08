import React, { useMemo, useState } from 'react';
import { Pause, Pencil, Play, Plus, Search, Trash2 } from 'lucide-react';
import { PageHeader } from '../components/layout/PageHeader';
import { RunSplitModal } from '../components/modals/RunSplitModal';
import { SplitRuleModal } from '../components/modals/SplitRuleModal';
import { useAppState } from '../context/AppStateContext';
import { calculateRequiredKobo } from '../lib/allocationEngine';
import { formatDateTimeBadge, formatKobo } from '../lib/money';
import { SplitRule } from '../types/paysplit';

interface SplitRulesPageProps {
  onOpenAccountDetails: () => void;
}

const SEGMENT_COLORS = [
  'bg-[#24A0ED]',
  'bg-[#38BDF8]',
  'bg-slate-900',
  'bg-[#0C4A6E]',
  'bg-[#1E3A8A]',
  'bg-indigo-500',
];

const DOT_COLORS = [
  'bg-[#24A0ED]',
  'bg-[#38BDF8]',
  'bg-slate-900',
  'bg-[#0C4A6E]',
  'bg-[#1E3A8A]',
  'bg-indigo-500',
];

export const SplitRulesPage: React.FC<SplitRulesPageProps> = ({ onOpenAccountDetails }) => {
  const { state, plannedAllocation, toggleRuleStatus, deleteRule } = useAppState();
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'ACTIVE' | 'PAUSED'>('ALL');
  const [search, setSearch] = useState('');
  const [ruleModalOpen, setRuleModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<SplitRule | null>(null);
  const [runSplitOpen, setRunSplitOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const baselineSalary =
    state.user.monthlySalaryKobo > 0 ? state.user.monthlySalaryKobo : state.salaryBalanceKobo;

  const allocPct =
    baselineSalary > 0
      ? Math.min(100, Math.round((plannedAllocation.totalAllocatedKobo * 100) / baselineSalary))
      : 0;

  const getDestinationLabel = (rule: SplitRule): string => {
    if (rule.destinationType === 'WALLET') {
      const w = state.wallets.find((item) => item.id === rule.targetWalletId);
      return w ? `${w.name} (wallet)` : 'Wallet';
    }
    const b = state.beneficiaries.find((item) => item.id === rule.beneficiaryId);
    return b ? `${b.name} (${b.bankName})` : 'Beneficiary';
  };

  const filteredRules = useMemo(() => {
    return [...state.rules]
      .sort((a, b) => a.priority - b.priority)
      .filter((r) => (statusFilter === 'ALL' ? true : r.status === statusFilter))
      .filter((r) => {
        if (!search.trim()) return true;
        const q = search.toLowerCase();
        return r.name.toLowerCase().includes(q) || getDestinationLabel(r).toLowerCase().includes(q);
      });
  }, [state.rules, statusFilter, search, state.wallets, state.beneficiaries]);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 4500);
  };

  return (
    <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6">
      <PageHeader
        title="Split Rules"
        breadcrumbs={[{ label: 'Dashboard', to: '/dashboard' }, { label: 'Split Rules' }]}
        actions={
          <>
            <button
              type="button"
              onClick={() => setRunSplitOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2.5 text-xs font-semibold text-white hover:bg-emerald-600"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              Run Split Now
            </button>
            <button
              type="button"
              onClick={() => {
                setEditingRule(null);
                setRuleModalOpen(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
            >
              <Plus className="h-3.5 w-3.5" />
              Add New Rule
            </button>
          </>
        }
      />

      {toast && (
        <div className="mb-4 flex items-center justify-between rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-900">
          <span>{toast}</span>
          <button type="button" onClick={() => setToast(null)} className="text-emerald-700 underline">
            Dismiss
          </button>
        </div>
      )}

      {/* Monthly Salary Baseline + Segmented Allocation Bar matching Split Rules.svg */}
      <div className="ice-card mb-6 rounded-3xl p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <p className="text-xs font-medium text-slate-500">Monthly Salary Baseline</p>
            <p className="mt-1 text-3xl font-bold tracking-tight text-slate-900">
              {formatKobo(baselineSalary)}
            </p>
          </div>

          <div className="flex items-center gap-8">
            <div>
              <p className="text-xs text-slate-500">Total Allocated</p>
              <p className="mt-1 text-lg font-bold text-slate-900">
                {formatKobo(plannedAllocation.totalAllocatedKobo)}
              </p>
            </div>
            <div>
              <p className="text-xs text-slate-500">Spend Account Remainder</p>
              <p className="mt-1 text-lg font-bold text-emerald-600">
                {formatKobo(plannedAllocation.remainingKobo)}
              </p>
            </div>
          </div>
        </div>

        <div className="mt-6">
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="text-slate-600">
              Allocation Progress: <strong className="text-slate-900">{allocPct}% of Salary</strong>
            </span>
            <span className="text-slate-500">{formatKobo(plannedAllocation.remainingKobo)} unallocated</span>
          </div>

          {/* Segmented Bar */}
          <div className="flex h-5 w-full overflow-hidden rounded-full bg-slate-200/70">
            {plannedAllocation.allocated.map((item, idx) => {
              const widthPct =
                baselineSalary > 0 ? Math.max(2, (item.amountKobo * 100) / baselineSalary) : 0;
              return (
                <div
                  key={item.ruleId}
                  title={`${item.ruleName}: ${formatKobo(item.amountKobo)}`}
                  className={`striped-progress h-full transition-all ${
                    SEGMENT_COLORS[idx % SEGMENT_COLORS.length]
                  }`}
                  style={{ width: `${widthPct}%` }}
                />
              );
            })}
          </div>

          {/* Legend */}
          <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-slate-700">
            {plannedAllocation.allocated.map((item, idx) => (
              <span key={item.ruleId} className="inline-flex items-center gap-1.5">
                <span className={`h-2 w-2 rounded-full ${DOT_COLORS[idx % DOT_COLORS.length]}`} />
                {item.ruleName}
              </span>
            ))}
            <span className="inline-flex items-center gap-1.5 text-slate-500">
              <span className="h-2 w-2 rounded-full bg-slate-300" />
              Spend Balance
            </span>
          </div>
        </div>
      </div>

      {/* All Salary Rules Table */}
      <div className="rounded-3xl border border-[#E4E4E4] bg-white p-5 shadow-card">
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="text-sm font-semibold text-slate-900">All Salary Rules</h2>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative">
              <Search className="absolute left-3 top-2.5 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search"
                className="w-44 rounded-xl border border-[#E4E4E4] py-1.5 pl-8 pr-3 text-xs focus:border-[#24A0ED] focus:outline-none"
              />
            </div>

            <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-0.5 text-xs">
              {(['ALL', 'ACTIVE', 'PAUSED'] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  onClick={() => setStatusFilter(st)}
                  className={`rounded-lg px-3 py-1 font-medium capitalize ${
                    statusFilter === st ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500'
                  }`}
                >
                  {st.toLowerCase()}
                </button>
              ))}
            </div>
          </div>
        </div>

        {filteredRules.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-200 py-12 text-center">
            <p className="text-sm font-semibold text-slate-800">No split rules found</p>
            <p className="mt-1 text-xs text-slate-500">
              Add a priority split rule to automate allocations to your wallets and beneficiaries.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-100 text-[11px] font-medium text-slate-400">
                  <th className="py-2.5 pr-3">Priority</th>
                  <th className="py-2.5 px-3">Rule Name</th>
                  <th className="py-2.5 px-3">Destination</th>
                  <th className="py-2.5 px-3">Method</th>
                  <th className="py-2.5 px-3">Date Created</th>
                  <th className="py-2.5 px-3">Estimated / Month</th>
                  <th className="py-2.5 px-3">Status</th>
                  <th className="py-2.5 pl-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredRules.map((rule) => {
                  const estKobo =
                    baselineSalary > 0 ? calculateRequiredKobo(baselineSalary, rule) : rule.allocatedThisMonthKobo;
                  return (
                    <tr key={rule.id} className="hover:bg-slate-50/80">
                      <td className="py-3.5 pr-3 font-semibold text-slate-500">#{rule.priority}</td>
                      <td className="py-3.5 px-3 font-medium text-slate-900">{rule.name}</td>
                      <td className="py-3.5 px-3 text-slate-700">{getDestinationLabel(rule)}</td>
                      <td className="py-3.5 px-3 font-medium text-slate-800">
                        {rule.ruleType === 'PERCENT_OF_SALARY'
                          ? `${rule.value}%`
                          : formatKobo(rule.value)}
                      </td>
                      <td className="py-3.5 px-3 text-slate-500">{formatDateTimeBadge(rule.createdAt)}</td>
                      <td className="py-3.5 px-3 font-semibold text-slate-900">
                        {rule.ruleType === 'FIXED_KOBO' ? formatKobo(rule.value) : formatKobo(estKobo)}
                      </td>
                      <td className="py-3.5 px-3">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                            rule.status === 'ACTIVE'
                              ? 'bg-emerald-50 text-emerald-700'
                              : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          {rule.status === 'ACTIVE' ? 'Active' : 'Paused'}
                        </span>
                      </td>
                      <td className="py-3.5 pl-3">
                        <div className="flex items-center justify-end gap-1.5">
                          <button
                            type="button"
                            title={rule.status === 'ACTIVE' ? 'Pause rule' : 'Resume rule'}
                            onClick={() => toggleRuleStatus(rule.id)}
                            className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                          >
                            {rule.status === 'ACTIVE' ? (
                              <Pause className="h-3.5 w-3.5" />
                            ) : (
                              <Play className="h-3.5 w-3.5" />
                            )}
                          </button>
                          <button
                            type="button"
                            title="Edit rule"
                            onClick={() => {
                              setEditingRule(rule);
                              setRuleModalOpen(true);
                            }}
                            className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                          >
                            <Pencil className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title="Delete rule"
                            onClick={() => deleteRule(rule.id)}
                            className="rounded-lg p-1.5 text-rose-500 hover:bg-rose-50"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <SplitRuleModal
        open={ruleModalOpen}
        onClose={() => setRuleModalOpen(false)}
        editingRule={editingRule}
      />
      <RunSplitModal
        open={runSplitOpen}
        onClose={() => setRunSplitOpen(false)}
        onOpenAccountDetails={onOpenAccountDetails}
        onExecuted={showToast}
      />
    </main>
  );
};
