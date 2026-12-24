import React, { useState } from 'react';
import clsx from 'clsx';
import { Truck, ClipboardList, FileText, PackageCheck, Warehouse, Undo2, Wrench, Ship, Container } from 'lucide-react';

import { ReorderQueue } from '../components/logistics/ReorderQueue';
import { StockPlanning } from '../components/logistics/StockPlanning';
import { ParcelLookup } from '../components/logistics/ParcelLookup';
import { ShipmentControlTower } from '../components/logistics/ShipmentControlTower';
import { PurchaseCoveragePanel } from '../components/logistics/PurchaseCoveragePanel';
import { PurchasingRecords } from '../components/logistics/PurchasingRecords';
import { PendingReceipts } from '../components/logistics/PendingReceipts';
import { StockReconciliation } from '../components/logistics/StockReconciliation';
import { WarehousePreviews } from '../components/logistics/WarehousePreviews';
import { ReturnPreview } from '../components/logistics/ReturnPreview';
import { LogisticsTools } from '../components/logistics/LogisticsTools';
import { PlanGate } from '../components/PlanUpgrade';
import { useAuth } from '../hooks/useAuth';

// ── Tab definitions ───────────────────────────────────────────────────────────

// Shipment journeys have a provenance-backed ledger; no claims are made about live carrier feeds.
// Final landed-cost analysis remains unavailable until financial sources are reconciled.
type TabId = 'reorder' | 'planning' | 'pos' | 'receiving' | 'shipments' | 'warehouse' | 'returns' | 'tools';

const TABS: { id: TabId; label: string; icon: React.ElementType }[] = [
  { id: 'reorder',   label: 'Reorder Queue',    icon: ClipboardList },
  { id: 'planning',  label: 'Stock Planning',   icon: Container     },
  { id: 'pos',       label: 'Purchase Orders',  icon: FileText      },
  { id: 'receiving', label: 'Receiving',         icon: PackageCheck  },
  { id: 'shipments', label: 'Shipments',         icon: Ship          },
  { id: 'warehouse', label: 'Warehouse',         icon: Warehouse     },
  { id: 'returns',   label: 'Returns',           icon: Undo2         },
  { id: 'tools',     label: 'Customs & Seasonality', icon: Wrench    },
];

// ── Page ─────────────────────────────────────────────────────────────────────

/** Logistics is part of the Professional plan and above. */
export function Logistics() {
  return (
    <PlanGate feature="logistics_pipeline" featureLabel="The logistics pipeline">
      <LogisticsWorkspace />
    </PlanGate>
  );
}

function LogisticsWorkspace() {
  const { role } = useAuth();
  // Warehouse staff only get the tools the server lets them use.
  const tabs = role === 'warehouse' ? TABS.filter((tab) => tab.id === 'warehouse') : TABS;
  const [activeTab, setActiveTab] = useState<TabId>(role === 'warehouse' ? 'warehouse' : 'reorder');

  // Products to reorder, as last loaded by the Reorder Queue tab (null = not known).
  const [reorderCount, setReorderCount] = useState<number | null>(null);

  return (
    <div className="flex flex-col h-full bg-slate-50">
      {/* Page header */}
      <div className="bg-white border-b border-slate-100 px-4 sm:px-6 py-4 flex-shrink-0">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-blue-50 flex items-center justify-center">
            <Truck size={18} className="text-blue-600" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-slate-900">Logistics Manager</h1>
            <p className="text-sm text-slate-600 mt-0.5">
              Reordering · Purchase orders · Receiving · Warehouse · Returns
            </p>
          </div>

          {/* Quick stats */}
          <div className="ml-auto flex items-center gap-4">
            {reorderCount != null && reorderCount > 0 && (
              <div className="text-center">
                <div className="text-lg font-bold text-slate-800">{reorderCount}</div>
                <div className="text-xs text-slate-600">Products to reorder</div>
              </div>
            )}
          </div>
        </div>

        {/* Tabs */}
        <div className="flex gap-1 mt-4 overflow-x-auto pb-1">
          {tabs.map(({ id, label, icon: Icon }) => {
            const badge = id === 'reorder' ? reorderCount ?? 0 : 0;

            return (
              <button
                key={id}
                onClick={() => setActiveTab(id)}
                className={clsx(
                  'flex shrink-0 items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-colors',
                  activeTab === id
                    ? 'bg-slate-800 text-white'
                    : 'text-slate-500 hover:bg-slate-100 hover:text-slate-700',
                )}
              >
                <Icon size={14} />
                {label}
                {badge > 0 && (
                  <span className={clsx(
                    'px-1.5 py-0.5 rounded-full text-[10px] font-bold min-w-[18px] text-center leading-none',
                    activeTab === id
                      ? 'bg-white/20 text-white'
                      : 'bg-slate-200 text-slate-600',
                  )}>
                    {badge}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Tab content */}
      <div className="flex-1 overflow-auto">
        <div className="bg-white min-h-full shadow-sm">
          {activeTab === 'reorder' && <ReorderQueue onCountChange={setReorderCount} />}

          {activeTab === 'planning' && <StockPlanning />}

          {activeTab === 'pos' && (
            <PurchasingRecords />
          )}

          {activeTab === 'receiving' && (
            <div className="p-4 sm:p-6 space-y-6">
              <p className="text-sm text-slate-600">
                Record a delivery from its purchase order on the Purchase Orders tab. Deliveries then wait here for approval.
              </p>
              <PendingReceipts />
              <StockReconciliation />
            </div>
          )}

          {activeTab === 'shipments' && (
            <div className="p-4 sm:p-6 space-y-4">
              <PurchaseCoveragePanel />
              <ShipmentControlTower />
              <ParcelLookup />
            </div>
          )}

          {activeTab === 'warehouse' && <WarehousePreviews />}

          {activeTab === 'returns' && <ReturnPreview />}

          {activeTab === 'tools' && <LogisticsTools />}
        </div>
      </div>
    </div>
  );
}
