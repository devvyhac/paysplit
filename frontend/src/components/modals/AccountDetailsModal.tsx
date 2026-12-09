import { SalaryAccountDetails } from '../SalaryAccountDetails';
import { ModalShell } from './ModalShell';

export function AccountDetailsModal({ onClose, demo }: { onClose: () => void; demo: boolean }) {
  return (
    <ModalShell open onClose={onClose} title="Salary Account">
      <SalaryAccountDetails demo={demo} onNavigate={onClose} />
    </ModalShell>
  );
}
