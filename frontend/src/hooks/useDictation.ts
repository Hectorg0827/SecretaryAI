import { useCallback, useEffect, useRef, useState } from 'react';
import { localeFor, useT } from '../lib/i18n';

type SpeechResult = { results: ArrayLike<ArrayLike<{ transcript: string }>> };
type BrowserSpeechRecognizer = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: SpeechResult) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type SpeechBrowser = Window & {
  SpeechRecognition?: new () => BrowserSpeechRecognizer;
  webkitSpeechRecognition?: new () => BrowserSpeechRecognizer;
};

/**
 * Speak instead of typing, in the person's language, in every Lola chat.
 * The microphone starts only when they press the button. The words are placed
 * in the message box to check; nothing is sent by itself.
 */
export function useDictation(onText: (text: string) => void, onStart?: () => void) {
  const { t, lang } = useT();
  const [listening, setListening] = useState(false);
  const [micError, setMicError] = useState('');
  const recognitionRef = useRef<BrowserSpeechRecognizer | null>(null);

  useEffect(() => () => {
    try { recognitionRef.current?.stop(); } catch { /* recognition may already be stopped */ }
  }, []);

  const toggle = useCallback(() => {
    setMicError('');
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
    const browser = window as SpeechBrowser;
    const Recognition = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
    if (!Recognition) {
      setMicError(t('home.micUnsupported'));
      return;
    }
    onStart?.();
    const recognition = new Recognition();
    recognitionRef.current = recognition;
    recognition.lang = localeFor(lang);
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.onresult = (event) => {
      const transcript = event.results[0]?.[0]?.transcript?.trim() ?? '';
      if (transcript) onText(transcript);
    };
    recognition.onerror = () => {
      setListening(false);
      setMicError(t('home.micDenied'));
    };
    recognition.onend = () => setListening(false);
    try {
      recognition.start();
      setListening(true);
    } catch {
      setListening(false);
      setMicError(t('home.micFailed'));
    }
  }, [lang, listening, onStart, onText, t]);

  return { listening, micError, toggle };
}
