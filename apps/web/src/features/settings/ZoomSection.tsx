'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Button, ErrorNotice, SectionHeader, Surface } from '@/components/ui/primitives';
import { usePrefs } from '@/providers/prefs';
import { useZoomApi } from '@/providers/data';
import styles from '../features.module.css';

export function ZoomSection() {
  const { t } = useTranslation();
  const zoom = useZoomApi();
  const queryClient = useQueryClient();
  const { locale, retentionDays } = usePrefs();
  const [consent, setConsent] = useState(false);
  const status = useQuery({
    queryKey: ['zoom-status'],
    queryFn: zoom.status,
    refetchInterval: (query) => (query.state.data?.connected ? false : 2000),
    retry: false,
  });
  const recordings = useQuery({
    queryKey: ['zoom-recordings'],
    queryFn: zoom.recordings,
    enabled: status.data?.connected === true,
  });
  const connect = useMutation({ mutationFn: zoom.authorize });

  const connectZoom = () => {
    // Open synchronously from the click so browser popup protection does not discard OAuth.
    const popup = window.open('about:blank', 'nodo-zoom-oauth', 'popup,width=600,height=720');
    connect.mutate(undefined, {
      onSuccess: (url) => {
        if (popup) popup.location.href = url;
        else window.location.href = url;
      },
      onError: () => popup?.close(),
    });
  };
  const disconnect = useMutation({
    mutationFn: zoom.disconnect,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['zoom-status'] }),
  });
  const importing = useMutation({
    mutationFn: (id: string) => zoom.importRecording(id, locale, retentionDays),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['meetings'] });
      void queryClient.invalidateQueries({ queryKey: ['zoom-recordings'] });
    },
  });

  if (status.isError || status.data?.configured === false) return null;
  return (
    <section className={styles.section}>
      <SectionHeader title={t('settings.zoom.title')} />
      <Surface>
        <p className={styles.muted}>{t('settings.zoom.body')}</p>
        {!status.data?.connected ? (
          <Button onClick={connectZoom} disabled={connect.isPending}>
            {t('settings.zoom.connect')}
          </Button>
        ) : (
          <>
            <p className={styles.muted}>{t('settings.zoom.connected')}</p>
            <label className={styles.choice}>
              <input
                type="checkbox"
                checked={consent}
                onChange={(event) => setConsent(event.target.checked)}
              />
              {t('settings.zoom.consent')}
            </label>
            {recordings.isError ? <ErrorNotice onRetry={() => void recordings.refetch()} /> : null}
            <div className={styles.stack}>
              {recordings.data?.map((recording) => (
                <div key={recording.provider_id} className={styles.choice}>
                  <strong>{recording.title}</strong>
                  <span className={styles.muted}>{recording.start_time?.slice(0, 10)}</span>
                  <Button
                    variant="secondary"
                    disabled={
                      !consent ||
                      importing.isPending ||
                      !recording.files.some((f) => f.file_type === 'TRANSCRIPT')
                    }
                    onClick={() => importing.mutate(recording.provider_id)}
                  >
                    {t('settings.zoom.import')}
                  </Button>
                </div>
              ))}
            </div>
            <Button variant="secondary" onClick={() => disconnect.mutate()}>
              {t('settings.zoom.disconnect')}
            </Button>
          </>
        )}
      </Surface>
    </section>
  );
}
