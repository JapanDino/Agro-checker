const lessonState = 'agropulse.desk.lesson.v1';
const lessonField = 'agropulse.desk.lesson.field.v1';

export function lessonReturnField(): string {
  try {
    const id = sessionStorage.getItem(lessonField) ?? '';
    return /^R(?:0[1-9]|1[0-9]|2[0-7])$/.test(id) ? id : 'R11';
  } catch {
    return 'R11';
  }
}

export function saveLessonReturnField(id: string): void {
  try {
    sessionStorage.setItem(lessonField, id);
  } catch { /* The default field is available if the browser blocks storage. */ }
}

export function lessonStep(): number {
  try {
    const step = Number(sessionStorage.getItem(lessonState));
    return Number.isInteger(step) && step >= 1 && step <= 4 ? step : 1;
  } catch {
    return 1;
  }
}

export function saveLessonStep(step: number): void {
  try {
    sessionStorage.setItem(lessonState, String(step));
  } catch { /* The lesson is still usable if the browser blocks storage. */ }
}
