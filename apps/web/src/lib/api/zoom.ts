import type { ApiClient } from './client';

export interface ZoomRecording {
  provider_id: string;
  meeting_id: string;
  title: string;
  start_time: string | null;
  duration_minutes: number;
  files: { file_type: string }[];
}

export interface ZoomApi {
  status(): Promise<{ configured: boolean; connected: boolean; scope: string }>;
  authorize(): Promise<string>;
  recordings(): Promise<ZoomRecording[]>;
  importRecording(id: string, locale: string, retentionDays: number): Promise<{ meeting_id: string }>;
  disconnect(): Promise<void>;
}

export function createZoomApi(client: ApiClient): ZoomApi {
  return {
    status: () => client.get('/v1/connectors/zoom/status'),
    async authorize() {
      const result = await client.post<{ authorization_url: string }>('/v1/connectors/zoom/authorize', {});
      return result.authorization_url;
    },
    async recordings() {
      const result = await client.get<{ items: ZoomRecording[] }>('/v1/connectors/zoom/recordings');
      return result.items;
    },
    importRecording: (id, locale, retentionDays) =>
      client.post('/v1/connectors/zoom/recordings/import', {
        provider_id: id,
        acknowledged: true,
        locale,
        retention_days: retentionDays,
      }),
    disconnect: () => client.delete('/v1/connectors/zoom'),
  };
}
