import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { adminSimulatedPayIns } from '../api/adminSimulatedPayIns';
import type { SimulatedCustomer, SimulatedCustomerDetail, SimulatedPayIn } from '../api/adminSimulatedPayIns';
import { customerError } from '../api/customer';
import { useAppState } from '../context/AppStateContext';

const field = 'mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm';
const button = 'rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium disabled:opacity-50';
const card = 'space-y-4 rounded-xl border border-slate-200 bg-white p-5';

export function AdminSimulatedPayInsPage() {
  const { state } = useAppState();
  const [customers, setCustomers] = useState<SimulatedCustomer[] | null>(null);
  const [customerId, setCustomerId] = useState('');
  const [details, setDetails] = useState<SimulatedCustomerDetail | null>(null);
  const [amount, setAmount] = useState('');
  const [delay, setDelay] = useState('0');
  const [reference, setReference] = useState('');
  const [result, setResult] = useState<SimulatedPayIn | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);
  const [detailsError, setDetailsError] = useState<string | null>(null);
  const [operationError, setOperationError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const request = new AbortController();
    void adminSimulatedPayIns.customers(request.signal).then(setCustomers).catch((error) => {
      if (!request.signal.aborted) setPageError(customerError(error, 'Could not load eligible customers.'));
    });
    return () => request.abort();
  }, []);

  useEffect(() => {
    if (!customerId) return;
    const request = new AbortController();
    void adminSimulatedPayIns.customer(customerId, request.signal).then(setDetails).catch((error) => {
      if (!request.signal.aborted) setDetailsError(customerError(error, 'Could not load the selected customer.'));
    });
    return () => request.abort();
  }, [customerId]);

  async function run(action: () => Promise<SimulatedPayIn>) {
    setBusy(true);
    setOperationError(null);
    try {
      const response = await action();
      setResult(response);
      setReference(response.reference);
    } catch (error) {
      setOperationError(customerError(error, 'Could not complete the simulated pay-in request.'));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = { customer_id: customerId, amount_kobo: Number(amount), delay_seconds: Number(delay) };
    if (!Number.isSafeInteger(input.amount_kobo) || input.amount_kobo < 1
      || !Number.isInteger(input.delay_seconds) || input.delay_seconds < 0 || input.delay_seconds > 3600) {
      setOperationError('Enter a positive whole number of kobo and a delay from 0 to 3600 seconds.');
      return;
    }
    const storageKey = 'paysplit:simulated-pay-in:' + JSON.stringify([state.user.id, input]);
    void run(async () => {
      const key = sessionStorage.getItem(storageKey) ?? crypto.randomUUID();
      sessionStorage.setItem(storageKey, key);
      const response = await adminSimulatedPayIns.submit(input, key);
      if (sessionStorage.getItem(storageKey) === key) sessionStorage.removeItem(storageKey);
      return response;
    });
  }

  function checkStatus(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (reference.trim()) void run(() => adminSimulatedPayIns.status(reference.trim()));
  }

  return (
    <main className="mx-auto max-w-5xl space-y-6 px-4 py-8 sm:px-6">
      <header>
        <h1 className="text-2xl font-semibold text-slate-950">Simulated salary pay-ins</h1>
        <p className="mt-1 text-sm text-slate-600">Send a test credit to a customer’s simulated salary account.</p>
      </header>
      {pageError ? <p role="alert">{pageError}</p> : (
        <div className="grid items-start gap-5 md:grid-cols-2">
          <form onSubmit={submit} className={card}>
            <h2 className="font-semibold">Submit a test credit</h2>
            <label className="block text-sm font-medium">
              Customer
              <select className={field} value={customerId} disabled={busy || !customers?.length}
                onChange={(event) => {
                  setDetails(null);
                  setDetailsError(null);
                  setCustomerId(event.target.value);
                }} required>
                <option value="">{customers ? 'Select a customer' : 'Loading customers…'}</option>
                {customers?.map((customer) => (
                  <option key={customer.id} value={customer.id}>
                    {customer.first_name} {customer.last_name} ({customer.email})
                  </option>
                ))}
              </select>
            </label>
            {customers?.length === 0 && <p className="text-sm">No eligible simulated accounts.</p>}
            {detailsError && <p role="alert" className="text-sm text-red-700">{detailsError}</p>}
            {details && (
              <div className="space-y-2 rounded-lg bg-slate-50 p-3 text-sm">
                <p className="font-semibold">Simulated account</p>
                <p>{details.bank_name} · {details.account_number}</p>
                <p>{details.account_name}</p>
                <p className="font-semibold">Active split rules</p>
                {details.rules.length ? (
                  <ul className="space-y-1">
                    {details.rules.map((rule) => (
                      <li key={rule.id}>
                        Priority {rule.priority} · {rule.name} · {rule.destination_name} ({rule.destination_type}) · {' '}
                        {rule.method === 'fixed' ? `${BigInt(rule.value).toLocaleString()} kobo` : `${Number(rule.value) / 100}%`}
                      </li>
                    ))}
                  </ul>
                ) : <p>No active split rules.</p>}
              </div>
            )}
            <label className="block text-sm font-medium">
              Amount (NGN kobo)
              <input className={field} type="number" min="1" step="1" value={amount} required
                disabled={busy} onChange={(event) => setAmount(event.target.value)} />
            </label>
            <label className="block text-sm font-medium">
              Delay (seconds)
              <input className={field} type="number" min="0" max="3600" step="1" value={delay} required
                disabled={busy} onChange={(event) => setDelay(event.target.value)} />
            </label>
            <button type="submit" className={button} disabled={busy || details?.id !== customerId}>
              Submit simulated pay-in
            </button>
          </form>
          <section className={card}>
            <h2 className="font-semibold">Pay-in status</h2>
            <form className="space-y-3" onSubmit={checkStatus}>
              <label className="block text-sm font-medium">
                Reference
                <input className={field} value={reference} disabled={busy} required
                  onChange={(event) => setReference(event.target.value)} />
              </label>
              <button type="submit" className={button} disabled={busy || !reference.trim()}>Check status</button>
            </form>
            {result && (
              <div className="space-y-2 rounded-lg bg-slate-50 p-3 text-sm">
                <div role="status">
                  <p className="font-semibold">
                    {result.status === 'credited' ? 'Simulated credit posted' : result.status === 'scheduled'
                      ? 'Simulated credit scheduled' : 'Simulated credit failed'}
                  </p>
                  <p className="break-all">{result.reference}</p>
                  <p>{result.amount_kobo.toLocaleString()} kobo · Account {result.account_number}</p>
                  <p>{result.credited_at ? 'Credited' : 'Scheduled'} {new Date(result.credited_at ?? result.scheduled_at).toLocaleString()}</p>
                  {result.split_status === 'queued' && <p>Split job queued.</p>}
                  {(result.split_status === 'processing' || result.split_status === 'pending') && <p>Split processing is underway.</p>}
                  {result.split_status === 'successful' && <p>Split completed successfully.</p>}
                  {result.split_status === 'partially_completed' && <p>Split partially completed.</p>}
                  {result.split_status === 'failed' && <p>Split execution failed.</p>}
                  {result.split_status === 'not_executed' && <p>No split execution was committed; check eligibility and active rules.</p>}
                  {result.duplicate && <p>Duplicate acknowledged.</p>}
                  {result.failure_code && <p>{result.failure_code === 'SIMULATOR_CUSTOMER_INELIGIBLE'
                    ? 'The customer is no longer eligible.' : 'Delivery failed after retrying.'}</p>}
                </div>
                {result.status === 'credited' && (
                  <button type="button" className={button} disabled={busy}
                    onClick={() => void run(() => adminSimulatedPayIns.replay(result.reference))}>Replay event</button>
                )}
              </div>
            )}
          </section>
          {operationError && <p role="alert" className="text-sm text-red-700 md:col-span-2">{operationError}</p>}
        </div>
      )}
    </main>
  );
}
