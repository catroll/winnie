import type {
  AdminSessionList,
  AdminUser,
  ErrorIncident,
  ErrorIncidentList,
  ErrorSummary,
  AdminUserCreate,
  AdminUserList,
  AdminUserUpdate,
  AIIntegration,
  AIIntegrationInput,
  AIProviderConfig,
  AIVendor,
  AIVendorCheck,
  AIVendorInput,
  AIVirtualModel,
  AIVirtualModelInput,
  AssistantChatResponse,
  AssistantConversation,
  AssistantConversationList,
  AssistantSkill,
  AssistantSkillList,
  AssistantStatus,
  AssistantTaskList,
  AssistantTaskRunList,
  CameraDayList,
  CameraSegmentList,
  CameraStatus,
  GatewayKeyCreated,
  GatewayKeyDraft,
  GatewayKeyList,
  Health,
  IndexConfigResponse,
  IndexEditableConfig,
  IndexBuildResult,
  IndexSearchResponse,
  IndexStatus,
  Meeting,
  MeetingList,
  NewsDigestFormat,
  NewsDigestResponse,
  NewsDraftDetail,
  PhoneApp,
  PhoneCalendarEvent,
  PhoneCall,
  PhoneCommand,
  PhoneContact,
  PhoneDevice,
  PhoneLocation,
  PhoneMessage,
  PhoneMessageSender,
  PhoneNotification,
  PhoneRangeQuery,
  PhoneSearchResponse,
  PhoneGeocodeResult,
  PhoneSummary,
  ProactiveChannelAttempt,
  ProactiveItem,
  ProactiveStatus,
  ScheduleEventInput,
  ScheduleEventUpdate,
  ScheduleMutation,
  ScheduleWeekPayload,
  NewsEventList,
  NewsRun,
  NewsRunDrafts,
  NewsSourceList,
  NewsStatus,
  Minutes,
  MailSettings,
  MailSettingsInput,
  MailSendResult,
  MailTestResult,
  MailTestTarget,
  MailCachedMessage,
  MailFolderList,
  MailSyncResult,
  ModelRuntime,
  Project,
  ProjectBoard,
  ProjectDocuments,
  ProjectGroupInput,
  ProjectInput,
  ProjectComment,
  ProjectLabel,
  ProjectLesson,
  ProjectLessonSummary,
  ProjectList,
  ProjectMemo,
  ProjectMemoSummary,
  ProjectTaskDetail,
  ProjectTaskPage,
  ProjectTrash,
  ProjectTaskInput,
  Readiness,
  RouteList,
  TemporaryPassword,
  TokenResponse,
  Transcript,
  UsageBalanceList,
  UsageOverview,
  UsageRecordList,
  User,
} from './types';
import { getToken } from '../auth/storage';

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '');

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly retryAfterSeconds: number | null;

  constructor(status: number, detail: string, retryAfterSeconds: number | null = null) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

let unauthorizedHandler: (() => void) | null = null;
let forbiddenHandler: (() => void) | null = null;

/** Called when a request that carried a token is answered with 401. */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

/** Called on 403 so the console can re-read the role before hiding admin UI. */
export function setForbiddenHandler(handler: (() => void) | null): void {
  forbiddenHandler = handler;
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  signal?: AbortSignal;
  /** Do not attach the bearer token; used by the login request. */
  anonymous?: boolean;
}

function parseRetryAfter(header: string | null): number | null {
  if (!header) {
    return null;
  }
  const seconds = Number(header);
  return Number.isFinite(seconds) && seconds >= 0 ? Math.ceil(seconds) : null;
}

function describeDetail(payload: unknown, fallback: string): string {
  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item
            ? String((item as { msg: unknown }).msg)
            : null,
        )
        .filter((message): message is string => Boolean(message));
      if (messages.length > 0) {
        return messages.join('; ');
      }
    }
  }
  return fallback;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' });
  const body =
    options.body === undefined ? undefined : JSON.stringify(options.body);
  if (body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  const token = options.anonymous ? null : getToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: options.method ?? 'GET',
      headers,
      body,
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiError(
      0,
      'Cannot reach the Winnie API. Check that the server is running and reachable.',
    );
  }

  return readResponse<T>(response, token);
}

/**
 * Upload one recorded utterance and get its text back.
 *
 * This is the phone's `POST /api/v1/assistant/transcribe` and the console sends
 * the same 16 kHz mono WAV, so one ASR binding serves both clients. Multipart
 * cannot go through `request()`: that helper serialises JSON.
 */
async function requestAudio<T>(path: string, audio: Blob): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' });
  const token = getToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  const form = new FormData();
  form.append('file', audio, 'utterance.wav');

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers,
      body: form,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiError(
      0,
      'Cannot reach the Winnie API. Check that the server is running and reachable.',
    );
  }
  return readResponse<T>(response, token);
}

/**
 * Fetch a binary body (a JPEG snapshot or an MP4 clip) with the session token.
 *
 * `<img>` and `<video>` cannot carry an Authorization header, so the console
 * fetches the bytes itself and gives the element an object URL. That also keeps
 * the token out of query strings, where it would end up in access logs.
 */
async function requestBinary(path: string, signal?: AbortSignal): Promise<Blob> {
  const headers = new Headers();
  const token = getToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { headers, signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiError(
      0,
      'Cannot reach the Winnie API. Check that the server is running and reachable.',
    );
  }

  if (response.status === 401 && token) {
    unauthorizedHandler?.();
  }
  if (response.status === 403 && token) {
    forbiddenHandler?.();
  }

  if (!response.ok) {
    let detail = `Request failed with HTTP ${response.status}.`;
    try {
      detail = describeDetail(await response.json(), detail);
    } catch {
      // A binary error body carries no detail; the status is what matters.
    }
    throw new ApiError(
      response.status,
      detail,
      parseRetryAfter(response.headers.get('Retry-After')),
    );
  }
  return response.blob();
}

/** Shared status handling so JSON and multipart requests fail identically. */
async function readResponse<T>(response: Response, token: string | null): Promise<T> {  if (response.status === 401 && token) {
    unauthorizedHandler?.();
  }
  if (response.status === 403 && token) {
    forbiddenHandler?.();
  }

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      // A non-JSON error body still carries a useful status.
    }
    throw new ApiError(
      response.status,
      describeDetail(payload, `Request failed with HTTP ${response.status}.`),
      parseRetryAfter(response.headers.get('Retry-After')),
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

function parseFilename(header: string | null, fallback: string): string {
  if (!header) {
    return fallback;
  }
  const quoted = /filename="([^"]+)"/i.exec(header);
  if (quoted?.[1]) {
    return quoted[1];
  }
  const bare = /filename=([^;]+)/i.exec(header);
  return bare?.[1]?.trim() || fallback;
}

function queryString(
  params: Record<
    string,
    string | number | boolean | string[] | undefined | null
  >,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    if (Array.isArray(value)) {
      // Repeated keys are how FastAPI reads a list query parameter.
      for (const item of value) {
        if (item !== '') search.append(key, item);
      }
      continue;
    }
    search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : '';
}

export const api = {
  health(): Promise<Health> {
    return request<Health>('/healthz');
  },

  readiness(): Promise<Readiness> {
    return request<Readiness>('/readyz');
  },

  routes(): Promise<RouteList> {
    return request<RouteList>('/routes');
  },

  gatewayKeys(scope: 'own' | 'all' = 'own'): Promise<GatewayKeyList> {
    const suffix = scope === 'all' ? '?scope=all' : '';
    return request<GatewayKeyList>(`/api/v1/gateway/keys${suffix}`);
  },

  createGatewayKey(payload: GatewayKeyDraft): Promise<GatewayKeyCreated> {
    return request<GatewayKeyCreated>('/api/v1/gateway/keys', {
      method: 'POST',
      body: payload,
    });
  },

  revokeGatewayKey(keyId: string): Promise<{ key: GatewayKeyCreated['key'] }> {
    return request<{ key: GatewayKeyCreated['key'] }>(
      `/api/v1/gateway/keys/${encodeURIComponent(keyId)}`,
      { method: 'DELETE' },
    );
  },

  // ---- room camera ----

  cameraStatus(): Promise<CameraStatus> {
    return request<CameraStatus>('/api/v1/senses/status');
  },

  /** Turn monitoring off: the daemon releases the camera and records nothing. */
  cameraPause(): Promise<CameraStatus> {
    return request<CameraStatus>('/api/v1/senses/pause', { method: 'POST' });
  },

  /** Turn monitoring back on and take the camera again. */
  cameraResume(): Promise<CameraStatus> {
    return request<CameraStatus>('/api/v1/senses/resume', { method: 'POST' });
  },

  /** Record the camera microphone continuously, or stop doing so. */
  cameraAudio(on: boolean): Promise<CameraStatus> {
    return request<CameraStatus>(`/api/v1/senses/audio?on=${on ? 1 : 0}`, {
      method: 'POST',
    });
  },

  cameraDays(): Promise<CameraDayList> {
    return request<CameraDayList>('/api/v1/senses/days');
  },

  cameraSegments(date: string): Promise<CameraSegmentList> {
    // A day has at most 1440 minutes and the console shows them all; the
    // daemon caps the limit so a bad client cannot ask for the whole tree.
    return request<CameraSegmentList>(
      `/api/v1/senses/segments?date=${encodeURIComponent(date)}&limit=2000`,
    );
  },

  /** One JPEG of the live stream; polled, because the camera is 3 fps. */
  cameraSnapshot(signal?: AbortSignal): Promise<Blob> {
    return requestBinary('/api/v1/senses/snapshot', signal);
  },

  cameraClip(date: string, name: string): Promise<Blob> {
    return requestBinary(
      `/api/v1/senses/clip?date=${encodeURIComponent(date)}&name=${encodeURIComponent(name)}`,
    );
  },

  indexStatus(): Promise<IndexStatus> {
    return request<IndexStatus>('/api/v1/index/status');
  },

  indexConfig(): Promise<IndexConfigResponse> {
    return request<IndexConfigResponse>('/api/v1/index/config');
  },

  saveIndexConfig(
    config: IndexEditableConfig,
  ): Promise<{ config: IndexEditableConfig; roots: string[] }> {
    return request('/api/v1/index/config', { method: 'PUT', body: { config } });
  },

  searchIndex(payload: {
    query: string;
    roots?: string[];
    since?: string;
    limit?: number;
  }): Promise<IndexSearchResponse> {
    return request('/api/v1/index/search', { method: 'POST', body: payload });
  },

  buildIndex(dryRun: boolean): Promise<{ build: IndexBuildResult }> {
    return request('/api/v1/index/build', {
      method: 'POST',
      body: { dry_run: dryRun },
    });
  },

  indexSkill(action: 'install' | 'check'): Promise<{ ok: boolean; path: string }> {
    return request('/api/v1/index/skill', { method: 'POST', body: { action } });
  },

  aiConfig(): Promise<AIProviderConfig> {
    return request<AIProviderConfig>('/api/v1/ai/config');
  },

  createAIVendor(input: AIVendorInput): Promise<{ vendor: AIVendor }> {
    return request('/api/v1/ai/vendors', { method: 'POST', body: input });
  },

  updateAIVendor(
    vendorId: string,
    input: AIVendorInput,
  ): Promise<{ vendor: AIVendor }> {
    return request(`/api/v1/ai/vendors/${encodeURIComponent(vendorId)}`, {
      method: 'PUT',
      body: input,
    });
  },

  setAIVendorKey(
    vendorId: string,
    apiKey: string,
  ): Promise<{ vendor: AIVendor }> {
    return request(
      `/api/v1/ai/vendors/${encodeURIComponent(vendorId)}/key`,
      { method: 'PUT', body: { api_key: apiKey } },
    );
  },

  /**
   * Probe the supplier's own API with the stored key.
   *
   * Read-only on the server: nothing is written, no tokens are spent, and the
   * answer is the supplier's own status plus its model list.
   */
  checkAIVendor(vendorId: string): Promise<{ check: AIVendorCheck }> {
    return request(
      `/api/v1/ai/vendors/${encodeURIComponent(vendorId)}/check`,
      { method: 'POST' },
    );
  },

  syncAIVendor(vendorId: string): Promise<{ vendor: AIVendor }> {
    return request(
      `/api/v1/ai/vendors/${encodeURIComponent(vendorId)}/models/sync`,
      { method: 'POST' },
    );
  },

  createAIIntegration(
    input: AIIntegrationInput,
  ): Promise<{ integration: AIIntegration }> {
    return request('/api/v1/ai/integrations', { method: 'POST', body: input });
  },

  updateAIIntegration(
    integrationId: string,
    input: AIIntegrationInput,
  ): Promise<{ integration: AIIntegration }> {
    return request(`/api/v1/ai/integrations/${encodeURIComponent(integrationId)}`, {
      method: 'PUT',
      body: input,
    });
  },

  deleteAIIntegration(
    integrationId: string,
  ): Promise<{ name: string; cleared_features: string[] }> {
    return request(`/api/v1/ai/integrations/${encodeURIComponent(integrationId)}`, {
      method: 'DELETE',
    });
  },

  setAIRuntime(runtime: ModelRuntime): Promise<{ runtime: ModelRuntime }> {
    return request('/api/v1/ai/runtime', { method: 'PUT', body: runtime });
  },

  createAIVirtualModel(
    input: AIVirtualModelInput,
  ): Promise<{ virtual_model: AIVirtualModel }> {
    return request('/api/v1/ai/virtual-models', {
      method: 'POST',
      body: input,
    });
  },

  updateAIVirtualModel(
    virtualId: string,
    input: AIVirtualModelInput,
  ): Promise<{ virtual_model: AIVirtualModel }> {
    return request(
      `/api/v1/ai/virtual-models/${encodeURIComponent(virtualId)}`,
      { method: 'PUT', body: input },
    );
  },

  deleteAIVirtualModel(
    virtualId: string,
  ): Promise<{ id: string; used_by: string[] }> {
    return request(
      `/api/v1/ai/virtual-models/${encodeURIComponent(virtualId)}`,
      { method: 'DELETE' },
    );
  },

  /**
   * Save several feature bindings as one transaction.
   *
   * The server validates the whole table before writing, so the console's one
   * save button cannot leave half the rows applied.
   */
  setAIFeatures(
    bindings: Record<string, { virtual: string }>,
  ): Promise<{ saved: number }> {
    return request('/api/v1/ai/features', {
      method: 'PUT',
      body: { bindings },
    });
  },

  setAIFeature(
    feature: string,
    binding: { virtual?: string; vendor?: string; model?: string },
  ): Promise<{ feature: string; binding: { vendor: string; model: string } }> {
    return request(`/api/v1/ai/features/${encodeURIComponent(feature)}`, {
      method: 'PUT',
      body: binding,
    });
  },

  scheduleWeek(date?: string): Promise<ScheduleWeekPayload> {
    const query = date ? `?date=${encodeURIComponent(date)}` : '';
    return request<ScheduleWeekPayload>(`/api/v1/schedule/week${query}`);
  },

  createScheduleEvent(input: ScheduleEventInput): Promise<ScheduleMutation> {
    return request<ScheduleMutation>('/api/v1/schedule/events', {
      method: 'POST',
      body: input,
    });
  },

  updateScheduleEvent(input: ScheduleEventUpdate): Promise<ScheduleMutation> {
    return request<ScheduleMutation>('/api/v1/schedule/events', {
      method: 'PATCH',
      body: input,
    });
  },

  deleteScheduleEvent(week: string, id: string): Promise<ScheduleMutation> {
    const search = new URLSearchParams({ week, id });
    return request<ScheduleMutation>(`/api/v1/schedule/events?${search.toString()}`, {
      method: 'DELETE',
    });
  },

  assistantTasks(): Promise<AssistantTaskList> {
    return request<AssistantTaskList>('/api/v1/assistant/tasks');
  },

  assistantStatus(): Promise<AssistantStatus> {
    return request<AssistantStatus>('/api/v1/assistant/status');
  },

  assistantSkills(): Promise<AssistantSkillList> {
    return request<AssistantSkillList>('/api/v1/assistant/skills');
  },

  setAssistantSkill(name: string, enabled: boolean): Promise<AssistantSkill> {
    return request<AssistantSkill>(
      `/api/v1/assistant/skills/${encodeURIComponent(name)}`,
      { method: 'PUT', body: { enabled } },
    );
  },

  assistantTaskRuns(params: {
    task_id?: string;
    limit?: number;
    offset?: number;
  } = {}): Promise<AssistantTaskRunList> {
    const search = new URLSearchParams();
    if (params.task_id) {
      search.set('task_id', params.task_id);
    }
    if (params.limit !== undefined) {
      search.set('limit', String(params.limit));
    }
    if (params.offset !== undefined) {
      search.set('offset', String(params.offset));
    }
    const query = search.toString();
    return request<AssistantTaskRunList>(
      `/api/v1/assistant/tasks/runs${query ? `?${query}` : ''}`,
    );
  },

  assistantConversations(params: {
    limit?: number;
    offset?: number;
    channel?: string;
  } = {}): Promise<AssistantConversationList> {
    const search = new URLSearchParams();
    if (params.limit !== undefined) {
      search.set('limit', String(params.limit));
    }
    if (params.offset !== undefined) {
      search.set('offset', String(params.offset));
    }
    if (params.channel) {
      search.set('channel', params.channel);
    }
    const query = search.toString();
    return request<AssistantConversationList>(
      `/api/v1/assistant/conversations${query ? `?${query}` : ''}`,
    );
  },

  assistantConversation(conversationId: string): Promise<AssistantConversation> {
    return request<AssistantConversation>(
      `/api/v1/assistant/conversations/${encodeURIComponent(conversationId)}`,
    );
  },

  assistantChat(payload: {
    message: string;
    conversation_id?: string;
    channel: 'admin' | 'web' | 'api';
    // A dictated turn is answered for the ear; omitted means typed.
    input?: 'text' | 'voice';
  }): Promise<AssistantChatResponse> {
    return request<AssistantChatResponse>('/api/v1/assistant/chat', {
      method: 'POST',
      body: payload,
    });
  },

  /**
   * The same chat turn, delivered as server-sent events.
   *
   * The endpoint is the same route as `assistantChat`; only the transport
   * differs. `onToken` runs as text arrives, so the page can paint a reply
   * while the model is still writing. The promise resolves with the assembled
   * reply so a caller that needs the whole text (the voice loop, a copy button)
   * does not have to accumulate it twice.
   */
  async assistantChatStream(
    payload: {
      message: string;
      conversation_id?: string;
      channel: 'admin' | 'web' | 'api';
      input?: 'text' | 'voice';
    },
    handlers: {
      onToken?: (text: string) => void;
      onTool?: (name: string) => void;
      onStart?: (conversationId: string) => void;
    } = {},
    signal?: AbortSignal,
  ): Promise<AssistantChatResponse> {
    const headers = new Headers({
      Accept: 'text/event-stream',
      'Content-Type': 'application/json',
    });
    const token = getToken();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    let response: Response;
    try {
      response = await fetch(`${API_BASE}/api/v1/assistant/chat`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ ...payload, stream: true }),
        signal,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        throw error;
      }
      throw new ApiError(
        0,
        'Cannot reach the Winnie API. Check that the server is running and reachable.',
      );
    }
    if (!response.ok) {
      if (response.status === 401 && token) {
        unauthorizedHandler?.();
      }
      let detail: unknown = null;
      try {
        detail = await response.json();
      } catch {
        // A non-JSON body still has a status worth reporting.
      }
      throw new ApiError(
        response.status,
        describeDetail(detail, `Request failed with HTTP ${response.status}.`),
      );
    }
    if (!response.body) {
      throw new ApiError(0, 'The reply stream could not be read.');
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let conversationId = payload.conversation_id ?? '';
    let reply = '';
    let failure: string | null = null;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done });
        // Events are separated by a blank line; a chunk may end mid-event.
        let boundary = buffer.indexOf('\n\n');
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          boundary = buffer.indexOf('\n\n');
          const line = frame.split('\n').find((entry) => entry.startsWith('data: '));
          if (!line) {
            continue;
          }
          const event = JSON.parse(line.slice(6)) as {
            type: string;
            text?: string;
            name?: string;
            conversation_id?: string;
            message?: string;
          };
          if (event.type === 'start') {
            conversationId = event.conversation_id ?? conversationId;
            handlers.onStart?.(conversationId);
          } else if (event.type === 'token') {
            reply += event.text ?? '';
            handlers.onToken?.(event.text ?? '');
          } else if (event.type === 'tool') {
            handlers.onTool?.(event.name ?? '');
          } else if (event.type === 'done') {
            reply = event.text ?? reply;
            conversationId = event.conversation_id ?? conversationId;
          } else if (event.type === 'error') {
            failure = event.message ?? 'The model call failed.';
          }
        }
        if (done) {
          break;
        }
      }
    } finally {
      reader.releaseLock();
    }
    if (failure) {
      throw new ApiError(502, failure);
    }
    return { conversation_id: conversationId, reply, tools_used: [], usage_tokens: 0 };
  },

  /**
   * Transcribe one spoken turn. A 422 means the vendor heard no speech, which
   * the voice bar reports as "try again" rather than as a failure.
   */
  assistantTranscribe(audio: Blob): Promise<{ text: string }> {
    return requestAudio<{ text: string }>('/api/v1/assistant/transcribe', audio);
  },

  usageOverview(days: number): Promise<UsageOverview> {
    return request<UsageOverview>(`/api/v1/usage/overview?days=${days}`);
  },

  usageRecords(params: {
    days: number;
    limit?: number;
    offset?: number;
    capability?: string;
    provider?: string;
    model?: string;
    status?: string;
  }): Promise<UsageRecordList> {
    const search = new URLSearchParams({ days: String(params.days) });
    if (params.limit !== undefined) {
      search.set('limit', String(params.limit));
    }
    if (params.offset !== undefined) {
      search.set('offset', String(params.offset));
    }
    for (const key of ['capability', 'provider', 'model', 'status'] as const) {
      const value = params[key];
      if (value) {
        search.set(key, value);
      }
    }
    return request<UsageRecordList>(`/api/v1/usage/records?${search.toString()}`);
  },

  usageBalances(): Promise<UsageBalanceList> {
    return request<UsageBalanceList>('/api/v1/usage/balances');
  },

  refreshUsageBalances(): Promise<UsageBalanceList> {
    return request<UsageBalanceList>('/api/v1/usage/balances/refresh', {
      method: 'POST',
    });
  },


  adminUsers(params: {
    q?: string;
    role?: string;
    isActive?: boolean;
    limit?: number;
    offset?: number;
  } = {}): Promise<AdminUserList> {
    return request<AdminUserList>(
      `/api/v1/admin/users${queryString({
        q: params.q,
        role: params.role,
        is_active: params.isActive,
        limit: params.limit,
        offset: params.offset,
      })}`,
    );
  },

  adminSessions(params: {
    q?: string;
    userId?: string;
    includeExpired?: boolean;
    limit?: number;
    offset?: number;
  } = {}): Promise<AdminSessionList> {
    return request<AdminSessionList>(
      `/api/v1/admin/sessions${queryString({
        q: params.q,
        user_id: params.userId,
        include_expired: params.includeExpired,
        limit: params.limit,
        offset: params.offset,
      })}`,
    );
  },

  createAdminUser(payload: AdminUserCreate): Promise<TemporaryPassword> {
    return request<TemporaryPassword>('/api/v1/admin/users', {
      method: 'POST',
      body: payload,
    });
  },

  updateAdminUser(
    userId: string,
    payload: AdminUserUpdate,
  ): Promise<AdminUser> {
    return request<AdminUser>(`/api/v1/admin/users/${userId}`, {
      method: 'PATCH',
      body: payload,
    });
  },

  resetAdminUserPassword(userId: string): Promise<TemporaryPassword> {
    return request<TemporaryPassword>(
      `/api/v1/admin/users/${userId}/reset-password`,
      { method: 'POST' },
    );
  },

  login(username: string, password: string): Promise<TokenResponse> {
    return request<TokenResponse>('/api/v1/auth/login', {
      method: 'POST',
      body: { username, password },
      anonymous: true,
    });
  },

  me(): Promise<User> {
    return request<User>('/api/v1/auth/me');
  },

  /** Probe /me without a token: succeeds when the tinyauth gate identifies us. */
  meAnonymous(): Promise<User> {
    return request<User>('/api/v1/auth/me', { anonymous: true });
  },

  logout(): Promise<void> {
    return request<void>('/api/v1/auth/logout', { method: 'POST' });
  },

  changePassword(currentPassword: string, newPassword: string): Promise<void> {
    return request<void>('/api/v1/auth/password', {
      method: 'POST',
      body: { current_password: currentPassword, new_password: newPassword },
    });
  },

  listMeetings(limit: number, offset: number): Promise<MeetingList> {
    return request<MeetingList>(
      `/api/v1/meetings?limit=${limit}&offset=${offset}`,
    );
  },

  getMeeting(meetingId: string): Promise<Meeting> {
    return request<Meeting>(`/api/v1/meetings/${meetingId}`);
  },

  getTranscript(meetingId: string): Promise<Transcript> {
    return request<Transcript>(`/api/v1/meetings/${meetingId}/transcript`);
  },

  getMinutes(meetingId: string): Promise<Minutes> {
    return request<Minutes>(`/api/v1/meetings/${meetingId}/minutes`);
  },

  regenerateMinutes(meetingId: string): Promise<Minutes> {
    return request<Minutes>(
      `/api/v1/meetings/${meetingId}/minutes/regenerate`,
      { method: 'POST' },
    );
  },

  newsStatus(): Promise<NewsStatus> {
    return request<NewsStatus>('/api/v1/news/status');
  },

  newsRuns(limit = 20): Promise<NewsRun[]> {
    return request<NewsRun[]>(`/api/v1/news/runs?limit=${limit}`);
  },

  startNewsRun(): Promise<NewsRun> {
    return request<NewsRun>('/api/v1/news/runs', {
      method: 'POST',
      body: {},
    });
  },

  newsRun(runId: string): Promise<NewsRun> {
    return request<NewsRun>(`/api/v1/news/runs/${encodeURIComponent(runId)}`);
  },

  newsDrafts(runId: string): Promise<NewsRunDrafts> {
    return request<NewsRunDrafts>(
      `/api/v1/news/runs/${encodeURIComponent(runId)}/drafts`,
    );
  },

  newsDraft(runId: string, eventId: string): Promise<NewsDraftDetail> {
    return request<NewsDraftDetail>(
      `/api/v1/news/runs/${encodeURIComponent(runId)}/drafts/${encodeURIComponent(eventId)}`,
    );
  },

  newsSources(): Promise<NewsSourceList> {
    return request<NewsSourceList>('/api/v1/news/sources');
  },

  regenerateNewsDraft(
    runId: string,
    eventId: string,
  ): Promise<NewsDraftDetail> {
    return request<NewsDraftDetail>(
      `/api/v1/news/runs/${encodeURIComponent(runId)}/drafts/${encodeURIComponent(eventId)}/regenerate`,
      { method: 'POST', body: {} },
    );
  },

  newsEvents(limit = 50): Promise<NewsEventList> {
    return request<NewsEventList>(`/api/v1/news/events?limit=${limit}`);
  },

  newsDigest(
    runId: string,
    format: NewsDigestFormat,
  ): Promise<NewsDigestResponse> {
    return request<NewsDigestResponse>(
      `/api/v1/news/runs/${encodeURIComponent(runId)}/digest?format=${encodeURIComponent(format)}`,
    );
  },

  async newsDraftText(runId: string, eventId: string): Promise<string> {
    const token = getToken();
    const headers = new Headers();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    let response: Response;
    try {
      response = await fetch(
        `${API_BASE}/api/v1/news/runs/${encodeURIComponent(runId)}/drafts/${encodeURIComponent(eventId)}/text`,
        { headers },
      );
    } catch {
      throw new ApiError(
        0,
        'Cannot reach the Winnie API. Check that the server is running and reachable.',
      );
    }
    if (response.status === 401 && token) {
      unauthorizedHandler?.();
    }
    if (!response.ok) {
      throw new ApiError(
        response.status,
        `Draft text export failed with HTTP ${response.status}.`,
      );
    }
    return response.text();
  },

  async newsDraftMarkdown(runId: string, eventId: string): Promise<string> {
    const token = getToken();
    const headers = new Headers();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    let response: Response;
    try {
      response = await fetch(
        `${API_BASE}/api/v1/news/runs/${encodeURIComponent(runId)}/drafts/${encodeURIComponent(eventId)}/markdown`,
        { headers },
      );
    } catch {
      throw new ApiError(
        0,
        'Cannot reach the Winnie API. Check that the server is running and reachable.',
      );
    }
    if (response.status === 401 && token) {
      unauthorizedHandler?.();
    }
    if (!response.ok) {
      throw new ApiError(
        response.status,
        `Draft export failed with HTTP ${response.status}.`,
      );
    }
    return response.text();
  },

  deleteMeeting(meetingId: string): Promise<void> {
    return request<void>(`/api/v1/meetings/${meetingId}`, { method: 'DELETE' });
  },

  async exportMeeting(
    meetingId: string,
    format: 'markdown' | 'txt',
  ): Promise<{ blob: Blob; filename: string }> {
    const token = getToken();
    const headers = new Headers();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }

    let response: Response;
    try {
      response = await fetch(
        `${API_BASE}/api/v1/meetings/${meetingId}/export?format=${format}`,
        { headers },
      );
    } catch {
      throw new ApiError(
        0,
        'Cannot reach the Winnie API. Check that the server is running and reachable.',
      );
    }

    if (response.status === 401 && token) {
      unauthorizedHandler?.();
    }
    if (!response.ok) {
      let payload: unknown = null;
      try {
        payload = await response.json();
      } catch {
        // Ignore a non-JSON error body.
      }
      throw new ApiError(
        response.status,
        describeDetail(payload, `Export failed with HTTP ${response.status}.`),
      );
    }

    return {
      blob: await response.blob(),
      filename: parseFilename(
        response.headers.get('Content-Disposition'),
        `meeting.${format === 'markdown' ? 'md' : 'txt'}`,
      ),
    };
  },

  // -- mailbox settings -------------------------------------------------

  mailSettings(): Promise<MailSettings> {
    return request<MailSettings>('/api/v1/settings/mail');
  },

  saveMailSettings(payload: MailSettingsInput): Promise<MailSettings> {
    return request<MailSettings>('/api/v1/settings/mail', {
      method: 'PUT',
      body: payload,
    });
  },

  testMail(target: MailTestTarget): Promise<MailTestResult> {
    return request<MailTestResult>('/api/v1/settings/mail/test', {
      method: 'POST',
      body: { target },
    });
  },

  sendMailTest(payload: { subject?: string; body?: string; to?: string }): Promise<MailSendResult> {
    return request<MailSendResult>('/api/v1/settings/mail/send', {
      method: 'POST',
      body: payload,
    });
  },

  mailFolders(): Promise<MailFolderList> {
    return request<MailFolderList>('/api/v1/mail/folders');
  },

  syncMail(): Promise<MailSyncResult> {
    return request<MailSyncResult>('/api/v1/mail/sync', { method: 'POST' });
  },

  mailMessages(
    params: { folder?: string; q?: string; unread?: boolean; limit?: number; offset?: number } = {},
  ): Promise<MailCachedMessage[]> {
    return request(
      `/api/v1/mail/messages${queryString({
        folder: params.folder,
        q: params.q,
        unread: params.unread,
        limit: params.limit,
        offset: params.offset,
      })}`,
    );
  },

  mailMessage(id: string): Promise<MailCachedMessage> {
    return request<MailCachedMessage>(`/api/v1/mail/messages/${id}`);
  },

  // -- phone data ------------------------------------------------------

  proactiveItems(
    params: { status?: string; kind?: string; limit?: number } = {},
  ): Promise<ProactiveItem[]> {
    return request(
      `/api/v1/proactive/items${queryString({
        status: params.status,
        kind: params.kind,
        limit: params.limit,
      })}`,
    );
  },

  proactiveStatus(): Promise<ProactiveStatus> {
    return request('/api/v1/proactive/status');
  },

  proactiveScan(): Promise<{ created: number }> {
    return request('/api/v1/proactive/scan', { method: 'POST' });
  },

  proactiveTest(channel = ''): Promise<{
    delivered: boolean;
    channel?: string;
    receipt?: string;
    error?: string;
    channels?: ProactiveChannelAttempt[];
    item: ProactiveItem;
  }> {
    return request('/api/v1/proactive/test', {
      method: 'POST',
      body: channel ? { channel } : {},
    });
  },

  proactiveAck(id: string): Promise<ProactiveItem> {
    return request(`/api/v1/proactive/items/${id}/ack`, {
      method: 'POST',
      body: { via: 'console' },
    });
  },

  proactiveSnooze(id: string, minutes = 60): Promise<ProactiveItem> {
    return request(`/api/v1/proactive/items/${id}/snooze`, {
      method: 'POST',
      body: { minutes },
    });
  },

  proactiveMute(id: string): Promise<ProactiveItem> {
    return request(`/api/v1/proactive/items/${id}/mute`, { method: 'POST' });
  },

  phoneSummary(): Promise<PhoneSummary> {
    return request<PhoneSummary>('/api/v1/phone/summary');
  },

  phoneDevices(): Promise<PhoneDevice[]> {
    return request<PhoneDevice[]>('/api/v1/phone/devices');
  },

  phoneCalendar(
    params: PhoneRangeQuery & { q?: string } = {},
  ): Promise<PhoneCalendarEvent[]> {
    return request(
      `/api/v1/phone/calendar${queryString({
        since: params.since,
        until: params.until,
        q: params.q,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneCalls(
    params: PhoneRangeQuery & { direction?: string; q?: string } = {},
  ): Promise<PhoneCall[]> {
    return request(
      `/api/v1/phone/calls${queryString({
        since: params.since,
        until: params.until,
        direction: params.direction,
        q: params.q,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneMessages(
    params: PhoneRangeQuery & {
      address?: string;
      excludeAddresses?: string[];
      hideServiceNumbers?: boolean;
      origin?: string;
      direction?: string;
      q?: string;
      unreadOnly?: boolean;
    } = {},
  ): Promise<PhoneMessage[]> {
    return request(
      `/api/v1/phone/messages${queryString({
        since: params.since,
        until: params.until,
        address: params.address,
        exclude_addresses: params.excludeAddresses,
        hide_service_numbers: params.hideServiceNumbers ? 'true' : undefined,
        origin: params.origin,
        direction: params.direction,
        q: params.q,
        unread_only: params.unreadOnly ? 'true' : undefined,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneMessageSenders(
    params: PhoneRangeQuery & {
      hideServiceNumbers?: boolean;
      origin?: string;
    } = {},
  ): Promise<PhoneMessageSender[]> {
    return request(
      `/api/v1/phone/messages/senders${queryString({
        since: params.since,
        until: params.until,
        hide_service_numbers: params.hideServiceNumbers ? 'true' : undefined,
        origin: params.origin,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneMessageThread(
    params: { address: string; deviceId?: string; limit?: number },
  ): Promise<PhoneMessage[]> {
    return request(
      `/api/v1/phone/messages/thread${queryString({
        address: params.address,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneContacts(
    params: PhoneRangeQuery & { q?: string } = {},
  ): Promise<PhoneContact[]> {
    return request(
      `/api/v1/phone/contacts${queryString({
        q: params.q,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneNotifications(
    params: PhoneRangeQuery & { app?: string; q?: string } = {},
  ): Promise<PhoneNotification[]> {
    return request(
      `/api/v1/phone/notifications${queryString({
        since: params.since,
        until: params.until,
        app: params.app,
        q: params.q,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  geocodePhoneLocations(params: PhoneRangeQuery = {}): Promise<PhoneGeocodeResult> {
    return request(
      `/api/v1/phone/locations/geocode${queryString({
        since: params.since,
        until: params.until,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
      { method: 'POST' },
    );
  },

  phoneLocations(params: PhoneRangeQuery = {}): Promise<PhoneLocation[]> {
    return request(
      `/api/v1/phone/locations${queryString({
        since: params.since,
        until: params.until,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneApps(
    params: PhoneRangeQuery & { q?: string } = {},
  ): Promise<PhoneApp[]> {
    return request(
      `/api/v1/phone/apps${queryString({
        q: params.q,
        device_id: params.deviceId,
        limit: params.limit,
      })}`,
    );
  },

  phoneCommands(status = '', limit = 100): Promise<PhoneCommand[]> {
    return request(`/api/v1/phone/commands${queryString({ status, limit })}`);
  },

  phoneSearch(query: string, limit = 30): Promise<PhoneSearchResponse> {
    return request(`/api/v1/phone/search${queryString({ q: query, limit })}`);
  },

  wipePhoneDevice(deviceId: string): Promise<{ removed: number }> {
    return request(`/api/v1/phone/devices/${deviceId}/data`, {
      method: 'DELETE',
    });
  },

  revokePhoneDevice(deviceId: string): Promise<void> {
    return request<void>(`/api/v1/phone/devices/${deviceId}`, {
      method: 'DELETE',
    });
  },

  restorePhoneDevice(deviceId: string): Promise<PhoneDevice> {
    return request<PhoneDevice>(`/api/v1/phone/devices/${deviceId}/restore`, {
      method: 'POST',
    });
  },

  // -- projects ---------------------------------------------------------

  projects(params: { status?: string; include_archived?: boolean } = {}): Promise<ProjectList> {
    return request<ProjectList>(`/api/v1/projects${queryString(params)}`);
  },

  project(projectId: string): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}`);
  },

  createProject(payload: ProjectInput): Promise<Project> {
    return request<Project>('/api/v1/projects', { method: 'POST', body: payload });
  },

  updateProject(
    projectId: string,
    payload: Partial<ProjectInput> & { status?: string },
  ): Promise<Project> {
    return request<Project>(`/api/v1/projects/${projectId}`, {
      method: 'PATCH',
      body: payload,
    });
  },

  updateProjectDocuments(
    projectId: string,
    payload: Partial<ProjectDocuments>,
  ): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/documents`, {
      method: 'PATCH',
      body: payload,
    });
  },

  projectMemos(projectId: string): Promise<ProjectMemoSummary[]> {
    return request<ProjectMemoSummary[]>(`/api/v1/projects/${projectId}/memos`);
  },

  projectMemo(projectId: string, memoId: string): Promise<ProjectMemo> {
    return request<ProjectMemo>(
      `/api/v1/projects/${projectId}/memos/${memoId}`,
    );
  },

  createProjectMemo(
    projectId: string,
    payload: { title: string; body?: string },
  ): Promise<ProjectMemo> {
    return request<ProjectMemo>(`/api/v1/projects/${projectId}/memos`, {
      method: 'POST',
      body: payload,
    });
  },

  updateProjectMemo(
    projectId: string,
    memoId: string,
    payload: { title?: string; body?: string },
  ): Promise<ProjectMemo> {
    return request<ProjectMemo>(
      `/api/v1/projects/${projectId}/memos/${memoId}`,
      { method: 'PATCH', body: payload },
    );
  },

  deleteProjectMemo(projectId: string, memoId: string): Promise<void> {
    return request<void>(`/api/v1/projects/${projectId}/memos/${memoId}`, {
      method: 'DELETE',
    });
  },

  projectLessons(projectId: string): Promise<ProjectLessonSummary[]> {
    return request<ProjectLessonSummary[]>(
      `/api/v1/projects/${projectId}/lessons`,
    );
  },

  projectLesson(projectId: string, lessonId: string): Promise<ProjectLesson> {
    return request<ProjectLesson>(
      `/api/v1/projects/${projectId}/lessons/${lessonId}`,
    );
  },

  createProjectLesson(
    projectId: string,
    payload: { slug: string; title: string; body?: string },
  ): Promise<ProjectLesson> {
    return request<ProjectLesson>(`/api/v1/projects/${projectId}/lessons`, {
      method: 'POST',
      body: payload,
    });
  },

  updateProjectLesson(
    projectId: string,
    lessonId: string,
    payload: { title?: string; body?: string },
  ): Promise<ProjectLesson> {
    return request<ProjectLesson>(
      `/api/v1/projects/${projectId}/lessons/${lessonId}`,
      { method: 'PATCH', body: payload },
    );
  },

  deleteProjectLesson(projectId: string, lessonId: string): Promise<void> {
    return request<void>(
      `/api/v1/projects/${projectId}/lessons/${lessonId}`,
      { method: 'DELETE' },
    );
  },

  deleteProject(projectId: string): Promise<void> {
    return request<void>(`/api/v1/projects/${projectId}`, { method: 'DELETE' });
  },

  createProjectGroup(projectId: string, payload: ProjectGroupInput): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/groups`, {
      method: 'POST',
      body: payload,
    });
  },

  updateProjectGroup(
    projectId: string,
    groupId: string,
    payload: Partial<ProjectGroupInput> & { status?: string },
  ): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/groups/${groupId}`, {
      method: 'PATCH',
      body: payload,
    });
  },

  deleteProjectGroup(projectId: string, groupId: string): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/groups/${groupId}`, {
      method: 'DELETE',
    });
  },

  reorderProjectGroups(projectId: string, ids: string[]): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/groups/reorder`, {
      method: 'POST',
      body: { ids },
    });
  },

  createProjectTask(projectId: string, payload: ProjectTaskInput): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/tasks`, {
      method: 'POST',
      body: payload,
    });
  },

  updateProjectTask(
    projectId: string,
    taskId: string,
    payload: Partial<ProjectTaskInput> & { status?: string },
  ): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/tasks/${taskId}`, {
      method: 'PATCH',
      body: payload,
    });
  },

  deleteProjectTask(projectId: string, taskId: string): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/tasks/${taskId}`, {
      method: 'DELETE',
    });
  },

  reorderProjectTasks(
    projectId: string,
    groupId: string | null,
    ids: string[],
  ): Promise<ProjectBoard> {
    return request<ProjectBoard>(`/api/v1/projects/${projectId}/tasks/reorder`, {
      method: 'POST',
      body: { group_id: groupId, ids },
    });
  },

  projectTask(projectId: string, taskId: string): Promise<ProjectTaskDetail> {
    return request<ProjectTaskDetail>(`/api/v1/projects/${projectId}/tasks/${taskId}`);
  },

  projectTrash(projectId: string): Promise<ProjectTrash> {
    return request<ProjectTrash>(`/api/v1/projects/${projectId}/trash`);
  },

  restoreProjectTask(projectId: string, taskId: string): Promise<ProjectBoard> {
    return request<ProjectBoard>(
      `/api/v1/projects/${projectId}/tasks/${taskId}/restore`,
      { method: 'POST' },
    );
  },

  purgeProjectTrash(projectId: string): Promise<{ purged: number; retention_days: number }> {
    return request<{ purged: number; retention_days: number }>(
      `/api/v1/projects/${projectId}/trash/purge`,
      { method: 'POST' },
    );
  },

  addProjectTaskComment(
    projectId: string,
    taskId: string,
    body: string,
  ): Promise<ProjectComment> {
    return request<ProjectComment>(
      `/api/v1/projects/${projectId}/tasks/${taskId}/comments`,
      { method: 'POST', body: { body } },
    );
  },

  allProjectTasks(
    params: {
      project?: string;
      status?: 'open' | 'done' | 'all';
      label?: string[];
      priority?: string;
      due_before?: string;
      search?: string;
      limit?: number;
    } = {},
  ): Promise<ProjectTaskPage> {
    return request<ProjectTaskPage>(`/api/v1/tasks${queryString(params)}`);
  },

  projectLabels(): Promise<{ labels: ProjectLabel[] }> {
    return request<{ labels: ProjectLabel[] }>('/api/v1/labels');
  },

  // -- error collection -------------------------------------------------

  errorSummary(): Promise<ErrorSummary> {
    return request<ErrorSummary>('/api/v1/errors/summary');
  },

  errors(
    params: {
      status?: string;
      service?: string;
      source?: string;
      query?: string;
      limit?: number;
      offset?: number;
    } = {},
  ): Promise<ErrorIncidentList> {
    return request<ErrorIncidentList>(`/api/v1/errors${queryString(params)}`);
  },

  setErrorStatus(id: string, status: string): Promise<ErrorIncident> {
    return request<ErrorIncident>(
      `/api/v1/errors/${encodeURIComponent(id)}/status`,
      { method: 'POST', body: { status } },
    );
  },

  diagnoseError(id: string): Promise<ErrorIncident> {
    return request<ErrorIncident>(
      `/api/v1/errors/${encodeURIComponent(id)}/diagnose`,
      { method: 'POST' },
    );
  },
};
