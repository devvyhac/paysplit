import React, { useState } from 'react';
import { Briefcase, GitFork, Users, Wallet as WalletIcon } from 'lucide-react';
import { useAppState } from '../../context/AppStateContext';
import { nairaToKobo } from '../../lib/money';
import { ModalShell } from '../modals/ModalShell';

interface SetupWizardModalProps {
  open: boolean;
  onClose: () => void;
}

export const SetupWizardModal: React.FC<SetupWizardModalProps> = ({ open, onClose }) => {
  const { state, createWallet, createBeneficiary, saveRule, completeSetupWizard } = useAppState();
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1);

  // Step 1: Income
  const [employer, setEmployer] = useState(state.user.employerName || 'Talent Nation');
  const [monthlySalary, setMonthlySalary] = useState('850000');
  const [payday, setPayday] = useState(state.user.expectedPaydayDay || 25);

  // Step 2: First Wallet
  const [walletName, setWalletName] = useState('Emergency Buffer');
  const [walletCategory, setWalletCategory] = useState('Emergency');
  const [walletTarget, setWalletTarget] = useState('1000000');
  const [createdWalletId, setCreatedWalletId] = useState<string | undefined>(state.wallets[0]?.id);

  // Step 3: First Beneficiary
  const [benName, setBenName] = useState('Mrs. Funke Adebayo');
  const [benBank, setBenBank] = useState('GTBank PLC');
  const [benAcct, setBenAcct] = useState('0123454857');
  const [createdBenId, setCreatedBenId] = useState<string | undefined>(state.beneficiaries[0]?.id);

  // Step 4: First Rule
  const [ruleName, setRuleName] = useState('Emergency Savings');
  const [rulePct, setRulePct] = useState('20');

  const steps = [
    { num: 1, title: 'Income', sub: 'Salary Info', icon: Briefcase },
    { num: 2, title: 'Wallets', sub: 'Savings Vault', icon: WalletIcon },
    { num: 3, title: 'Recipients', sub: 'Beneficiary', icon: Users },
    { num: 4, title: 'Rules', sub: 'Split Strategy', icon: GitFork },
  ] as const;

  const handleNext = () => {
    if (step === 1) {
      completeSetupWizard({
        employerName: employer,
        monthlySalaryKobo: nairaToKobo(monthlySalary),
        expectedPaydayDay: payday,
      });
      setStep(2);
      return;
    }
    if (step === 2) {
      if (walletName.trim()) {
        const w = createWallet({
          name: walletName,
          category: walletCategory,
          targetKobo: nairaToKobo(walletTarget) || null,
          color: 'green',
        });
        setCreatedWalletId(w.id);
      }
      setStep(3);
      return;
    }
    if (step === 3) {
      if (benName.trim() && /^\d{10}$/.test(benAcct.trim())) {
        const b = createBeneficiary({
          name: benName,
          bankName: benBank,
          accountNumber: benAcct.trim(),
          category: 'Family Support',
        });
        setCreatedBenId(b.id);
      }
      setStep(4);
      return;
    }
    if (step === 4) {
      const targetWallet = createdWalletId ?? state.wallets[0]?.id;
      if (ruleName.trim() && (targetWallet || createdBenId)) {
        saveRule({
          name: ruleName,
          priority: 1,
          ruleType: 'PERCENT_OF_SALARY',
          value: Math.min(100, Math.max(1, Number(rulePct) || 20)),
          destinationType: targetWallet ? 'WALLET' : 'BENEFICIARY',
          targetWalletId: targetWallet,
          beneficiaryId: targetWallet ? undefined : createdBenId,
        });
      }
      completeSetupWizard({ onboardingWizardCompleted: true });
      onClose();
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      title="Configure your Salary Partitions"
      subtitle="Complete 4 steps to activate automated payroll distribution."
      maxWidthClass="max-w-xl"
    >
      {/* Stepper matching dashboard-4..6.svg */}
      <div className="mb-6 grid grid-cols-4 gap-2">
        {steps.map((s) => {
          const Icon = s.icon;
          const active = step === s.num;
          const done = step > s.num;
          return (
            <div key={s.num} className="flex flex-col items-center text-center">
              <div
                className={`flex h-10 w-10 items-center justify-center rounded-xl border transition ${
                  active
                    ? 'border-[#24A0ED] bg-[#EAF6FF] text-[#24A0ED]'
                    : done
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-600'
                    : 'border-slate-200 bg-slate-50 text-slate-400'
                }`}
              >
                <Icon className="h-4 w-4" />
              </div>
              <span className={`mt-1.5 text-xs font-semibold ${active ? 'text-slate-900' : 'text-slate-500'}`}>
                {s.title}
              </span>
              <span className="text-[10px] text-slate-400">{s.sub}</span>
            </div>
          );
        })}
      </div>

      {step === 1 && (
        <div className="space-y-3.5">
          <h3 className="text-sm font-semibold text-slate-900">Salary Income Profile</h3>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Employer Name</label>
            <input
              type="text"
              value={employer}
              onChange={(e) => setEmployer(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Monthly Salary (₦)</label>
              <input
                type="text"
                value={monthlySalary}
                onChange={(e) => setMonthlySalary(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Expected Payday</label>
              <input
                type="number"
                min={1}
                max={31}
                value={payday}
                onChange={(e) => setPayday(Number(e.target.value) || 25)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="space-y-3.5">
          <h3 className="text-sm font-semibold text-slate-900">Create First Wallet</h3>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Wallet Name</label>
              <input
                type="text"
                value={walletName}
                onChange={(e) => setWalletName(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Category</label>
              <select
                value={walletCategory}
                onChange={(e) => setWalletCategory(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] bg-white px-3 py-2.5 text-sm"
              >
                <option value="Emergency">Emergency</option>
                <option value="Vacation">Vacation</option>
                <option value="Investment">Investment</option>
              </select>
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Target Amount (₦)</label>
            <input
              type="text"
              value={walletTarget}
              onChange={(e) => setWalletTarget(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
            />
          </div>
        </div>
      )}

      {step === 3 && (
        <div className="space-y-3.5">
          <h3 className="text-sm font-semibold text-slate-900">Add First Beneficiary</h3>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">Recipient Name</label>
            <input
              type="text"
              value={benName}
              onChange={(e) => setBenName(e.target.value)}
              className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Bank</label>
              <input
                type="text"
                value={benBank}
                onChange={(e) => setBenBank(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Account Number</label>
              <input
                type="text"
                maxLength={10}
                value={benAcct}
                onChange={(e) => setBenAcct(e.target.value.replace(/\D/g, ''))}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
          </div>
        </div>
      )}

      {step === 4 && (
        <div className="space-y-3.5">
          <h3 className="text-sm font-semibold text-slate-900">Create First Split Rule</h3>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Rule Name</label>
              <input
                type="text"
                value={ruleName}
                onChange={(e) => setRuleName(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Percentage of Salary (%)</label>
              <input
                type="number"
                min={1}
                max={100}
                value={rulePct}
                onChange={(e) => setRulePct(e.target.value)}
                className="w-full rounded-xl border border-[#E4E4E4] px-3 py-2.5 text-sm"
              />
            </div>
          </div>
        </div>
      )}

      <div className="mt-6 flex gap-3">
        <button
          type="button"
          onClick={() => (step === 1 ? onClose() : setStep((s) => (s - 1) as 1 | 2 | 3 | 4))}
          className="flex-1 rounded-xl border border-[#E4E4E4] bg-white py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          {step === 1 ? 'Skip for Now' : 'Go Back'}
        </button>
        <button
          type="button"
          onClick={handleNext}
          className="flex-1 rounded-xl bg-[#24A0ED] py-2.5 text-sm font-semibold text-white hover:bg-[#1B8CD4]"
        >
          {step === 4 ? 'Complete Setup & Launch Dashboard' : 'Next'}
        </button>
      </div>
    </ModalShell>
  );
};
