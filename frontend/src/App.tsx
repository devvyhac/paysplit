import { isCancel } from 'axios';
import React, { useState, useEffect } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { TopNavbar } from './components/layout/TopNavbar';
import { AccountDetailsModal } from './components/modals/AccountDetailsModal';
import { AppStateProvider, useAppState } from './context/AppStateContext';
import { AdminSimulatedPayInsPage } from './pages/AdminSimulatedPayInsPage';
import { AnalyticsPage } from './pages/AnalyticsPage';
import { AuthPage } from './pages/AuthPage';
import { BeneficiaryDetailPage } from './pages/BeneficiaryDetailPage';
import { DashboardPage } from './pages/DashboardPage';
import { DestinationsPage } from './pages/DestinationsPage';
import { KycOnboardingPage } from './pages/KycOnboardingPage';
import { ProfileSettingsPage } from './pages/ProfileSettingsPage';
import { SplitRulesPage } from './pages/SplitRulesPage';
import { TransactionsPage } from './pages/TransactionsPage';
import { WalletDetailPage } from './pages/WalletDetailPage';
import apiClient from './api/client';
import { customerApi, kycProfilePatch } from './api/customer';
import { createInitialState } from './api/mockClient';

const AuthLoading: React.FC = () => (
  <div className="min-h-screen bg-[#FBFDFF] flex items-center justify-center">
    <Loader2 className="h-8 w-8 animate-spin text-[#24A0ED]" />
  </div>
);

const AppShell: React.FC = () => {
  const { state, setAuth, updateProfile } = useAppState();
  const { key: viewKey } = useLocation();
  const accountView = JSON.stringify([state.user.id, state.isDemoSession, viewKey]);
  const [openAccountView, setOpenAccountView] = useState<string | null>(null);
  const openAccountDetails = () => setOpenAccountView(accountView);
  const [authChecked, setAuthChecked] = useState(false);

  // Check auth status on mount if we have tokens
  useEffect(() => {
    let mounted = true;
    // Safety timeout in case auth check hangs
    const timeoutId = setTimeout(() => {
      if (mounted) setAuthChecked(true);
    }, 5000);

    const checkAuth = async () => {
      try {
        if (apiClient.isAuthenticated()) {
          try {
            const user = await apiClient.getMe();
            // Sync app state with real user data
            if (mounted) {
              setAuth({
                id: user.id,
                role: user.role,
                accountCode: '',
                firstName: user.first_name,
                lastName: user.last_name,
                email: user.email,
                phone: '',
                memberSince: new Date().toLocaleDateString('en-US', { month: 'long', year: 'numeric' }),
                kycStatus: 'UNVERIFIED',
                tierLabel: 'Tier 0 (Unverified)',
                employerName: '',
                monthlySalaryKobo: 0,
                expectedPaydayDay: 25,
                onboardingWizardCompleted: false,
              });
              void customerApi.getKyc().then((status) => {
                if (mounted) updateProfile(kycProfilePatch(status));
              }).catch(() => {
                // KYC remains available independently of session hydration.
              });
            }
          } catch (error) {
            if (mounted && !isCancel(error)) {
              apiClient.clearAuth();
              setAuth(createInitialState().user, false);
            }
          }
        } else {
          if (mounted && state.isAuthenticated && !state.isDemoSession) {
            setAuth(createInitialState().user, false);
          }
        }
      } finally {
        if (mounted) {
          clearTimeout(timeoutId);
          setAuthChecked(true);
        }
      }
    };
    checkAuth();
    return () => { mounted = false; clearTimeout(timeoutId); };
  }, [setAuth, updateProfile, state.isAuthenticated, state.isDemoSession]);

  useEffect(() => {
    setOpenAccountView(null);
  }, [accountView, state.isAuthenticated]);

  if (!authChecked) {
    return <AuthLoading />;
  }

  if (!state.isAuthenticated) {
    return (
      <Routes>
        <Route path="/auth" element={<AuthPage />} />
        <Route path="/verify-email" element={<AuthPage />} />
        <Route path="/reset-password" element={<AuthPage />} />
        <Route path="*" element={<Navigate to="/auth" replace />} />
      </Routes>
    );
  }

  const isAdmin = !state.isDemoSession && state.user.role === 'admin';

  return (
    <div className="min-h-screen bg-[#FBFDFF]">
      <TopNavbar onOpenAccountDetails={openAccountDetails} />
      <Routes>
        <Route path="/auth" element={<Navigate to="/dashboard" replace />} />
        <Route path="/verify-email" element={<AuthPage />} />
        <Route path="/reset-password" element={<AuthPage />} />
        <Route
          path="/dashboard"
          element={<DashboardPage onOpenAccountDetails={openAccountDetails} />}
        />
        <Route path="/kyc" element={<KycOnboardingPage />} />
        <Route path="/admin/simulated-pay-ins" element={isAdmin
          ? <AdminSimulatedPayInsPage />
          : <div className="mx-auto max-w-3xl p-6" role="alert">Administrator privileges are required.</div>}
        />
        <Route path="/transactions" element={<TransactionsPage />} />
        <Route path="/destinations" element={<DestinationsPage />} />
        <Route path="/destinations/wallet/:id" element={<WalletDetailPage />} />
        <Route path="/destinations/beneficiary/:id" element={<BeneficiaryDetailPage />} />
        <Route
          path="/split-rules"
          element={<SplitRulesPage onOpenAccountDetails={openAccountDetails} />}
        />
        <Route path="/analytics" element={<AnalyticsPage />} />
        <Route
          path="/profile"
          element={<ProfileSettingsPage />}
        />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>

      {openAccountView === accountView && (
        <AccountDetailsModal
          key={accountView}
          demo={Boolean(state.isDemoSession)}
          onClose={() => setOpenAccountView(null)}
        />
      )}
    </div>
  );
};

export const App: React.FC = () => {
  return (
    <AppStateProvider>
      <BrowserRouter>
        <AppShell />
      </BrowserRouter>
    </AppStateProvider>
  );
};

export default App;