import { useState } from 'react';
import clsx from 'clsx';
import { CustomersTab } from './setup/CustomersTab';
import { EmailTab } from './setup/EmailTab';
import { MoneyTab } from './setup/MoneyTab';
import { PricesTab } from './setup/PricesTab';
import { StockTab } from './setup/StockTab';

const TABS = [['stock', 'Warehouses & products', StockTab], ['customers', 'Customers', CustomersTab], ['prices', 'Prices & states', PricesTab], ['money', 'Money', MoneyTab], ['email', 'Email sorting', EmailTab]] as const;

/** One place for the facts Lola needs about the company. */
export function CompanySetup() {
  const [tab, setTab] = useState<typeof TABS[number][0]>('stock');
  const Current = TABS.find(([id]) => id === tab)![2];
  return (
    <div className="h-full overflow-auto bg-slate-50">
      <div className="mx-auto max-w-7xl space-y-4 p-4 sm:p-6">
        <div><h1 className="text-xl font-bold text-slate-900">Company Setup</h1><p className="text-sm text-slate-600">The facts about your company that Lola uses everywhere. Fill in what you have; you can come back any time.</p></div>
        <div role="tablist" aria-label="Company Setup" className="flex gap-1 overflow-x-auto pb-1">{TABS.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)} className={clsx('shrink-0 rounded-lg px-4 py-2 text-sm font-medium', tab === id ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-100')}>{label}</button>))}</div>
        <Current />
      </div>
    </div>
  );
}
