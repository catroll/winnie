import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link } from 'react-router-dom';

import { api } from '../api/client';
import type { ProjectList, ProjectTask } from '../api/types';
import { EmptyState, ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';
import { useApi } from '../lib/hooks';
import { PRIORITIES, priorityLabel, statusLabel } from '../lib/projects';

const STATE = ['open', 'done', 'all'] as const;

/**
 * Every task from every project in one list.
 *
 * The board page answers "what is in this project"; this answers "what is
 * open anywhere", which is the question a morning check starts with. Filters
 * are applied by the API, so the count above the list is the real total rather
 * than the number of rows rendered.
 */
export function AllTasksPage() {
  const [projectId, setProjectId] = useState('');
  const [state, setState] = useState<(typeof STATE)[number]>('open');
  const [priority, setPriority] = useState('');
  const [label, setLabel] = useState('');
  const [search, setSearch] = useState('');
  // Applied only on submit, so typing does not re-query on every keystroke.
  const [applied, setApplied] = useState({ search: '', label: '' });

  const projects = useApi<ProjectList>(() => api.projects({ include_archived: true }), []);
  const tasks = useApi(
    () =>
      api.allProjectTasks({
        project: projectId || undefined,
        status: state,
        priority: priority || undefined,
        label: applied.label ? [applied.label] : undefined,
        search: applied.search || undefined,
        limit: 500,
      }),
    [projectId, state, priority, applied],
  );

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setApplied({ search: search.trim(), label: label.trim() });
  }

  const rows: ProjectTask[] = tasks.status === 'success' ? tasks.data.tasks : [];
  const total = tasks.status === 'success' ? tasks.data.total : 0;

  return (
    <>
      <PageHeader title={tr('All tasks')} />
      <div className="app-content">
        <div className="container-fluid">
          <p className="text-secondary">
            {tr('Every task from every project, filtered by the server.')}
          </p>

          <form className="card mb-3" onSubmit={apply}>
            <div className="card-body">
              <div className="row g-2">
                <div className="col-12 col-lg-3">
                  <label className="form-label" htmlFor="all-tasks-project">
                    {tr('Project')}
                  </label>
                  <select
                    id="all-tasks-project"
                    className="form-select"
                    value={projectId}
                    onChange={(event) => setProjectId(event.target.value)}
                  >
                    <option value="">{tr('All projects')}</option>
                    {projects.status === 'success'
                      ? projects.data.projects.map((project) => (
                          <option key={project.id} value={project.id}>
                            {project.identifier
                              ? `${project.identifier} · ${project.name}`
                              : project.name}
                          </option>
                        ))
                      : null}
                  </select>
                </div>
                <div className="col-6 col-lg-2">
                  <label className="form-label" htmlFor="all-tasks-state">
                    {tr('State')}
                  </label>
                  <select
                    id="all-tasks-state"
                    className="form-select"
                    value={state}
                    onChange={(event) =>
                      setState(event.target.value as (typeof STATE)[number])
                    }
                  >
                    <option value="open">{tr('Open')}</option>
                    <option value="done">{tr('Done')}</option>
                    <option value="all">{tr('All')}</option>
                  </select>
                </div>
                <div className="col-6 col-lg-2">
                  <label className="form-label" htmlFor="all-tasks-priority">
                    {tr('Priority')}
                  </label>
                  <select
                    id="all-tasks-priority"
                    className="form-select"
                    value={priority}
                    onChange={(event) => setPriority(event.target.value)}
                  >
                    <option value="">{tr('Any')}</option>
                    {PRIORITIES.map((value) => (
                      <option key={value} value={value}>
                        {value === 'none' ? tr('None') : value}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="col-6 col-lg-2">
                  <label className="form-label" htmlFor="all-tasks-label">
                    {tr('Label')}
                  </label>
                  <input
                    id="all-tasks-label"
                    className="form-control"
                    value={label}
                    placeholder={tr('user')}
                    onChange={(event) => setLabel(event.target.value)}
                  />
                </div>
                <div className="col-6 col-lg-3">
                  <label className="form-label" htmlFor="all-tasks-search">
                    {tr('Search')}
                  </label>
                  <input
                    id="all-tasks-search"
                    className="form-control"
                    value={search}
                    placeholder={tr('Title or description text')}
                    onChange={(event) => setSearch(event.target.value)}
                  />
                </div>
              </div>
              <button className="btn btn-primary mt-3" type="submit">
                {tr('Apply')}
              </button>
            </div>
          </form>

          {tasks.status === 'loading' ? <LoadingBlock /> : null}
          {tasks.status === 'error' ? (
            <ErrorBlock error={tasks.error} onRetry={tasks.reload} />
          ) : null}
          {tasks.status === 'success' && rows.length === 0 ? (
            <div className="card">
              <EmptyState message="No task matches these filters." />
            </div>
          ) : null}
          {tasks.status === 'success' && rows.length > 0 ? (
            <>
              <p className="small text-secondary">
                {tr('{{count}} matching tasks', { count: total })}
              </p>
              <div className="table-responsive">
                <table className="table table-sm align-middle">
                  <thead>
                    <tr>
                      <th scope="col">{tr('Key')}</th>
                      <th scope="col">{tr('Project')}</th>
                      <th scope="col">{tr('Task')}</th>
                      <th scope="col">{tr('Status')}</th>
                      <th scope="col">{tr('Priority')}</th>
                      <th scope="col">{tr('Due')}</th>
                      <th scope="col">{tr('Labels')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((task) => (
                      <tr key={task.id}>
                        <td>
                          <code className="small">{task.key}</code>
                        </td>
                        <td>
                          <Link to={`/projects/${task.project_id}`}>
                            {task.project_identifier || task.project_name}
                          </Link>
                        </td>
                        <td>
                          <Link
                            to={`/projects/${task.project_id}/tasks/${task.id}`}
                          >
                            {task.title}
                          </Link>
                          {task.comment_count ? (
                            <span className="text-secondary small">
                              {' '}
                              ({task.comment_count})
                            </span>
                          ) : null}
                        </td>
                        <td className="small">{statusLabel(task.status)}</td>
                        <td className="small">
                          {task.priority === 'none' ? '-' : priorityLabel(task.priority)}
                        </td>
                        <td className="small">{task.due_on || '-'}</td>
                        <td>
                          {task.labels.map((item) => (
                            <span key={item.id} className="badge text-bg-secondary me-1">
                              {item.name}
                            </span>
                          ))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
        </div>
      </div>
    </>
  );
}
