/**
 * Validate untrusted or server-returned external URLs before placing them in
 * `<a href={...}>` so `javascript:`, `data:`, `vbscript:`, or `file:` URIs can
 * never execute DOM XSS when clicked.
 */
export function safeExternalHref(rawUrl: string | null | undefined): string | null {
  if (typeof rawUrl !== 'string') return null;
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.toString();
    }
  } catch {
    return null;
  }
  return null;
}
