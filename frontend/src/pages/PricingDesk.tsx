import { useCallback, useEffect, useState } from 'react';
import clsx from 'clsx';
import { useAuth } from '../hooks/useAuth';
import { errorText, pricingDesk, type SettingsResponse } from '../lib/pricingDesk';
import { ApprovalsTab } from './pricing/ApprovalsTab';
import { ProductsTab } from './pricing/ProductsTab';
import { PublishedTab } from './pricing/PublishedTab';
import { RatesTab } from './pricing/RatesTab';
import { SettingsTab } from './pricing/SettingsTab';
import { Notice } from './pricing/ui';

const TABS = [['products', 'Products & costs'], ['approvals', 'Price approvals'], ['published', 'Published prices'], ['rates', 'Rates'], ['settings', 'Settings']] as const;
type Tab = typeof TABS[number][0];

export function PricingDesk() {
  const { role } = useAuth();
  const [tab, setTab] = useState<Tab>(role === 'compliance' ? 'approvals' : 'products');
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { pricingDesk.settings().then(setSettings).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); }, [load]);
  return (
    <div className="h-full overflow-auto bg-slate-50">
      <div className="mx-auto max-w-7xl space-y-4 p-4 sm:p-6">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Pricing Desk</h1>
          <p className="text-sm text-slate-600">Enter the FOB price. Lion BI adds duty, tariffs, fees and taxes, and follows each price until it is posted.</p>
        </div>
        <div role="tablist" aria-label="Pricing Desk" className="flex gap-1 overflow-x-auto pb-1">
          {TABS.map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
              className={clsx('shrink-0 rounded-lg px-4 py-2 text-sm font-medium', tab === id ? 'bg-slate-800 text-white' : 'text-slate-600 hover:bg-slate-100')}>{label}</button>
          ))}
        </div>
        <Notice error={error} />
        {tab === 'products' && <ProductsTab settings={settings} onRates={() => setTab('rates')} />}
        {tab === 'approvals' && <ApprovalsTab />}
        {tab === 'published' && <PublishedTab canCheck={role !== 'finance_controller'} />}
        {tab === 'rates' && <RatesTab />}
        {tab === 'settings' && settings && <SettingsTab data={settings} onSaved={load} />}
      </div>
    </div>
  );
}
