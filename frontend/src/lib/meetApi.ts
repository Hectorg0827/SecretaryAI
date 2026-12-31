import { api } from './api';

export interface MeetCall {
  id: string;
  started_at: string;
  ended_at: string;
  people: string[];
  has_transcript: boolean;
}

export interface SuggestedTask {
  title: string;
  owner_name: string | null;
  due_date: string | null;
  quote: string;
}

export interface CallReview {
  language: 'en' | 'es';
  summary: string[];
  tasks: SuggestedTask[];
  email: { subject: string; body: string } | null;
  complete: boolean;
  call_date: string;
}

export const meet = {
  status: () => api.get<{ available: boolean; connected: boolean }>('/api/meet/status'),
  connectUrl: () => api.get<{ url: string }>('/api/meet/connect-url'),
  disconnect: () => api.delete<{ connected: boolean }>('/api/meet/connection'),
  calls: () => api.get<{ items: MeetCall[] }>('/api/meet/calls'),
  review: (id: string) => api.post<CallReview>(`/api/meet/calls/${encodeURIComponent(id)}/review`, {}),
  saveTasks: (callTitle: string, tasks: SuggestedTask[]) =>
    api.post<{ created: number }>('/api/meet/tasks', { call_title: callTitle, tasks }),
};
