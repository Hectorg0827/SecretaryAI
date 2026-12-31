import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useDictation } from '../../hooks/useDictation';
import { LionUIIcon } from '../lola/LionUIIcon';
import { useChatStore } from '../../stores/chatStore';
import { contextKey, type LolaContext } from '../../lib/lolaContext';
import { MessageBubble } from './MessageBubble';
import { LolaOrb } from '../lola/LolaOrb';
import { LolaGlyph } from '../lola/LolaGlyph';
import { useLolaVoiceStore } from '../../stores/lolaVoiceStore';
import { localeFor, tl, useT, type TranslationKey } from '../../lib/i18n';
import './lola-chat.css';

const QUICK_PROMPTS: TranslationKey[] = ['chat.prompt1', 'chat.prompt2', 'chat.prompt3', 'chat.prompt4'];

const WORKSPACE_ES: Record<string, string> = {
  dashboard: 'panel', finance: 'finanzas', accounts: 'clientes', inventory: 'inventario', inbox: 'bandeja',
  work: 'pendientes', logistics: 'logística', compliance: 'cumplimiento', insights: 'análisis', settings: 'configuración',
};
export const workspaceName = (workspace: string) => tl(workspace, WORKSPACE_ES[workspace] ?? workspace);

export function ChatInterface({
  onBack, onClose, compact = false, context, initialHistoryOpen = false,
}: {
  onBack?: () => void;
  onClose?: () => void;
  compact?: boolean;
  context?: LolaContext;
  initialHistoryOpen?: boolean;
} = {}) {
  const { messages, isStreaming, conversationId, context: activeContext, sendMessage, clearConversation,
    beginContext, conversations, historyLoading, loadingMore, hasMore, historyError, deletingId, deleteConversation,
    loadConversations, loadMoreConversations, openConversation } = useChatStore();
  const { t, lang } = useT();
  const [historyOpen, setHistoryOpen] = useState(initialHistoryOpen);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [input, setInput] = useState('');
  const messagesRef = useRef<HTMLDivElement>(null);
  const followLatestRef = useRef(true);
  const speak = useLolaVoiceStore((state) => state.speak);
  const stopSpeaking = useLolaVoiceStore((state) => state.stop);
  const voiceStatus = useLolaVoiceStore((state) => state.status);
  const lastAnswer = [...messages].reverse().find((message) =>
    message.role === 'assistant' && !message.streaming && message.content.trim().length > 0);
  const initialContextKey = contextKey(context ?? null);
  useEffect(() => {
    if (context) beginContext(context);
    // The context object may be regenerated; only switch when its identity changes.
  }, [initialContextKey, beginContext]);

  useEffect(() => {
    if (initialHistoryOpen) void loadConversations();
  }, [initialHistoryOpen, loadConversations]);

  const addDictation = useCallback((text: string) => setInput((previous) => (previous ? `${previous} ${text}` : text).slice(0, 4000)), []);
  const { listening, micError, toggle: toggleMicrophone } = useDictation(addDictation, stopSpeaking);

  const canReadAloud = typeof window !== 'undefined' &&
    'speechSynthesis' in window && typeof SpeechSynthesisUtterance !== 'undefined';

  // Only follow the newest reply if the reader is near the bottom.
  // Never yank the page away while someone is reviewing older evidence.
  useEffect(() => {
    const area = messagesRef.current;
    if (area && followLatestRef.current) area.scrollTop = area.scrollHeight;
  }, [messages, isStreaming]);

  const trackScroll = () => {
    const area = messagesRef.current;
    if (!area) return;
    followLatestRef.current = area.scrollHeight - area.scrollTop - area.clientHeight < 110;
  };

  const handleSend = (value = input) => {
    const text = value.trim();
    if (!text || isStreaming) return;
    setInput('');
    followLatestRef.current = true;
    void sendMessage(text);
  };

  const handleKey = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      handleSend();
    }
  };

  return (
    <section className={compact ? "lola-chat lola-chat--compact" : "lola-chat"} aria-label="Lola conversation">
      <div className="lola-chat__topline">
        <div className="lola-chat__heading">
          {onBack && <button type="button" className="lola-chat__back" onClick={onBack} aria-label={t('chat.overview')}><LionUIIcon kind="back" size={16} /><span>{t('chat.overview')}</span></button>}
          <div className="lola-chat__identity"><LolaOrb state={isStreaming ? "thinking" : undefined} className="lola-orb--mini" /><div><strong>Lola</strong><small>{t('chat.assistantTagline')}</small></div></div>
        </div>
        <div className="lola-chat__controls">
          <button type="button" className="lola-chat__history-toggle" aria-label={t('chat.historyLabel')} aria-controls="lola-chat-history"
            aria-expanded={historyOpen} onClick={() => { setHistoryOpen(!historyOpen); if (!historyOpen) void loadConversations(); }}>
            <LionUIIcon kind="history" size={16} /> <span>{t('chat.history')}</span>
          </button>
          {onClose && <button type="button" className="lola-chat__clear" aria-label={t('chat.closeAssistant')}
            onClick={onClose}><LionUIIcon kind="close" size={17} /></button>}
          <button type="button" className="lola-chat__clear" onClick={() => { clearConversation(); setHistoryOpen(false); }}
            disabled={isStreaming} aria-label={t('chat.newConversationLabel')} title={t('chat.newConversation')}><LionUIIcon kind="refresh" size={17} /></button>
        </div>
      </div>
      {historyOpen && (
        <div id="lola-chat-history" className="lola-chat__history" aria-label={t('chat.savedRegion')}>
          <div className="lola-chat__history-heading">
            <strong>{t('chat.historyLabel')}</strong>
            <button type="button" onClick={() => void loadConversations()} disabled={historyLoading}>{t('chat.refresh')}</button>
          </div>
          {historyError && <p className="lola-chat__history-state" role="alert">{historyError}</p>}
          {historyLoading ? <p className="lola-chat__history-state" role="status">{t('chat.loadingConversations')}</p>
            : conversations.length === 0 ? <p className="lola-chat__history-state">{t('chat.noConversations')}</p>
            : <div className="lola-chat__history-list">
                {conversations.map((conversation) => (
                  <div className={`lola-chat__history-item ${conversation.conversation_id === conversationId ? 'is-active' : ''}`}
                    key={conversation.conversation_id}>
                    <button type="button" className="lola-chat__history-open"
                      aria-label={t('chat.openConversation', { title: conversation.preview || t('chat.untitled') })}
                      onClick={async () => { if (await openConversation(conversation.conversation_id)) { setHistoryOpen(false); setConfirmDelete(null); } }}
                      disabled={isStreaming || !!deletingId || historyLoading}>
                      <span>{conversation.preview || t('chat.untitledConversation')}</span>
                      <small>{conversation.created_at ? new Date(conversation.created_at).toLocaleDateString(localeFor(lang)) : t('chat.savedConversation')}</small>
                    </button>
                    <button type="button" className="lola-chat__history-delete"
                      title={t('chat.deleteConversation')}
                      aria-label={t('chat.deleteConversationNamed', { title: conversation.preview || t('chat.untitled') })}
                      disabled={isStreaming || !!deletingId}
                      onClick={() => setConfirmDelete(conversation.conversation_id)}><LionUIIcon kind="delete" size={15} /></button>
                    {confirmDelete === conversation.conversation_id && (
                      <div className="lola-chat__confirm" role="group" aria-label={t('chat.confirmDeleteRegion')}>
                        <span>{t('chat.deletePermanently')}</span>
                        <button type="button" onClick={() => setConfirmDelete(null)}>{t('common.cancel')}</button>
                        <button type="button" className="is-danger" disabled={!!deletingId}
                          onClick={async () => { if (await deleteConversation(conversation.conversation_id)) setConfirmDelete(null); }}>
                          {deletingId === conversation.conversation_id ? t('chat.deleting') : t('chat.delete')}
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>}
          {hasMore && !historyLoading && (
            <button type="button" className="lola-chat__more" disabled={loadingMore}
              onClick={() => void loadMoreConversations()}>
              {loadingMore ? t('chat.loadingOlder') : t('chat.loadOlder')}
            </button>
          )}
        </div>
      )}
      {activeContext && activeContext.workspace !== 'home' && (
        <div className="lola-chat__context" role="status">
          <span>{t('chat.viewing')} <strong>{workspaceName(activeContext.workspace)}</strong>
            {activeContext.entity_label ? ` · ${activeContext.entity_label}` : ''}</span>
          <small>{t('chat.contextHint')}</small>
        </div>
      )}
      <div ref={messagesRef} onScroll={trackScroll} className="lola-chat__messages" role="log" aria-label={t('chat.messagesRegion')} aria-live="polite">
        {messages.length === 0 && (
          <div className="lola-chat__welcome">
            <LolaGlyph size={42} className="lola-chat__welcome-mark" />
            <div className="lola-chat__eyebrow">{t('chat.eyebrow')}</div>
            <h2>{t('chat.welcomeTitle')}</h2>
            <p>{t('chat.welcomeBody')}</p>
            <div className="lola-chat__prompts">
              {QUICK_PROMPTS.map((key) => t(key)).map((question) => (
                <button type="button" key={question} onClick={() => handleSend(question)} disabled={isStreaming}>{question}<LionUIIcon kind="up" size={14} /></button>
              ))}
            </div>
          </div>
        )}
        {messages.map((msg) => <MessageBubble key={msg.id} message={msg} />)}
        {isStreaming && messages[messages.length - 1]?.role === 'user' && (
          <div className="lola-chat__thinking" role="status"><LionUIIcon kind="loading" size={15} className="animate-spin" /> {t('chat.thinking')}</div>
        )}
      </div>
      <div className="lola-chat__bottom">
        <div className="lola-chat__composer">
          <label className="sr-only" htmlFor="lola-chat-input">{t('chat.messageLabel')}</label>
          <textarea id="lola-chat-input" value={input} onChange={e => setInput(e.target.value)} onKeyDown={handleKey}
            placeholder={t('chat.placeholder')} rows={2} maxLength={4000} disabled={isStreaming} />
          <button type="button" onClick={toggleMicrophone} disabled={isStreaming} aria-pressed={listening}
            aria-label={listening ? t('home.stopDictation') : t('home.startDictation')}>
            <LionUIIcon kind={listening ? 'microphone-off' : 'microphone'} size={18} />
          </button>
          <button type="button" onClick={() => handleSend()} disabled={!input.trim() || isStreaming} aria-label={t('chat.send')}>
            {isStreaming ? <LionUIIcon kind="loading" size={18} className="animate-spin" /> : <LionUIIcon kind="up" size={19} />}
          </button>
        </div>
        {micError && <p role="alert" className="lola-chat__privacy">{micError}</p>}
        {canReadAloud && lastAnswer && !isStreaming && (
          <button type="button" className="lola-chat__read" onClick={() => {
            if (voiceStatus === 'speaking') stopSpeaking();
            else speak(lastAnswer.content);
          }} aria-label={voiceStatus === 'speaking' ? t('chat.stopVoiceLabel') : t('chat.readAloudLabel')}>
            {voiceStatus === 'speaking' ? <LionUIIcon kind="voice-off" size={15} /> : <LionUIIcon kind="voice" size={15} />}
            {voiceStatus === 'speaking' ? t('chat.stopVoice') : t('chat.readAloud')}
          </button>
        )}
        <p className="lola-chat__privacy"><LionUIIcon kind="compliance" size={12} /> {t('chat.privacy')}</p>
      </div>
    </section>
  );
}
