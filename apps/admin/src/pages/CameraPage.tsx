import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { api, ApiError } from '../api/client';
import type { CameraSegment, CameraStatus } from '../api/types';
import { EmptyState, ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';
import { useApi } from '../lib/hooks';

type View = 'live' | 'history';

interface PlayingClip {
  day: string;
  name: string;
  start: string;
  people: number;
  url: string;
}

/**
 * Room camera: two separate jobs, so two separate views.
 *
 * "Live" is a polled JPEG rather than a video element: the camera runs at
 * 3 fps, and a poll works through the same authenticated API as everything
 * else without leaving a stream open when the tab is hidden. It also owns the
 * monitoring switch, because turning the camera off is a privacy action the
 * owner takes while watching.
 *
 * "History" opens only on request: the playing video sits next to a
 * scrollable list of the day's minutes, and each row says how many people the
 * detector saw, so the interesting minute can be found without watching the
 * whole day.
 */
export function CameraPage() {
  const [view, setView] = useState<View>('live');

  // ---- monitoring state and switch -----------------------------------

  const [status, setStatus] = useState<CameraStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [monitorBusy, setMonitorBusy] = useState(false);
  const [monitorError, setMonitorError] = useState<string | null>(null);
  const [audioBusy, setAudioBusy] = useState(false);
  const [audioError, setAudioError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    const tick = async () => {
      try {
        const next = await api.cameraStatus();
        if (!cancelled) {
          setStatus(next);
          setStatusError(null);
        }
      } catch (error) {
        if (!cancelled) {
          setStatusError(describe(error));
        }
      }
      if (!cancelled) {
        timer = window.setTimeout(() => void tick(), 2000);
      }
    };

    void tick();
    return () => {
      cancelled = true;
      if (timer !== undefined) {
        window.clearTimeout(timer);
      }
    };
  }, []);

  const cameraState = status?.camera ?? 'starting';
  const monitoringOff = cameraState === 'paused';

  async function toggleMonitoring() {
    const turningOff = cameraState !== 'paused';
    if (
      turningOff &&
      !window.confirm(
        tr('Turn off monitoring? The camera stops recording until you turn it back on.'),
      )
    ) {
      return;
    }
    setMonitorBusy(true);
    setMonitorError(null);
    try {
      const next = turningOff ? await api.cameraPause() : await api.cameraResume();
      setStatus(next);
      if (turningOff && frameUrl.current) {
        URL.revokeObjectURL(frameUrl.current);
        frameUrl.current = null;
        setFrame(null);
      }
    } catch (error) {
      setMonitorError(describe(error));
    } finally {
      setMonitorBusy(false);
    }
  }

  async function toggleAudio(on: boolean) {
    setAudioBusy(true);
    setAudioError(null);
    try {
      setStatus(await api.cameraAudio(on));
    } catch (error) {
      setAudioError(describe(error));
    } finally {
      setAudioBusy(false);
    }
  }

  // ---- live frame -----------------------------------------------------

  const [frame, setFrame] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const frameUrl = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (frameUrl.current) {
        URL.revokeObjectURL(frameUrl.current);
      }
    };
  }, []);

  useEffect(() => {
    if (view !== 'live' || cameraState !== 'running') {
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
  }, [view, cameraState]);

  // ---- history --------------------------------------------------------

  const days = useApi(() => api.cameraDays(), []);
  const [day, setDay] = useState('');
  const segments = useApi(
    () => (day ? api.cameraSegments(day) : Promise.resolve({ segments: [] })),
    [day],
  );

  const [clip, setClip] = useState<PlayingClip | null>(null);
  const [clipBusy, setClipBusy] = useState<string | null>(null);
  const [clipError, setClipError] = useState<string | null>(null);
  const clipUrl = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      if (clipUrl.current) {
        URL.revokeObjectURL(clipUrl.current);
      }
    };
  }, []);

  useEffect(() => {
    if (!day && days.data && days.data.days.length > 0) {
      setDay(days.data.days[0].date);
    }
  }, [day, days.data]);

  const ordered = useMemo(
    () =>
      segments.status === 'success'
        ? [...segments.data.segments].sort((a, b) => b.start.localeCompare(a.start))
        : [],
    [segments.status, segments.data],
  );

  const play = useCallback(
    async (segment: CameraSegment, forDay: string) => {
      const name = segment.file.split('/').pop() ?? '';
      setClipBusy(name);
      setClipError(null);
      try {
        const blob = await api.cameraClip(forDay, name);
        const url = URL.createObjectURL(blob);
        if (clipUrl.current) {
          URL.revokeObjectURL(clipUrl.current);
        }
        clipUrl.current = url;
        setClip({
          day: forDay,
          name,
          start: segment.start,
          people: segment.people ?? 0,
          url,
        });
      } catch (error) {
        setClipError(describe(error));
      } finally {
        setClipBusy(null);
      }
    },
    [],
  );

  // Opening History puts the newest minute of the day on screen, so the tab
  // never lands on an empty player.
  useEffect(() => {
    if (view !== 'history' || !day || ordered.length === 0) {
      return;
    }
    if (clip && clip.day === day) {
      return;
    }
    void play(ordered[0], day);
  }, [view, day, ordered, clip, play]);

  // The list shares the height of the player beside it.
  const playerRef = useRef<HTMLDivElement | null>(null);
  const [playerHeight, setPlayerHeight] = useState<number | null>(null);

  useEffect(() => {
    if (view !== 'history') {
      return;
    }
    const element = playerRef.current;
    if (!element) {
      return;
    }
    const measure = () =>
      setPlayerHeight(Math.round(element.getBoundingClientRect().height));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [view]);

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
        <ul className="nav nav-tabs mb-3">
          <li className="nav-item">
            <button
              type="button"
              className={`nav-link ${view === 'live' ? 'active' : ''}`}
              onClick={() => setView('live')}
            >
              <i className="bi bi-broadcast me-1" aria-hidden="true" />
              {tr('Live view')}
            </button>
          </li>
          <li className="nav-item">
            <button
              type="button"
              className={`nav-link ${view === 'history' ? 'active' : ''}`}
              onClick={() => setView('history')}
            >
              <i className="bi bi-clock-history me-1" aria-hidden="true" />
              {tr('History')}
            </button>
          </li>
        </ul>

        {view === 'live' ? (
          <div className="row g-3">
            <div className="col-12 col-lg-8">
              <div className="card">
                <div className="card-header d-flex align-items-center gap-2">
                  <h2 className="card-title mb-0">{tr('Live view')}</h2>
                  <span className={`badge text-bg-${stateClass} text-capitalize`}>
                    {tr(cameraState)}
                  </span>
                </div>
                <div className="card-body p-2 p-sm-3">
                  <div
                    className="position-relative overflow-hidden rounded bg-dark"
                    style={{ aspectRatio: '4 / 3' }}
                  >
                    {monitoringOff ? (
                      <div className="d-flex h-100 flex-column align-items-center justify-content-center text-secondary gap-2">
                        <i className="bi bi-camera-video-off fs-1" aria-hidden="true" />
                        <span>{tr('Monitoring is off')}</span>
                        <span className="small">
                          {tr('The camera is released and nothing is recorded.')}
                        </span>
                      </div>
                    ) : cameraState === 'running' && frame ? (
                      <img
                        src={frame}
                        alt={tr('Live view')}
                        className="w-100 h-100"
                        style={{ objectFit: 'contain' }}
                      />
                    ) : (
                      <div className="d-flex h-100 flex-column align-items-center justify-content-center text-secondary gap-2">
                        {cameraState === 'error' ? (
                          <i className="bi bi-exclamation-triangle fs-2" aria-hidden="true" />
                        ) : null}
                        <span>
                          {cameraState === 'error'
                            ? tr('The camera is not available.')
                            : tr('Waiting for the first frame…')}
                        </span>
                      </div>
                    )}
                    {cameraState === 'running' ? (
                      <span className="badge text-bg-dark position-absolute bottom-0 start-0 m-2">
                        <i className="bi bi-person-fill" aria-hidden="true" />{' '}
                        {status?.people ?? 0} · {tr(status?.activity ?? 'away')}
                      </span>
                    ) : null}
                    {cameraState === 'running' && frame && status?.last_frame_at ? (
                      // The frame's own capture time, not `new Date()`: a clock
                      // that keeps ticking over a frozen image is the bug this
                      // label exists to make impossible.
                      <span className="badge text-bg-dark position-absolute top-0 end-0 m-2 font-monospace">
                        <i className="bi bi-clock" aria-hidden="true" />{' '}
                        {status.last_frame_at.slice(11, 19)}
                      </span>
                    ) : null}
                  </div>
                  {liveError ? (
                    <p className="text-danger small mt-2 mb-0">{liveError}</p>
                  ) : null}
                  {statusError ? (
                    <p className="text-danger small mt-2 mb-0">{statusError}</p>
                  ) : null}
                </div>
              </div>
            </div>

            <div className="col-12 col-lg-4">
              <div className="card h-100">
                <div className="card-header">
                  <h2 className="card-title mb-0">{tr('Monitoring')}</h2>
                </div>
                <div className="card-body">
                  <p className="small text-secondary">
                    {monitoringOff
                      ? tr('The camera is released and nothing is recorded.')
                      : tr('Recording and detection are on.')}
                  </p>
                  <button
                    type="button"
                    className={`btn w-100 ${
                      monitoringOff ? 'btn-success' : 'btn-outline-danger'
                    }`}
                    onClick={() => void toggleMonitoring()}
                    disabled={monitorBusy || !status}
                  >
                    {monitorBusy ? (
                      <span
                        className="spinner-border spinner-border-sm me-1"
                        aria-hidden="true"
                      />
                    ) : (
                      <i
                        className={`bi ${
                          monitoringOff ? 'bi-camera-video' : 'bi-camera-video-off'
                        } me-1`}
                        aria-hidden="true"
                      />
                    )}
                    {tr(monitoringOff ? 'Turn on monitoring' : 'Turn off monitoring')}
                  </button>
                  {monitorError ? (
                    <p className="text-danger small mt-2 mb-0">{monitorError}</p>
                  ) : null}

                  <div className="form-check form-switch mt-3">
                    <input
                      className="form-check-input"
                      type="checkbox"
                      role="switch"
                      id="camera-audio"
                      checked={status?.record_audio ?? false}
                      onChange={(event) => void toggleAudio(event.target.checked)}
                      disabled={audioBusy || !status}
                    />
                    <label className="form-check-label" htmlFor="camera-audio">
                      {tr('Record audio')}
                    </label>
                  </div>
                  <p className="small text-secondary mb-0">
                    {audioBusy ? (
                      <span
                        className="spinner-border spinner-border-sm me-1"
                        aria-hidden="true"
                      />
                    ) : status?.record_audio === false ? (
                      <i className="bi bi-mic-mute me-1" aria-hidden="true" />
                    ) : (
                      <i className="bi bi-mic me-1" aria-hidden="true" />
                    )}
                    {status?.record_audio === false
                      ? tr('Audio is off')
                      : status?.audio === 'error'
                        ? tr('The microphone is not available.')
                        : status?.audio === 'recording'
                          ? tr('Recording audio')
                          : tr('Audio is recorded continuously while monitoring is on.')}
                  </p>
                  {audioError ? (
                    <p className="text-danger small mt-2 mb-0">{audioError}</p>
                  ) : null}

                  <hr />

                  <dl className="row small text-secondary mb-0">
                    <dt className="col-6 fw-normal">{tr('People')}</dt>
                    <dd className="col-6 mb-1">
                      {status?.people ?? 0} · {tr(status?.activity ?? 'away')}
                    </dd>
                    <dt className="col-6 fw-normal">{tr('Resolution')}</dt>
                    <dd className="col-6 mb-1">
                      {status?.resolution ?? '—'}
                      {status?.target_fps ? ` · ${status.target_fps} fps` : ''}
                    </dd>
                    <dt className="col-6 fw-normal">{tr('Detector')}</dt>
                    <dd className="col-6 mb-1">
                      {status?.detect === 'running' && status.detect_ms
                        ? `${tr('running')} · ${status.detect_ms} ms`
                        : tr(status?.detect ?? 'off')}
                    </dd>
                    <dt className="col-6 fw-normal">{tr('Disk free')}</dt>
                    <dd className="col-6 mb-1">
                      {formatBytes(status?.disk_free_bytes)}
                    </dd>
                    <dt className="col-6 fw-normal">{tr('Retention')}</dt>
                    <dd className="col-6 mb-1">
                      {status?.retention_days
                        ? tr('{{count}} days', { count: status.retention_days })
                        : '—'}
                    </dd>
                  </dl>
                </div>
              </div>
            </div>
          </div>
        ) : (
          <>
            <div className="d-flex flex-wrap align-items-center gap-2 mb-3">
              <select
                className="form-select form-select-sm w-auto"
                value={day}
                onChange={(event) => setDay(event.target.value)}
                aria-label={tr('Recording day')}
                disabled={days.status !== 'success' || days.data.days.length === 0}
              >
                {days.status === 'success' && days.data.days.length === 0 ? (
                  <option value="">{tr('No recordings yet')}</option>
                ) : null}
                {days.data?.days.map((entry) => (
                  <option key={entry.date} value={entry.date}>
                    {entry.date} · {entry.segments}
                  </option>
                ))}
              </select>
              {segments.status === 'success' ? (
                <span className="small text-secondary">
                  {tr('{{count}} clips', { count: segments.data.segments.length })}
                </span>
              ) : null}
            </div>

            {days.status === 'loading' ? <LoadingBlock /> : null}
            {days.status === 'error' ? (
              <ErrorBlock error={days.error} onRetry={days.reload} />
            ) : null}

            {days.status === 'success' && days.data.days.length === 0 ? (
              <EmptyState message="No recordings yet" />
            ) : null}

            {days.status === 'success' && days.data.days.length > 0 ? (
              <div className="row g-3">
                <div className="col-12 col-lg-8">
                  <div className="card" ref={playerRef}>
                    <div className="card-header d-flex align-items-center gap-2">
                      <h2 className="card-title mb-0">{tr('Playback')}</h2>
                      {clip ? (
                        <>
                          <span className="badge text-bg-light font-monospace">
                            {clip.start.slice(11, 16)}
                          </span>
                          <span className="badge text-bg-warning">
                            <i className="bi bi-person-fill" aria-hidden="true" />{' '}
                            {clip.people}
                          </span>
                        </>
                      ) : null}
                      {clip ? (
                        <a
                          className="ms-auto small"
                          href={clip.url}
                          download={clip.name.replace(/\.mkv$/, '.mp4')}
                        >
                          {tr('Download')}
                        </a>
                      ) : null}
                    </div>
                    <div className="card-body p-2">
                      <div
                        className="position-relative overflow-hidden rounded bg-black"
                        style={{ aspectRatio: '4 / 3' }}
                      >
                        {clip ? (
                          <video
                            src={clip.url}
                            className="w-100 h-100"
                            style={{ objectFit: 'contain' }}
                            controls
                            autoPlay
                            muted
                            playsInline
                          />
                        ) : (
                          <div className="d-flex h-100 align-items-center justify-content-center text-secondary">
                            {tr('Select a minute from the list')}
                          </div>
                        )}
                      </div>
                      {clipError ? (
                        <p className="text-danger small mt-2 mb-0">{clipError}</p>
                      ) : null}
                    </div>
                  </div>
                </div>

                <div className="col-12 col-lg-4">
                  <div
                    className="card d-flex flex-column"
                    style={{ height: playerHeight ? `${playerHeight}px` : 360 }}
                  >
                    <div className="card-header d-flex align-items-center gap-2">
                      <h2 className="card-title mb-0">{tr('Recordings')}</h2>
                      <span className="badge text-bg-secondary ms-auto">
                        {segments.status === 'success' ? ordered.length : '—'}
                      </span>
                    </div>
                    <div
                      className="card-body p-0 flex-grow-1"
                      style={{ minHeight: 0, overflowY: 'auto' }}
                    >
                      {segments.status === 'loading' ? <LoadingBlock /> : null}
                      {segments.status === 'error' ? (
                        <ErrorBlock error={segments.error} onRetry={segments.reload} />
                      ) : null}
                      {segments.status === 'success' && ordered.length === 0 ? (
                        <EmptyState message="No clips for this day" />
                      ) : null}
                      {segments.status === 'success' && ordered.length > 0 ? (
                        <ul className="list-group list-group-flush">
                          {ordered.map((segment) => {
                            const name = segment.file.split('/').pop() ?? '';
                            const active = clip?.name === name;
                            const people = segment.people ?? 0;
                            return (
                              <li className="list-group-item p-0" key={segment.file}>
                                <button
                                  type="button"
                                  className={`list-group-item list-group-item-action d-flex align-items-center gap-2 border-0 ${
                                    active ? 'active' : ''
                                  }`}
                                  onClick={() => void play(segment, day)}
                                >
                                  <span className="font-monospace">
                                    {segment.start.slice(11, 16)}
                                  </span>
                                  <span
                                    className={`badge ${
                                      people > 0
                                        ? active
                                          ? 'text-bg-warning text-dark'
                                          : 'text-bg-warning'
                                        : 'text-bg-light text-dark'
                                    }`}
                                  >
                                    <i
                                      className="bi bi-person-fill"
                                      aria-hidden="true"
                                    />{' '}
                                    {people}
                                  </span>
                                  {segment.static ? (
                                    <span className="badge text-bg-secondary">
                                      {tr('Static')}
                                    </span>
                                  ) : null}
                                  {segment.complete === false ? (
                                    <span className="badge text-bg-secondary">
                                      {tr('Partial')}
                                    </span>
                                  ) : null}
                                  <span
                                    className={`ms-auto small ${
                                      active ? 'text-white' : 'text-secondary'
                                    }`}
                                  >
                                    {formatBytes(segment.bytes)}
                                  </span>
                                  {clipBusy === name ? (
                                    <span
                                      className="spinner-border spinner-border-sm"
                                      aria-hidden="true"
                                    />
                                  ) : null}
                                </button>
                              </li>
                            );
                          })}
                        </ul>
                      ) : null}
                    </div>
                  </div>
                </div>
              </div>
            ) : null}

            <p className="small text-secondary mt-2 mb-0">
              {tr(
                'Changed minutes are kept as 640×480 clips for 30 days; quiet minutes keep one frame.',
              )}
            </p>
          </>
        )}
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
