import { describe, expect, it } from 'vitest';
import { parseEvent } from './api';

describe('server-sent event parsing', () => {
  it('parses event names and JSON payloads', () => {
    expect(parseEvent('event: delta\ndata: {"text":"Hello"}')).toEqual({
      event: 'delta',
      data: { text: 'Hello' },
    });
  });

  it('supports multiline data and rejects malformed events', () => {
    expect(parseEvent('data: {"text":\ndata: "Hello"}')).toEqual({
      event: 'message',
      data: { text: 'Hello' },
    });
    expect(parseEvent('event: delta')).toBeNull();
    expect(parseEvent('data: not-json')).toBeNull();
  });
});
