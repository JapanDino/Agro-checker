import { NgTemplateOutlet } from '@angular/common';
import { afterNextRender, Component, computed, DestroyRef, inject, Injector, signal } from '@angular/core';
import { DeskLearning } from './desk-learning';
import { saveLessonReturnField } from './desk-learning-state';
import {
  dateInputValue, deskModes, fieldPattern, initialDeskMode, pendingOuting, storeDeskMode,
  storePendingOuting, validOutingDate, type DeskMode, type DeskRadar, type DeskRadarComparison, type DeskRadarNotice, type DeskSatelliteStatus,
  type DeskSummary, type FieldPassport, type OutingRequest,
} from './desk-workflows';

type DeskTab = 'today' | 'fields' | 'record' | 'notices';
type Feedback = 'checking' | 'confirmed' | 'false_alarm' | 'later';
type Metric = 'ndvi' | 'ndmi';
type DeskRead = 'normal' | 'archive' | 'radar-recovery';

interface Field { id: string; label: string }
interface Observation { date: string; ndvi: number | null; ndmi: number | null }
interface Notice {
  id: string;
  fieldId: string;
  fieldLabel: string;
  title: string;
  reason: string;
  action: string;
  date: string;
  feedback: Feedback | null;
  feedbackVersion: string | null;
  fresh?: boolean;
  expiresAt?: string | null;
  comparisonUrl?: string;
}
interface FeedbackResult { id: string; feedback: Feedback; feedbackVersion: string }
interface DeskData {
  token: string;
  fields: Field[];
  field: Field;
  series: Observation[];
  archiveVersion?: string;
  latestUsableAt?: string | null;
  nextFromInspection?: { date: string; action: string; reason: string } | null;
  notices: Notice[];
  radarNotice?: DeskRadarNotice | null;
  radarVersion?: string | null;
}
interface Point { x: number; y: number; date: string }
interface Chart {
  paths: string[];
  points: Point[];
  ticks: { label: string; y: number }[];
  firstDate: string;
  lastDate: string;
  latest: { date: string; value: number };
}

const deskApi = '/api/workstation/desk';
const satelliteApi = deskApi + '/satellite';
const radarApi = deskApi + '/radar';
const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'long', timeZone: 'UTC' });
const archiveCheckFormat = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow',
});
const shortDateFormat = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit', month: '2-digit', year: '2-digit', timeZone: 'UTC',
});
const valueFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 3, minimumFractionDigits: 2 });
const areaFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });
const measurementFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
const tabList: { id: DeskTab; name: string }[] = [
  { id: 'today', name: 'Сегодня' },
  { id: 'fields', name: 'Поля' },
  { id: 'record', name: 'Внести данные' },
  { id: 'notices', name: 'Уведомления' },
];
const choices: { id: Feedback; label: string; status: string }[] = [
  { id: 'checking', label: 'Возьму в работу', status: 'В работе' },
  { id: 'confirmed', label: 'Подтвердилось', status: 'Подтвердилось' },
  { id: 'false_alarm', label: 'Ложный сигнал', status: 'Ложный сигнал' },
  { id: 'later', label: 'Отложить', status: 'Отложено' },
];

function usable(value: number | null): value is number {
  return value !== null && Number.isFinite(value);
}

function makeChart(series: Observation[], key: Metric): Chart | null {
  const samples = series
    .map(item => ({ date: item.date, time: Date.parse(item.date), value: item[key] }))
    .filter(item => Number.isFinite(item.time))
    .sort((left, right) => left.time - right.time);
  const observations = samples.filter(item => usable(item.value));
  const latest = observations.at(-1);
  if (!latest || !usable(latest.value)) return null;

  const values = observations.map(item => item.value!);
  const low = Math.max(-1, Math.floor(Math.min(...values) * 10) / 10 - 0.05);
  const high = Math.min(1, Math.ceil(Math.max(...values) * 10) / 10 + 0.05);
  const first = samples[0];
  const last = samples[samples.length - 1];
  const span = last.time - first.time;
  const y = (value: number) => 123 - 108 * (value - low) / (high - low);
  const paths: string[] = [];
  const points: Point[] = [];
  let segment: string[] = [];

  for (const item of samples) {
    if (!usable(item.value)) {
      if (segment.length > 1) paths.push(segment.join(' '));
      segment = [];
      continue;
    }
    const x = span ? 54 + 486 * (item.time - first.time) / span : 297;
    const valueY = y(item.value);
    points.push({ x, y: valueY, date: item.date });
    segment.push(x.toFixed(2) + ',' + valueY.toFixed(2));
  }
  if (segment.length > 1) paths.push(segment.join(' '));
  return {
    paths, points,
    ticks: [high, (low + high) / 2, low].map(value => ({ label: valueFormat.format(value), y: y(value) })),
    firstDate: first.date,
    lastDate: last.date,
    latest: { date: latest.date, value: latest.value },
  };
}

class DeskHttpError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

async function deskRequest<T>(url: string, fallback: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...options, signal: AbortSignal.timeout(15_000) });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok || !body || typeof body !== 'object') {
    const error = body && typeof body === 'object' && 'error' in body ? body.error : null;
    throw new DeskHttpError(response.status, typeof error === 'string' && error.trim() ? error : fallback);
  }
  return body as T;
}

@Component({ selector: 'agro-guided', imports: [DeskLearning, NgTemplateOutlet], templateUrl: './desk.html' })
export class AgroDesk {
  private readonly injector = inject(Injector);
  protected readonly learning = signal(location.hash === '#obuchenie');
  protected readonly tabs = tabList;
  protected readonly modes = deskModes;
  protected readonly mode = signal(initialDeskMode());
  protected readonly passport = signal<FieldPassport | null>(null);
  protected readonly passportLoading = signal(false);
  protected readonly passportError = signal(false);
  protected readonly radarComparison = signal<DeskRadarComparison | null>(null);
  protected readonly radarLoading = signal(false);
  protected readonly radarLoadError = signal(false);
  protected readonly radarSaving = signal(false);
  protected readonly radarMessage = signal('');
  protected readonly radarNoticeMessage = signal('');
  protected readonly failedRadarImage = signal('');
  protected readonly summary = signal<DeskSummary | null>(null);
  protected readonly summaryLoading = signal(false);
  protected readonly summaryError = signal(false);
  protected readonly plansOpen = signal(false);
  private passportSequence = 0;
  private radarSequence = 0;
  private summarySequence = 0;

  protected readonly outingPending = signal(pendingOuting());
  protected readonly outingOpen = signal(!!this.outingPending());
  protected readonly outingFieldIds = signal(this.outingPending()?.fieldIds ?? []);
  protected readonly outingDate = signal(this.outingPending()?.date ?? dateInputValue());
  protected readonly outingActor = signal(this.outingPending()?.actor ?? '');
  protected readonly outingCandidate = signal('');
  protected readonly outingBusy = signal(false);
  protected readonly outingError = signal('');
  protected readonly savedOutingId = signal('');
  protected readonly feedbackChoices = choices;
  protected readonly metrics: { id: Metric; title: string; description: string }[] = [
    { id: 'ndvi', title: 'Зелёность посевов', description: 'Индекс NDVI' },
    { id: 'ndmi', title: 'Влага в растениях', description: 'Индекс NDMI' },
  ];
  protected readonly historyLink = location.hash === '#istoriya';
  protected readonly activeTab = signal<DeskTab>(this.historyLink || location.hash === '#pole' ? 'fields' : 'today');
  protected readonly data = signal<DeskData | null>(null);
  protected readonly selectedField = signal('');
  protected readonly loading = signal(true);
  protected readonly loadError = signal('');
  protected readonly feedbackSaving = signal<ReadonlySet<string>>(new Set());
  protected readonly feedbackErrors = signal<Readonly<Record<string, string>>>({});
  protected readonly noticeUpdate = signal('');
  protected readonly noticeNeedsRefresh = signal(false);
  protected readonly satellite = signal<DeskSatelliteStatus | null>(null);
  protected readonly satelliteUnavailable = signal(false);
  protected readonly satelliteStarting = signal(false);
  protected readonly satelliteRequestError = signal('');
  private readonly noticeClock = signal(Date.now());
  private archiveVersionInView: string | null | undefined;
  private radarVersionInView: string | null | undefined;
  private radarCardVersionInView: string | null | undefined;
  private reconcilingArchive = false;
  private satelliteTimer: number | undefined;
  private satellitePoll: Promise<void> | null = null;
  private stopped = false;
  private loadSequence = 0;
  private feedbackSequence = 0;
  private readonly feedbackSaved = new Map<string, FeedbackResult & { sequence: number }>();
  private readonly radarOpened = new Set<string>();

  protected readonly fieldData = computed(() => {
    const value = this.data();
    return value?.field.id === this.selectedField() ? value : null;
  });
  protected readonly notices = computed(() => this.data()?.notices ?? []);
  protected readonly radarNotice = computed(() => {
    const notice = this.data()?.radarNotice;
    const expires = this.noticeExpiry(notice?.expiresAt);
    return notice && expires !== null && expires > this.noticeClock() ? notice : null;
  });
  protected readonly unread = computed(() => {
    const optical = this.notices().filter(notice => this.noticeIsFresh(notice) && notice.feedback === null).length;
    const radar = this.radarNotice();
    return optical + Number(!!radar && !radar.read);
  });
  private readonly satelliteUpdating = computed(() =>
    this.satellite()?.state === 'updating' || this.satellite()?.radar?.state === 'updating',
  );
  protected readonly satelliteStatusText = computed(() => {
    const status = this.satellite();
    if (this.satelliteStarting()) return 'Запускаем проверку архива…';
    if (this.satelliteUnavailable()) return 'Статус проверки архива сейчас недоступен.';
    if (!status) return '';
    if (this.satelliteUpdating()) return 'Проверяем спутниковый архив…';
    if (!status.enabled && status.radar?.enabled) return '';
    if (status.state === 'error') return 'Последняя проверка архива не удалась.';
    if (status.checkedAt) {
      const date = new Date(status.checkedAt);
      if (Number.isFinite(date.getTime())) return 'Архив проверен ' + archiveCheckFormat.format(date) + ' МСК.';
    }
    return status.enabled ? 'Архив ещё не проверяли.' : 'Проверка спутникового архива отключена.';
  });
  protected readonly radarArchiveText = computed(() => {
    const radar = this.satellite()?.radar;
    if (!radar?.enabled) return '';
    if (radar.state === 'updating') return 'Проверяем снимки Sentinel‑1…';
    if (radar.state === 'error') return 'Проверка снимков Sentinel‑1 не удалась.';
    const date = radar.checkedAt ? new Date(radar.checkedAt) : null;
    return date && Number.isFinite(date.getTime())
      ? 'Снимки Sentinel‑1 проверены ' + archiveCheckFormat.format(date) + ' МСК.'
      : 'Снимки Sentinel‑1 ещё не проверяли.';
  });
  protected readonly satelliteRefreshDisabled = computed(() => {
    const status = this.satellite();
    return !(status?.enabled || status?.radar?.enabled) || this.satelliteUpdating() ||
      this.satelliteStarting() || !this.fieldData();
  });
  protected readonly latestFieldScene = computed(() => {
    const field = this.fieldData();
    if (field?.latestUsableAt !== undefined) return field.latestUsableAt;
    return field?.series.filter(row => usable(row.ndvi) || usable(row.ndmi))
      .reduce<string | null>((latest, row) => !latest || row.date > latest ? row.date : latest, null) ?? null;
  });
  protected readonly nextNotice = computed(() => {
    const id = this.selectedField();
    if (!this.fieldData()) return null;
    const matching = this.notices().filter(notice => notice.fieldId === id);
    return matching.find(notice => notice.feedback === null) ??
      matching.find(notice => notice.feedback === 'checking') ?? null;
  });
  protected readonly charts = computed(() => ({
    ndvi: makeChart(this.fieldData()?.series ?? [], 'ndvi'),
    ndmi: makeChart(this.fieldData()?.series ?? [], 'ndmi'),
  }));
  protected readonly outingFields = computed(() => this.outingFieldIds().map(id =>
    this.data()?.fields.find(field => field.id === id) ?? { id, label: id },
  ));
  protected readonly outingOtherFields = computed(() =>
    this.data()?.fields.filter(field => !this.outingFieldIds().includes(field.id)) ?? [],
  );
  protected readonly visiblePlans = computed(() =>
    (this.summary()?.plans ?? []).filter(plan => this.mode() === 'summary' || this.plansOpen() || plan.id === this.savedOutingId()),
  );

  constructor() {
    document.title = 'Рабочий стол · AgroPulse';
    const requestedField = new URLSearchParams(location.search).get('fid') ?? '';
    const startupField = fieldPattern.test(requestedField) ? requestedField : 'R11';
    if (this.learning()) saveLessonReturnField(startupField);
    void this.loadField(startupField);
    if (this.historyLink) {
      void this.loadPassport().then(() => afterNextRender(() => {
        document.getElementById('desk-field-history')?.scrollIntoView({ block: 'start' });
      }, { injector: this.injector }));
    } else if (this.activeTab() === 'fields') {
      void this.loadPassport();
    }
    if (this.mode() === 'summary') void this.loadSummary();
    document.addEventListener('visibilitychange', this.checkArchiveVisibility);
    navigator.serviceWorker?.addEventListener('message', this.refreshInspectionHistory);
    window.addEventListener('pageshow', this.refreshInspectionHistory);
    inject(DestroyRef).onDestroy(() => {
      this.stopped = true;
      window.clearTimeout(this.satelliteTimer);
      document.removeEventListener('visibilitychange', this.checkArchiveVisibility);
      navigator.serviceWorker?.removeEventListener('message', this.refreshInspectionHistory);
      window.removeEventListener('pageshow', this.refreshInspectionHistory);
    });
    void this.pollSatellite();
  }

  private readonly refreshInspectionHistory = (event: Event): void => {
    if (event instanceof MessageEvent && event.data !== 'scouting-visit-sync') return;
    if (this.activeTab() === 'fields' && !this.passportLoading()) void this.loadPassport(true);
    if ((this.plansOpen() || this.mode() === 'summary') && !this.summaryLoading()) void this.loadSummary(true);
  };

  private readonly checkArchiveVisibility = (): void => {
    window.clearTimeout(this.satelliteTimer);
    if (!document.hidden) void this.pollSatellite();
  };

  private pollSatellite(): Promise<void> {
    if (this.stopped || document.hidden) return Promise.resolve();
    if (this.satellitePoll) return this.satellitePoll;
    window.clearTimeout(this.satelliteTimer);
    this.satellitePoll = this.readSatelliteStatus();
    return this.satellitePoll;
  }

  private async readSatelliteStatus(): Promise<void> {
    this.updateNoticeClock();
    try {
      const status = await deskRequest<DeskSatelliteStatus>(satelliteApi, 'Не удалось проверить статус архива.');
      if (this.stopped) return;
      this.satellite.set(status);
      this.satelliteUnavailable.set(false);
      await this.reconcileSatelliteArchive(status);
    } catch {
      if (!this.stopped) this.satelliteUnavailable.set(true);
    } finally {
      this.satellitePoll = null;
      this.scheduleSatellitePoll();
    }
  }

  private updateNoticeClock(): void {
    const active = document.activeElement;
    const notice = this.radarNotice();
    const hadRadarFocus = !!notice && !!active?.closest('.desk-radar-notice');
    this.noticeClock.set(Date.now());
    if (hadRadarFocus && !this.radarNotice()) {
      this.radarNoticeMessage.set('Срок сигнала Sentinel‑1 истёк.');
      this.restoreRadarStatusFocus(active, 'desk-radar-notice-status');
    }
  }

  private scheduleSatellitePoll(): void {
    if (this.stopped || document.hidden || this.satellitePoll) return;
    window.clearTimeout(this.satelliteTimer);
    let delay = this.satelliteUpdating() ? 4_000 : 60_000;
    const now = Date.now();
    for (const notice of this.notices()) {
      const expires = this.noticeExpiry(notice.expiresAt);
      if (notice.fresh && expires !== null && expires > this.noticeClock()) {
        delay = Math.min(delay, Math.max(1, expires - now));
      }
    }
    const radarExpires = this.noticeExpiry(this.radarNotice()?.expiresAt);
    if (radarExpires !== null) delay = Math.min(delay, Math.max(1, radarExpires - now));
    this.satelliteTimer = window.setTimeout(() => void this.pollSatellite(), delay);
  }

  private noticeExpiry(expiresAt: string | null | undefined): number | null {
    const expires = Date.parse(expiresAt ?? '');
    return Number.isFinite(expires) ? expires : null;
  }

  protected noticeIsFresh(notice: Notice): boolean {
    if (notice.fresh !== true) return false;
    const expires = this.noticeExpiry(notice.expiresAt);
    return expires === null || expires > this.noticeClock();
  }

  private async reconcileSatelliteArchive(status: DeskSatelliteStatus): Promise<void> {
    if (this.reconcilingArchive) return;
    const version = status.version ?? status.latestSceneAt;
    const field = this.fieldData();
    const displayedVersion = status.version ? field?.archiveVersion ?? this.archiveVersionInView : this.archiveVersionInView;
    if (displayedVersion === undefined) {
      this.archiveVersionInView = version;
    }
    const archiveChanged = displayedVersion !== undefined && !!version && version !== displayedVersion &&
      (!!status.version || (status.state !== 'updating' && status.state !== 'error'));
    const radarVersion = status.radar?.version;
    const displayedRadar = field?.radarVersion === undefined ? this.radarVersionInView : field.radarVersion;
    const radarChanged = radarVersion !== undefined && displayedRadar !== undefined && radarVersion !== displayedRadar;
    if (field && field.radarVersion === undefined && this.radarVersionInView === undefined) this.radarVersionInView = radarVersion;
    const radarCardChanged = field?.field.id === 'R11' && this.activeTab() === 'fields' && radarVersion !== undefined &&
      (field.radarVersion !== undefined || this.radarCardVersionInView !== undefined || radarChanged) &&
      radarVersion !== this.radarCardVersionInView;
    const noticeExpired = this.notices().some(notice => notice.fresh && !this.noticeIsFresh(notice));
    const radarExpiry = this.noticeExpiry(this.data()?.radarNotice?.expiresAt);
    const radarExpired = radarExpiry !== null && radarExpiry <= this.noticeClock();
    const contextChanged = archiveChanged || radarChanged || noticeExpired || radarExpired;
    if ((!contextChanged && !radarCardChanged) || this.deferArchiveUpdate()) return;
    this.reconcilingArchive = true;
    try {
      if (contextChanged) {
        if (!await this.loadField(this.selectedField(), 'archive')) return;
        this.archiveVersionInView = version;
        if (this.fieldData()?.radarVersion === undefined && radarVersion !== undefined) this.radarVersionInView = radarVersion;
      }
      if (radarCardChanged && this.selectedField() === 'R11' && this.activeTab() === 'fields') {
        await this.loadRadarComparison(true);
      }
    } finally {
      this.reconcilingArchive = false;
    }
  }

  private reconcileKnownRadar(): void {
    const status = this.satellite();
    if (status?.radar && this.fieldData()) void this.reconcileSatelliteArchive(status);
  }

  private deferArchiveUpdate(): boolean {
    return this.learning() || this.loading() || this.outingBusy() || !this.fieldData() ||
      (this.activeTab() === 'today' && this.outingOpen()) ||
      this.feedbackSaving().size > 0 || this.radarSaving() || this.radarLoading() ||
      !!document.activeElement?.closest('.desk-notice, .desk-next-reason, .desk-passport-next, .desk-radar');
  }

  protected async requestSatelliteRefresh(): Promise<void> {
    if (this.satelliteUnavailable()) {
      await this.pollSatellite();
      return;
    }
    const token = this.fieldData()?.token;
    if (!token || this.satelliteRefreshDisabled()) return;
    this.satelliteStarting.set(true);
    this.satelliteRequestError.set('');
    try {
      const response = await fetch(satelliteApi, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Field-Token': token },
        body: '{}',
        signal: AbortSignal.timeout(15_000),
      });
      if (response.status === 403) {
        const renewed = await this.renewDeskToken(token).catch(() => false);
        this.satelliteRequestError.set(renewed
          ? 'Доступ обновился. Нажмите «Проверить снимки» ещё раз.'
          : 'Не удалось обновить доступ. Попробуйте ещё раз.');
        return;
      }
      const status = await response.json().catch(() => null) as DeskSatelliteStatus | null;
      if (response.status === 503) {
        if (status && (status.state === 'error' || status.radar?.state === 'error')) {
          this.satellite.set(status);
          this.satelliteUnavailable.set(false);
          const message = status.state === 'error' ? status.message : status.radar?.message;
          this.satelliteRequestError.set(message || 'Не удалось запустить проверку. Попробуйте ещё раз.');
          await this.reconcileSatelliteArchive(status);
          return;
        }
      }
      if (!response.ok) throw new Error('Сервер не принял запрос.');
      if (this.satellitePoll) await this.satellitePoll;
      if (status && typeof status.enabled === 'boolean') {
        this.satellite.set(status);
        await this.reconcileSatelliteArchive(status);
      } else {
        this.satellite.update(previous => previous ? { ...previous, state: 'updating' } : null);
      }
      await this.pollSatellite();
    } catch {
      this.satelliteRequestError.set('Не удалось запустить проверку. Попробуйте ещё раз.');
    } finally {
      this.satelliteStarting.set(false);
    }
  }

  private async renewDeskToken(rejected: string): Promise<boolean> {
    const id = this.selectedField();
    const context = await deskRequest<DeskData>(deskApi + '?fid=' + encodeURIComponent(id), 'Не удалось обновить доступ.');
    if (context.field.id === id && context.token) {
      this.data.update(snapshot => snapshot?.field.id === id && snapshot.token === rejected
        ? { ...snapshot, token: context.token }
        : snapshot);
    }
    const current = this.fieldData()?.token;
    return !!current && current !== rejected;
  }


  protected openLesson(event: Event): void {
    event.preventDefault();
    const field = this.selectedField() || 'R11';
    saveLessonReturnField(field);
    const url = new URL(location.href);
    url.searchParams.set('fid', field);
    url.hash = 'obuchenie';
    history.replaceState(null, '', url);
    this.learning.set(true);
    requestAnimationFrame(() => document.getElementById('lesson-heading')?.focus());
  }

  protected closeLesson(fields = false): void {
    history.replaceState(null, '', location.pathname + location.search);
    this.learning.set(false);
    if (fields) this.changeTab('fields', true);
    else requestAnimationFrame(() => document.getElementById('desk-learning-link')?.focus());
  }

  protected changeTab(tab: DeskTab, focus = false): void {
    this.activeTab.set(tab);
    if (tab === 'fields') void this.loadPassport(this.passport()?.fieldId === this.selectedField());
    if (focus) requestAnimationFrame(() => document.getElementById('desk-tab-' + tab)?.focus());
  }

  protected openFieldCharts(): void {
    this.changeTab('fields');
    afterNextRender(() => {
      const target = document.getElementById('desk-field-charts') ?? document.getElementById('desk-tab-fields');
      target?.focus({ preventScroll: true });
      target?.scrollIntoView({ block: 'start' });
    }, { injector: this.injector });
  }

  protected modeChanged(event: Event): void {
    const mode = (event.target as HTMLSelectElement).value as DeskMode;
    if (!this.modes.some(item => item.id === mode)) return;
    this.mode.set(mode);
    storeDeskMode(mode);
    if (mode === 'summary') {
      this.changeTab('today');
      void this.loadSummary();
    }
  }

  protected async loadPassport(quiet = false): Promise<void> {
    const id = this.selectedField();
    if (!fieldPattern.test(id)) return;
    if (id === 'R11' && !this.radarLoading()) void this.loadRadarComparison();
    const sequence = ++this.passportSequence;
    if (!quiet) {
      this.passportLoading.set(true);
      this.passportError.set(false);
    }
    try {
      const result = await deskRequest<FieldPassport>(deskApi + '/field?fid=' + encodeURIComponent(id), 'Не удалось открыть паспорт.');
      if (sequence !== this.passportSequence || this.selectedField() !== id) return;
      if (result.fieldId !== id) throw new Error('Загружен паспорт другого поля.');
      this.passport.set(result);
      this.passportError.set(false);
    } catch {
      if (!quiet && sequence === this.passportSequence && this.selectedField() === id) this.passportError.set(true);
    } finally {
      if (sequence === this.passportSequence) this.passportLoading.set(false);
    }
  }

  private async loadRadarComparison(quiet = false): Promise<boolean> {
    const sequence = ++this.radarSequence;
    const statusVersion = this.satellite()?.radar?.version;
    const pinnedVersion = statusVersion === undefined ? this.fieldData()?.radarVersion : statusVersion;
    if (!quiet) {
      this.radarLoading.set(true);
      this.radarLoadError.set(false);
    }
    try {
      const result = await deskRequest<DeskRadar>(radarApi + '?fid=R11',
        'Не удалось загрузить радарное сравнение.', { cache: 'no-store' });
      if (sequence !== this.radarSequence || this.selectedField() !== 'R11' || (quiet && this.deferArchiveUpdate())) return false;
      if (result.fieldId !== 'R11') throw new Error('Получены снимки другого поля.');
      this.radarComparison.set(result.comparison);
      this.radarCardVersionInView = result.radarVersion === undefined ? pinnedVersion : result.radarVersion;
      this.radarLoadError.set(false);
      return true;
    } catch {
      if (!quiet && sequence === this.radarSequence && this.selectedField() === 'R11') this.radarLoadError.set(true);
      return false;
    } finally {
      if (sequence === this.radarSequence) {
        this.radarLoading.set(false);
        if (!quiet) this.reconcileKnownRadar();
      }
    }
  }

  protected retryRadar(): void {
    const status = document.getElementById('desk-radar-status');
    status?.focus();
    this.radarMessage.set('');
    void this.loadRadarComparison().then(updated => {
      if (!updated) return;
      afterNextRender(() => {
        if (document.activeElement === status) document.getElementById('desk-radar-start')?.focus();
      }, { injector: this.injector });
    });
  }

  private restoreRadarStatusFocus(previous: Element | null, statusId: string): void {
    afterNextRender(() => {
      if (document.activeElement === previous || document.activeElement === document.body) {
        document.getElementById(statusId)?.focus();
      }
    }, { injector: this.injector });
  }

  protected async openRadarInspection(comparisonId: string, source: 'field' | 'notice' = 'field'): Promise<void> {
    const field = this.fieldData();
    const fromNotice = source === 'notice';
    const visibleId = fromNotice ? this.radarNotice()?.comparisonId : this.radarComparison()?.id;
    if (!field || this.radarSaving() || visibleId !== comparisonId ||
      (!fromNotice && (field.field.id !== 'R11' || this.radarLoading() || this.radarLoadError()))) return;
    const message = fromNotice ? this.radarNoticeMessage : this.radarMessage;
    this.radarSaving.set(true);
    message.set('');
    try {
      const result = await deskRequest<{ taskId: string; inspectionUrl: string }>(
        radarApi, 'Не удалось открыть осмотр по снимкам.',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Field-Token': field.token },
          body: JSON.stringify({ comparisonId }),
        },
      );
      const url = new URL(result.inspectionUrl, location.origin);
      if (!result.taskId || url.origin !== location.origin || url.pathname !== '/scouting/inspections') {
        throw new Error('Журнал не подтвердил задание.');
      }
      this.radarOpened.add(comparisonId);
      this.data.update(current => current?.radarNotice?.comparisonId === comparisonId
        ? { ...current, radarNotice: { ...current.radarNotice, read: true } } : current);
      if (this.selectedField() === field.field.id &&
        this.activeTab() === (fromNotice ? 'notices' : 'fields') && !this.learning()) location.assign(url.href);
    } catch (error) {
      if (this.selectedField() !== field.field.id) return;
      if (error instanceof DeskHttpError && error.status === 403) {
        const renewed = await this.renewDeskToken(field.token).catch(() => false);
        message.set(renewed ? 'Доступ обновился. Нажмите кнопку осмотра ещё раз.' :
          'Не удалось обновить доступ. Попробуйте ещё раз.');
      } else if (error instanceof DeskHttpError && error.status === 409) {
        const action = document.getElementById(fromNotice ? 'desk-radar-notice-start' : 'desk-radar-start');
        const restoreFocus = document.activeElement === action;
        message.set('Снимки для задания изменились. Обновляем сравнение.');
        const updated = fromNotice ? await this.loadField(field.field.id, 'radar-recovery') : await this.loadRadarComparison();
        const comparisonAvailable = !!(fromNotice ? this.radarNotice() : this.radarComparison());
        message.set(updated && comparisonAvailable
          ? 'Сравнение обновилось. Проверьте даты и снова откройте осмотр.'
          : updated ? 'Подходящей пары снимков сейчас нет.' : 'Повторите загрузку снимков перед осмотром.');
        if (updated && !comparisonAvailable && restoreFocus) {
          this.restoreRadarStatusFocus(action, fromNotice ? 'desk-radar-notice-status' : 'desk-radar-status');
        }
      } else {
        message.set('Не удалось открыть осмотр по снимкам. Попробуйте ещё раз.');
      }
    } finally {
      this.radarSaving.set(false);
    }
  }

  protected measurementLabel(value: number): string {
    return measurementFormat.format(value);
  }

  protected async loadSummary(quiet = false): Promise<void> {
    const sequence = ++this.summarySequence;
    if (!quiet) {
      this.summaryLoading.set(true);
      this.summaryError.set(false);
    }
    try {
      const result = await deskRequest<DeskSummary>(deskApi + '/summary', 'Не удалось обновить сводку.');
      if (sequence === this.summarySequence) {
        this.summary.set(result);
        this.summaryError.set(false);
      }
    } catch {
      if (!quiet && sequence === this.summarySequence) this.summaryError.set(true);
    } finally {
      if (sequence === this.summarySequence) this.summaryLoading.set(false);
    }
  }

  protected retryPassport(): void {
    document.getElementById('desk-passport-status')?.focus();
    void this.loadPassport();
  }

  protected retrySummary(): void {
    document.getElementById('desk-plans-title')?.focus();
    void this.loadSummary();
  }

  protected togglePlans(): void {
    const open = !this.plansOpen();
    this.plansOpen.set(open);
    if (open) {
      const loading = this.loadSummary();
      requestAnimationFrame(() => {
        const title = document.getElementById('desk-plans-title');
        title?.focus({ preventScroll: true });
        title?.scrollIntoView({ block: 'start' });
        const scrollTop = window.scrollY;
        void loading.then(() => requestAnimationFrame(() => {
          if (this.plansOpen() && document.activeElement === title && window.scrollY === scrollTop) {
            title?.scrollIntoView({ block: 'start' });
          }
        }));
      });
    }
  }

  protected areaLabel(value: number): string {
    return areaFormat.format(value) + ' га';
  }

  protected firstOutingDay(): string {
    return dateInputValue();
  }

  protected outingNotice(id: string): Notice | null {
    const pinned = this.pinnedOutingNoticeId(id);
    if (this.outingPending()) return this.notices().find(notice => notice.id === pinned) ?? null;
    return this.notices().find(notice => notice.fieldId === id && (notice.feedback === null || notice.feedback === 'checking')) ?? null;
  }

  protected pinnedOutingNoticeId(id: string): string | null {
    const draft = this.outingPending();
    return draft?.noticeIds[draft.fieldIds.indexOf(id)] ?? null;
  }

  protected startOuting(): void {
    if (!this.outingPending() && !this.outingOpen()) {
      this.savedOutingId.set('');
      this.outingFieldIds.set([this.selectedField()]);
      this.outingCandidate.set('');
      this.outingError.set('');
    }
    this.outingOpen.set(true);
    requestAnimationFrame(() => document.getElementById('desk-outing-title')?.focus());
  }

  protected closeOuting(): void {
    this.outingOpen.set(false);
    requestAnimationFrame(() => document.getElementById('desk-start-outing')?.focus());
  }

  protected setOutingCandidate(event: Event): void {
    this.outingCandidate.set((event.target as HTMLSelectElement).value);
  }

  protected addOutingField(): void {
    const id = this.outingCandidate();
    if (this.outingFieldIds().length >= 3 || !this.outingOtherFields().some(field => field.id === id)) return;
    this.outingFieldIds.update(fields => [...fields, id]);
    this.outingCandidate.set('');
    requestAnimationFrame(() => document.getElementById(this.outingFieldIds().length === 3 ? 'desk-outing-date' : 'desk-outing-add-field')?.focus());
  }

  protected removeOutingField(id: string): void {
    this.outingFieldIds.update(fields => fields.filter(field => field !== id));
    requestAnimationFrame(() => document.getElementById('desk-outing-add-field')?.focus());
  }

  protected setOutingDate(event: Event): void {
    this.outingDate.set((event.target as HTMLInputElement).value);
  }

  protected setOutingActor(event: Event): void {
    this.outingActor.set((event.target as HTMLInputElement).value);
  }

  protected async saveOuting(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (this.outingBusy() || this.loading()) return;
    if (this.loadError() || !this.fieldData()) {
      this.outingError.set('Сначала повторите загрузку полей.');
      return;
    }
    const form = event.currentTarget as HTMLFormElement;
    let request = this.outingPending();
    if (!request) {
      const fieldIds = this.outingFieldIds();
      const date = this.outingDate();
      const actor = this.outingActor().trim();
      if (!fieldIds.length) {
        this.outingError.set('Добавьте хотя бы одно поле.');
        document.getElementById('desk-outing-add-field')?.focus();
        return;
      }
      if (!validOutingDate(date) || !actor || !form.reportValidity()) {
        this.outingError.set('Укажите дату выезда и имя.');
        document.getElementById(!validOutingDate(date) ? 'desk-outing-date' : 'desk-outing-actor')?.focus();
        return;
      }
      const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
      const noticeIds = fieldIds.map(id => this.outingNotice(id)?.id ?? null);
      request = { requestId, fieldIds, noticeIds, date, actor };
      this.outingPending.set(request);
      storePendingOuting(request);
    }
    const token = this.data()?.token;
    if (!token) {
      this.outingError.set('Сначала повторите загрузку полей.');
      return;
    }
    this.outingBusy.set(true);
    this.outingError.set('');
    document.getElementById('desk-outing-title')?.focus({ preventScroll: true });
    try {
      const result = await deskRequest<{ id: string }>(deskApi + '/outings', 'Не удалось сохранить план.', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Field-Token': token },
        body: JSON.stringify(request),
      });
      if (typeof result.id !== 'string' || !result.id.trim()) throw new Error('План не подтверждён.');
      const previouslyFocused = document.activeElement;
      const focusWasInForm = document.getElementById('desk-outing')?.contains(previouslyFocused);
      this.outingPending.set(null);
      storePendingOuting(null);
      this.outingOpen.set(false);
      this.savedOutingId.set(result.id);
      afterNextRender(() => {
        if (focusWasInForm && this.activeTab() === 'today' && !this.learning() &&
          (document.activeElement === previouslyFocused || document.activeElement === document.body)) {
          document.getElementById('desk-outing-saved')?.focus();
        }
      }, { injector: this.injector });
      void this.loadSummary();
    } catch (error) {
      if (error instanceof DeskHttpError && error.status === 409) {
        this.outingPending.set(null);
        storePendingOuting(null);
        this.outingError.set('Данные для плана изменились. Обновляем участки и спутниковые сигналы.');
        const refreshed = await this.loadField(this.selectedField());
        this.outingError.set(refreshed
          ? 'Данные обновились. Проверьте задания и сохраните план снова.'
          : 'Обновите данные полей, чтобы проверить задания перед сохранением.');
      } else if (error instanceof DeskHttpError && [400, 422].includes(error.status)) {
        this.outingPending.set(null);
        storePendingOuting(null);
        this.outingError.set(error.message);
      } else if (error instanceof DeskHttpError && error.status === 403) {
        const refreshed = await this.loadField(this.selectedField());
        this.outingError.set(refreshed ? 'Доступ обновился. Повторите сохранение.' : 'Сначала повторите загрузку полей.');
      } else {
        this.outingError.set('Не удалось подтвердить сохранение. Повторите отправку этого плана.');
      }
    } finally {
      this.outingBusy.set(false);
    }
  }

  protected skipToMain(event: MouseEvent): void {
    event.preventDefault();
    const main = document.getElementById('desk-main');
    main?.focus({ preventScroll: true });
    main?.scrollIntoView({ block: 'start' });
  }

  protected handleTabKeys(event: KeyboardEvent, tab: DeskTab): void {
    const index = this.tabs.findIndex(item => item.id === tab);
    let next: number;
    switch (event.key) {
      case 'ArrowLeft': next = (index - 1 + this.tabs.length) % this.tabs.length; break;
      case 'ArrowRight': next = (index + 1) % this.tabs.length; break;
      case 'Home': next = 0; break;
      case 'End': next = this.tabs.length - 1; break;
      default: return;
    }
    event.preventDefault();
    this.changeTab(this.tabs[next].id, true);
  }

  protected fieldChanged(event: Event): void {
    const fieldId = (event.target as HTMLSelectElement).value;
    const url = new URL(location.href);
    url.searchParams.set('fid', fieldId);
    history.replaceState(null, '', url);
    void this.loadField(fieldId);
    void this.loadPassport();
  }

  protected async retryLoad(): Promise<void> {
    const status = document.getElementById('desk-status');
    status?.focus();
    if (await this.loadField(this.selectedField() || 'R11')) {
      requestAnimationFrame(() => {
        if (document.activeElement === status) document.getElementById('desk-panel-' + this.activeTab())?.focus();
      });
    }
  }

  private async loadField(id: string, read: DeskRead = 'normal'): Promise<boolean> {
    const quiet = read !== 'normal';
    const sequence = ++this.loadSequence;
    const knownFeedback = this.feedbackSequence;
    if (!quiet) {
      this.loading.set(true);
      this.loadError.set('');
      this.selectedField.set(id);
    }
    try {
      const result = await deskRequest<DeskData>(deskApi + '?fid=' + encodeURIComponent(id), 'Не удалось загрузить данные.');
      if (sequence !== this.loadSequence || (quiet && result.field.id !== id) ||
        (read === 'archive' && this.deferArchiveUpdate())) return false;
      const notices = result.notices.map(notice => {
        const saved = this.feedbackSaved.get(notice.id);
        return saved && saved.sequence > knownFeedback
          ? { ...notice, feedback: saved.feedback, feedbackVersion: saved.feedbackVersion } : notice;
      });
      const radarNotice = result.radarNotice && this.radarOpened.has(result.radarNotice.comparisonId)
        ? { ...result.radarNotice, read: true } : result.radarNotice;
      if (read === 'archive' && radarNotice && radarNotice.id !== this.data()?.radarNotice?.id) this.radarNoticeMessage.set('');
      this.data.set({ ...result, notices, radarNotice });
      this.updateNoticeClock();
      this.scheduleSatellitePoll();
      if (!quiet) this.selectedField.set(result.field.id);
      this.noticeNeedsRefresh.set(false);
      return true;
    } catch {
      if (!quiet && sequence === this.loadSequence) this.loadError.set('Не удалось загрузить данные. Проверьте, что AgroPulse запущен.');
      return false;
    } finally {
      if (!quiet && sequence === this.loadSequence) {
        this.loading.set(false);
        this.reconcileKnownRadar();
      }
    }
  }

  protected async saveFeedback(notice: Notice, feedback: Feedback): Promise<void> {
    const current = this.data();
    if (!current || this.noticeNeedsRefresh() || notice.feedback === feedback || this.feedbackSaving().has(notice.id)) return;
    this.noticeUpdate.set('');
    this.feedbackSaving.update(previous => new Set(previous).add(notice.id));
    this.feedbackErrors.update(previous => ({ ...previous, [notice.id]: '' }));
    try {
      const result = await deskRequest<FeedbackResult>(
        deskApi + '/feedback', 'Не удалось сохранить отметку.',
        { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Field-Token': current.token },
          body: JSON.stringify({ id: notice.id, feedback, expected: notice.feedbackVersion ?? null }) },
      );
      if (result.id !== notice.id || result.feedback !== feedback || !result.feedbackVersion) {
        throw new Error('Журнал не подтвердил отметку.');
      }
      this.feedbackSaved.set(result.id, { ...result, sequence: ++this.feedbackSequence });
      this.data.update(value => value ? {
        ...value,
        notices: value.notices.map(item => item.id === result.id ? { ...item, ...result } : item),
      } : value);
    } catch (error) {
      if (error instanceof DeskHttpError && (error.status === 403 || error.status === 409)) {
        this.noticeNeedsRefresh.set(true);
        this.noticeUpdate.set('Обновляем уведомления.');
        const updated = await this.loadField(this.selectedField());
        this.noticeUpdate.set(updated
          ? 'Уведомления обновлены. Выберите отметку ещё раз, если она нужна.'
          : 'Обновите уведомления, прежде чем поставить отметку.');
      } else {
        this.feedbackErrors.update(previous => ({ ...previous, [notice.id]: 'Не удалось сохранить отметку. Попробуйте ещё раз.' }));
      }
    } finally {
      this.feedbackSaving.update(previous => {
        const next = new Set(previous);
        next.delete(notice.id);
        return next;
      });
    }
  }

  protected feedbackLabel(feedback: Feedback | null): string {
    return this.feedbackChoices.find(choice => choice.id === feedback)?.status ?? 'Ждёт отметки';
  }

  protected guidedUrl(fieldId = this.selectedField()): string {
    return '/workstation/guided/#fid=' + encodeURIComponent(fieldId || 'R11');
  }

  protected mapUrl(): string {
    return '/scouting#map?area=' + encodeURIComponent(this.selectedField());
  }

  protected journalUrl(): string {
    return '/scouting/inspections?field=' + encodeURIComponent(this.selectedField() || 'R11');
  }

  protected dateLabel(value: string): string {
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? dateFormat.format(date) : value;
  }

  protected shortDateLabel(value: string): string {
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? shortDateFormat.format(date) : value;
  }

  protected indexLabel(value: number | null): string {
    return usable(value) ? valueFormat.format(value) : 'Нет данных';
  }
}
