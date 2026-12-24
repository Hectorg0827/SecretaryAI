import { create } from 'zustand';
import { api } from '../lib/api';
import { currentLang, tl } from '../lib/i18n';
import { cleanContext, contextKey, readContext, type LolaContext } from '../lib/lolaContext';

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date;
  streaming?: boolean;
}
export interface ConversationSummary {
  conversation_id: string;
  preview: string;
  created_at?: string | null;
}

interface ChatStore {
  messages: Message[];
  isStreaming: boolean;
  conversationId: string | null;
  context: LolaContext | null;
  conversations: ConversationSummary[];
  historyLoading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  historyError: string | null;
  deletingId: string | null;
  sendMessage: (text: string) => Promise<void>;
  clearConversation: () => void;
  beginContext: (context: LolaContext | null) => void;
  loadConversations: () => Promise<void>;
  loadMoreConversations: () => Promise<void>;
  openConversation: (id: string) => Promise<boolean>;
  deleteConversation: (id: string) => Promise<boolean>;
}

/** The real reason in plain words, so the person knows whether trying again helps. */
export function whyLolaFailed(error: unknown): string {
  const reason = error instanceof Error ? error.message : '';
  if (/Session expired/.test(reason)) return tl('Your session expired. Please sign in again.', 'Su sesión venció. Inicie sesión de nuevo.');
  if (/Conversation not found/.test(reason)) {
    return tl('This conversation is no longer accessible. Start a new conversation.', 'Esta conversación ya no está disponible. Empiece una nueva.');
  }
  if (/subscription/i.test(reason)) {
    return tl('Your company’s Lion BI plan is not active. The account owner can renew it in Settings → Billing.', 'El plan de Lion BI de su empresa no está activo. El dueño de la cuenta puede renovarlo en Configuración → Facturación.');
  }
  if ((error as { code?: string } | null)?.code === 'qbo_reconnect_required') return reason;
  if (/Too many|rate limit/i.test(reason)) {
    return tl('Too many questions at once. Wait a minute and ask again.', 'Demasiadas preguntas seguidas. Espere un minuto y pregunte de nuevo.');
  }
  if (/could not be saved/.test(reason)) {
    return tl('Lola answered, but the conversation could not be saved. Please ask again.', 'Lola respondió, pero no se pudo guardar la conversación. Pregunte de nuevo.');
  }
  if (error instanceof TypeError) {
    return tl('Lion BI could not be reached. Check your internet connection and try again.', 'No se pudo conectar con Lion BI. Revise su conexión a internet e inténtelo de nuevo.');
  }
  if (currentLang() === 'es') {
    if (/higher permission|requires owner|no .*access|access denied|unauthorized|disabled on/i.test(reason)) {
      return 'Su puesto no permite ver estos datos, o esa función está apagada.';
    }
    if (/unavailable|could not be read|incomplete/i.test(reason) && !/response was incomplete/.test(reason)) {
      return 'No se pudieron leer los datos de su negocio en este momento, así que Lola no dio ninguna cifra. Inténtelo en unos minutos.';
    }
  }
  const base = tl('Lola could not complete or save this response. Please try again.', 'Lola no pudo completar o guardar esta respuesta. Inténtelo de nuevo.');
  // Keep the server's own words when it gave a reason, not a bare status code.
  return reason && !/HTTP \d|incomplete|no stream/i.test(reason) ? `${base} (${reason})` : base;
}

let msgIdCounter = 0;
const nextId = () => String(++msgIdCounter);

/** Single source of truth for every Lola entry point: Home, contextual panel, history. */
export const useChatStore = create<ChatStore>((set, get) => ({
  messages: [],
  isStreaming: false,
  conversationId: null,
  context: null,
  conversations: [],
  historyLoading: false,
  loadingMore: false,
  hasMore: false,
  historyError: null,
  deletingId: null,

  beginContext: (context) => {
    if (get().isStreaming) return;
    const clean = context ? cleanContext(context) : null;
    if (contextKey(get().context) === contextKey(clean)) return;
    // Switching workspaces starts a new conversation, while prior turns remain
    // saved on the server. Never relabel another page's conversation.
    set({ context: clean, messages: [], conversationId: null, historyError: null });
  },

  loadConversations: async () => {
    set({ historyLoading: true, historyError: null });
    try {
      const data = await api.get<unknown>('/api/chat/conversations?limit=50&offset=0');
      const value = data as { conversations?: unknown; has_more?: unknown } | null;
      if (!value || !Array.isArray(value.conversations)) throw new Error('Invalid history response');
      const conversations = value.conversations.filter((item): item is ConversationSummary => (
        item !== null && typeof item === 'object'
        && typeof item.conversation_id === 'string'
        && typeof item.preview === 'string'
      ));
      set({ conversations, hasMore: value.has_more === true });
    } catch {
      set({ historyError: tl('Conversation history is unavailable. Please try again.', 'El historial no está disponible. Inténtelo de nuevo.') });
    } finally {
      set({ historyLoading: false });
    }
  },

  loadMoreConversations: async () => {
    if (get().historyLoading || get().loadingMore || !get().hasMore) return;
    set({ loadingMore: true, historyError: null });
    try {
      const offset = get().conversations.length;
      const data = await api.get<unknown>('/api/chat/conversations?limit=50&offset=' + offset);
      const value = data as { conversations?: unknown; has_more?: unknown } | null;
      if (!value || !Array.isArray(value.conversations)) throw new Error('Invalid history response');
      const page = value.conversations.filter((item): item is ConversationSummary => (
        item !== null && typeof item === 'object'
        && typeof item.conversation_id === 'string'
        && typeof item.preview === 'string'
      ));
      set((state) => {
        const existing = new Set(state.conversations.map((item) => item.conversation_id));
        return {
          conversations: [...state.conversations, ...page.filter((item) => !existing.has(item.conversation_id))],
          hasMore: value.has_more === true,
        };
      });
    } catch {
      set({ historyError: tl('Older conversations could not be loaded.', 'No se pudieron cargar las conversaciones anteriores.') });
    } finally {
      set({ loadingMore: false });
    }
  },

  openConversation: async (id) => {
    if (get().isStreaming || get().deletingId || !id) return false;
    set({ historyLoading: true, historyError: null });
    try {
      const data = await api.get<unknown>('/api/chat/history/' + encodeURIComponent(id) + '?limit=200');
      const value = data as { conversation_id?: unknown; messages?: unknown } | null;
      if (!value || value.conversation_id !== id || !Array.isArray(value.messages)) {
        throw new Error('Invalid conversation response');
      }
      const saved = value.messages.filter((item): item is { role: 'user' | 'assistant'; content: string;
        timestamp?: string; context?: unknown } => {
        if (!item || typeof item !== 'object') return false;
        const record = item as Record<string, unknown>;
        return (record.role === 'user' || record.role === 'assistant')
          && typeof record.content === 'string';
      });
      const messages: Message[] = saved.map((message) => ({
        id: nextId(),
        role: message.role,
        content: message.content,
        timestamp: message.timestamp && !Number.isNaN(Date.parse(message.timestamp))
          ? new Date(message.timestamp) : new Date(),
      }));
      const lastContext = [...saved].reverse().find((m) => m.role === 'user' && m.context);
      set({ conversationId: id, messages, context: readContext(lastContext?.context) });
      return true;
    } catch {
      set({ historyError: tl('This conversation could not be opened.', 'No se pudo abrir esta conversación.') });
      return false;
    } finally {
      set({ historyLoading: false });
    }
  },

  deleteConversation: async (id) => {
    if (!id || get().isStreaming || get().deletingId) return false;
    set({ deletingId: id, historyError: null });
    try {
      const result = await api.delete<{ deleted: boolean; conversation_id: string }>(
        '/api/chat/conversations/' + encodeURIComponent(id),
      );
      if (!result.deleted || result.conversation_id !== id) throw new Error('Unexpected deletion response');
      set((state) => ({
        conversations: state.conversations.filter((item) => item.conversation_id !== id),
        ...(state.conversationId === id ? { conversationId: null, messages: [] } : {}),
      }));
      return true;
    } catch {
      set({ historyError: tl('Conversation could not be deleted. Please try again.', 'No se pudo borrar la conversación. Inténtelo de nuevo.') });
      return false;
    } finally {
      set({ deletingId: null });
    }
  },

  sendMessage: async (text) => {
    if (get().isStreaming || get().deletingId) return;
    const trimmed = text.trim();
    if (!trimmed) return;
    const conversationId = get().conversationId ?? undefined;
    const context = get().context ?? undefined;
    const userMsg: Message = { id: nextId(), role: 'user', content: trimmed, timestamp: new Date() };
    const assistantMsg: Message = {
      id: nextId(), role: 'assistant', content: '', timestamp: new Date(), streaming: true,
    };
    set((state) => ({ messages: [...state.messages, userMsg, assistantMsg], isStreaming: true }));
    let succeeded = false;
    try {
      for await (const event of api.streamChat(trimmed, conversationId, context)) {
        if (event.conversationId && !get().conversationId) set({ conversationId: event.conversationId });
        if (event.text) {
          set((state) => ({
            messages: state.messages.map((message) =>
              message.id === assistantMsg.id ? { ...message, content: message.content + event.text } : message),
          }));
        }
      }
      succeeded = true;
    } catch (error) {
      const friendly = whyLolaFailed(error);
      set((state) => ({
        messages: state.messages.map((message) =>
          message.id === assistantMsg.id ? { ...message, content: friendly } : message),
      }));
    } finally {
      set((state) => ({
        isStreaming: false,
        messages: state.messages.map((message) =>
          message.id === assistantMsg.id ? { ...message, streaming: false } : message),
      }));
    }
    // Persisted server-side after each completed turn. Refresh history for discovery.
    if (succeeded) void get().loadConversations();
  },

  clearConversation: () => {
    if (get().isStreaming) return;
    set({ messages: [], conversationId: null, historyError: null });
  },
}));
