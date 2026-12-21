import { describe, expect, it } from 'vitest';
import { safeExternalHref } from './safeUrl';

describe('safeExternalHref', () => {
  it('allows https and http URLs', () => {
    expect(safeExternalHref('https://www.ttb.gov/permits')).toBe('https://www.ttb.gov/permits');
    expect(safeExternalHref('http://localhost:8000/callback')).toBe('http://localhost:8000/callback');
  });

  it('rejects javascript, data, file, vbscript, and malformed URLs', () => {
    expect(safeExternalHref('javascript:alert(document.cookie)')).toBeNull();
    expect(safeExternalHref('  JAVASCRIPT:alert(1)  ')).toBeNull();
    expect(safeExternalHref('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(safeExternalHref('vbscript:msgbox(1)')).toBeNull();
    expect(safeExternalHref('file:///etc/passwd')).toBeNull();
    expect(safeExternalHref('')).toBeNull();
    expect(safeExternalHref(null)).toBeNull();
    expect(safeExternalHref(undefined)).toBeNull();
  });
});
