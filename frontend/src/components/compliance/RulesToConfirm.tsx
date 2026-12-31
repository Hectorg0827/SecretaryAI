import { useCallback, useEffect, useMemo, useState } from 'react';
import { complianceDepartmentApi as dept, type OfficialRule } from '../../lib/complianceDepartmentApi';
import { tl } from '../../lib/i18n';
import { errorText, PLACES, PRIMARY, SECONDARY } from './shared';

type Group = 'US-NY' | 'US-NJ' | 'US-FL' | 'US' | 'fda' | 'organic';

function groupOf(rule: OfficialRule): Group {
  return rule.topic === 'fda' || rule.topic === 'organic' ? rule.topic : (rule.jurisdiction as Group);
}

function LawWatch({ canApprove }: { canApprove: boolean }) {
  const [state, setState] = useState<{ running: boolean; topics: { topic: string; on: boolean; last_checked: string | null }[] } | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(() => { dept.lawWatch().then(setState).catch((e) => setError(errorText(e))); }, []);
  useEffect(load, [load]);
  if (error) return <p role="alert" className="text-sm text-red-700">{error}</p>;
  if (!state) return null;
  const on = state.topics.every((t) => t.on);
  const checked = state.topics.map((t) => t.last_checked).filter(Boolean).sort().pop();
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm">
      <p className="font-medium text-slate-900">{tl('Watch for law changes', 'Vigilar cambios en la ley')}</p>
      <p className="mt-1 text-slate-600">
        {on
          ? tl('Lola checks official TTB, FDA and USDA notices every day. New ones wait for you in Insights, Goals & Watch.',
            'Lola revisa cada día los avisos oficiales de TTB, FDA y USDA. Los nuevos lo esperan en Informes, Metas y vigilancia.')
          : tl('Lola can check official TTB, FDA and USDA notices every day and show you the new ones.',
            'Lola puede revisar cada día los avisos oficiales de TTB, FDA y USDA y mostrarle los nuevos.')}
        {on && checked && ` ${tl('Last checked', 'Última revisión')}: ${checked.slice(0, 10)}.`}
      </p>
      {on && !state.running && (
        <p className="mt-1 text-amber-800">{tl('The daily check is switched off on this server.', 'La revisión diaria está apagada en este servidor.')}</p>
      )}
      {!on && canApprove && (
        <button type="button" className={`${PRIMARY} mt-2`}
          onClick={() => { dept.startLawWatch().then(load).catch((e) => setError(errorText(e))); }}>
          {tl('Start watching', 'Empezar a vigilar')}
        </button>
      )}
    </div>
  );
}

function RuleRow({ rule, canApprove, onConfirmed }: { rule: OfficialRule; canApprove: boolean; onConfirmed: () => void }) {
  const [opened, setOpened] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const confirm = async () => {
    setBusy(true);
    setError('');
    try {
      await dept.confirmOfficial([rule.key]);
      onConfirmed();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-72">
          <p className="text-sm font-medium text-slate-900">{rule.title}</p>
          <p className="mt-0.5 text-sm text-slate-700">{rule.value}</p>
          {rule.corrects && (
            <p className="mt-0.5 text-xs text-amber-800">{tl('Lion BI had', 'Lion BI tenía')}: {rule.before}</p>
          )}
          {rule.note && <p className="mt-0.5 text-xs text-slate-500">{rule.note}</p>}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <a className={SECONDARY} href={rule.source_url} target="_blank" rel="noreferrer noopener" onClick={() => setOpened(true)}>
            {tl('Open official page', 'Abrir página oficial')}
          </a>
          {rule.state === 'confirmed'
            ? <span data-testid="official-state" className="rounded bg-green-100 px-2 py-1 text-xs text-green-800">{tl('Confirmed', 'Confirmada')}</span>
            : canApprove && (
              <button type="button" className={PRIMARY} disabled={!opened || busy} onClick={() => void confirm()}
                title={opened ? undefined : tl('Open the official page first', 'Abra primero la página oficial')}>
                {rule.state === 'recheck' ? tl('Still correct', 'Sigue correcta') : tl('It matches', 'Coincide')}
              </button>
            )}
        </div>
      </div>
      {error && <p role="alert" className="mt-1 text-sm text-red-700">{error}</p>}
    </li>
  );
}

export function RulesToConfirm({ canApprove }: { canApprove: boolean }) {
  const [rules, setRules] = useState<OfficialRule[] | null>(null);
  const [error, setError] = useState('');
  const [group, setGroup] = useState<Group>('US-NY');
  const load = useCallback(() => {
    dept.official().then((r) => { setRules(r.rules); setError(''); }).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);
  const shown = useMemo(() => (rules ?? []).filter((r) => groupOf(r) === group)
    .sort((a, b) => Number(a.state === 'confirmed') - Number(b.state === 'confirmed') || Number(b.corrects) - Number(a.corrects)), [rules, group]);
  const tabs: [Group, string][] = [
    ['US-NY', PLACES['US-NY']], ['US-NJ', PLACES['US-NJ']], ['US-FL', PLACES['US-FL']], ['US', tl('Federal', 'Federal')],
    ['fda', 'FDA'], ['organic', tl('Organic', 'Orgánico')],
  ];
  if (error) return <p role="alert" className="text-sm text-red-700">{error}</p>;
  if (!rules) return <p className="text-sm text-slate-600">{tl('Loading…', 'Cargando…')}</p>;
  const done = rules.filter((r) => r.state === 'confirmed').length;
  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-semibold text-slate-900">{tl('Rules to confirm', 'Reglas por confirmar')}</h3>
        <p className="mt-1 text-sm text-slate-600">
          {tl('Lola read these on official pages. Open the page, compare, then press “It matches”. Tax reports, dates and shipment checks only use rules you confirm.',
            'Lola leyó estas reglas en páginas oficiales. Abra la página, compare y presione “Coincide”. Los reportes de impuestos, las fechas y la revisión de envíos solo usan las reglas que usted confirma.')}
        </p>
        <p className="mt-1 text-sm font-medium text-slate-800">{done} {tl('of', 'de')} {rules.length} {tl('confirmed', 'confirmadas')}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {tabs.map(([id, label]) => {
          const left = rules.filter((r) => groupOf(r) === id && r.state !== 'confirmed').length;
          return (
            <button key={id} type="button" aria-pressed={group === id} onClick={() => setGroup(id)}
              className={`rounded-full px-3 py-1 text-sm ${group === id ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700'}`}>
              {label}{left > 0 ? ` (${left})` : ' ✓'}
            </button>
          );
        })}
      </div>
      <ul className="divide-y divide-slate-200">
        {shown.map((rule) => <RuleRow key={rule.key} rule={rule} canApprove={canApprove} onConfirmed={load} />)}
      </ul>
      {!canApprove && <p className="text-sm text-slate-600">{tl('An owner or manager confirms rules.', 'Un dueño o gerente confirma las reglas.')}</p>}
      <LawWatch canApprove={canApprove} />
    </div>
  );
}
