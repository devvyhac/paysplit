import React from 'react';
import { ArrowRight, IdCard } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

export const OnboardingBanner: React.FC = () => {
  const navigate = useNavigate();

  return (
    <div className="flex flex-col gap-3 rounded-2xl border border-[#CBE6FC] bg-[#F4F9FF] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex items-center gap-3.5">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white text-[#24A0ED] shadow-sm border border-[#E1EFFC]">
          <IdCard className="h-5 w-5" />
        </div>
        <div>
          <p className="text-sm font-semibold text-slate-900">Complete Onboarding</p>
          <p className="text-xs text-slate-600">
            Verify your account with BVN or NIN to unlock automated splitting and dedicated payouts.
          </p>
        </div>
      </div>

      <button
        type="button"
        onClick={() => navigate('/kyc')}
        className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#1B8CD4]"
      >
        Complete Onboarding
        <ArrowRight className="h-3.5 w-3.5" />
      </button>
    </div>
  );
};
