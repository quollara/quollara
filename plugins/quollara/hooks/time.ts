/**
 * @fileoverview Writes times in the tracker's time zone. The mod keeps each
 * time as an instant, as the records do. Text marks an instant as
 * {{T:<instant>}} for a time of day, or {{DT:<instant>}} for a date and time,
 * and an agent gives one as {at: <instant>}. The pane writes each one with AM
 * or PM, so its times match the ticket's. An agent gives the time between
 * two instants as {from: <instant>, to: <instant>}, and the mod computes it,
 * so no duration is worked out by hand.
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
    /** A fact's value as text, with its instants written in the zone. */
    value: (one: Value) =>
      times(
        typeof one === 'string'
          ? one
          : 'at' in one
            ? `{{DT:${one.at}}}`
            : `${between(one.from, one.to)}, from {{DT:${one.from}}} to {{DT:${one.to}}}`,
      ),
    /** The time of day of an instant, in the zone. */
    clock: (instant: string) => clock.format(new Date(instant)),
    /** The zone's short name, such as UTC or EST. */
    name:
      zone.formatToParts(new Date()).find(part => part.type === 'timeZoneName')
        ?.value ?? timeZone,
  };
}

/**
 * Writes the time between two instants, in days, hours and minutes.
 *
 * @param from - The earlier instant, as ISO-8601 text.
 * @param to - The later instant, as ISO-8601 text.
 * @returns The duration, such as "1 day 21 hours 20 minutes", or the two
 *   instants as given when either is not an instant.
 */
export function between(from: string, to: string): string {
  const minutes = Math.round((Date.parse(to) - Date.parse(from)) / 60000);
  if (Number.isNaN(minutes)) {
    return `${from} to ${to}`;
  }
  const sign = minutes < 0 ? 'minus ' : '';
  const whole = Math.abs(minutes);
  const parts = [
    [Math.floor(whole / 1440), 'day'],
    [Math.floor((whole % 1440) / 60), 'hour'],
    [whole % 60, 'minute'],
  ] as const;
  const named = parts
    .filter(([count]) => count > 0)
    .map(([count, unit]) => `${count} ${unit}${count === 1 ? '' : 's'}`);

  return named.length > 0 ? `${sign}${named.join(' ')}` : '0 minutes';
}

/** The functions that write instants in one time zone. */
export type Clock = ReturnType<typeof clockIn>;
