/**
 * @fileoverview The trackers that the mod writes ticket text for. Each
 * tracker has one writer, which turns the models of ticket.ts into the
 * tracker's own text. The writer only writes text. How to act in the tracker
 * is in the tracker's guide, in the skill quollara-records-and-trackers. To
 * add a tracker, add a writer here, its name to the Tracker type, and its
 * guide to that skill.
 */

import type {Tracker} from '../../types';
import type {SummaryModel, UpdateModel} from '../ticket';
import {github} from './github';

/** Writes a tracker's text from the ticket's models. */
export interface TrackerWriter {
  /** The tracker's name, as people read it. */
  name: string;
  /** Writes the ticket's summary. */
  summary(model: SummaryModel): string;
  /** Writes one update. */
  update(model: UpdateModel): string;
}

/** The writer of each tracker, by the name that open_incident takes. */
export const TRACKERS: Record<Tracker, TrackerWriter> = {github};
