import { useState, type FormEvent } from 'react';

import { api } from '../api/client';
import type { AdminSession, AdminSessionList } from '../api/types';
import { EmptyState, ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';
import { formatDateTime } from '../lib/format';
import { useApi } from '../lib/hooks';

const PAGE_SIZE = 25;

/**
 * Every account that still holds a working session, one row per device.
 *
 * The token itself is never sent to the browser; the row answers "who is
 * signed in, from where, and when did they last use it". Expired sessions are
 * hidden by default because the question is usually about the present.
 */
export function SessionsPage() {
  const [queryDraft, setQueryDraft] = useState('');
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState<'active' | 'all'>('active');
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);

  const result = useApi<AdminSessionList>(
    () =>
      api.adminSessions({
        q: query || undefined,
        includeExpired: status === 'all',
        limit: PAGE_SIZE,
        offset,
      }),
    [query, status, offset, revision],
  );

  const applySearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setOffset(0);
    setQuery(queryDraft.trim());
  };

  const data = result.data;

  return (
    <>
      <PageHeader title="Sessions" />
      <div className="app-content">
        <div className="container-fluid">
          <div className="card mb-4">
            <div className="card-header">
              <h3 className="card-title mb-0">{tr('Signed-in sessions')}</h3>
              <div className="card-tools">
                <button
                  type="button"
                  className="btn btn-outline-secondary btn-sm"
                  onClick={() => setRevision((value) => value + 1)}
                >
                  <i className="bi bi-arrow-clockwise me-1" aria-hidden="true" />
                  {tr('Refresh')}
                </button>
              </div>
            </div>
            <div className="card-body">
              <p className="text-secondary small mb-3">
                {tr(
                  'One row per signed-in device. Expired sessions are hidden unless you ask for them.',
                )}
              </p>
              <form className="row g-2 align-items-end mb-3" onSubmit={applySearch}>
                <div className="col-sm-6 col-lg-4">
                  <label className="form-label small" htmlFor="session-search">
                    {tr('Search accounts')}
                  </label>
                  <input
                    id="session-search"
                    className="form-control form-control-sm"
                    value={queryDraft}
                    onChange={(event) => setQueryDraft(event.target.value)}
                    placeholder={tr('Username or display name')}
                  />
                </div>
                <div className="col-sm-3 col-lg-2">
                  <label className="form-label small" htmlFor="session-status">
                    {tr('Status')}
                  </label>
                  <select
                    id="session-status"
                    className="form-select form-select-sm"
                    value={status}
                    onChange={(event) => {
                      setStatus(event.target.value as 'active' | 'all');
                      setOffset(0);
                    }}
                  >
                    <option value="active">{tr('Online only')}</option>
                    <option value="all">{tr('All sessions')}</option>
                  </select>
                </div>
                <div className="col-sm-3 col-lg-2 d-flex gap-2">
                  <button type="submit" className="btn btn-outline-secondary btn-sm">
                    <i className="bi bi-search me-1" aria-hidden="true" />
                    {tr('Search')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary btn-sm"
                    onClick={() => {
                      setQueryDraft('');
                      setQuery('');
                      setStatus('active');
                      setOffset(0);
                    }}
                  >
                    {tr('Reset')}
                  </button>
                </div>
              </form>

              {result.status === 'loading' ? (
                <LoadingBlock label={tr('Loading sessions…')} />
              ) : result.status === 'error' ? (
                <ErrorBlock error={result.error} onRetry={result.reload} />
              ) : data && data.items.length === 0 ? (
                <EmptyState message={tr('No sessions match these filters.')} />
              ) : (
                <>
                  <div className="table-responsive">
                    <table className="table table-striped table-hover align-middle mb-0">
                      <thead>
                        <tr>
                          <th scope="col">{tr('Account')}</th>
                          <th scope="col">{tr('Device')}</th>
                          <th scope="col">{tr('IP address')}</th>
                          <th scope="col">{tr('Signed in at')}</th>
                          <th scope="col">{tr('Last active')}</th>
                          <th scope="col">{tr('Expires')}</th>
                          <th scope="col">{tr('Status')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data?.items.map((item: AdminSession) => (
                          <tr key={item.id}>
                            <td>
                              <div className="fw-semibold font-monospace">
                                {item.username}
                              </div>
                              {item.display_name ? (
                                <div className="small text-secondary">
                                  {item.display_name}
                                </div>
                              ) : null}
                            </td>
                            <td title={item.user_agent ?? undefined}>
                              {item.device}
                            </td>
                            <td className="font-monospace small">
                              {item.ip || '—'}
                            </td>
                            <td className="text-nowrap text-secondary">
                              {formatDateTime(item.created_at)}
                            </td>
                            <td className="text-nowrap text-secondary">
                              {formatDateTime(item.last_used_at)}
                            </td>
                            <td className="text-nowrap text-secondary">
                              {formatDateTime(item.expires_at)}
                            </td>
                            <td>
                              <span
                                className={`badge ${
                                  item.is_expired
                                    ? 'text-bg-secondary'
                                    : 'text-bg-success'
                                }`}
                              >
                                {item.is_expired ? tr('Expired') : tr('Online')}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mt-3">
                    <span className="small text-secondary">
                      {tr('Showing {{from}}–{{to}} of {{total}}', {
                        from: data && data.total > 0 ? offset + 1 : 0,
                        to: data ? Math.min(offset + PAGE_SIZE, data.total) : 0,
                        total: data?.total ?? 0,
                      })}
                    </span>
                    <div className="btn-group">
                      <button
                        type="button"
                        className="btn btn-outline-secondary btn-sm"
                        disabled={offset === 0}
                        onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                      >
                        {tr('Previous')}
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline-secondary btn-sm"
                        disabled={!data || offset + PAGE_SIZE >= data.total}
                        onClick={() => setOffset(offset + PAGE_SIZE)}
                      >
                        {tr('Next')}
                      </button>
                    </div>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
