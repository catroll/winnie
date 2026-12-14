import { useState } from 'react';
import type { FormEvent } from 'react';
import { Link } from 'react-router-dom';

import { ApiError, api } from '../api/client';
import type { ProjectKind, ProjectList, ProjectStatus } from '../api/types';
import { EmptyState, ErrorBlock, LoadingBlock } from '../components/AsyncContent';
import { Markdown } from '../components/Markdown';
import { PageHeader } from '../components/PageHeader';
import { tr } from '../i18n';
import { useApi } from '../lib/hooks';

const STATUS_LABEL: Record<ProjectStatus, string> = {
  active: 'Ongoing',
  paused: 'Paused',
  done: 'Done',
  archived: 'Archived',
};

const KIND_LABEL: Record<ProjectKind, string> = {
  general: 'General',
  software: 'Software',
};

function messageOf(error: unknown): string {
  if (error instanceof ApiError) return error.detail;
  if (error instanceof Error) return error.message;
  return tr('The request failed.');
}

export function ProjectsPage() {
  const [includeArchived, setIncludeArchived] = useState(false);
  const [revision, setRevision] = useState(0);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [kind, setKind] = useState<ProjectKind>('general');
  const [identifier, setIdentifier] = useState('');
  const [formError, setFormError] = useState('');
  const [busy, setBusy] = useState(false);

  const result = useApi<ProjectList>(
    () => api.projects({ include_archived: includeArchived }),
    [includeArchived, revision],
  );

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setFormError(tr('Project name is required.'));
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      await api.createProject({
        name: trimmed,
        description: description.trim(),
        kind,
        identifier: identifier.trim().toUpperCase() || null,
      });
      setName('');
      setDescription('');
      setKind('general');
      setIdentifier('');
      setRevision((value) => value + 1);
    } catch (error) {
      setFormError(messageOf(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Projects" />
      <div className="app-content">
        <div className="container-fluid">
          <p className="text-secondary">
            {tr(
              'A project collects one effort. Tasks sit in the backlog, or in a group. A software project uses a group as a version.',
            )}
          </p>

          <div className="card mb-3">
            <div className="card-header">{tr('Add a project')}</div>
            <form className="card-body" onSubmit={(event) => void create(event)}>
              <div className="row g-2">
                <div className="col-12 col-lg-4">
                  <label className="form-label" htmlFor="project-name">
                    {tr('Name')}
                  </label>
                  <input
                    id="project-name"
                    className="form-control"
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    maxLength={120}
                  />
                </div>
                <div className="col-6 col-lg-3">
                  <label className="form-label" htmlFor="project-kind">
                    {tr('Kind')}
                  </label>
                  <select
                    id="project-kind"
                    className="form-select"
                    value={kind}
                    onChange={(event) => setKind(event.target.value as ProjectKind)}
                  >
                    <option value="general">{tr('General')}</option>
                    <option value="software">{tr('Software')}</option>
                  </select>
                </div>
                <div className="col-6 col-lg-2">
                  <label className="form-label" htmlFor="project-identifier">
                    {tr('Key prefix')}
                  </label>
                  <input
                    id="project-identifier"
                    className="form-control text-uppercase"
                    value={identifier}
                    onChange={(event) => setIdentifier(event.target.value.toUpperCase())}
                    placeholder="H"
                    maxLength={8}
                  />
                </div>
                <div className="col-12 col-lg-3">
                  <label className="form-label" htmlFor="project-description">
                    {tr('Description')}
                  </label>
                  <input
                    id="project-description"
                    className="form-control"
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    placeholder={tr('What this project is for')}
                    maxLength={20000}
                  />
                </div>
              </div>
              {formError ? (
                <div className="text-danger small mt-2" role="alert">
                  {formError}
                </div>
              ) : null}
              <button className="btn btn-primary mt-3" type="submit" disabled={busy}>
                {tr('Add')}
              </button>
            </form>
          </div>

          <div className="d-flex justify-content-end mb-2">
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              onClick={() => setIncludeArchived((value) => !value)}
            >
              {includeArchived ? tr('Hide archived') : tr('Show archived')}
            </button>
          </div>

          {result.status === 'loading' ? <LoadingBlock /> : null}
          {result.status === 'error' ? (
            <ErrorBlock error={result.error} onRetry={result.reload} />
          ) : null}
          {result.status === 'success' && result.data.projects.length === 0 ? (
            <div className="card">
              <EmptyState message="No projects yet. Create one with the form above." />
            </div>
          ) : null}
          {result.status === 'success' && result.data.projects.length > 0 ? (
            <div className="row g-3">
              {result.data.projects.map((project) => (
                <div className="col-12 col-lg-6" key={project.id}>
                  <div className="card h-100">
                    <div className="card-body">
                      <div className="d-flex flex-wrap gap-2 mb-2">
                        {project.identifier ? (
                          <span className="badge text-bg-primary">{project.identifier}</span>
                        ) : null}
                        <span className="badge text-bg-secondary">
                          {tr(KIND_LABEL[project.kind])}
                        </span>
                        <span className="badge text-bg-light">
                          {tr(STATUS_LABEL[project.status])}
                        </span>
                      </div>
                      <h2 className="h5">
                        <Link to={`/projects/${project.id}`}>{project.name}</Link>
                      </h2>
                      {project.description ? (
                        // A project's description is Markdown, like a task's.
                        // The card stays scannable; the full text is one click
                        // away on the project page.
                        <div className="text-secondary mb-2 project-card-description">
                          <Markdown source={project.description} />
                        </div>
                      ) : null}
                      <p className="mb-0 small text-secondary">
                        {tr('{{open}} open, {{doing}} doing', {
                          open: project.open_tasks,
                          doing: project.doing_tasks,
                        })}
                        {' · '}
                        {tr('{{count}} open groups', { count: project.open_groups })}
                      </p>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </>
  );
}
