import { NgTemplateOutlet } from '@angular/common';
import { afterNextRender, Component, computed, effect, inject, Injector, signal } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { lessonReturnField, saveLessonStep } from './desk-learning-state';
import { moistureHeadline, outcomes } from './guidance';
import type { Advice, Draft, FieldView, GroundMoisture, InspectionRequest, Outcome } from './guidance';

const route = '/api/workstation/guided';
const practiceField = 'R11';
const savedActorKey = 'agropulse.guided.actor';
const pendingInspectionKey = 'agropulse.guided.pending.v1';
const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'long', timeZone: 'Europe/Moscow' });
const visitDateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short' });
const indexFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3, signDisplay: 'exceptZero' });

class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, fallback: string, init?: RequestInit): Promise<T> {
  const timeout = AbortSignal.timeout(20_000);
  const signal = init?.signal ? AbortSignal.any([init.signal, timeout]) : timeout;
  const response = await fetch(path, { ...init, signal });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body && typeof body === 'object' && 'error' in body ? body.error : null;
    throw new ApiError(response.status, typeof error === 'string' && error.trim() ? error : fallback);
  }
  if (!body || typeof body !== 'object') throw new Error(fallback);
  return body as T;
}

type AdviceState = {
  path: string;
  revision: number;
} & ({ status: 'ready'; value: Advice } | { status: 'error' | 'stale' });

function savedActor(): string {
  try {
    return localStorage.getItem(savedActorKey) ?? '';
  } catch {
    return '';
  }
}

function toLocalInput(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate()) +
    'T' + pad(date.getHours()) + ':' + pad(date.getMinutes());
}

function observationDate(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime()) || toLocalInput(date) !== value || date.getFullYear() < 2000) return null;
  return date.getTime() <= Date.now() ? date : null;
}

function emptyDraft(actor = ''): Draft {
  return { actor, observedLocal: toLocalInput(new Date()), outcome: null, groundMoisture: null, notes: '', confirmed: false };
}

function restorePending(): InspectionRequest | null {
  try {
    const body = JSON.parse(sessionStorage.getItem(pendingInspectionKey) ?? 'null') as InspectionRequest | null;
    if (!body || typeof body.requestId !== 'string' || !/^[0-9a-f]{32}$/.test(body.requestId) ||
        typeof body.fieldId !== 'string' || !/^[a-zA-Z0-9_-]{1,120}$/.test(body.fieldId) ||
        (body.evidenceVersion !== null && (typeof body.evidenceVersion !== 'string' || body.evidenceVersion.length > 200)) ||
        typeof body.actor !== 'string' || !body.actor.trim() || body.actor.length > 100 ||
        typeof body.observedAt !== 'string' || !Number.isFinite(Date.parse(body.observedAt)) ||
        !outcomes.some(option => option.value === body.outcome) ||
        ![null, 'dry', 'normal', 'wet'].includes(body.groundMoisture) ||
        (body.outcome === 'not_checked' && body.groundMoisture !== null) ||
        typeof body.notes !== 'string' || body.notes.length > 1000 || body.confirmed !== true) {
      return null;
    }
    const { requestId, fieldId, evidenceVersion, actor, observedAt, outcome, groundMoisture, notes, confirmed } = body;
    return { requestId, fieldId, evidenceVersion, actor, observedAt, outcome, groundMoisture, notes, confirmed };
  } catch {
    return null;
  }
}

function updateStoredPending(body: InspectionRequest | null): void {
  try {
    if (body) sessionStorage.setItem(pendingInspectionKey, JSON.stringify(body));
    else sessionStorage.removeItem(pendingInspectionKey);
  } catch { /* Retry state remains available in the page if storage is blocked. */ }
}

function draftFor(body: InspectionRequest): Draft {
  return { actor: body.actor, observedLocal: toLocalInput(new Date(body.observedAt)), outcome: body.outcome, groundMoisture: body.groundMoisture, notes: body.notes, confirmed: body.confirmed };
}
@Component({
  selector: 'agro-guided',
  imports: [NgTemplateOutlet],
  templateUrl: './app.html',
})
class GuidedScouting {
  private readonly injector = inject(Injector);
  protected readonly outcomeOptions = outcomes;
  protected readonly moistureHeadline = moistureHeadline;
  protected readonly training = signal(false);
  protected readonly demoLaunch: boolean;
  protected readonly lessonDemo: boolean;
  private readonly exerciseField = signal<FieldView | null>(null);
  private readonly exerciseLoading = signal(false);
  private readonly exerciseLoadError = signal('');
  private readonly adviceRevision = signal(0);
  private readonly adviceResponse = signal<AdviceState | null>(null);
  protected readonly liveField = signal<FieldView | null>(null);
  protected readonly selectedField = signal('');
  protected readonly loading = signal(true);
  protected readonly loadError = signal('');
  protected readonly imageError = signal(false);
  protected readonly busy = signal(false);
  protected readonly pending = signal(restorePending());
  protected readonly saveError = signal(this.pending() ? 'Журнал ещё не подтвердил эту запись. Повторите сохранение.' : '');
  protected readonly saved = signal<{ field: string; fieldId: string; id: string } | null>(null);
  protected readonly practiced = signal(false);
  protected readonly checkedForm = signal(false);
  private readonly workDraft = signal(emptyDraft(savedActor()));
  private readonly exerciseDraft = signal(emptyDraft());
  private readonly fieldDrafts = new Map<string, Draft>();
  private latestFieldRequest = 0;
  private requestedField = '';

  protected readonly view = computed(() => this.training() ? this.exerciseField() : this.liveField());
  protected readonly fieldLoading = computed(() => this.training() ? this.exerciseLoading() : this.loading());
  protected readonly fieldLoadError = computed(() => this.training() ? this.exerciseLoadError() : this.loadError());
  protected readonly draft = computed(() => this.training() ? this.exerciseDraft() : this.workDraft());
  private readonly advicePath = computed(() => {
    const view = this.view();
    if (this.fieldLoading() || this.fieldLoadError() || !view) return '';
    const draft = this.draft();
    const params = new URLSearchParams({ fid: view.field.id, version: view.satellite?.version ?? '' });
    if (draft.outcome) params.set('outcome', draft.outcome);
    if (draft.groundMoisture && draft.outcome !== 'not_checked') params.set('ground', draft.groundMoisture);
    return route + '/advice?' + params.toString();
  });
  protected readonly adviceState = computed(() => {
    const path = this.advicePath();
    if (!path) {
      return this.fieldLoading() ? { status: 'loading' as const } : { status: 'unavailable' as const };
    }
    const response = this.adviceResponse();
    return response?.path === path && response.revision === this.adviceRevision()
      ? response
      : { status: 'loading' as const };
  });
  protected readonly hasOutcomeError = computed(() => this.checkedForm() && !this.draft().outcome);
  protected readonly hasActorError = computed(() => this.checkedForm() && !this.training() && !this.draft().actor.trim());
  protected readonly hasDateError = computed(() => this.checkedForm() && !this.training() && !observationDate(this.draft().observedLocal));
  protected readonly hasConfirmationError = computed(() => this.checkedForm() && !this.training() && !this.draft().confirmed);
  protected readonly formLocked = computed(() =>
    this.busy() || (!this.training() && (this.loading() || !!this.loadError() || !!this.pending())),
  );

  constructor() {
    const hash = new URLSearchParams(location.hash.slice(1));
    const linkedField = hash.get('fid') ?? '';
    const field = /^R(?:0[1-9]|1[0-9]|2[0-7])$/.test(linkedField) ? linkedField : undefined;
    const search = new URLSearchParams(location.search);
    this.demoLaunch = search.get('demo') === '1' || hash.get('demo') === '1';
    this.lessonDemo = this.demoLaunch && location.hash === '#lesson';
    this.training.set(this.demoLaunch);
    if (this.demoLaunch) void this.loadExercise();
    else void this.loadField(this.pending()?.fieldId ?? field);

    effect(onCleanup => {
      const path = this.advicePath();
      const revision = this.adviceRevision();
      if (!path) return;
      const controller = new AbortController();
      onCleanup(() => controller.abort());
      void this.fetchAdvice(path, revision, controller.signal);
    });
  }

  private async fetchAdvice(path: string, revision: number, signal: AbortSignal): Promise<void> {
    try {
      const value = await request<Advice>(path, 'Не удалось получить подсказку.', { signal });
      if (!signal.aborted) {
        this.keepFocusInView(() => this.adviceResponse.set({ path, revision, status: 'ready', value }));
      }
    } catch (error) {
      if (!signal.aborted) {
        const status = error instanceof ApiError && error.status === 409 ? 'stale' : 'error';
        this.adviceResponse.set({ path, revision, status });
      }
    }
  }

  private keepFocusInView(update: () => void): void {
    const focused = document.activeElement;
    const scrollTop = window.scrollY;
    const before = focused?.getBoundingClientRect();
    update();
    if (!(focused instanceof HTMLElement) || !focused.closest('.inspection') || !before ||
        before.bottom <= 0 || before.top >= window.innerHeight) return;
    afterNextRender(() => {
      if (document.activeElement !== focused || window.scrollY !== scrollTop) return;
      const bounds = focused.getBoundingClientRect();
      if (bounds.bottom > window.innerHeight || bounds.top < 0) focused.scrollIntoView({ block: 'nearest' });
    }, { injector: this.injector });
  }

  protected async retryAdvice(event: Event): Promise<void> {
    const stale = this.adviceState().status === 'stale';
    document.getElementById('advice-title')?.focus();
    if (event.currentTarget instanceof HTMLButtonElement) event.currentTarget.disabled = true;
    this.adviceRevision.update(revision => revision + 1);
    if (stale) {
      if (this.training()) await this.loadExercise();
      else await this.loadField();
    }
  }

  protected skipToContent(event: Event): void {
    const content = document.getElementById('content');
    if (!content) return;
    event.preventDefault();
    content.focus({ preventScroll: true });
    content.scrollIntoView({ block: 'start' });
  }

  protected fieldChanged(event: Event): void {
    const id = (event.target as HTMLSelectElement).value;
    const previous = this.liveField();
    if (previous) {
      if (this.saved()) {
        this.fieldDrafts.delete(previous.field.id);
        this.workDraft.set(emptyDraft(this.workDraft().actor));
      } else {
        this.fieldDrafts.set(previous.field.id, this.workDraft());
      }
    }
    this.saved.set(null);
    this.checkedForm.set(false);
    this.saveError.set('');
    void this.loadField(id);
  }

  protected async retryField(event: Event): Promise<void> {
    const retryButton = event.currentTarget;
    if (this.training()) {
      document.getElementById('observation-title')?.focus();
      await this.loadExercise();
      return;
    }
    await this.loadField(this.requestedField);
    requestAnimationFrame(() => {
      const focused = document.activeElement;
      if (!this.training() && !this.loading() && !this.loadError() &&
          (focused === document.body || focused === retryButton)) {
        document.getElementById('field')?.focus();
      }
    });
  }

  private async loadField(id = this.liveField()?.field.id ?? ''): Promise<void> {
    this.requestedField = id;
    this.selectedField.set(id || this.liveField()?.field.id || '');
    const requestNumber = ++this.latestFieldRequest;
    this.loading.set(true);
    this.loadError.set('');
    try {
      const data = await this.fetchField(id);
      if (requestNumber !== this.latestFieldRequest) return;
      if (data.field.id !== this.liveField()?.field.id) {
        const pending = this.pending();
        this.workDraft.set(pending?.fieldId === data.field.id
          ? draftFor(pending)
          : this.fieldDrafts.get(data.field.id) ?? emptyDraft(this.workDraft().actor));
      }
      this.liveField.set(data);
      this.selectedField.set(data.field.id);
      this.imageError.set(false);
    } catch {
      if (requestNumber !== this.latestFieldRequest) return;
      this.loadError.set('Не удалось загрузить данные поля. Проверьте, что AgroPulse запущен, и повторите.');
    } finally {
      if (requestNumber === this.latestFieldRequest) this.keepFocusInView(() => this.loading.set(false));
    }
  }

  private fetchField(id: string): Promise<FieldView> {
    return request<FieldView>(id ? route + '?fid=' + encodeURIComponent(id) : route, 'Не удалось загрузить поле.');
  }

  private async loadExercise(): Promise<void> {
    this.exerciseLoading.set(true);
    this.exerciseLoadError.set('');
    try {
      this.exerciseField.set(await this.fetchField(practiceField));
      this.imageError.set(false);
    } catch {
      this.exerciseField.set(null);
      this.exerciseLoadError.set('Не удалось загрузить снимки учебного поля. Повторите загрузку.');
    } finally {
      this.keepFocusInView(() => this.exerciseLoading.set(false));
    }
  }

  protected setTraining(event: Event): void {
    if (this.demoLaunch) return;
    const enabled = (event.target as HTMLInputElement).checked;
    this.training.set(enabled);
    this.checkedForm.set(false);
    this.imageError.set(false);
    if (enabled && !this.exerciseField() && !this.exerciseLoading()) void this.loadExercise();
  }

  protected setDraft(change: Partial<Draft>): void {
    const active = this.training() ? this.exerciseDraft : this.workDraft;
    active.update(draft => ({ ...draft, ...change }));
  }

  protected selectOutcome(outcome: Outcome): void {
    const groundMoisture = outcome === 'not_checked' ? null : this.draft().groundMoisture;
    this.setDraft({ outcome, groundMoisture, confirmed: false });
  }
  protected groundChanged(event: Event): void {
    const value = (event.target as HTMLSelectElement).value as GroundMoisture | '';
    this.setDraft({ groundMoisture: value || null });
  }

  protected value(event: Event): string {
    return (event.target as HTMLInputElement | HTMLTextAreaElement).value;
  }

  protected checked(event: Event): boolean {
    return (event.target as HTMLInputElement).checked;
  }

  protected dateLabel(date: string): string {
    const instant = new Date(date);
    return Number.isFinite(instant.getTime()) ? dateFormat.format(instant) : date;
  }

  protected localDateLabel(value: string): string {
    const instant = new Date(value);
    return Number.isFinite(instant.getTime()) ? visitDateFormat.format(instant) : 'По времени устройства.';
  }

  protected indexLabel(value: number): string {
    return indexFormat.format(value);
  }

  protected coverageLabel(value: number): string {
    return Math.round(value).toLocaleString('ru-RU');
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.formLocked()) return;
    this.checkedForm.set(true);
    const draft = this.draft();

    if (!draft.outcome) {
      this.focus('first-outcome');
      return;
    }
    if (this.training()) {
      this.practiced.set(true);
      if (this.lessonDemo) saveLessonStep(4);
      this.focus('training-success');
      return;
    }

    if (!draft.actor.trim()) {
      this.focus('actor');
      return;
    }
    const observedAt = observationDate(draft.observedLocal);
    if (!observedAt) {
      this.focus('observed-at');
      return;
    }
    if (!draft.confirmed) {
      this.focus('visit-confirmed');
      return;
    }
    const field = this.liveField();
    if (!field) return;
    const body: InspectionRequest = {
      requestId: crypto.randomUUID().replaceAll('-', ''),
      fieldId: field.field.id,
      evidenceVersion: field.satellite?.version ?? null,
      actor: draft.actor.trim(),
      observedAt: observedAt.toISOString(),
      outcome: draft.outcome,
      groundMoisture: draft.outcome === 'not_checked' ? null : draft.groundMoisture,
      notes: draft.notes.trim(),
      confirmed: draft.confirmed,
    };
    this.setPending(body);
    await this.send(body);
  }

  protected async retrySave(): Promise<void> {
    const body = this.pending();
    if (body && !this.busy()) await this.send(body);
  }

  private async send(body: InspectionRequest): Promise<void> {
    let field = this.liveField();
    if (!field || field.field.id !== body.fieldId) return;
    this.busy.set(true);
    this.saveError.set('');
    const submit = (token: string) => request<{ id: string }>(
      route + '/inspections',
      'Не удалось сохранить осмотр.',
      { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Field-Token': token }, body: JSON.stringify(body) },
    );

    try {
      let result: { id: string };
      try {
        result = await submit(field.token);
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 403) throw error;
        field = await this.fetchField(body.fieldId);
        this.liveField.set(field);
        result = await submit(field.token);
      }
      if (!result.id) throw new Error('Журнал не подтвердил сохранение.');
      try {
        localStorage.setItem(savedActorKey, body.actor);
      } catch { /* The recorded visit is already stored in the journal. */ }
      this.saved.set({ id: result.id, field: field.field.label, fieldId: field.field.id });
      this.setPending(null);
      this.checkedForm.set(false);
      this.focus('save-success');
    } catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        this.setPending(null);
        if (error.status === 409 || /архив|съёмк|спутник|снимки обновились/i.test(error.message)) await this.loadField(body.fieldId);
        this.saveError.set(error.message);
      } else {
        this.saveError.set('Журнал не подтвердил сохранение. Повторите отправку. Запись сохранится один раз.');
      }
      this.focus('save-error');
    } finally {
      this.busy.set(false);
    }
  }

  private setPending(body: InspectionRequest | null): void {
    this.pending.set(body);
    updateStoredPending(body);
  }

  protected journalUrl(fieldId: string): string {
    return '/scouting/inspections?field=' + encodeURIComponent(fieldId);
  }

  protected deskUrl(): string {
    const field = this.lessonDemo ? lessonReturnField() : this.view()?.field.id ?? 'R11';
    return '/workstation/desk/?fid=' + encodeURIComponent(field) + (this.lessonDemo ? '#obuchenie' : '');
  }

  protected startAgain(): void {
    if (this.training()) {
      this.exerciseDraft.set(emptyDraft());
      this.practiced.set(false);
    } else {
      this.workDraft.set(emptyDraft(this.workDraft().actor));
      this.saved.set(null);
    }
    this.checkedForm.set(false);
    this.focus('first-outcome');
  }

  private focus(id: string): void {
    requestAnimationFrame(() => document.getElementById(id)?.focus());
  }
}

if (location.pathname === '/workstation/desk/') {
  void import('./desk').then(({ AgroDesk }) => bootstrapApplication(AgroDesk));
} else {
  void bootstrapApplication(GuidedScouting);
}
