import { useEffect, useState, type ReactNode } from 'react';
import { Lock, Sparkles } from 'lucide-react';
import { api } from '../lib/api';
import { useAuth } from '../hooks/useAuth';
import { tl, useT } from '../lib/i18n';

/** One plan as returned by /api/billing/plans and /api/billing/entitlements. */
export type PlanSummary = {
  id: string;
  name?: string;
  audience?: string;
  price_monthly_cents?: number | null;
  price_monthly_max_cents?: number | null;
  price_yearly_cents?: number | null;
  max_users?: number | null;
  max_locations?: number | null;
  entitlements?: string[];
  /** The features behind entitlement_labels, in the same order. */
  offered_entitlements?: string[];
  entitlement_labels?: string[];
};

export type EntitlementsRead = {
  billing_enabled: boolean;
  plan_id: string | null;
  plan: PlanSummary | null;
  entitlements: string[];
  upgrades: PlanSummary[];
};

/** Whole cents -> "$1,499.00". Integer input only; anything else is not shown. */
export function formatCents(cents: unknown): string | null {
  if (typeof cents !== 'number' || !Number.isSafeInteger(cents) || cents < 0) return null;
  const dollars = Math.trunc(cents / 100);
  const rest = String(cents % 100).padStart(2, '0');
  return `$${dollars.toLocaleString('en-US')}.${rest}`;
}

/** "$599.00" or "$999.00 to $1,499.00" for a volume-priced plan. */
export function monthlyPriceText(plan: PlanSummary): string | null {
  const low = formatCents(plan.price_monthly_cents);
  if (!low) return null;
  const high = formatCents(plan.price_monthly_max_cents);
  return high && plan.price_monthly_max_cents !== plan.price_monthly_cents ? `${low} ${tl('to', 'a')} ${high}` : low;
}

function isEntitlementsRead(value: unknown): value is EntitlementsRead {
  const v = value as EntitlementsRead | null;
  return Boolean(v) && typeof v?.billing_enabled === 'boolean'
    && Array.isArray(v?.entitlements) && Array.isArray(v?.upgrades);
}

/** Loads the caller's plan. `null` while loading or when it could not be read. */
export function useEntitlements(): { data: EntitlementsRead | null; failed: boolean } {
  const [data, setData] = useState<EntitlementsRead | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    api.get<unknown>('/api/billing/entitlements')
      .then((result) => {
        if (!live) return;
        if (isEntitlementsRead(result)) setData(result); else setFailed(true);
      })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, []);
  return { data, failed };
}

/** Plain-language upgrade prompt for a module the current plan does not include. */
export function UpgradePrompt({ featureLabel, requiredPlan }: {
  featureLabel: string;
  requiredPlan?: PlanSummary | null;
}) {
  useT();
  const { role } = useAuth();
  const price = requiredPlan ? monthlyPriceText(requiredPlan) : null;
  return (
    <section role="status" aria-label={tl('Upgrade required', 'Hay que mejorar el plan')}
      className="m-4 max-w-xl rounded-xl border border-amber-200 bg-amber-50 p-5 text-sm text-amber-950 space-y-2">
      <h2 className="flex items-center gap-2 font-semibold">
        <Lock className="h-4 w-4" aria-hidden="true" /> {featureLabel} {tl('is not in your current plan', 'no está en su plan actual')}
      </h2>
      {requiredPlan ? (
        <p>
          {tl('It is included in the', 'Está incluido en el plan')} <strong>{requiredPlan.name ?? requiredPlan.id}</strong>{tl(' plan', '')}
          {price ? ` (${price} ${tl('per month', 'al mes')})` : ''}.
        </p>
      ) : (
        <p>{tl('It is not available on a plan you can buy online right now.', 'No está disponible en un plan que se pueda comprar en línea en este momento.')}</p>
      )}
      {role === 'owner' ? (
        <a href="/settings?tab=billing"
          className="inline-flex items-center gap-1.5 rounded-lg bg-slate-800 px-3 py-2 font-medium text-white hover:bg-slate-700">
          <Sparkles className="h-4 w-4" aria-hidden="true" /> {tl('See plans in Settings', 'Ver planes en Configuración')}
        </a>
      ) : (
        <p className="text-amber-900">{tl('Ask the account owner to upgrade in Settings, Billing.', 'Pida al dueño de la cuenta que mejore el plan en Configuración, Facturación.')}</p>
      )}
    </section>
  );
}

/**
 * Shows `children` unless the plan is known AND does not include `feature`.
 * If the plan cannot be read, the page is shown and the server decides
 * (it enforces the same rule and answers 403).
 */
export function PlanGate({ feature, featureLabel, children }: {
  feature: string;
  featureLabel: string;
  children: ReactNode;
}) {
  const { data } = useEntitlements();
  if (!data || !data.billing_enabled || data.plan_id === null || data.entitlements.includes(feature)) {
    return <>{children}</>;
  }
  const required = data.upgrades.find((plan) => plan.entitlements?.includes(feature)) ?? null;
  return <UpgradePrompt featureLabel={featureLabel} requiredPlan={required} />;
}
