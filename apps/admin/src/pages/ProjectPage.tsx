import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { ApiError, api } from '../api/client';
import type {
  ProjectBoard,
  ProjectComment,
  ProjectGroup,
  ProjectGroupStatus,
  ProjectKind,
  ProjectStatus,
  ProjectTask,
  ProjectTaskPriority,
  ProjectTaskStatus,
  ProjectTrash,
} from '../api/types';
import { ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { Markdown } from '../components/Markdown';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';

const PROJECT_STATUS: Record<ProjectStatus, string> = {
  active: 'Ongoing',
  paused: 'Paused',
  done: 'Done',
  archived: 'Archived',
};

const TASK_STATUS: Record<ProjectTaskStatus, string> = {
  todo: 'To do',
  doing: 'Doing',
  done: 'Done',
  dropped: 'Dropped',
};

// P0 is the most urgent. "None" is a task nobody ranked, not the least
// urgent one, so it is listed last and labelled rather than shown as blank.
const PRIORITY: Record<ProjectTaskPriority, string> = {
  P0: 'P0',
  P1: 'P1',
  P2: 'P2',
  P3: 'P3',
  none: 'None',
};

const PRIORITY_KEYS = Object.keys(PRIORITY) as ProjectTaskPriority[];

function messageOf(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  if (error instanceof Error) return error.message;
  return tr('The request failed.');
}

function moved(ids: string[], id: string, delta: number): string[] | null {
  const index = ids.indexOf(id);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= ids.length) return null;
  const next = ids.slice();
  const [item] = next.splice(index, 1);
  next.splice(target, 0, item);
  return next;
}

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const navigate = useNavigate();
  const [board, setBoard] = useState<ProjectBoard | null>(null);
  const [loadError, setLoadError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<'list' | 'board'>('list');

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setBoard(null);
    setLoadError(null);
    api.project(projectId).then(
      (data) => {
        if (!alive) return;
        setBoard(data);
        setLoading(false);
      },
      (error: unknown) => {
        if (!alive) return;
        setLoadError(error instanceof Error ? error : new Error(String(error)));
        setLoading(false);
      },
    );
    return () => {
      alive = false;
    };
  }, [projectId]);

  async function run(work: () => Promise<ProjectBoard | void>) {
    setBusy(true);
    setActionError('');
    try {
      const next = await work();
      if (next) setBoard(next);
    } catch (error) {
      setActionError(messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  async function saveProject(patch: {
    name?: string;
    summary?: string;
    kind?: ProjectKind;
    status?: ProjectStatus;
    identifier?: string | null;
  }) {
    if (!board) return;
    setBusy(true);
    setActionError('');
    try {
      const project = await api.updateProject(projectId, patch);
      setBoard({ ...board, project });
    } catch (error) {
      setActionError(messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  async function removeProject() {
    if (!board) return;
    if (!window.confirm(tr('Delete this project? Its groups and tasks are removed.'))) return;
    setBusy(true);
    try {
      await api.deleteProject(projectId);
      navigate('/projects');
    } catch (error) {
      setActionError(messageOf(error));
      setBusy(false);
    }
  }

  if (loading) {
    return (
      <>
        <PageHeader title="Project" crumbs={[{ label: 'Projects', to: '/projects' }]} />
        <div className="app-content">
          <div className="container-fluid">
            <LoadingBlock />
          </div>
        </div>
      </>
    );
  }

  if (loadError || !board) {
    return (
      <>
        <PageHeader title="Project" crumbs={[{ label: 'Projects', to: '/projects' }]} />
        <div className="app-content">
          <div className="container-fluid">
            <ErrorBlock
              error={loadError ?? new Error(tr('The project was not found.'))}
              onRetry={() => window.location.reload()}
            />
          </div>
        </div>
      </>
    );
  }

  const project = board.project;
  const software = project.kind === 'software';
  const allTasks = [
    ...board.groups.flatMap((group) => group.tasks),
    ...board.backlog,
  ];

  return (
    <>
      <PageHeader title="Project" crumbs={[{ label: 'Projects', to: '/projects' }]} />
      <div className="app-content">
        <div className="container-fluid">
          <p className="mb-3">
            <Link to="/projects">{tr('Projects')}</Link>
          </p>
          {actionError ? (
            <div className="alert alert-danger" role="alert">
              {actionError}
            </div>
          ) : null}

          <ProjectHeader
            board={board}
            busy={busy}
            onSave={(patch) => void saveProject(patch)}
            onDelete={() => void removeProject()}
          />

          <div className="d-flex flex-wrap gap-2 align-items-center mb-3">
            <div className="btn-group" role="group" aria-label={tr('View')}>
              <button
                type="button"
                className={`btn btn-sm ${view === 'list' ? 'btn-primary' : 'btn-outline-secondary'}`}
                aria-pressed={view === 'list'}
                onClick={() => setView('list')}
              >
                {tr('List')}
              </button>
              <button
                type="button"
                className={`btn btn-sm ${view === 'board' ? 'btn-primary' : 'btn-outline-secondary'}`}
                aria-pressed={view === 'board'}
                onClick={() => setView('board')}
              >
                {tr('Board')}
              </button>
            </div>
            <span className="small text-secondary">
              {tr('{{count}} tasks', { count: allTasks.length })}
            </span>
          </div>

          {view === 'board' ? (
            <StatusBoard
              tasks={allTasks}
              groups={board.groups}
              busy={busy}
              projectId={projectId}
              onRun={run}
            />
          ) : (
            <>
              <TaskBucket
                title={tr('Backlog')}
                hint={tr('Tasks not placed in a group yet.')}
                tasks={board.backlog}
                groups={board.groups}
                groupId={null}
                busy={busy}
                onRun={run}
                projectId={projectId}
              />

              <GroupSection
                software={software}
                board={board}
                busy={busy}
                projectId={projectId}
                onRun={run}
              />
            </>
          )}

          <TrashSection projectId={projectId} count={board.trash_count} onRun={run} />
        </div>
      </div>
    </>
  );
}

function ProjectHeader({
  board,
  busy,
  onSave,
  onDelete,
}: {
  board: ProjectBoard;
  busy: boolean;
  onSave: (patch: {
    name?: string;
    summary?: string;
    kind?: ProjectKind;
    status?: ProjectStatus;
    identifier?: string | null;
  }) => void;
  onDelete: () => void;
}) {
  const project = board.project;
  const [name, setName] = useState(project.name);
  const [summary, setSummary] = useState(project.summary);
  const [identifier, setIdentifier] = useState(project.identifier);

  useEffect(() => {
    setName(project.name);
    setSummary(project.summary);
    setIdentifier(project.identifier);
  }, [project.name, project.summary, project.identifier]);

  return (
    <div className="card mb-3">
      <div className="card-body">
        <div className="row g-2">
          <div className="col-12 col-lg-5">
            <label className="form-label" htmlFor="project-edit-name">
              {tr('Name')}
            </label>
            <input
              id="project-edit-name"
              className="form-control"
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={120}
            />
          </div>
          <div className="col-6 col-lg-2">
            <label className="form-label" htmlFor="project-edit-identifier">
              {tr('Key prefix')}
            </label>
            <input
              id="project-edit-identifier"
              className="form-control text-uppercase"
              value={identifier}
              placeholder="H"
              maxLength={8}
              onChange={(event) => setIdentifier(event.target.value.toUpperCase())}
            />
          </div>
          <div className="col-6 col-lg-2">
            <label className="form-label" htmlFor="project-edit-kind">
              {tr('Kind')}
            </label>
            <select
              id="project-edit-kind"
              className="form-select"
              value={project.kind}
              disabled={busy}
              onChange={(event) => onSave({ kind: event.target.value as ProjectKind })}
            >
              <option value="general">{tr('General')}</option>
              <option value="software">{tr('Software')}</option>
            </select>
          </div>
          <div className="col-6 col-lg-3">
            <label className="form-label" htmlFor="project-edit-status">
              {tr('Status')}
            </label>
            <select
              id="project-edit-status"
              className="form-select"
              value={project.status}
              disabled={busy}
              onChange={(event) => onSave({ status: event.target.value as ProjectStatus })}
            >
              {(Object.keys(PROJECT_STATUS) as ProjectStatus[]).map((status) => (
                <option key={status} value={status}>
                  {tr(PROJECT_STATUS[status])}
                </option>
              ))}
            </select>
          </div>
          <div className="col-12">
            <label className="form-label" htmlFor="project-edit-summary">
              {tr('Summary')}
            </label>
            <textarea
              id="project-edit-summary"
              className="form-control"
              rows={2}
              value={summary}
              onChange={(event) => setSummary(event.target.value)}
              maxLength={2000}
            />
          </div>
        </div>
        <div className="d-flex flex-wrap gap-2 mt-3">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !name.trim()}
            onClick={() =>
              onSave({
                name: name.trim(),
                summary: summary.trim(),
                identifier: identifier.trim() || null,
              })
            }
          >
            {tr('Save')}
          </button>
          <button type="button" className="btn btn-outline-danger" disabled={busy} onClick={onDelete}>
            {tr('Delete')}
          </button>
        </div>
      </div>
    </div>
  );
}

function GroupSection({
  software,
  board,
  busy,
  projectId,
  onRun,
}: {
  software: boolean;
  board: ProjectBoard;
  busy: boolean;
  projectId: string;
  onRun: (work: () => Promise<ProjectBoard | void>) => Promise<void>;
}) {
  const [name, setName] = useState('');
  const [goal, setGoal] = useState('');
  const [target, setTarget] = useState('');
  const heading = software ? tr('Versions') : tr('Groups');
  const ids = board.groups.map((group) => group.id);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    await onRun(async () => {
      const next = await api.createProjectGroup(projectId, {
        name: trimmed,
        goal: goal.trim(),
        target_on: target || null,
      });
      setName('');
      setGoal('');
      setTarget('');
      return next;
    });
  }

  return (
    <section className="mt-4">
      <h2 className="h4">{heading}</h2>
      <form className="card mb-3" onSubmit={(event) => void add(event)}>
        <div className="card-body">
          <div className="row g-2">
            <div className="col-12 col-lg-4">
              <label className="form-label" htmlFor="group-name">
                {tr('Name')}
              </label>
              <input
                id="group-name"
                className="form-control"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder={software ? tr('Version name, such as 0.4') : tr('Group name')}
                maxLength={80}
              />
            </div>
            <div className="col-12 col-lg-5">
              <label className="form-label" htmlFor="group-goal">
                {tr('Goal')}
              </label>
              <input
                id="group-goal"
                className="form-control"
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                placeholder={
                  software ? tr('What this version ships') : tr('What this group is for')
                }
                maxLength={500}
              />
            </div>
            <div className="col-12 col-lg-3">
              <label className="form-label" htmlFor="group-target">
                {tr('Target date')}
              </label>
              <input
                id="group-target"
                className="form-control"
                type="date"
                value={target}
                onChange={(event) => setTarget(event.target.value)}
              />
            </div>
          </div>
          <button className="btn btn-primary mt-3" type="submit" disabled={busy || !name.trim()}>
            {software ? tr('Add version') : tr('Add group')}
          </button>
        </div>
      </form>

      {board.groups.length === 0 ? (
        <p className="text-secondary">{tr('No groups yet. Tasks can stay in the backlog.')}</p>
      ) : null}

      {board.groups.map((group, index) => (
        <GroupCard
          key={group.id}
          group={group}
          software={software}
          busy={busy}
          projectId={projectId}
          groups={board.groups}
          first={index === 0}
          last={index === board.groups.length - 1}
          onRun={onRun}
          onMove={(delta) => {
            const next = moved(ids, group.id, delta);
            if (!next) return;
            void onRun(() => api.reorderProjectGroups(projectId, next));
          }}
        />
      ))}
    </section>
  );
}

function GroupCard({
  group,
  software,
  busy,
  projectId,
  groups,
  first,
  last,
  onRun,
  onMove,
}: {
  group: ProjectGroup;
  software: boolean;
  busy: boolean;
  projectId: string;
  groups: ProjectGroup[];
  first: boolean;
  last: boolean;
  onRun: (work: () => Promise<ProjectBoard | void>) => Promise<void>;
  onMove: (delta: number) => void;
}) {
  const shippedLabel = software ? tr('Released') : tr('Finished');
  const statusLabel: Record<ProjectGroupStatus, string> = {
    open: tr('Ongoing'),
    shipped: shippedLabel,
    dropped: tr('Dropped'),
  };

  return (
    <div className="card mb-3">
      <div className="card-header d-flex flex-wrap gap-2 align-items-center">
        <strong className="me-auto">{group.name}</strong>
        <button
          type="button"
          className="btn btn-sm btn-outline-secondary"
          disabled={busy || first}
          onClick={() => onMove(-1)}
          aria-label={tr('Move up')}
        >
          <i className="bi bi-arrow-up" aria-hidden="true" />
        </button>
        <button
          type="button"
          className="btn btn-sm btn-outline-secondary"
          disabled={busy || last}
          onClick={() => onMove(1)}
          aria-label={tr('Move down')}
        >
          <i className="bi bi-arrow-down" aria-hidden="true" />
        </button>
        <select
          className="form-select form-select-sm w-auto"
          aria-label={tr('Status')}
          value={group.status}
          disabled={busy}
          onChange={(event) =>
            void onRun(() =>
              api.updateProjectGroup(projectId, group.id, {
                status: event.target.value,
              }),
            )
          }
        >
          {(Object.keys(statusLabel) as ProjectGroupStatus[]).map((status) => (
            <option key={status} value={status}>
              {statusLabel[status]}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="btn btn-sm btn-outline-danger"
          disabled={busy}
          onClick={() => {
            const question = tr('Delete this group? Its tasks return to the backlog.');
            if (!window.confirm(question)) return;
            void onRun(() => api.deleteProjectGroup(projectId, group.id));
          }}
        >
          {tr('Delete')}
        </button>
      </div>
      <div className="card-body">
        {group.goal ? <p className="mb-2">{group.goal}</p> : null}
        {group.target_on ? (
          <p className="small text-secondary">
            {tr('Target date')}: {group.target_on}
          </p>
        ) : null}
        <TaskBucket
          title=""
          hint=""
          tasks={group.tasks}
          groups={groups}
          groupId={group.id}
          busy={busy}
          projectId={projectId}
          onRun={onRun}
        />
      </div>
    </div>
  );
}

function TaskBucket({
  title,
  hint,
  tasks,
  groups,
  groupId,
  busy,
  projectId,
  onRun,
}: {
  title: string;
  hint: string;
  tasks: ProjectTask[];
  groups: ProjectGroup[];
  groupId: string | null;
  busy: boolean;
  projectId: string;
  onRun: (work: () => Promise<ProjectBoard | void>) => Promise<void>;
}) {
  const [draft, setDraft] = useState('');
  const ids = tasks.map((task) => task.id);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const titleText = draft.trim();
    if (!titleText) return;
    await onRun(async () => {
      const next = await api.createProjectTask(projectId, {
        title: titleText,
        group_id: groupId,
      });
      setDraft('');
      return next;
    });
  }

  return (
    <section className={title ? 'card mb-3' : ''}>
      <div className={title ? 'card-body' : ''}>
        {title ? <h2 className="h5">{title}</h2> : null}
        {hint ? <p className="text-secondary small">{hint}</p> : null}
        {tasks.length === 0 ? <p className="text-secondary small mb-2">{tr('Nothing here yet.')}</p> : null}
        <ul className="list-unstyled mb-3">
          {tasks.map((task, index) => (
            <TaskRow
              key={task.id}
              task={task}
              groups={groups}
              busy={busy}
              projectId={projectId}
              first={index === 0}
              last={index === tasks.length - 1}
              onRun={onRun}
              onMove={(delta) => {
                const next = moved(ids, task.id, delta);
                if (!next) return;
                void onRun(() => api.reorderProjectTasks(projectId, groupId, next));
              }}
            />
          ))}
        </ul>
        <form className="d-flex gap-2" onSubmit={(event) => void add(event)}>
          <label className="visually-hidden" htmlFor={`add-task-${groupId ?? 'backlog'}`}>
            {tr('Task title')}
          </label>
          <input
            id={`add-task-${groupId ?? 'backlog'}`}
            className="form-control"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder={tr('Task title')}
            maxLength={200}
          />
          <button className="btn btn-outline-primary" type="submit" disabled={busy || !draft.trim()}>
            {tr('Add')}
          </button>
        </form>
      </div>
    </section>
  );
}

function TaskRow({
  task,
  groups,
  busy,
  projectId,
  first,
  last,
  onRun,
  onMove,
}: {
  task: ProjectTask;
  groups: ProjectGroup[];
  busy: boolean;
  projectId: string;
  first: boolean;
  last: boolean;
  onRun: (work: () => Promise<ProjectBoard | void>) => Promise<void>;
  onMove: (delta: number) => void;
}) {
  const [notes, setNotes] = useState(task.notes);
  const [open, setOpen] = useState(false);
  const [labels, setLabels] = useState(task.labels.map((label) => label.name).join(', '));
  const [editingLabels, setEditingLabels] = useState(false);
  const [commentsOpen, setCommentsOpen] = useState(false);

  useEffect(() => {
    setNotes(task.notes);
  }, [task.notes]);

  useEffect(() => {
    setLabels(task.labels.map((label) => label.name).join(', '));
  }, [task.labels]);

  const labelNames = labels
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean);

  return (
    <li className="border rounded p-2 mb-2">
      <div className="row g-2 align-items-center">
        <div className="col-auto">
          <button
            type="button"
            className="btn btn-sm btn-outline-secondary"
            disabled={busy || first}
            onClick={() => onMove(-1)}
            aria-label={tr('Move up')}
          >
            <i className="bi bi-arrow-up" aria-hidden="true" />
          </button>
          <button
            type="button"
            className="btn btn-sm btn-outline-secondary ms-1"
            disabled={busy || last}
            onClick={() => onMove(1)}
            aria-label={tr('Move down')}
          >
            <i className="bi bi-arrow-down" aria-hidden="true" />
          </button>
        </div>
        <div className="col-auto">
          <code className="small text-secondary">{task.key}</code>
        </div>
        <div className="col-6 col-lg-2">
          <select
            className="form-select form-select-sm"
            aria-label={tr('Status')}
            value={task.status}
            disabled={busy}
            onChange={(event) =>
              void onRun(() =>
                api.updateProjectTask(projectId, task.id, { status: event.target.value }),
              )
            }
          >
            {(Object.keys(TASK_STATUS) as ProjectTaskStatus[]).map((status) => (
              <option key={status} value={status}>
                {tr(TASK_STATUS[status])}
              </option>
            ))}
          </select>
        </div>
        <div className="col-12 col-lg">
          <input
            className="form-control form-control-sm"
            aria-label={tr('Task title')}
            defaultValue={task.title}
            key={task.title}
            maxLength={200}
            onBlur={(event) => {
              const next = event.target.value.trim();
              if (next && next !== task.title) {
                void onRun(() => api.updateProjectTask(projectId, task.id, { title: next }));
              }
            }}
          />
        </div>
        <div className="col-6 col-lg-2">
          <select
            className="form-select form-select-sm"
            aria-label={tr('Priority')}
            value={task.priority}
            disabled={busy}
            onChange={(event) =>
              void onRun(() =>
                api.updateProjectTask(projectId, task.id, {
                  priority: event.target.value as ProjectTaskPriority,
                }),
              )
            }
          >
            {PRIORITY_KEYS.map((priority) => (
              <option key={priority} value={priority}>
                {tr(PRIORITY[priority])}
              </option>
            ))}
          </select>
        </div>
        <div className="col-6 col-lg-2">
          <input
            className="form-control form-control-sm"
            type="date"
            aria-label={tr('Due')}
            value={task.due_on}
            disabled={busy}
            onChange={(event) =>
              void onRun(() =>
                api.updateProjectTask(projectId, task.id, {
                  due_on: event.target.value || null,
                }),
              )
            }
          />
        </div>
        <div className="col-8 col-lg-2">
          <select
            className="form-select form-select-sm"
            aria-label={tr('Move to')}
            value={task.group_id ?? ''}
            disabled={busy}
            onChange={(event) =>
              void onRun(() =>
                api.updateProjectTask(projectId, task.id, {
                  group_id: event.target.value || null,
                }),
              )
            }
          >
            <option value="">{tr('Ungrouped')}</option>
            {groups.map((group) => (
              <option key={group.id} value={group.id}>
                {group.name}
              </option>
            ))}
          </select>
        </div>
        <div className="col-auto">
          <button
            type="button"
            className="btn btn-sm btn-outline-secondary"
            aria-expanded={editingLabels}
            onClick={() => setEditingLabels((value) => !value)}
          >
            {tr('Labels')}
          </button>
          <button
            type="button"
            className="btn btn-sm btn-outline-secondary ms-1"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
          >
            {tr('Notes')}
          </button>
          <button
            type="button"
            className="btn btn-sm btn-outline-secondary ms-1"
            aria-expanded={commentsOpen}
            onClick={() => setCommentsOpen((value) => !value)}
          >
            {tr('Comments')} ({task.comment_count})
          </button>
          <button
            type="button"
            className="btn btn-sm btn-outline-danger ms-1"
            disabled={busy}
            onClick={() => {
              if (!window.confirm(tr('Move this task to the trash? It can be restored for 30 days.'))) return;
              void onRun(() => api.deleteProjectTask(projectId, task.id));
            }}
          >
            {tr('Delete')}
          </button>
        </div>
      </div>

      {task.labels.length ? (
        <div className="mt-2 d-flex flex-wrap gap-1">
          {task.labels.map((label) => (
            <span key={label.id} className="badge text-bg-secondary">
              {label.name}
            </span>
          ))}
        </div>
      ) : null}

      {editingLabels ? (
        <div className="mt-2 d-flex gap-2">
          <label className="visually-hidden" htmlFor={`task-labels-${task.id}`}>
            {tr('Labels')}
          </label>
          <input
            id={`task-labels-${task.id}`}
            className="form-control form-control-sm"
            value={labels}
            placeholder={tr('Comma separated')}
            maxLength={400}
            onChange={(event) => setLabels(event.target.value)}
            onBlur={() => {
              const current = task.labels.map((label) => label.name);
              const same =
                current.length === labelNames.length &&
                current.every((name, index) => name === labelNames[index]);
              if (!same) {
                void onRun(() =>
                  api.updateProjectTask(projectId, task.id, { labels: labelNames }),
                );
              }
            }}
          />
        </div>
      ) : null}

      {open ? (
        <textarea
          className="form-control form-control-sm mt-2"
          rows={4}
          aria-label={tr('Notes')}
          value={notes}
          maxLength={8000}
          onChange={(event) => setNotes(event.target.value)}
          onBlur={() => {
            if (notes.trim() !== task.notes) {
              void onRun(() => api.updateProjectTask(projectId, task.id, { notes: notes.trim() }));
            }
          }}
        />
      ) : task.notes ? (
        // Rendered through the shared Markdown component, which never inserts
        // HTML: an injected script shows up as text, not as a script.
        <div className="small mt-2 border-start ps-2">
          <Markdown source={task.notes} />
        </div>
      ) : null}

      {commentsOpen ? (
        <CommentPanel projectId={projectId} taskId={task.id} busy={busy} />
      ) : null}
    </li>
  );
}

function CommentPanel({
  projectId,
  taskId,
  busy,
}: {
  projectId: string;
  taskId: string;
  busy: boolean;
}) {
  const [comments, setComments] = useState<ProjectComment[] | null>(null);
  const [draft, setDraft] = useState('');
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);

  useEffect(() => {
    let alive = true;
    api.projectTask(projectId, taskId).then(
      (detail) => {
        if (alive) setComments(detail.comments);
      },
      (problem: unknown) => {
        if (alive) setError(messageOf(problem));
      },
    );
    return () => {
      alive = false;
    };
  }, [projectId, taskId]);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = draft.trim();
    if (!body) return;
    setSending(true);
    setError('');
    try {
      const created = await api.addProjectTaskComment(projectId, taskId, body);
      setComments((current) => [...(current ?? []), created]);
      setDraft('');
    } catch (problem) {
      setError(messageOf(problem));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="mt-2 border-start ps-2">
      {error ? (
        <div className="alert alert-danger py-1 px-2 small" role="alert">
          {error}
        </div>
      ) : null}
      {comments === null ? (
        <p className="small text-secondary mb-1">{tr('Loading…')}</p>
      ) : comments.length === 0 ? (
        <p className="small text-secondary mb-1">{tr('No comments yet.')}</p>
      ) : (
        <ul className="list-unstyled mb-2">
          {comments.map((comment) => (
            <li key={comment.id} className="small mb-1">
              <span className="text-secondary">{comment.created_at}</span>{' '}
              <Markdown source={comment.body} breaks />
            </li>
          ))}
        </ul>
      )}
      <form className="d-flex gap-2" onSubmit={(event) => void add(event)}>
        <label className="visually-hidden" htmlFor={`comment-${taskId}`}>
          {tr('Comment')}
        </label>
        <input
          id={`comment-${taskId}`}
          className="form-control form-control-sm"
          value={draft}
          placeholder={tr('Add a comment')}
          maxLength={8000}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button
          className="btn btn-sm btn-outline-primary"
          type="submit"
          disabled={busy || sending || !draft.trim()}
        >
          {tr('Add')}
        </button>
      </form>
    </div>
  );
}

function StatusBoard({
  tasks,
  groups,
  busy,
  projectId,
  onRun,
}: {
  tasks: ProjectTask[];
  groups: ProjectGroup[];
  busy: boolean;
  projectId: string;
  onRun: (work: () => Promise<ProjectBoard | void>) => Promise<void>;
}) {
  const columns = Object.keys(TASK_STATUS).filter(
    (status) => status !== 'dropped',
  ) as ProjectTaskStatus[];
  return (
    <div className="row g-3 mb-3">
      {columns.map((status) => {
        const column = tasks.filter((task) => task.status === status);
        return (
          <div className="col-12 col-lg-4" key={status}>
            <div className="card h-100">
              <div className="card-header d-flex align-items-center">
                <strong className="me-auto">{tr(TASK_STATUS[status])}</strong>
                <span className="badge text-bg-secondary">{column.length}</span>
              </div>
              <div className="card-body">
                {column.length === 0 ? (
                  <p className="small text-secondary mb-0">{tr('Nothing here yet.')}</p>
                ) : (
                  <ul className="list-unstyled mb-0">
                    {column.map((task) => (
                      <TaskRow
                        key={task.id}
                        task={task}
                        groups={groups}
                        busy={busy}
                        projectId={projectId}
                        first
                        last
                        onMove={() => undefined}
                        onRun={onRun}
                      />
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function TrashSection({
  projectId,
  count,
  onRun,
}: {
  projectId: string;
  count: number;
  onRun: (work: () => Promise<ProjectBoard | void>) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [trash, setTrash] = useState<ProjectTrash | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    let alive = true;
    api.projectTrash(projectId).then(
      (data) => {
        if (alive) setTrash(data);
      },
      (problem: unknown) => {
        if (alive) setError(messageOf(problem));
      },
    );
    return () => {
      alive = false;
    };
  }, [open, projectId, count]);

  if (!count) return null;

  return (
    <section className="card mb-3">
      <div className="card-header d-flex align-items-center">
        <strong className="me-auto">{tr('Trash')}</strong>
        <span className="badge text-bg-secondary me-2">{count}</span>
        <button
          type="button"
          className="btn btn-sm btn-outline-secondary"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
        >
          {open ? tr('Hide') : tr('Show')}
        </button>
      </div>
      {open ? (
        <div className="card-body">
          {error ? (
            <div className="alert alert-danger py-1 px-2 small" role="alert">
              {error}
            </div>
          ) : null}
          <p className="small text-secondary">
            {tr('Deleted tasks can be restored for {{days}} days.', {
              days: trash?.retention_days ?? 30,
            })}
          </p>
          {trash === null ? (
            <LoadingBlock />
          ) : trash.tasks.length === 0 ? (
            <p className="small text-secondary mb-0">{tr('Nothing here yet.')}</p>
          ) : (
            <ul className="list-unstyled mb-0">
              {trash.tasks.map((task) => (
                <li key={task.id} className="d-flex align-items-center gap-2 mb-2">
                  <code className="small text-secondary">{task.key}</code>
                  <span className="me-auto">{task.title}</span>
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-primary"
                    onClick={() =>
                      void onRun(() => api.restoreProjectTask(projectId, task.id))
                    }
                  >
                    {tr('Restore')}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}
    </section>
  );
}
