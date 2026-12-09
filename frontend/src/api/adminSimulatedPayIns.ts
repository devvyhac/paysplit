import apiClient from './client';

const path = '/admin/simulated-pay-ins';

export interface SimulatedCustomer {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  account_number: string;
  account_name: string | null;
  bank_name: string | null;
  currency: string;
}

interface ActiveRule {
  id: string;
  name: string;
  destination_type: 'wallet' | 'beneficiary';
  destination_name: string;
  method: 'fixed' | 'percentage';
  value: string;
  priority: number;
}

export interface SimulatedCustomerDetail extends SimulatedCustomer {
  rules: ActiveRule[];
}

export interface PayInSubmission {
  customer_id: string;
  amount_kobo: number;
  delay_seconds: number;
}

export interface SimulatedPayIn {
  reference: string;
  customer_id: string;
  account_number: string;
  amount_kobo: number;
  status: 'scheduled' | 'credited' | 'failed';
  scheduled_at: string;
  credited_at: string | null;
  failure_code: string | null;
  duplicate: boolean;
  split_status:
    | 'queued'
    | 'processing'
    | 'pending'
    | 'successful'
    | 'partially_completed'
    | 'failed'
    | 'not_executed'
    | null;
}

export const adminSimulatedPayIns = {
  customers: (signal: AbortSignal) => apiClient.get<SimulatedCustomer[]>(path + '/customers', { signal }),
  customer: (id: string, signal: AbortSignal) =>
    apiClient.get<SimulatedCustomerDetail>(path + '/customers/' + encodeURIComponent(id), { signal }),
  submit: (input: PayInSubmission, key: string) =>
    apiClient.post<SimulatedPayIn>(path, input, { headers: { 'Idempotency-Key': key } }),
  status: (reference: string) => apiClient.get<SimulatedPayIn>(path + '/' + encodeURIComponent(reference)),
  replay: (reference: string) => apiClient.post<SimulatedPayIn>(path + '/' + encodeURIComponent(reference) + '/replay'),
};
