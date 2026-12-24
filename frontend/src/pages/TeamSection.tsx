import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { tl, useT } from '../lib/i18n';

type Member = { id: string; full_name: string | null; email: string; role: string; is_active: boolean };
const INVITE_ROLES = [
  ['manager', 'Manager', 'Gerente'],
  ['sales_rep', 'Sales Rep (own accounts, orders, stock)', 'Vendedor (sus clientes, pedidos y existencias)'],
  ['back_office', 'Back Office (accounts, orders, purchasing)', 'Oficina (clientes, pedidos, compras)'],
  ['finance_controller', 'Finance Controller (AR, AP, ledger)', 'Contralor financiero (por cobrar, por pagar, libro mayor)'],
  ['ar_specialist', 'Accounts Receivable (AR only)', 'Cuentas por cobrar (solo por cobrar)'],
  ['ap_specialist', 'Accounts Payable (AP only)', 'Cuentas por pagar (solo por pagar)'],
  ['pricing_billbacks', 'Pricing & Billbacks (pricing only)', 'Precios y bill-backs (solo precios)'],
  ['warehouse', 'Warehouse (receiving, inbound, stock)', 'Almacén (recepción, entradas, existencias)'],
  ['compliance', 'Compliance (licenses, filings, rules)', 'Cumplimiento (licencias, trámites, reglas)'],
  ['accounting', 'Accounting (AR and AP counts)', 'Contabilidad (conteos por cobrar y por pagar)'],
] as const;
type InviteRole = (typeof INVITE_ROLES)[number][0];

function roleName(role: string): string {
  if (role === 'owner') return tl('Owner', 'Dueño');
  const found = INVITE_ROLES.find(([value]) => value === role);
  return found ? tl(found[1], found[2]).replace(/ \(.*\)$/, '') : role.replace(/_/g, ' ');
}

/** Owner-only team management; server always re-checks owner and company. */
export function TeamSection() {
  useT();
  const [members, setMembers] = useState<Member[]>([]);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<InviteRole>('manager');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState(false);
  const [notice, setNotice] = useState('');
  const [memberRoles, setMemberRoles] = useState<Record<string, InviteRole>>({});
  const [busyMember, setBusyMember] = useState<string | null>(null);
  const [confirmDisable, setConfirmDisable] = useState<string | null>(null);

  const reloadMembers = async () => {
    const result = await api.get<{ members: Member[] }>('/api/team/members');
    setMembers(result.members);
    setMemberRoles(Object.fromEntries(result.members.map((member) => [
      member.id, INVITE_ROLES.some(([role]) => role === member.role)
        ? member.role as InviteRole : 'manager',
    ])));
  };

  useEffect(() => {
    reloadMembers()
      .catch(() => setError(tl('Could not load team members.', 'No se pudo cargar el equipo.')));
  }, []);

  const changeRole = async (member: Member) => {
    const selected = memberRoles[member.id];
    if (!selected || selected === member.role) return;
    setBusyMember(member.id);
    setError('');
    setNotice('');
    try {
      await api.patch(`/api/team/members/${member.id}/role`, { role: selected });
      await reloadMembers();
      setNotice(tl(`Updated ${member.full_name || member.email}'s role. They will be asked to sign in again.`, `Puesto de ${member.full_name || member.email} actualizado. Tendrá que iniciar sesión de nuevo.`));
    } catch (error) {
      setError(error instanceof Error ? error.message : tl('Could not update team role', 'No se pudo cambiar el puesto'));
    } finally {
      setBusyMember(null);
    }
  };

  const disableMember = async (member: Member) => {
    setBusyMember(member.id);
    setError('');
    setNotice('');
    try {
      await api.delete(`/api/team/members/${member.id}`);
      await reloadMembers();
      setNotice(tl(`Disabled ${member.full_name || member.email}. They can no longer use Lion BI.`, `${member.full_name || member.email} fue desactivado. Ya no puede usar Lion BI.`));
    } catch (error) {
      setError(error instanceof Error ? error.message : tl('Could not disable team member', 'No se pudo desactivar a la persona'));
    } finally {
      setBusyMember(null);
      setConfirmDisable(null);
    }
  };

  const turnOn = async (member: Member) => {
    setBusyMember(member.id);
    setError('');
    setNotice('');
    try {
      await api.post(`/api/team/members/${member.id}/reactivate`, {});
      await reloadMembers();
      const who = member.full_name || member.email;
      setNotice(tl(`${who} can sign in again with the same password and role.`, `${who} puede volver a entrar con la misma contraseña y el mismo puesto.`));
    } catch (error) {
      setError(error instanceof Error ? error.message : tl('Could not turn this person back on', 'No se pudo reactivar a esta persona'));
    } finally {
      setBusyMember(null);
    }
  };

  const invite = async (event: React.FormEvent) => {
    event.preventDefault();
    setError('');
    setSent(false);
    setLoading(true);
    try {
      const result = await api.post<{ status: string }>('/api/team/invitations', {
        full_name: name.trim(), email: email.trim().toLowerCase(), role,
      });
      if (result.status !== 'sent') throw new Error(tl('The invitation was not accepted by the mail provider.', 'El proveedor de correo no aceptó la invitación.'));
      setSent(true);
      setName('');
      setEmail('');
      setRole('manager');
    } catch (e) {
      setError(e instanceof Error ? e.message : tl('Could not send invitation', 'No se pudo enviar la invitación'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-5">
      <p className="text-sm text-slate-600">{tl('Invite a Manager or a read-only finance department specialist. Only Managers can approve purchase orders; finance specialists cannot post payments, approve expenses, or change pricing. Invites expire after 48 hours and can be used once.', 'Invite a un gerente, vendedor o especialista de departamento. Solo los gerentes pueden aprobar órdenes de compra; los especialistas de finanzas no pueden registrar pagos, aprobar gastos ni cambiar precios. Las invitaciones vencen en 48 horas y se usan una sola vez.')}</p>
      <form onSubmit={invite} className="space-y-3">
        <label className="block text-sm font-medium" htmlFor="team-role">{tl('Department role', 'Puesto')}</label>
        <select id="team-role" value={role} onChange={(e) => setRole(e.target.value as InviteRole)}
          className="w-full border rounded-lg px-3 py-2">
          {INVITE_ROLES.map(([value, en, es]) => <option key={value} value={value}>{tl(en, es)}</option>)}
        </select>
        <label className="block text-sm font-medium" htmlFor="team-name">{tl('Team member name', 'Nombre de la persona')}</label>
        <input id="team-name" required minLength={2} maxLength={120} value={name}
          onChange={(e) => setName(e.target.value)} className="w-full border rounded-lg px-3 py-2" />
        <label className="block text-sm font-medium" htmlFor="team-email">{tl('Team member email', 'Correo de la persona')}</label>
        <input id="team-email" type="email" required value={email} maxLength={254}
          onChange={(e) => setEmail(e.target.value)} className="w-full border rounded-lg px-3 py-2" />
        <button className="rounded-lg bg-blue-600 text-white font-medium px-4 py-2 disabled:opacity-50"
          disabled={loading || name.trim().length < 2 || !email.includes('@')} type="submit">
          {loading ? tl('Sending invitation…', 'Enviando invitación…') : tl('Send invitation', 'Enviar invitación')}
        </button>
      </form>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {sent && <p role="status" className="text-sm text-emerald-700">{tl('Invitation accepted by the email provider. The recipient must open their email and activate their role before gaining any access.', 'Invitación enviada. La persona debe abrir el correo y activar su acceso antes de poder entrar.')}</p>}
      <h2 className="font-semibold text-slate-800">{tl('Current team members', 'Equipo actual')}</h2>
      <p className="text-sm text-slate-600">{tl('Only the company owner can change staff roles or disable access. Disabled accounts are retained for audit history. You cannot change or disable another owner.', 'Solo el dueño puede cambiar puestos o desactivar accesos. Las cuentas desactivadas se guardan para el historial. No se puede cambiar ni desactivar a otro dueño.')}</p>
      {notice && <p role="status" className="text-sm text-emerald-700">{notice}</p>}
      <ul className="divide-y divide-slate-100">
        {members.map((member) => (
          <li key={member.id} className="py-3 text-sm flex flex-wrap justify-between items-center gap-3">
            <span>{member.full_name || member.email} <span className="text-slate-500">({member.email})</span></span>
            {member.role === 'owner' || !member.is_active ? (
              <span className="flex flex-wrap items-center gap-2 text-slate-600">
                {roleName(member.role)}{member.is_active ? tl(' — protected', ' — protegido') : tl(' — disabled', ' — desactivado')}
                {!member.is_active && member.role !== 'owner' && (
                  <button type="button" onClick={() => void turnOn(member)} disabled={busyMember !== null}
                    className="rounded-lg border border-emerald-300 px-3 py-1.5 text-emerald-700 disabled:opacity-50">
                    {tl('Turn back on', 'Reactivar')}
                  </button>
                )}
              </span>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <label className="sr-only" htmlFor={`member-role-${member.id}`}>{tl('Role for', 'Puesto de')} {member.full_name || member.email}</label>
                <select id={`member-role-${member.id}`} value={memberRoles[member.id] || member.role}
                  onChange={(event) => setMemberRoles((previous) => ({ ...previous, [member.id]: event.target.value as InviteRole }))}
                  className="border rounded-lg px-2 py-1.5" disabled={busyMember !== null}>
                  {INVITE_ROLES.map(([value, en, es]) => <option key={value} value={value}>{tl(en, es)}</option>)}
                </select>
                <button type="button" onClick={() => changeRole(member)}
                  disabled={busyMember !== null || !memberRoles[member.id] || memberRoles[member.id] === member.role}
                  className="rounded-lg bg-blue-600 text-white px-3 py-1.5 disabled:opacity-50">{tl('Save role', 'Guardar puesto')}</button>
                {confirmDisable === member.id ? (
                  <span className="flex gap-2 items-center">
                    <span className="text-red-700">{tl('Disable access?', '¿Desactivar acceso?')}</span>
                    <button type="button" onClick={() => disableMember(member)} disabled={busyMember !== null}
                      className="rounded-lg bg-red-700 text-white px-3 py-1.5 disabled:opacity-50">{tl('Confirm disable', 'Sí, desactivar')}</button>
                    <button type="button" onClick={() => setConfirmDisable(null)} disabled={busyMember !== null}
                      className="rounded-lg border px-3 py-1.5">{tl('Cancel', 'Cancelar')}</button>
                  </span>
                ) : (
                  <button type="button" onClick={() => setConfirmDisable(member.id)} disabled={busyMember !== null}
                    className="rounded-lg border border-red-300 text-red-700 px-3 py-1.5 disabled:opacity-50">{tl('Disable', 'Desactivar')}</button>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
