/** Team workspace API client (tasks, knowledge, onboarding, office, role home). */
import { api } from './api';

export type TaskStatus = 'open' | 'in_progress' | 'done' | 'cancelled';
export interface TeamTask {
  id: string; title: string; details: string; assigned_to: string; created_by: string | null;
  source: 'person' | 'lola_alert'; source_ref: string | null; status: TaskStatus;
  priority: 'low' | 'normal' | 'high'; due_at: string | null; remind_at: string | null;
  last_reminded_at?: string | null;
  follow_up_of: string | null; completed_at: string | null;
}
export interface TaskSummary { open: number; overdue: number; due_this_week: number }
export interface Person { id: string; full_name: string; role: string }
export interface KnowledgeDoc {
  id: string; title: string; body: string; category: 'process' | 'company_rule' | 'policy' | 'how_to';
  visible_roles: string[];
}
export interface Citation { ref: number; doc_id: string; title: string; category: string }
export interface KnowledgeAnswer { answer: string; citations: Citation[]; grounded: boolean; scope?: string }
export interface ChecklistItem { key: string; title: string; kind: string; status: string; due_on: string }
export interface ChecklistProgress {
  assignment_id: string; user_id: string; start_date: string; items: ChecklistItem[];
  total: number; completed: number; overdue: number; percent: number;
}
export interface OfficeTemplate { id: string; name: string; kind: string; body: string; placeholders: string[] }
export interface ScheduleSuggestion {
  task_id: string; title: string; suggested_start: string; duration_minutes: number;
  due_at: string | null; after_due: boolean;
}
export interface RoleHome {
  config: { role: string; title: string; greeting: string; sections: string[]; data_scope: string; links: string[] };
  data: Record<string, Record<string, unknown>> & {
    my_tasks: { summary: TaskSummary; next: TeamTask[] };
  };
}

const base = '/api/workspace';
export const workspace = {
  home: () => api.get<RoleHome>(`${base}/home`),
  tasks: (scope: 'mine' | 'team' = 'mine') =>
    api.get<{ tasks: TeamTask[]; summary: TaskSummary }>(`${base}/tasks?scope=${scope}`),
  createTask: (body: { title: string; details?: string; assigned_to?: string; due_at?: string;
    priority?: string; follow_up_of?: string }) => api.post<TeamTask>(`${base}/tasks`, body),
  updateTask: (id: string, body: { status?: TaskStatus; note?: string }) =>
    api.patch<TeamTask>(`${base}/tasks/${id}`, body),
  people: () => api.get<{ people: Person[] }>(`${base}/people`),
  schedule: () => api.get<{ suggestions: ScheduleSuggestion[]; note: string }>(`${base}/schedule`),
  knowledge: () => api.get<{ documents: KnowledgeDoc[]; can_edit: boolean }>(`${base}/knowledge`),
  addDoc: (body: { title: string; body: string; category: string; visible_roles: string[] }) =>
    api.post<KnowledgeDoc>(`${base}/knowledge`, body),
  updateDoc: (id: string, body: { title?: string; body?: string; category?: string; visible_roles?: string[]; archived?: boolean }) =>
    api.patch<KnowledgeDoc>(`${base}/knowledge/${id}`, body),
  assignOnboarding: (user_id: string, start_date: string) =>
    api.post<{ id: string }>(`${base}/onboarding/assignments`, { user_id, start_date }),
  ask: (question: string) => api.post<KnowledgeAnswer>(`${base}/lola/ask`, { question }),
  myOnboarding: () =>
    api.get<{ checklists: ChecklistProgress[]; company_rules: KnowledgeDoc[] }>(`${base}/onboarding/me`),
  teamOnboarding: () => api.get<{ checklists: ChecklistProgress[] }>(`${base}/onboarding/team`),
  completeItem: (assignmentId: string, key: string) =>
    api.post<ChecklistProgress>(`${base}/onboarding/assignments/${assignmentId}/items/${key}/complete`, {}),
  officeTemplates: () => api.get<{ templates: OfficeTemplate[]; can_edit: boolean }>(`${base}/office/templates`),
  renderTemplate: (id: string, values: Record<string, string>) =>
    api.post<{ text: string; missing: string[] }>(`${base}/office/templates/${id}/render`, { values }),
};

export function formatDue(value: string | null): string {
  if (!value) return 'No due date';
  return new Date(value).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}
