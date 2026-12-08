import { isAxiosError } from 'axios';
import apiClient from './client';
import type { UserProfile } from '../types/paysplit';

interface Profile {
  country: string;
  phone: string;
  expected_salary_day: number | null;
}

export interface Customer {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  status: string;
  email_verified_at: string | null;
  profile: Profile | null;
}

export interface KycStatus {
  verification_id: string | null;
  provider: string | null;
  id_type: 'bvn' | 'nin' | null;
  identifier_masked: string | null;
  identifier_last4: string | null;
  overall_status: string;
  identity_status: string;
  liveness_status: string;
  tier: string;
  next_action: string;
  failure_reason: string | null;
}

export const customerApi = {
  get: () => apiClient.get<Customer>('/me'),
  saveNames: (first_name: string, last_name: string) =>
    apiClient.patch<Customer>('/me', { first_name, last_name }),
  saveProfile: (profile: Profile) => apiClient.put<Profile>('/me/profile', profile),
  getKyc: () => apiClient.get<KycStatus>('/kyc/status'),
  startKyc: (id_type: 'bvn' | 'nin', identifier: string, selfie_image?: string) =>
    apiClient.post<KycStatus>('/kyc/start', { id_type, identifier, selfie_image }),
  submitCode: (code: string) => apiClient.post<KycStatus>('/kyc/submit-code', { code }),
  submitLiveness: (selfie_image: string) =>
    apiClient.post<KycStatus>('/kyc/liveness', { selfie_image }),
};

export function customerError(error: unknown, fallback: string) {
  return isAxiosError<{ error?: { message?: string } }>(error)
    ? error.response?.data?.error?.message || fallback
    : fallback;
}

export function kycProfilePatch(status: KycStatus): Partial<UserProfile> {
  const approved = status.overall_status === 'approved';
  return {
    kycStatus: approved ? 'VERIFIED' : 'UNVERIFIED',
    tierLabel: approved ? 'Tier 2' : 'Tier 0 (Unverified)',
    kycIdType: status.id_type === 'bvn' ? 'BVN' : status.id_type === 'nin' ? 'NIN' : undefined,
    kycLast4: status.identifier_last4 ?? undefined,
  };
}
