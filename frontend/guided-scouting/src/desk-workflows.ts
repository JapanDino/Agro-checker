export type DeskMode = 'simple' | 'extended' | 'summary';

export interface DeskSatelliteStatus {
  state: 'idle' | 'updating' | 'ready' | 'error';
  enabled: boolean;
  checkedAt: string | null;
  latestSceneAt: string | null;
  message?: string;
  version?: string | null;
  radar?: {
    enabled: boolean;
    state: 'idle' | 'updating' | 'ready' | 'error';
    checkedAt: string | null;
    version: string | null;
    message?: string;
  };
}

export interface DeskRadarPoint { id: 'A' | 'B'; latitude: number; longitude: number }

export interface DeskRadarComparison {
  id: string;
  beforeDate: string;
  afterDate: string;
  points: DeskRadarPoint[];
  imageUrl?: string;
}

export interface DeskRadarNotice {
  id: string;
  comparisonId: string;
  beforeDate: string;
  afterDate: string;
  expiresAt: string;
  read: boolean;
  points: DeskRadarPoint[];
}

export interface DeskRadar {
  fieldId: 'R11';
  comparison: DeskRadarComparison | null;
  radarVersion?: string | null;
}

interface FieldEvent {
  date: string;
  kind: 'inspection' | 'operation' | 'observation';
  title: string;
  notes: string;
  result?: string;
  observedLocation?: {latitude: number; longitude: number; source: 'manual' | 'device'; accuracyM?: number} | null;
  photos?: {url: string; name: string}[];
  moistureCheck?: { depthCm: number; pointAPct: number; pointBPct: number };
  radarCheck?: DeskRadarComparison;
  detailUrl?: string;
}

export interface FieldPassport {
  fieldId: string;
  areaHa: number | null;
  areaSource: 'farm' | 'approximate' | null;
  crop: string | null;
  cropSource: string | null;
  boundaryConfirmed: boolean;
  hasFarmContext: boolean;
  events: FieldEvent[];
  journalUrl: string;
  mapUrl: string;
}

export interface OutingPlan {
  id: string;
  title: string;
  date: string | null;
  fields: { id: string; label: string; action: string; taskId: string; done: boolean; inspectionUrl: string }[];
  exportUrl: string;
}

export interface DeskSummary {
  openTasks: number;
  inspections: number;
  plans: OutingPlan[];
  farmContextAvailable: boolean;
}

export interface OutingRequest {
  requestId: string;
  fieldIds: string[];
  noticeIds: (string | null)[];
  date: string;
  actor: string;
}

export const deskModes: ReadonlyArray<{ id: DeskMode; label: string }> = [
  { id: 'simple', label: 'Простой' },
  { id: 'extended', label: 'Расширенный' },
  { id: 'summary', label: 'Сводка' },
];
export const fieldPattern = /^R(?:0[1-9]|1[0-9]|2[0-7])$/;

const modeKey = 'agropulse.desk-mode';
const pendingKey = 'agropulse.desk-outing-pending';
const farmDayFormat = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit',
});

export function initialDeskMode(): DeskMode {
  try {
    return deskModes.find(mode => mode.id === localStorage.getItem(modeKey))?.id ?? 'simple';
  } catch {
    return 'simple';
  }
}

export function storeDeskMode(mode: DeskMode): void {
  try { localStorage.setItem(modeKey, mode); } catch { /* Display preference can be temporary. */ }
}

export function dateInputValue(): string {
  return farmDayFormat.format(new Date());
}

export function validOutingDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

export function pendingOuting(): OutingRequest | null {
  try {
    const value: OutingRequest | null = JSON.parse(sessionStorage.getItem(pendingKey) ?? 'null');
    if (value && typeof value.requestId === 'string' && /^[a-f0-9]{32}$/.test(value.requestId) &&
      Array.isArray(value.fieldIds) && value.fieldIds.length > 0 && value.fieldIds.length <= 3 &&
      value.fieldIds.every(id => typeof id === 'string' && fieldPattern.test(id)) &&
      new Set(value.fieldIds).size === value.fieldIds.length &&
      Array.isArray(value.noticeIds) && value.noticeIds.length === value.fieldIds.length &&
      value.noticeIds.every((id, index) => id === null ||
        (typeof id === 'string' && /^R\d{2}-[a-f0-9]{32}$/.test(id) && id.startsWith(value.fieldIds[index] + '-'))) &&
      typeof value.actor === 'string' && !!value.actor.trim() && value.actor.length <= 120 &&
      typeof value.date === 'string' && validOutingDate(value.date)) return value;
  } catch { /* A missing or unavailable draft starts a new plan. */ }
  return null;
}

export function storePendingOuting(request: OutingRequest | null): void {
  try {
    if (request) sessionStorage.setItem(pendingKey, JSON.stringify(request));
    else sessionStorage.removeItem(pendingKey);
  } catch { /* The same immutable request is retained in the open page. */ }
}
