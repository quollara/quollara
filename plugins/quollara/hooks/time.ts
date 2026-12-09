/**
 * @fileoverview Writes times in the tracker's time zone. The mod keeps each
 * time as an instant, as the records do. Text marks an instant as
 * {{T:<instant>}} for a time of day, or {{DT:<instant>}} for a date and time,
 * and an agent gives one as {at: <instant>}. The pane writes each one with AM
 * or PM, so its times match the ticket's.
 */

import type {Value} from '../types';

/**
 * Makes the functions that write instants in one time zone.
 *
 * @param timeZone - The IANA time zone to write times in.
 * @returns The functions, and the zone's short name.
 */
export function clockIn(timeZone: string) {
  const clock = new Intl.DateTimeFormat('en-US', {
    timeZone,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
  const day = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
  const zone = new Intl.DateTimeFormat('en-US', {
    timeZone,
    timeZoneName: 'short',
  });
  const times = (text: string) =>
    text.replace(
      /\{\{(T|DT):([^}]+)\}\}/g,
      (whole, kind: string, instant: string) => {
        const at = new Date(instant);
        if (Number.isNaN(at.getTime())) {
          return instant;
        }

        return kind === 'T'
          ? clock.format(at)
          : `${day.format(at)}, ${clock.format(at)}`;
      },
    );

  return {
    /** The text with each instant in it written in the zone. */
    times,
    /** A fact's value as text, with its instant written in the zone. */
    value: (one: Value) =>
      times(typeof one === 'string' ? one : `{{DT:${one.at}}}`),
    /** The time of day of an instant, in the zone. */
    clock: (instant: string) => clock.format(new Date(instant)),
    /** The zone's short name, such as UTC or EST. */
    name:
      zone.formatToParts(new Date()).find(part => part.type === 'timeZoneName')
        ?.value ?? timeZone,
  };
}

/** The functions that write instants in one time zone. */
export type Clock = ReturnType<typeof clockIn>;
