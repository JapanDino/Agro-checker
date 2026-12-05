import { afterNextRender, Component, output, signal } from '@angular/core';
import { lessonStep, saveLessonStep } from './desk-learning-state';

@Component({ selector: 'agro-desk-learning', templateUrl: './desk-learning.html' })
export class DeskLearning {
  protected readonly step = signal(lessonStep());
  protected readonly answer = signal<'gap' | 'change' | null>(null);
  protected readonly closed = output<void>();
  protected readonly fieldsOpened = output<void>();

  constructor() {
    if (this.step() === 4) {
      afterNextRender(() => {
        if (document.activeElement === document.body) document.getElementById('lesson-step-title')?.focus();
      });
    }
  }

  protected go(step: number): void {
    this.step.set(step);
    this.answer.set(null);
    saveLessonStep(step);
    requestAnimationFrame(() => document.getElementById('lesson-step-title')?.focus());
  }
}
