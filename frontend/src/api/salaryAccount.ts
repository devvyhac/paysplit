import { isAxiosError } from 'axios';
import apiClient from './client';

export interface SalaryAccount {
  id: string;
  status: 'pending' | 'active' | 'failed';
  provider: string;
  account_number: string | null;
  bank_name: string | null;
  account_name: string | null;
  currency: string;
  ledger_account_id: string;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface SalaryBalance {
  ledger_account_id: string;
  currency: string;
  balance_kobo: number;
}

export const salaryAccountApi = {
  balance: (signal: AbortSignal) =>
    apiClient.get<SalaryBalance>('/salary-account/balance', { signal }),
  get: (signal: AbortSignal) => apiClient.get<SalaryAccount>('/salary-account', { signal }),
  provision: (signal: AbortSignal) =>
    apiClient.post<SalaryAccount>('/salary-account', undefined, { signal }),
};

export function salaryAccountError(error: unknown) {
  if (isAxiosError<{ error?: { code?: string } }>(error)) {
    return { status: error.response?.status, code: error.response?.data?.error?.code };
  }
  return {};
}
