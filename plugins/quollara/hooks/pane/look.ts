/**
 * @fileoverview The pane's look. It holds each stage's colour, the marks
 * before the parts' headings, the colours of results and of call statuses,
 * and the widths of the label columns.
 */

import type {ActionState, Call, Stage, Tone} from '../../types';

/**
 * Each stage's colour, as Quollara's docs draw the data incident loop:
 * Investigate takes Diagnose's, the loop's last step that it covers.
 */
export const STAGE_COLOUR: Record<Stage, string> = {
  investigate: '#8b5cf6',
  resolve: '#3b82f6',
  prevent: '#22c55e',
};

/** The mark before a part's heading, and its colour. */
export interface Mark {
  text: string;
  colour?: 'success' | 'warning';
}

/** The marks of a part that has ended, that has started, and that has not. */
export const MARK: Record<'ended' | 'started' | 'none', Mark> = {
  ended: {text: '[✓]', colour: 'success'},
  started: {text: '[●]', colour: 'warning'},
  none: {text: '[ ]'},
};

// Results are coloured words. Their colours are the session theme's own
// success, warning and error, which Claude Code keeps readable on the
// person's light or dark background.

/** Each result's colour. */
export const TONE: Record<Tone, {colour: 'success' | 'warning' | 'error'}> = {
  good: {colour: 'success'},
  late: {colour: 'warning'},
  bad: {colour: 'error'},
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
