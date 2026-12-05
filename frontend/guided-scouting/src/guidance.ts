export type Outcome = 'observed_change' | 'nothing_notable' | 'unclear' | 'not_checked';
export type GroundMoisture = 'dry' | 'normal' | 'wet';

export interface Field {
  id: string;
  label: string;
}

export interface Satellite {
  beforeDate: string;
  afterDate: string;
  ndmiDelta: number;
  ndmiReliable: boolean;
  ndviDelta: number;
  coveragePercent: number | null;
  imageUrl: string | null;
  version: string;
}

export interface FieldView {
  token: string;
  fields: Field[];
  field: Field;
  satellite: Satellite | null;
  unavailableReason: string | null;
}

export interface Advice {
  action: string;
  explanation: string;
  satellite: { beforeDate: string; afterDate: string; coveragePercent: number } | null;
}

export interface Draft {
  actor: string;
  observedLocal: string;
  outcome: Outcome | null;
  groundMoisture: GroundMoisture | null;
  notes: string;
  confirmed: boolean;
}

export interface InspectionRequest {
  requestId: string;
  fieldId: string;
  evidenceVersion: string | null;
  actor: string;
  observedAt: string;
  outcome: Outcome;
  groundMoisture: GroundMoisture | null;
  notes: string;
  confirmed: boolean;
}

export const outcomes: { value: Outcome; label: string }[] = [
  { value: 'nothing_notable', label: 'Всё как обычно' },
  { value: 'observed_change', label: 'Заметил изменения' },
  { value: 'unclear', label: 'Пока не уверен' },
  { value: 'not_checked', label: 'Не удалось осмотреть' },
];

function visibleDirection(delta: number): number {
  return Math.sign(Math.round(Math.abs(delta) * 100) * Math.sign(delta));
}

export function moistureHeadline(satellite: Satellite): string {
  if (!satellite.ndmiReliable) return 'Изменение по снимкам неустойчиво';
  const direction = visibleDirection(satellite.ndmiDelta);
  if (direction < 0) return 'Снимки указывают на снижение влаги в растениях';
  if (direction > 0) return 'Снимки указывают на рост влаги в растениях';
  return 'Индекс влаги на снимках почти не изменился';
}
