import { useCallback, useEffect, useId, useState, type ReactNode } from 'react';
import { AlertTriangle, ExternalLink, RefreshCw, ShieldCheck } from 'lucide-react';
import { api } from '../lib/api';
import { useAuth, type Role } from '../hooks/useAuth';
import { formatCents, monthlyPriceText, useEntitlements, type PlanSummary } from './PlanUpgrade';
import { tl, useT } from '../lib/i18n';

type SubscriptionRead = {
  status?: string;
  current_period_end?: string | null;
  cancel_at_period_end?: boolean;
  stripe_customer_id?: string | null;
  stripe_subscription_id?: string | null;
};

type PlanRead = { name?: string; slug?: string; id?: string };

type BillingRead = {
  subscription: SubscriptionRead | null;
  plan: PlanRead | null;
};

type PlanOption = PlanSummary & {
  price_monthly_usd?: number | string | null;
  price_yearly_usd?: number | string | null;
  features?: unknown;
};

/** Integer-cent prices from the catalog win; legacy dollar fields are a fallback. */
function planPrice(plan: PlanOption, period: BillingPeriod): string | null {
  if (period === 'yearly') return formatCents(plan.price_yearly_cents) ?? displayPrice(plan.price_yearly_usd);
  return monthlyPriceText(plan) ?? displayPrice(plan.price_monthly_usd);
}

function planFeatures(plan: PlanOption): string[] {
  const labels = featureList(plan.entitlement_labels);
  return labels.length > 0 ? labels : featureList(plan.features);
}

type BillingPeriod = 'monthly' | 'yearly';

export type BillingReturn = 'success' | 'cancelled' | 'portal';

// The server lets only the account owner start checkout or open the Stripe
// portal (manage_billing plus an explicit owner check, since view_all would
// otherwise admit managers). UI hint only; the server decides.
export const BILLING_MANAGER_ROLES: readonly Role[] = ['owner'];

// Stripe keeps billing these; a second checkout would start a second subscription.
const BILLED_STATUSES = ['active', 'trialing', 'past_due'];

const returnNotice = (status: BillingReturn): string => ({
  success: tl('You finished checkout on Stripe. Your subscription appears below once Stripe confirms the payment, which can take a minute. Use Refresh to check.',
    'Terminó el pago en Stripe. Su suscripción aparece abajo cuando Stripe confirme el pago; puede tardar un minuto. Use Actualizar para revisar.'),
  cancelled: tl('You left Stripe checkout before paying, so no payment was made.', 'Salió de Stripe antes de pagar, así que no se hizo ningún pago.'),
  portal: tl('You are back from Stripe. Any changes you made there appear below once Stripe confirms them. Use Refresh to check.',
    'Regresó de Stripe. Los cambios que hizo aparecen abajo cuando Stripe los confirme. Use Actualizar para revisar.'),
})[status];

/** Payment redirects may only go to Stripe's own HTTPS pages. */
export function isStripePageUrl(rawUrl: unknown, host: 'checkout.stripe.com' | 'billing.stripe.com'): rawUrl is string {
  if (typeof rawUrl !== 'string') return false;
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === 'https:' && parsed.hostname === host && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

function displayDate(value?: string | null): string {
  if (!value) return tl('Not provided by billing service', 'El servicio de pagos no lo indica');
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? tl('Date unavailable', 'Fecha no disponible') : parsed.toLocaleDateString();
}

function displayPrice(value: number | string | null | undefined): string | null {
  const amount = typeof value === 'string' ? Number(value) : value;
  if (typeof amount !== 'number' || !Number.isFinite(amount) || amount < 0) return null;
  return amount.toLocaleString(undefined, { style: 'currency', currency: 'USD' });
}

function featureList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];
}

/** The server's own plain-language reason, or a plain fallback when it never answered. */
function failureMessage(reason: unknown, fallback: string): string {
  if (reason instanceof TypeError) return tl('Lion BI could not be reached. Check your internet connection and try again.', 'No se pudo conectar con Lion BI. Revise su conexión a internet e inténtelo de nuevo.');
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

const SUBSCRIPTION_ES: Record<string, string> = {
  active: 'activa', trialing: 'en prueba', past_due: 'pago atrasado', canceled: 'cancelada', unpaid: 'sin pagar', incomplete: 'incompleta',
};
const subscriptionLabel = (status?: string) => status ? tl(status, SUBSCRIPTION_ES[status] ?? status) : tl('Unknown', 'Desconocido');

function navigateTo(url: string) {
  window.location.assign(url);
}

const BUTTON_PRIMARY =
  'inline-flex items-center gap-1.5 bg-slate-800 text-white rounded-lg px-3 py-2 text-sm font-medium hover:bg-slate-700 disabled:opacity-50';
const BUTTON_SECONDARY =
  'inline-flex items-center gap-1.5 border border-slate-300 rounded-lg px-3 py-2 text-sm text-slate-800 bg-white hover:bg-slate-50 disabled:opacity-50';

function ErrorText({ children }: { children: ReactNode }) {
  return <p role="alert" className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-3">{children}</p>;
}

function PlanPicker({ redirect }: { redirect: (url: string) => void }) {
  const [plans, setPlans] = useState<PlanOption[] | null>(null);
  const [plansError, setPlansError] = useState(false);
  const [period, setPeriod] = useState<BillingPeriod>('monthly');
  const [planId, setPlanId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const groupName = useId();

  const loadPlans = useCallback(async () => {
    setPlans(null);
    setPlansError(false);
    try {
      const result = await api.get<{ plans?: unknown }>('/api/billing/plans');
      if (!Array.isArray(result?.plans)) throw new Error('Plans unavailable');
      setPlans((result.plans as PlanOption[]).filter((plan) => typeof plan?.id === 'string' && plan.id.length > 0));
    } catch {
      setPlansError(true);
    }
  }, []);

  useEffect(() => { loadPlans(); }, [loadPlans]);

  async function startCheckout() {
    if (!planId) { setError(tl('Choose a plan first.', 'Primero elija un plan.')); return; }
    setBusy(true);
    setError('');
    try {
      const result = await api.post<{ checkout_url?: unknown }>('/api/billing/checkout', {
        plan_id: planId, billing_period: period,
      });
      const url = result?.checkout_url;
      if (!isStripePageUrl(url, 'checkout.stripe.com')) {
        throw new Error(tl('The payment service did not return a secure Stripe checkout page. Nothing was charged.', 'El servicio de pagos no devolvió una página segura de Stripe. No se cobró nada.'));
      }
      redirect(url);
      // Stay busy: the browser is leaving for Stripe.
    } catch (reason) {
      setError(failureMessage(reason, tl('Checkout could not be started. Nothing was charged.', 'No se pudo iniciar el pago. No se cobró nada.')));
      setBusy(false);
    }
  }

  return (
    <section aria-label={tl('Choose a plan', 'Elija un plan')} className="space-y-3 border-t border-slate-200 pt-4">
      <h2 className="text-sm font-semibold text-slate-800">{tl('Choose a plan', 'Elija un plan')}</h2>
      {plansError ? (
        <div className="space-y-2">
          <ErrorText>{tl('Plans could not be loaded, so checkout is not available right now.', 'No se pudieron cargar los planes, así que no se puede pagar en este momento.')}</ErrorText>
          <button type="button" onClick={loadPlans} className={BUTTON_SECONDARY}>{tl('Try again', 'Intentar de nuevo')}</button>
        </div>
      ) : plans === null ? (
        <p role="status" className="text-sm text-slate-600">{tl('Loading plans…', 'Cargando planes…')}</p>
      ) : plans.length === 0 ? (
        <p role="status" className="text-sm text-slate-600">{tl('No plans are available to buy online right now.', 'No hay planes disponibles para comprar en línea en este momento.')}</p>
      ) : (
        <>
          <div role="radiogroup" aria-label={tl('Billing period', 'Período de cobro')} className="inline-flex rounded-lg border border-slate-300 p-0.5 text-sm">
            {(['monthly', 'yearly'] as const).map((value) => (
              <button key={value} type="button" role="radio" aria-checked={period === value} disabled={busy}
                onClick={() => setPeriod(value)}
                className={`px-3 py-1.5 rounded-md ${period === value ? 'bg-slate-800 text-white' : 'text-slate-700'}`}>
                {value === 'monthly' ? tl('Pay monthly', 'Pago mensual') : tl('Pay yearly', 'Pago anual')}
              </button>
            ))}
          </div>
          <fieldset className="space-y-2" disabled={busy}>
            <legend className="sr-only">Plan</legend>
            {plans.map((plan) => {
              const price = planPrice(plan, period);
              const features = planFeatures(plan);
              return (
                <label key={plan.id}
                  className={`flex gap-3 rounded-lg border p-3 text-sm cursor-pointer ${planId === plan.id ? 'border-slate-800 bg-slate-50' : 'border-slate-200'}`}>
                  <input type="radio" name={groupName} value={plan.id} checked={planId === plan.id}
                    onChange={() => setPlanId(plan.id)} className="mt-1" />
                  <span className="space-y-1">
                    <span className="block font-medium text-slate-900">
                      {plan.name ?? plan.id}
                      {' · '}
                      {price ? `${price} ${period === 'yearly' ? tl('per year', 'al año') : tl('per month', 'al mes')}` : tl('Price shown at checkout', 'El precio se muestra al pagar')}
                    </span>
                    {plan.audience && <span className="block text-slate-600">{plan.audience}</span>}
                    {typeof plan.max_users === 'number' && (
                      <span className="block text-slate-600">{tl(`Up to ${plan.max_users} users`, `Hasta ${plan.max_users} usuarios`)}</span>
                    )}
                    {features.length > 0 && <span className="block text-xs text-slate-500">{features.join(' · ')}</span>}
                  </span>
                </label>
              );
            })}
          </fieldset>
          <p className="text-xs text-slate-600">
            {tl('You will enter your card and confirm the payment on Stripe’s secure page. Nothing is charged until you finish there, and Lion BI never sees your card number.', 'Escribirá su tarjeta y confirmará el pago en la página segura de Stripe. No se cobra nada hasta que termine allí, y Lion BI nunca ve el número de su tarjeta.')}
          </p>
          <button type="button" onClick={startCheckout} disabled={busy} className={BUTTON_PRIMARY}>
            {busy ? tl('Opening Stripe…', 'Abriendo Stripe…') : <>{tl('Continue to secure payment', 'Continuar al pago seguro')} <ExternalLink className="w-3 h-3" aria-hidden="true" /></>}
          </button>
          {error && <ErrorText>{error}</ErrorText>}
        </>
      )}
    </section>
  );
}

/** What the current plan includes and what each higher plan adds. */
function PlanEntitlements({ stillBilled, canManageBilling }: { stillBilled: boolean; canManageBilling: boolean }) {
  const { data } = useEntitlements();
  if (!data || !data.plan) return null;
  const included = featureList(data.plan.entitlement_labels);
  const have = new Set(data.entitlements);
  return (
    <section aria-label={tl('Plan features', 'Funciones del plan')} className="space-y-3 border-t border-slate-200 pt-4 text-sm">
      <h2 className="font-semibold text-slate-800">{tl(`Included in your ${data.plan.name ?? data.plan.id} plan`, `Incluido en su plan ${data.plan.name ?? data.plan.id}`)}</h2>
      {included.length > 0 && <p className="text-slate-700">{included.join(' · ')}</p>}
      {data.upgrades.map((plan) => {
        const extra = (plan.offered_entitlements ?? plan.entitlements ?? [])
          .map((key, index) => (have.has(key) ? null : plan.entitlement_labels?.[index]))
          .filter((label): label is string => typeof label === 'string');
        const price = monthlyPriceText(plan);
        return (
          <div key={plan.id} role="note" aria-label={tl(`Upgrade to ${plan.name ?? plan.id}`, `Mejorar a ${plan.name ?? plan.id}`)}
            className="rounded-lg border border-indigo-200 bg-indigo-50 p-3 text-indigo-950">
            <p className="font-medium">
              {tl('Upgrade to', 'Mejorar a')} {plan.name ?? plan.id}{price ? ` · ${price} ${tl('per month', 'al mes')}` : ''}
            </p>
            {plan.audience && <p className="text-xs text-indigo-900">{plan.audience}</p>}
            {extra.length > 0 && <p className="mt-1">{tl('Adds', 'Agrega')}: {extra.join(' · ')}</p>}
          </div>
        );
      })}
      {data.upgrades.length > 0 && (
        <p className="text-xs text-slate-600">
          {!canManageBilling
            ? tl('Only the account owner can change the plan.', 'Solo el dueño de la cuenta puede cambiar el plan.')
            : stillBilled
              ? tl('To upgrade, use Manage subscription below. Stripe shows the new price before anything changes.', 'Para mejorar el plan, use Administrar suscripción abajo. Stripe muestra el precio nuevo antes de cambiar nada.')
              : tl('Choose a plan below to subscribe.', 'Elija un plan abajo para suscribirse.')}
        </p>
      )}
    </section>
  );
}

function ManageSubscription({ redirect }: { redirect: (url: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function openPortal() {
    setBusy(true);
    setError('');
    try {
      const result = await api.post<{ portal_url?: unknown }>('/api/billing/portal', {});
      const url = result?.portal_url;
      if (!isStripePageUrl(url, 'billing.stripe.com')) {
        throw new Error(tl('The payment service did not return a secure Stripe page. Nothing was changed.', 'El servicio de pagos no devolvió una página segura de Stripe. No se cambió nada.'));
      }
      redirect(url);
    } catch (reason) {
      setError(failureMessage(reason, tl('The subscription page could not be opened. Nothing was changed.', 'No se pudo abrir la página de suscripción. No se cambió nada.')));
      setBusy(false);
    }
  }

  return (
    <section aria-label={tl('Manage subscription', 'Administrar suscripción')} className="space-y-2 border-t border-slate-200 pt-4">
      <p className="text-sm text-slate-700">
        {tl('Change your plan, update your card, download invoices or cancel on Stripe’s secure page.', 'Cambie su plan, actualice su tarjeta, descargue facturas o cancele en la página segura de Stripe.')}
      </p>
      <button type="button" onClick={openPortal} disabled={busy} className={BUTTON_PRIMARY}>
        {busy ? tl('Opening Stripe…', 'Abriendo Stripe…') : <>{tl('Manage subscription', 'Administrar suscripción')} <ExternalLink className="w-3 h-3" aria-hidden="true" /></>}
      </button>
      {error && <ErrorText>{error}</ErrorText>}
    </section>
  );
}

/** Subscription record plus owner-only Stripe checkout and subscription management. */
export function BillingStatus({ returnStatus = null, redirect = navigateTo }: {
  returnStatus?: BillingReturn | null;
  /** Sends the browser to Stripe; replaceable in tests. */
  redirect?: (url: string) => void;
}) {
  useT();
  const { role } = useAuth();
  const canManageBilling = BILLING_MANAGER_ROLES.includes(role);
  const [billing, setBilling] = useState<BillingRead | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const result = await api.get<BillingRead>('/api/billing/subscription');
      setBilling(result);
      setError(false);
    } catch {
      setBilling(null);
      setError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const subscription = billing?.subscription ?? null;
  const stillBilled = Boolean(subscription?.stripe_subscription_id)
    && BILLED_STATUSES.includes(subscription?.status ?? '');
  // Only offer purchase once the current record is known; an unknown status
  // could otherwise start a second, parallel subscription.
  const showPlans = canManageBilling && !loading && !error && !stillBilled;
  const showPortal = canManageBilling && !loading && !error && Boolean(subscription?.stripe_customer_id);

  return (
    <section aria-label={tl('Billing status', 'Estado de facturación')} className="space-y-4 py-4">
      <div className="rounded-lg bg-blue-50 border border-blue-200 p-4 text-sm text-blue-900">
        <ShieldCheck className="inline-block h-4 w-4 mr-1" aria-hidden="true" />
        {tl('Payments are taken by Stripe on its own secure page. Lion BI never sees your card number.', 'Los pagos los cobra Stripe en su propia página segura. Lion BI nunca ve el número de su tarjeta.')}
      </div>
      {returnStatus && (
        <p role="status" className="text-sm text-slate-800 bg-slate-50 border border-slate-200 rounded-lg p-3">
          {returnNotice(returnStatus)}
        </p>
      )}
      <div className="flex justify-between items-center gap-3">
        <h2 className="text-sm font-semibold text-slate-800">{tl('Current subscription record', 'Suscripción actual')}</h2>
        <button type="button" onClick={refresh} disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-2 rounded border border-slate-200 text-xs text-slate-700 disabled:opacity-50">
          <RefreshCw className={`w-3 h-3 ${loading ? 'animate-spin' : ''}`} /> {tl('Refresh', 'Actualizar')}
        </button>
      </div>
      {loading ? (
        <p role="status" className="text-sm text-slate-600">{tl('Checking account billing data…', 'Revisando su facturación…')}</p>
      ) : error ? (
        <p role="alert" className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded p-3">
          <AlertTriangle className="inline-block w-4 h-4 mr-1" /> {tl('Billing service unavailable. Subscription status is unknown, so plans and payment changes are not offered until it loads. Use Refresh to try again.',
            'La facturación no está disponible. No se conoce el estado de la suscripción, así que no se ofrecen planes ni cambios hasta que cargue. Use Actualizar para intentar de nuevo.')}
        </p>
      ) : !subscription ? (
        <p role="status" className="text-sm text-slate-600">
          {tl('No subscription record returned for this account. This does not confirm trial or payment eligibility.', 'Esta cuenta todavía no tiene una suscripción registrada.')}
        </p>
      ) : (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-3 text-sm">
          <dt className="text-slate-500">Plan</dt>
          <dd className="font-medium text-slate-900">{billing?.plan?.name ?? billing?.plan?.slug ?? billing?.plan?.id ?? tl('Plan not identified', 'Plan no identificado')}</dd>
          <dt className="text-slate-500">{tl('Recorded status', 'Estado registrado')}</dt>
          <dd className="font-medium text-slate-900">{subscriptionLabel(subscription.status)}</dd>
          <dt className="text-slate-500">{tl('Current period ends', 'Fin del período actual')}</dt>
          <dd className="font-medium text-slate-900">{displayDate(subscription.current_period_end)}</dd>
          <dt className="text-slate-500">{tl('Cancellation scheduled', 'Cancelación programada')}</dt>
          <dd className="font-medium text-slate-900">
            {subscription.cancel_at_period_end === undefined ? tl('Not reported', 'No indicado') : subscription.cancel_at_period_end ? tl('Yes', 'Sí') : 'No'}
          </dd>
        </dl>
      )}
      <p className="text-xs text-slate-500">
        {tl('Status above is Lion BI’s record. It changes only after Stripe confirms a payment or change.', 'El estado de arriba es el registro de Lion BI. Cambia solo cuando Stripe confirma un pago o cambio.')}
      </p>
      {!loading && !error && <PlanEntitlements stillBilled={stillBilled} canManageBilling={canManageBilling} />}
      {showPortal && <ManageSubscription redirect={redirect} />}
      {showPlans && <PlanPicker redirect={redirect} />}
      {!canManageBilling && (
        <p className="text-xs text-slate-500">{tl('Only the account owner can buy or change the subscription.', 'Solo el dueño de la cuenta puede comprar o cambiar la suscripción.')}</p>
      )}
    </section>
  );
}
