import React, { useState } from 'react';
import { Bell, ChevronLeft, ChevronRight, Play, Plus, Upload } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAppState } from '../../context/AppStateContext';

interface HeroBannerProps {
  onExportCsv: () => void;
  onCreateWallet: () => void;
  onRunSplit: () => void;
}

export const HeroBanner: React.FC<HeroBannerProps> = ({
  onExportCsv,
  onCreateWallet,
  onRunSplit,
}) => {
  const { state } = useAppState();
  const [notifIdx, setNotifIdx] = useState(0);

  const notifications = state.notifications;
  const activeNotif = notifications[notifIdx % Math.max(1, notifications.length)];

  const todayFormatted = new Date().toLocaleDateString('en-US', {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  });

  const hour = new Date().getHours();
  const greeting = hour < 12 ? 'Good Morning' : hour < 17 ? 'Good Afternoon' : 'Good Evening';

  return (
    <section className="hero-gradient relative overflow-hidden text-white">
      <div className="mx-auto max-w-[1320px] px-4 pb-8 pt-6 sm:px-6">
        {/* Top floating notification carousel card matching dashboard.png */}
        <div className="mx-auto mb-6 max-w-md rounded-2xl border border-white/10 bg-white/[0.04] p-4 backdrop-blur-sm">
          <div className="flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-slate-300">
              <Bell className="h-3.5 w-3.5 text-[#24A0ED]" />
              Notification
            </span>
            <div className="flex items-center gap-2">
              {notifications.length > 1 && (
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    aria-label="Previous notification"
                    onClick={() =>
                      setNotifIdx((i) => (i - 1 + notifications.length) % notifications.length)
                    }
                    className="rounded p-0.5 text-slate-400 hover:text-white"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    aria-label="Next notification"
                    onClick={() => setNotifIdx((i) => (i + 1) % notifications.length)}
                    className="rounded p-0.5 text-slate-400 hover:text-white"
                  >
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
              <Link
                to={activeNotif?.linkTo ?? '/transactions'}
                className="inline-flex items-center gap-0.5 font-medium text-[#24A0ED] hover:underline"
              >
                View <ChevronRight className="h-3 w-3" />
              </Link>
            </div>
          </div>

          <p className="mt-2.5 text-sm leading-relaxed text-slate-100">
            {activeNotif
              ? activeNotif.body
              : 'Welcome to Paysplit! Configure your salary partitions and run automated splits.'}
          </p>

          <div className="mt-3 flex justify-center gap-1.5">
            {(notifications.length > 0 ? notifications.slice(0, 3) : [{ id: '0' }]).map((item, idx) => (
              <span
                key={item.id}
                className={`h-1 rounded-full transition-all ${
                  idx === notifIdx % Math.max(1, Math.min(3, notifications.length))
                    ? 'w-5 bg-[#24A0ED]'
                    : 'w-2 bg-white/25'
                }`}
              />
            ))}
          </div>
        </div>

        {/* Bottom greeting + action buttons */}
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight sm:text-[28px]">
              {greeting}, {state.user.firstName}!
            </h1>
            <p className="mt-1 text-xs text-slate-300">{todayFormatted}</p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={onExportCsv}
              className="inline-flex items-center gap-2 rounded-xl border border-white/20 bg-white/5 px-4 py-2.5 text-xs font-medium text-white hover:bg-white/10"
            >
              Export
              <Upload className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={onCreateWallet}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#24A0ED] px-4 py-2.5 text-xs font-semibold text-white shadow-sm hover:bg-[#1B8CD4]"
            >
              <Plus className="h-3.5 w-3.5" />
              Create Wallet
            </button>
            <button
              type="button"
              onClick={onRunSplit}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-500 px-4 py-2.5 text-xs font-semibold text-white shadow-sm hover:bg-emerald-600"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              Run Split Now
            </button>
          </div>
        </div>
      </div>
    </section>
  );
};
