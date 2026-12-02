import { describe, expect, it, vi } from 'vitest';

import type { ApiClient } from './client';
import { createZoomApi } from './zoom';

function client(): ApiClient {
  return {
    get: vi.fn(),
    post: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    blob: vi.fn(),
  };
}

describe('Zoom API', () => {
  it('reads connection status and starts authorization', async () => {
    const http = client();
    vi.mocked(http.get).mockResolvedValue({ configured: true, connected: false, scope: '' });
    vi.mocked(http.post).mockResolvedValue({ authorization_url: 'https://zoom.us/oauth/authorize' });
    const zoom = createZoomApi(http);

    await expect(zoom.status()).resolves.toEqual({ configured: true, connected: false, scope: '' });
    await expect(zoom.authorize()).resolves.toBe('https://zoom.us/oauth/authorize');
    expect(http.get).toHaveBeenCalledWith('/v1/connectors/zoom/status');
    expect(http.post).toHaveBeenCalledWith('/v1/connectors/zoom/authorize', {});
  });

  it('lists, imports, and disconnects recordings', async () => {
    const http = client();
    const recording = {
      provider_id: 'uuid/with/slash',
      meeting_id: '123',
      title: 'Planning',
      start_time: '2026-12-01T10:00:00Z',
      duration_minutes: 30,
      files: [{ file_type: 'TRANSCRIPT' }],
    };
    vi.mocked(http.get).mockResolvedValue({ items: [recording] });
    vi.mocked(http.post).mockResolvedValue({ meeting_id: 'nodo-meeting' });
    vi.mocked(http.delete).mockResolvedValue(undefined);
    const zoom = createZoomApi(http);

    await expect(zoom.recordings()).resolves.toEqual([recording]);
    await expect(zoom.importRecording(recording.provider_id, 'it', 30)).resolves.toEqual({
      meeting_id: 'nodo-meeting',
    });
    await zoom.disconnect();

    expect(http.post).toHaveBeenCalledWith('/v1/connectors/zoom/recordings/import', {
      provider_id: 'uuid/with/slash',
      acknowledged: true,
      locale: 'it',
      retention_days: 30,
    });
    expect(http.delete).toHaveBeenCalledWith('/v1/connectors/zoom');
  });
});
