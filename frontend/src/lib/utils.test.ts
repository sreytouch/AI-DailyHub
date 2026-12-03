import { describe, expect, it } from 'vitest';
import { dateInput, initials, toCSV } from './utils';

describe('utility formatting', () => {
  it('builds concise initials', () => {
    expect(initials('Srey Touch')).toBe('ST');
    expect(initials('DailyHub')).toBe('D');
  });

  it('normalizes ISO dates for date inputs', () => {
    expect(dateInput('2026-12-03T08:00:00Z')).toBe('2026-12-03');
    expect(dateInput(null)).toBe('');
  });

  it('escapes CSV values and neutralizes spreadsheet formulas', () => {
    const csv = toCSV([{ name: 'Ada "Lovelace"', value: '=2+2' }]);
    expect(csv).toBe('"name","value"\n"Ada ""Lovelace""","\'=2+2"');
  });
});
