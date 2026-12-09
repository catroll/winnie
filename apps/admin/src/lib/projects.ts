/**
 * Task vocabulary shared by the task list, the detail page and the aggregate
 * list. It lives here so the three views cannot drift apart: a status renamed
 * in one of them would otherwise show up untranslated in another.
 */

import type {
  ProjectActivityEntry,
  ProjectGroup,
  ProjectTaskPriority,
  ProjectTaskStatus,
} from '../api/types';
import { tr } from '../i18n';

export const TASK_STATUS_LABELS: Record<ProjectTaskStatus, string> = {
  todo: 'To do',
  doing: 'Doing',
  done: 'Done',
  dropped: 'Dropped',
};

// P0 is the most urgent. "None" is a task nobody ranked, not the least
// urgent one, so it is listed last and labelled rather than shown as blank.
export const PRIORITY_LABELS: Record<ProjectTaskPriority, string> = {
  P0: 'P0',
  P1: 'P1',
  P2: 'P2',
  P3: 'P3',
  none: 'None',
};

export const PRIORITIES = Object.keys(PRIORITY_LABELS) as ProjectTaskPriority[];
export const TASK_STATUSES = Object.keys(TASK_STATUS_LABELS) as ProjectTaskStatus[];

export function statusLabel(status: ProjectTaskStatus): string {
  return tr(TASK_STATUS_LABELS[status]);
}

export function priorityLabel(priority: ProjectTaskPriority): string {
  return tr(PRIORITY_LABELS[priority]);
}

/** The badge colour for a status, so every view uses the same one. */
export function statusBadge(status: ProjectTaskStatus): string {
  switch (status) {
    case 'done':
      return 'text-bg-success';
    case 'doing':
      return 'text-bg-primary';
    case 'dropped':
      return 'text-bg-secondary';
    default:
      return 'text-bg-light border';
  }
}

export function priorityBadge(priority: ProjectTaskPriority): string {
  switch (priority) {
    case 'P0':
      return 'text-bg-danger';
    case 'P1':
      return 'text-bg-warning';
    case 'P2':
      return 'text-bg-info';
    case 'P3':
      return 'text-bg-light border';
    default:
      return 'text-bg-light border';
  }
}

export function groupName(groups: ProjectGroup[], groupId: string | null): string {
  if (!groupId) return '';
  return groups.find((group) => group.id === groupId)?.name ?? '';
}

/**
 * Word one history entry. The API stores the field and its two values, never a
 * sentence, so the wording happens here, in the reader's language.
 */
export function describeActivity(entry: ProjectActivityEntry): string {
  const before = entry.from_value;
  const after = entry.to_value;
  switch (entry.kind) {
    case 'created':
      return tr('created the task');
    case 'status':
      return tr('changed the status from {{from}} to {{to}}', {
        from: labelForStatus(before),
        to: labelForStatus(after),
      });
    case 'priority':
      return tr('changed the priority from {{from}} to {{to}}', {
        from: before || tr('None'),
        to: after || tr('None'),
      });
    case 'due':
      if (!after) return tr('cleared the due date');
      if (!before) return tr('set the due date to {{to}}', { to: after });
      return tr('changed the due date from {{from}} to {{to}}', { from: before, to: after });
    case 'group':
      if (!after) return tr('moved the task to the backlog');
      if (!before) return tr('moved the task to {{to}}', { to: after });
      return tr('moved the task from {{from}} to {{to}}', { from: before, to: after });
    case 'title':
      return tr('changed the title');
    case 'notes':
      return tr('updated the description');
    case 'labels':
      return tr('changed the labels from {{from}} to {{to}}', {
        from: before || tr('None'),
        to: after || tr('None'),
      });
    case 'deleted':
      return tr('moved the task to the trash');
    case 'restored':
      return tr('restored the task from the trash');
    default:
      return entry.kind;
  }
}

function labelForStatus(value: string): string {
  if (value in TASK_STATUS_LABELS) {
    return statusLabel(value as ProjectTaskStatus);
  }
  return value || tr('None');
}
