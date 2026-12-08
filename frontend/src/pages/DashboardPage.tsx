import React, { useMemo, useState } from 'react';
import { ChevronRight, Search, Sparkles } from 'lucide-react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { CashFlowChart } from '../components/dashboard/CashFlowChart';
import { HeroBanner } from '../components/dashboard/HeroBanner';
import { KpiRow } from '../components/dashboard/KpiRow';
import { OnboardingBanner } from '../components/dashboard/OnboardingBanner';
import { PartitionRing } from '../components/dashboard/PartitionRing';
import { SetupWizardModal } from '../components/dashboard/SetupWizardModal';
import { CreateWalletModal } from '../components/modals/CreateWalletModal';
import { ReceiptModal } from '../components/modals/ReceiptModal';
import { RunSplitModal } from '../components/modals/RunSplitModal';
import { WalletCompactRow } from '../components/WalletCardTile';
import { useAppState } from '../context/AppStateContext';
import { exportTransactionsCsv } from '../lib/csvExport';
import { formatDateShort, formatKobo } from '../lib/money';
import { LedgerTransaction } from '../types/paysplit';

interface DashboardPageProps {
  onOpenAccountDetails: () => void;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({ onOpenAccountDetails }) => {
  const { state } = useAppState();
  const navigate = useNavigate();
  const { state: navigationState } = useLocation();

  const [activityFilter, setActivityFilter] = useState<'ALL' | 'WALLET' | 'BENEFICIARY'>('ALL');
  const [activitySearch, setActivitySearch] = useState('');
  const [createWalletOpen, setCreateWalletOpen] = useState(false);
  const [runSplitOpen, setRunSplitOpen] = useState(false);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [selectedTx, setSelectedTx] = useState<LedgerTransaction | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const filteredActivities = useMemo(() => {
    return state.transactions
      .filter((tx) => {
        if (activityFilter === 'WALLET') return tx.kind === 'WALLET_SPLIT' || tx.kind === 'WALLET_TO_SALARY';
        if (activityFilter === 'BENEFICIARY') return tx.kind === 'BENEFICIARY_PAYOUT';
        return true;
      })
      .filter((tx) => {
        if (!activitySearch.trim()) return true;
        const q = activitySearch.toLowerCase();
        return (
          tx.destinationLabel.toLowerCase().includes(q) ||
          tx.category.toLowerCase().includes(q) ||
          tx.reference.toLowerCase().includes(q)
        );
      });
  }, [state.transactions, activityFilter, activitySearch]);

  const showToast = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 4500);
  };

  return (
    <div>
      <HeroBanner
        onExportCsv={() => exportTransactionsCsv(state.transactions)}
        onCreateWallet={() => setCreateWalletOpen(true)}
        onRunSplit={() => setRunSplitOpen(true)}
      />

      <main className="mx-auto max-w-[1320px] space-y-5 px-4 py-6 sm:px-6">
        {navigationState?.emailVerified && (
          <div role="status" className="flex items-center justify-between rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
            <span>Your email has been verified.</span>
            <button type="button" onClick={() => navigate('/dashboard', { replace: true })} className="text-emerald-700 underline">
              Dismiss
            </button>
          </div>
        )}
        {toast && (
          <div className="flex items-center justify-between rounded-2xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-900">
            <span>{toast}</span>
            <button type="button" onClick={() => setToast(null)} className="text-emerald-700 underline">
              Dismiss
            </button>
          </div>
        )}

        {/* Complete Onboarding Banner when Unverified (matching dashboard-2.png) */}
        {state.user.kycStatus !== 'VERIFIED' && <OnboardingBanner />}

        {/* Setup Wizard nudge when new user has no rules yet */}
        {!state.user.onboardingWizardCompleted && state.rules.length === 0 && (
          <div className="flex flex-col gap-3 rounded-2xl border border-[#E4E4E4] bg-white px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2.5 text-xs text-slate-700">
              <Sparkles className="h-4 w-4 text-[#24A0ED]" />
              <span>
                <strong>Quick Setup:</strong> Configure your salary baseline, first wallet, beneficiary, and split rule in 4 steps.
              </span>
            </div>
            <button
              type="button"
              onClick={() => setWizardOpen(true)}
              className="rounded-xl border border-[#24A0ED] bg-[#F4F9FF] px-3.5 py-1.5 text-xs font-semibold text-[#24A0ED] hover:bg-[#EAF5FF]"
            >
              Launch Partition Wizard
            </button>
          </div>
        )}

        <KpiRow onOpenAccountDetails={onOpenAccountDetails} />

        {/* Cash Flow Chart + Salary Partition Ring */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <div className="lg:col-span-8">
            <CashFlowChart
              transactions={state.transactions}
              headlineBalanceKobo={state.salaryBalanceKobo}
            />
          </div>
          <div className="lg:col-span-4">
            <PartitionRing />
          </div>
        </div>

        {/* Bottom Row: Recent Activity & Splits + Wallets */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* Recent Activity & Splits */}
          <div className="rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card lg:col-span-8">
            <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Recent Activity & Splits</h2>

              <div className="flex flex-wrap items-center gap-2">
                <div className="relative">
                  <Search className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
                  <input
                    type="text"
                    value={activitySearch}
                    onChange={(e) => setActivitySearch(e.target.value)}
                    placeholder="Search"
                    className="w-36 rounded-xl border border-[#E4E4E4] py-1.5 pl-8 pr-2.5 text-xs focus:border-[#24A0ED] focus:outline-none"
                  />
                </div>

                <div className="inline-flex rounded-xl border border-[#E4E4E4] bg-slate-50 p-0.5 text-xs">
                  {(
                    [
                      { id: 'ALL', label: 'All Transactions' },
                      { id: 'WALLET', label: 'Wallets' },
                      { id: 'BENEFICIARY', label: 'Beneficiaries' },
                    ] as const
                  ).map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActivityFilter(tab.id)}
                      className={`rounded-lg px-2.5 py-1 font-medium transition ${
                        activityFilter === tab.id
                          ? 'bg-white text-slate-900 shadow-sm'
                          : 'text-slate-500 hover:text-slate-800'
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {filteredActivities.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-200 py-12 text-center">
                <p className="text-sm font-semibold text-slate-800">No activity yet</p>
                <p className="mt-1 text-xs text-slate-500">
                  Simulate a salary pay-in or run your split rules to see ledger activity here.
                </p>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-100 text-[11px] font-medium text-slate-400">
                      <th className="py-2.5 pr-3">Destination / Rule</th>
                      <th className="py-2.5 px-3">Category</th>
                      <th className="py-2.5 px-3">Date</th>
                      <th className="py-2.5 px-3">Status</th>
                      <th className="py-2.5 pl-3 text-right">Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredActivities.slice(0, 5).map((tx) => (
                      <tr
                        key={tx.id}
                        onClick={() => setSelectedTx(tx)}
                        className="cursor-pointer transition hover:bg-slate-50/80"
                      >
                        <td className="py-3 pr-3 font-medium text-slate-900">{tx.destinationLabel}</td>
                        <td className="py-3 px-3">
                          <span className="rounded-lg border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] text-slate-600">
                            {tx.category}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-slate-500">{formatDateShort(tx.dateIso)}</td>
                        <td className="py-3 px-3">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              tx.status === 'Success'
                                ? 'bg-emerald-50 text-emerald-700'
                                : tx.status === 'Skipped'
                                ? 'bg-amber-50 text-amber-700'
                                : 'bg-rose-50 text-rose-700'
                            }`}
                          >
                            {tx.status}
                          </span>
                        </td>
                        <td
                          className={`py-3 pl-3 text-right font-semibold ${
                            tx.signedDisplayKobo > 0
                              ? 'text-emerald-600'
                              : tx.kind === 'BENEFICIARY_PAYOUT'
                              ? 'text-rose-600'
                              : 'text-[#24A0ED]'
                          }`}
                        >
                          {formatKobo(tx.signedDisplayKobo, { showPlus: true })}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="mt-4 flex items-center justify-between border-t border-slate-100 pt-3 text-xs text-slate-500">
              <span>
                Showing {Math.min(5, filteredActivities.length)} of {filteredActivities.length} activity entries
              </span>
              <Link to="/transactions" className="inline-flex items-center gap-0.5 font-medium text-[#24A0ED] hover:underline">
                View Full Ledger <ChevronRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </div>

          {/* Wallets Right Card */}
          <div className="flex flex-col justify-between rounded-2xl border border-[#E4E4E4] bg-white p-5 shadow-card lg:col-span-4">
            <div>
              <div className="mb-4 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-900">Wallets</h2>
                <Link to="/destinations" className="text-slate-400 hover:text-[#24A0ED]">
                  <ChevronRight className="h-4 w-4" />
                </Link>
              </div>

              {state.wallets.length === 0 ? (
                <div className="py-10 text-center">
                  <p className="text-sm font-semibold text-slate-800">No wallet yet</p>
                  <p className="mt-1 text-xs text-slate-500">
                    You have no wallet to display yet. Create a wallet
                  </p>
                  <button
                    type="button"
                    onClick={() => setCreateWalletOpen(true)}
                    className="mt-4 rounded-xl bg-[#24A0ED] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
                  >
                    Create Wallet
                  </button>
                </div>
              ) : (
                <div className="space-y-2.5">
                  {state.wallets.slice(0, 4).map((wal) => (
                    <WalletCompactRow
                      key={wal.id}
                      wallet={wal}
                      onClick={() => navigate(`/destinations/wallet/${wal.id}`)}
                    />
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </main>

      <CreateWalletModal open={createWalletOpen} onClose={() => setCreateWalletOpen(false)} />
      <RunSplitModal
        open={runSplitOpen}
        onClose={() => setRunSplitOpen(false)}
        onOpenPayIn={onOpenAccountDetails}
        onExecuted={showToast}
      />
      <SetupWizardModal open={wizardOpen} onClose={() => setWizardOpen(false)} />
      <ReceiptModal open={!!selectedTx} onClose={() => setSelectedTx(null)} transaction={selectedTx} />
    </div>
  );
};
