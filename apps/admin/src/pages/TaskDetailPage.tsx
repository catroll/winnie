import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { ApiError, api } from '../api/client';
import type {
  ProjectActivityEntry,
  ProjectBoard,
  ProjectGroup,
  ProjectTaskDetail,
  ProjectTaskPriority,
  ProjectTaskStatus,
} from '../api/types';
import { ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { Markdown } from '../components/Markdown';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';
import { formatDateTime } from '../lib/format';
import { useApi } from '../lib/hooks';
import {
  PRIORITIES,
  TASK_STATUSES,
  describeActivity,
  groupName,
  priorityBadge,
  priorityLabel,
  statusBadge,
  statusLabel,
} from '../lib/projects';

interface DetailData {
  board: ProjectBoard;
  task: ProjectTaskDetail;
}

function messageOf(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  if (error instanceof Error) return error.message;
  return tr('The request failed.');
}

interface Patch {
  title?: string;
  notes?: string;
  status?: ProjectTaskStatus;
  priority?: ProjectTaskPriority;
  due_on?: string | null;
  group_id?: string | null;
  labels?: string[];
}

/**
 * One task: read it first, edit only on request.
 *
 * The list page shows what is needed to choose a task; this page is where a
 * task is read and changed. Opening it changes nothing, and the edit form is
 * mounted only after "Edit", so a stray click or keypress cannot overwrite a
 * description. The history below mixes changes and comments in one stream.
 */
export function TaskDetailPage() {
  const { projectId = '', taskId = '' } = useParams<{
    projectId: string;
    taskId: string;
  }>();
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState('');

  const data = useApi<DetailData>(async () => {
    const [board, task] = await Promise.all([
      api.project(projectId),
      api.projectTask(projectId, taskId),
    ]);
    return { board, task };
  }, [projectId, taskId]);

  if (data.status === 'loading') {
    return (
      <>
        <PageHeader title="Task" crumbs={[{ label: 'Projects', to: '/projects' }]} />
        <div className="app-content">
          <div className="container-fluid">
            <LoadingBlock />
          </div>
        </div>
      </>
    );
  }

  if (data.status === 'error') {
    return (
      <>
        <PageHeader title="Task" crumbs={[{ label: 'Projects', to: '/projects' }]} />
        <div className="app-content">
          <div className="container-fluid">
            <ErrorBlock error={data.error} onRetry={data.reload} />
          </div>
        </div>
      </>
    );
  }

  const { board, task } = data.data;
  const groups = board.groups;

  async function save(patch: Patch) {
    setBusy(true);
    setActionError('');
    try {
      await api.updateProjectTask(projectId, taskId, patch);
      setEditing(false);
      data.reload();
    } catch (error) {
      setActionError(messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (
      !window.confirm(
        tr('Move this task to the trash? It can be restored for 30 days.'),
      )
    ) {
      return;
    }
    setBusy(true);
    setActionError('');
    try {
      await api.deleteProjectTask(projectId, taskId);
      navigate(`/projects/${projectId}`);
    } catch (error) {
      setActionError(messageOf(error));
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Task"
        crumbs={[
          { label: 'Projects', to: '/projects' },
          { label: board.project.name, to: `/projects/${projectId}` },
          { label: task.key },
        ]}
      />
      <div className="app-content">
        <div className="container-fluid">
          <p className="mb-3">
            <Link to={`/projects/${projectId}`}>
              <i className="bi bi-arrow-left me-1" aria-hidden="true" />
              {tr('Back to project')}
            </Link>
          </p>

          {actionError ? (
            <div className="alert alert-danger" role="alert">
              {actionError}
            </div>
          ) : null}

          <div className="card mb-3">
            <div className="card-body">
              <div className="d-flex flex-wrap gap-2 align-items-start mb-2">
                <code className="text-secondary">{task.key}</code>
                <span className={`badge ${statusBadge(task.status)}`}>
                  {statusLabel(task.status)}
                </span>
                <span className={`badge ${priorityBadge(task.priority)}`}>
                  {priorityLabel(task.priority)}
                </span>
                <span className="ms-auto d-flex gap-2">
                  {editing ? null : (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={() => {
                        setActionError('');
                        setEditing(true);
                      }}
                    >
                      {tr('Edit')}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-danger"
                    disabled={busy}
                    onClick={() => void remove()}
                  >
                    {tr('Delete')}
                  </button>
                </span>
              </div>
              <h2 className="h4 mb-3">{task.title}</h2>

              {editing ? (
                <TaskEditor
                  task={task}
                  groups={groups}
                  busy={busy}
                  onCancel={() => setEditing(false)}
                  onSave={(patch) => void save(patch)}
                />
              ) : (
                <TaskFacts task={task} groups={groups} />
              )}
            </div>
          </div>

          <div className="card mb-3">
            <div className="card-header">{tr('Description')}</div>
            <div className="card-body">
              {task.notes ? (
                <Markdown source={task.notes} />
              ) : (
                <p className="text-secondary mb-0">{tr('No description yet.')}</p>
              )}
            </div>
          </div>

          <HistoryCard
            projectId={projectId}
            taskId={taskId}
            activity={task.activity}
            busy={busy}
            onReload={data.reload}
          />
        </div>
      </div>
    </>
  );
}

function TaskFacts({ task, groups }: { task: ProjectTaskDetail; groups: ProjectGroup[] }) {
  const group = groupName(groups, task.group_id);
  return (
    <dl className="row mb-0 small">
      <dt className="col-6 col-lg-2 text-secondary">{tr('Status')}</dt>
      <dd className="col-6 col-lg-4">{statusLabel(task.status)}</dd>
      <dt className="col-6 col-lg-2 text-secondary">{tr('Priority')}</dt>
      <dd className="col-6 col-lg-4">{priorityLabel(task.priority)}</dd>
      <dt className="col-6 col-lg-2 text-secondary">{tr('Due')}</dt>
      <dd className="col-6 col-lg-4">{task.due_on || '—'}</dd>
      <dt className="col-6 col-lg-2 text-secondary">{tr('Group')}</dt>
      <dd className="col-6 col-lg-4">{group || tr('No group')}</dd>
      <dt className="col-6 col-lg-2 text-secondary">{tr('Labels')}</dt>
      <dd className="col-6 col-lg-4">
        {task.labels.length
          ? task.labels.map((label) => (
              <span key={label.id} className="badge text-bg-secondary me-1">
                {label.name}
              </span>
            ))
          : '—'}
      </dd>
      <dt className="col-6 col-lg-2 text-secondary">{tr('Created')}</dt>
      <dd className="col-6 col-lg-4">{formatDateTime(task.created_at)}</dd>
      <dt className="col-6 col-lg-2 text-secondary">{tr('Updated')}</dt>
      <dd className="col-6 col-lg-4">{formatDateTime(task.updated_at)}</dd>
      {task.completed_at ? (
        <>
          <dt className="col-6 col-lg-2 text-secondary">{tr('Completed')}</dt>
          <dd className="col-6 col-lg-4">{formatDateTime(task.completed_at)}</dd>
        </>
      ) : null}
    </dl>
  );
}

function TaskEditor({
  task,
  groups,
  busy,
  onCancel,
  onSave,
}: {
  task: ProjectTaskDetail;
  groups: ProjectGroup[];
  busy: boolean;
  onCancel: () => void;
  onSave: (patch: Patch) => void;
}) {
  const [title, setTitle] = useState(task.title);
  const [notes, setNotes] = useState(task.notes);
  const [status, setStatus] = useState<ProjectTaskStatus>(task.status);
  const [priority, setPriority] = useState<ProjectTaskPriority>(task.priority);
  const [due, setDue] = useState(task.due_on);
  const [groupId, setGroupId] = useState(task.group_id ?? '');
  const [labels, setLabels] = useState(
    task.labels.map((label) => label.name).join(', '),
  );

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) return;
    onSave({
      title: trimmed,
      notes: notes.trim(),
      status,
      priority,
      due_on: due || null,
      group_id: groupId || null,
      labels: labels
        .split(',')
        .map((name) => name.trim())
        .filter(Boolean),
    });
  }

  return (
    <form onSubmit={submit}>
      <div className="row g-2">
        <div className="col-12">
          <label className="form-label" htmlFor="task-edit-title">
            {tr('Task title')}
          </label>
          <input
            id="task-edit-title"
            className="form-control"
            value={title}
            maxLength={200}
            onChange={(event) => setTitle(event.target.value)}
          />
        </div>
        <div className="col-6 col-lg-3">
          <label className="form-label" htmlFor="task-edit-status">
            {tr('Status')}
          </label>
          <select
            id="task-edit-status"
            className="form-select"
            value={status}
            onChange={(event) => setStatus(event.target.value as ProjectTaskStatus)}
          >
            {TASK_STATUSES.map((value) => (
              <option key={value} value={value}>
                {statusLabel(value)}
              </option>
            ))}
          </select>
        </div>
        <div className="col-6 col-lg-3">
          <label className="form-label" htmlFor="task-edit-priority">
            {tr('Priority')}
          </label>
          <select
            id="task-edit-priority"
            className="form-select"
            value={priority}
            onChange={(event) => setPriority(event.target.value as ProjectTaskPriority)}
          >
            {PRIORITIES.map((value) => (
              <option key={value} value={value}>
                {priorityLabel(value)}
              </option>
            ))}
          </select>
        </div>
        <div className="col-6 col-lg-3">
          <label className="form-label" htmlFor="task-edit-due">
            {tr('Due')}
          </label>
          <input
            id="task-edit-due"
            className="form-control"
            type="date"
            value={due}
            onChange={(event) => setDue(event.target.value)}
          />
        </div>
        <div className="col-6 col-lg-3">
          <label className="form-label" htmlFor="task-edit-group">
            {tr('Group')}
          </label>
          <select
            id="task-edit-group"
            className="form-select"
            value={groupId}
            onChange={(event) => setGroupId(event.target.value)}
          >
            <option value="">{tr('Ungrouped')}</option>
            {groups.map((group) => (
              <option key={group.id} value={group.id}>
                {group.name}
              </option>
            ))}
          </select>
        </div>
        <div className="col-12">
          <label className="form-label" htmlFor="task-edit-labels">
            {tr('Labels')}
          </label>
          <input
            id="task-edit-labels"
            className="form-control"
            value={labels}
            placeholder={tr('Comma separated')}
            maxLength={400}
            onChange={(event) => setLabels(event.target.value)}
          />
        </div>
        <div className="col-12">
          <label className="form-label" htmlFor="task-edit-notes">
            {tr('Description')}
          </label>
          <textarea
            id="task-edit-notes"
            className="form-control"
            rows={8}
            value={notes}
            maxLength={8000}
            onChange={(event) => setNotes(event.target.value)}
          />
        </div>
      </div>
      <div className="d-flex gap-2 mt-3">
        <button className="btn btn-primary" type="submit" disabled={busy || !title.trim()}>
          {tr('Save')}
        </button>
        <button
          type="button"
          className="btn btn-outline-secondary"
          disabled={busy}
          onClick={onCancel}
        >
          {tr('Cancel')}
        </button>
      </div>
    </form>
  );
}

function HistoryCard({
  projectId,
  taskId,
  activity,
  busy,
  onReload,
}: {
  projectId: string;
  taskId: string;
  activity: ProjectActivityEntry[];
  busy: boolean;
  onReload: () => void;
}) {
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = draft.trim();
    if (!body) return;
    setSending(true);
    setError('');
    try {
      await api.addProjectTaskComment(projectId, taskId, body);
      setDraft('');
      onReload();
    } catch (problem) {
      setError(messageOf(problem));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="card mb-3">
      <div className="card-header d-flex align-items-center">
        <strong className="me-auto">{tr('History')}</strong>
        <span className="badge text-bg-secondary">
          {tr('{{count}} entries', { count: activity.length })}
        </span>
      </div>
      <div className="card-body">
        {activity.length === 0 ? (
          <p className="small text-secondary">{tr('No history yet.')}</p>
        ) : (
          <ul className="list-unstyled mb-3">
            {activity.map((entry) => (
              <li key={entry.id} className="d-flex gap-2 mb-2">
                <span className="text-secondary small text-nowrap">
                  {formatDateTime(entry.created_at)}
                </span>
                {entry.kind === 'comment' ? (
                  // Rendered through the shared component, which never inserts
                  // HTML: a comment cannot script the page.
                  <div className="small">
                    <Markdown source={entry.body} breaks />
                  </div>
                ) : (
                  <span className="small text-secondary">{describeActivity(entry)}</span>
                )}
              </li>
            ))}
          </ul>
        )}

        {error ? (
          <div className="alert alert-danger py-1 px-2 small" role="alert">
            {error}
          </div>
        ) : null}

        <form onSubmit={(event) => void add(event)}>
          <label className="form-label" htmlFor="task-comment">
            {tr('Comment')}
          </label>
          <textarea
            id="task-comment"
            className="form-control"
            rows={3}
            value={draft}
            placeholder={tr('Add a comment')}
            maxLength={8000}
            onChange={(event) => setDraft(event.target.value)}
          />
          <button
            className="btn btn-primary mt-2"
            type="submit"
            disabled={busy || sending || !draft.trim()}
          >
            {tr('Add')}
          </button>
        </form>
      </div>
    </div>
  );
}
