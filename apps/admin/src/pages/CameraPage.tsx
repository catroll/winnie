import { useEffect, useRef, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { CameraSegment } from '../api/types';
import { EmptyState, ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';
import { useApi } from '../lib/hooks';

/**
 * Live view and recorded minutes of the room camera.
 *
 * The camera runs at 3 fps and writes one Matroska file per changed minute, so
 * "live" is a polled JPEG rather than a video element: it costs one small
 * request per interval, works through the same authenticated API as everything
 * else, and cannot leave a dangling stream open when the tab is hidden.
 *
 * A recording plays from an object URL, because a `<video src>` cannot send the
 * session token. Clips are one minute and a few hundred kilobytes, so buffering
 * the whole file is cheaper than a signed-URL scheme would be.
 */
export function CameraPage() {
  const status = useApi(() => api.cameraStatus(), []);
  const days = useApi(() => api.cameraDays(), []);

  const [day, setDay] = useState('');
  const segments = useApi(
    () => (day ? api.cameraSegments(day) : Promise.resolve({ segments: [] })),
    [day],
  );

  const [live, setLive] = useState(true);
  const [frame, setFrame] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const frameUrl = useRef<string | null>(null);

  const [clip, setClip] = useState<{ name: string; url: string } | null>(null);
  const [clipBusy, setClipBusy] = useState(false);
  const [clipError, setClipError] = useState<string | null>(null);
  const clipUrl = useRef<string | null>(null);

  useEffect(() => {
    if (!day && days.data && days.data.days.length > 0) {
      setDay(days.data.days[0].date);
    }
  }, [day, days.data]);

  useEffect(() => {
    return () => {
      if (frameUrl.current) {
        URL.revokeObjectURL(frameUrl.current);
      }
    };
  }, []);

  useEffect(() => {
    return () => {
      if (clipUrl.current) {
        URL.revokeObjectURL(clipUrl.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!live) {
      return;
    }
    let cancelled = false;
    let timer: number | undefined;

    const tick = async () => {
      try {
        const blob = await api.cameraSnapshot();
        if (cancelled) {
          return;
        }
        const url = URL.createObjectURL(blob);
        if (frameUrl.current) {
          URL.revokeObjectURL(frameUrl.current);
        }
        frameUrl.current = url;
        setFrame(url);
        setLiveError(null);
      } catch (error) {
        if (!cancelled) {
          setLiveError(describe(error));
        }
      }
      if (!cancelled) {
        timer = window.setTimeout(() => void tick(), 400);
      }
    };

    void tick();
    return () => {
      cancelled = true;
      if (timer !== undefined) {
        window.clearTimeout(timer);
      }
    };
  }, [live]);

  async function play(segment: CameraSegment) {
    if (!day) {
      return;
    }
    const name = segment.file.split('/').pop() ?? '';
    setClipBusy(true);
    setClipError(null);
    try {
      const blob = await api.cameraClip(day, name);
      const url = URL.createObjectURL(blob);
      if (clipUrl.current) {
        URL.revokeObjectURL(clipUrl.current);
      }
      clipUrl.current = url;
      setClip({ name, url });
    } catch (error) {
      setClipError(describe(error));
    } finally {
      setClipBusy(false);
    }
  }

  const cameraState = status.data?.camera ?? 'starting';
  const stateClass =
    cameraState === 'running'
      ? 'success'
      : cameraState === 'paused'
        ? 'warning'
        : 'secondary';

  return (
    <>
      <PageHeader title="Camera" crumbs={[{ label: 'Workspace' }]} />

      <div className="container-fluid">
        {status.status === 'loading' ? <LoadingBlock /> : null}
        {status.status === 'error' ? (
          <ErrorBlock error={status.error} onRetry={status.reload} />
        ) : null}

        {status.status === 'success' ? (
          <div className="row g-3">
            <div className="col-12 col-lg-7">
              <div className="card">
                <div className="card-header d-flex align-items-center gap-2">
                  <h2 className="card-title mb-0">{tr('Live view')}</h2>
                  <span className={`badge text-bg-${stateClass} text-capitalize`}>
                    {tr(cameraState)}
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary ms-auto"
                    onClick={() => setLive((value) => !value)}
                  >
                    <i
                      className={`bi ${live ? 'bi-pause-fill' : 'bi-play-fill'}`}
                      aria-hidden="true"
                    />{' '}
                    {tr(live ? 'Pause' : 'Resume')}
                  </button>
                </div>
                <div className="card-body">
                  {frame ? (
                    <img
                      src={frame}
                      alt={tr('Live view')}
                      className="img-fluid w-100 rounded bg-dark"
                    />
                  ) : (
                    <div
                      className="d-flex align-items-center justify-content-center rounded bg-dark text-secondary"
                      style={{ aspectRatio: '4 / 3' }}
                    >
                      {tr('Waiting for the first frame…')}
                    </div>
                  )}
                  {liveError ? (
                    <p className="text-danger small mt-2 mb-0">{liveError}</p>
                  ) : null}
                  <dl className="row small text-secondary mt-3 mb-0">
                    <dt className="col-6 col-sm-3 fw-normal">{tr('People')}</dt>
                    <dd className="col-6 col-sm-3 mb-1">
                      {status.data.people ?? 0} · {tr(status.data.activity ?? 'away')}
                    </dd>
                    <dt className="col-6 col-sm-3 fw-normal">{tr('Resolution')}</dt>
                    <dd className="col-6 col-sm-3 mb-1">
                      {status.data.resolution ?? '—'}
                      {status.data.target_fps ? ` · ${status.data.target_fps} fps` : ''}
                    </dd>
                    <dt className="col-6 col-sm-3 fw-normal">{tr('Disk free')}</dt>
                    <dd className="col-6 col-sm-3 mb-1">
                      {formatBytes(status.data.disk_free_bytes)}
                    </dd>
                    <dt className="col-6 col-sm-3 fw-normal">{tr('Retention')}</dt>
                    <dd className="col-6 col-sm-3 mb-1">
                      {status.data.retention_days
                        ? tr('{{count}} days', { count: status.data.retention_days })
                        : '—'}
                    </dd>
                  </dl>
                </div>
              </div>

              {clip ? (
                <div className="card mt-3">
                  <div className="card-header">
                    <h2 className="card-title mb-0">
                      {tr('Playing')} {clip.name.replace(/\.mkv$/, '')}
                    </h2>
                  </div>
                  <div className="card-body">
                    <video
                      src={clip.url}
                      className="w-100 rounded bg-black"
                      controls
                      autoPlay
                      muted
                      playsInline
                    />
                  </div>
                </div>
              ) : null}
            </div>

            <div className="col-12 col-lg-5">
              <div className="card">
                <div className="card-header d-flex align-items-center gap-2">
                  <h2 className="card-title mb-0">{tr('Recordings')}</h2>
                  {days.status === 'success' && days.data.days.length > 0 ? (
                    <select
                      className="form-select form-select-sm ms-auto w-auto"
                      value={day}
                      onChange={(event) => setDay(event.target.value)}
                      aria-label={tr('Recording day')}
                    >
                      {days.data.days.map((entry) => (
                        <option key={entry.date} value={entry.date}>
                          {entry.date} · {entry.segments}
                        </option>
                      ))}
                    </select>
                  ) : null}
                </div>
                <div className="card-body p-0">
                  {clipError ? (
                    <div className="alert alert-danger m-3 mb-0" role="alert">
                      {clipError}
                    </div>
                  ) : null}
                  {days.status === 'loading' || segments.status === 'loading' ? (
                    <LoadingBlock />
                  ) : null}
                  {days.status === 'error' ? (
                    <ErrorBlock error={days.error} onRetry={days.reload} />
                  ) : null}
                  {days.status === 'success' && days.data.days.length === 0 ? (
                    <EmptyState message="No recordings yet" />
                  ) : null}
                  {segments.status === 'error' ? (
                    <ErrorBlock error={segments.error} onRetry={segments.reload} />
                  ) : null}
                  {segments.status === 'success' && segments.data.segments.length === 0 &&
                  days.status === 'success' && days.data.days.length > 0 ? (
                    <EmptyState message="No clips for this day" />
                  ) : null}
                  {segments.status === 'success' && segments.data.segments.length > 0 ? (
                    <div className="table-responsive">
                      <table className="table table-sm table-hover align-middle mb-0">
                        <thead>
                          <tr>
                            <th scope="col">{tr('Time')}</th>
                            <th scope="col">{tr('Size')}</th>
                            <th scope="col" className="text-end">
                              {tr('Open')}
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {segments.data.segments.map((segment) => {
                            const name = segment.file.split('/').pop() ?? '';
                            const active = clip?.name === name;
                            return (
                              <tr key={segment.file} className={active ? 'table-active' : ''}>
                                <td>
                                  <span className="font-monospace">
                                    {segment.start.slice(11, 16)}
                                  </span>{' '}
                                  {segment.static ? (
                                    <span className="badge text-bg-secondary ms-1">
                                      {tr('Static minute')}
                                    </span>
                                  ) : null}
                                  {segment.complete === false ? (
                                    <span className="badge text-bg-warning ms-1">
                                      {tr('Partial minute')}
                                    </span>
                                  ) : null}
                                </td>
                                <td className="text-secondary small">
                                  {formatBytes(segment.bytes)}
                                </td>
                                <td className="text-end">
                                  <button
                                    type="button"
                                    className="btn btn-sm btn-outline-primary"
                                    disabled={clipBusy}
                                    onClick={() => void play(segment)}
                                  >
                                    {tr('Play')}
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                </div>
              </div>
              <p className="small text-secondary mt-2 mb-0">
                {tr(
                  'Changed minutes are kept as 640×480 clips for 30 days; quiet minutes keep one frame.',
                )}
              </p>
            </div>
          </div>
        ) : null}
      </div>
    </>
  );
}

function describe(error: unknown): string {
  if (error instanceof ApiError) {
    return error.detail;
  }
  return error instanceof Error ? error.message : String(error);
}

function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) {
    return '—';
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  if (bytes < 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}
