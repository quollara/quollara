/**
 * @fileoverview The pane's look. It holds each step's colour, the marks before
 * the steps' headings, the colours of results and of call statuses, and the
 * widths of the label columns.
 */

import type {ActionState, Call, Step, Tone} from '../../types';

/** Each step's colour, as Quollara's docs draw the data incident loop. */
export const STEP_COLOUR: Record<Step, string> = {
  detect: '#f43f5e',
  triage: '#f97316',
  diagnose: '#8b5cf6',
  resolve: '#3b82f6',
  prevent: '#22c55e',
  report: '#06b6d4',
};

/** The mark before a step's heading, and its colour. */
export interface Mark {
  text: string;
  colour?: 'success' | 'warning';
}

/** The marks of a step that is done, that waits, and that has not started. */
export const MARK: Record<'done' | 'waiting' | 'notStarted', Mark> = {
  done: {text: '[✓]', colour: 'success'},
  waiting: {text: '[●]', colour: 'warning'},
  notStarted: {text: '[ ]'},
};

// Results are coloured words. Their colours are the session theme's own
// success, warning and error, which Claude Code keeps readable on the
// person's light or dark background.

/** Each result's colour, and its name in a calendar's legend. */
export const TONE: Record<
  Tone,
  {colour: 'success' | 'warning' | 'error'; name: string}
> = {
  good: {colour: 'success', name: 'On time and usable'},
  late: {colour: 'warning', name: 'Late'},
  bad: {colour: 'error', name: 'No passing run recorded'},
};

/** The colour of each action item state. */
export const ACTION_STATE: Record<ActionState, 'success' | 'warning'> = {
  open: 'warning',
  decided: 'success',
};

/** The colour of each way a call can end. */
export const STATUS: Record<Call['status'], 'success' | 'error'> = {
  ok: 'success',
  error: 'error',
  refused: 'error',
};

/** The width of a label's column in the pane. */
export const LABEL_COLUMNS = 22;

/** The width of a label's column in a call's log. */
export const LOG_LABEL_COLUMNS = 11;
