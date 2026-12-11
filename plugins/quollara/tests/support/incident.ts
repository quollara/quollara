/**
 * @fileoverview A made-up incident whose Resolve waits, for the tests that
 * draw a whole pane: a daily file arrived late. It fills each part of the pane.
 * Times in sentences are written as {{T:<instant>}} for a time or
 * {{DT:<instant>}} for a date and time, in UTC, and the pane writes them in
 * the incident's time zone.
 */

import type {Incident, Tone} from '../../types';

/**
 * Gives a tone for each day of January 2000.
 *
 * @returns One tone for each day: late on the 1st, bad on the 18th.
 */
function january(): Tone[] {
  return Array.from({length: 31}, (_, i) =>
    i + 1 === 1 ? 'late' : i + 1 === 18 ? 'bad' : 'good',
  );
}

/** The incident. */
export const INCIDENT: Incident = {
  tracker: 'github',
  title: 'Daily file for 1 January arrived late',
  // The zone that the tracker shows times in.
  timeZone: 'UTC',
  header: [
    {label: 'Tracker', value: 'GitHub'},
    {label: 'Opened by', value: 'A consumer of the data'},
    {label: 'Ticket', value: '#12'},
    {label: 'Opened on', value: '{{DT:2000-01-02T10:02:00Z}}'},
    {label: 'Status', value: 'In progress'},
  ],
  ticket: {steps: {}, actions: []},
  posted: {},
  actions: [
    {
      label: 'Tell the producer that the file was late?',
      state: 'open',
      note: 'The data owner decides.',
    },
    {
      label: 'Hold the daily report until the file arrives?',
      state: 'decided',
      note: 'Yes. The data owner held it until {{T:2000-01-02T09:10:00Z}}.',
    },
  ],
  findings: {
    detect: {
      status: 'done',
      facts: [
        {label: 'How it was found', value: 'A consumer reported it'},
        {
          label: 'Could checks have found it?',
          value:
            'Yes. The arrival check failed at {{T:2000-01-02T06:00:00Z}}, 4 hours before the report.',
        },
      ],
    },
    triage: {
      status: 'done',
      facts: [
        {
          label: 'Type of failure',
          value: 'The data contract: the file was late',
        },
        {label: 'Deliveries hit', value: '1 (the file for 1 January)'},
        {
          label: 'Data affected',
          value: 'None. The file was complete and correct once it arrived.',
        },
      ],
    },
    diagnose: {
      status: 'done',
      facts: [
        {
          label: 'Cause',
          value:
            'The producer wrote the file at {{T:2000-01-02T08:40:00Z}}. It was due at {{T:2000-01-02T06:00:00Z}}.',
        },
        {label: 'File late by', value: '2 hours 40 minutes'},
        {
          label: 'Data usable at',
          value:
            '{{T:2000-01-02T09:10:00Z}}, 2 hours 10 minutes after the agreed {{T:2000-01-02T07:00:00Z}}',
        },
      ],
      tables: [
        {
          title: 'History of the delivery, 2 January',
          columns: ['Time', 'What happened', 'Result'],
          rows: [
            {
              cells: [
                '{{T:2000-01-02T06:00:00Z}}',
                'Arrival check looked for the file',
                'File not found',
              ],
              tone: 'bad',
            },
            {
              cells: [
                '{{T:2000-01-02T07:00:00Z}}',
                'Arrival check looked again',
                'File not found',
              ],
              tone: 'bad',
            },
            {
              cells: [
                '{{T:2000-01-02T08:00:00Z}}',
                'Arrival check looked again',
                'File not found',
              ],
              tone: 'bad',
            },
            {
              cells: [
                '{{T:2000-01-02T08:40:00Z}}',
                'The producer wrote the file',
                'Arrived late',
              ],
              tone: 'late',
            },
            {
              cells: [
                '{{T:2000-01-02T09:00:00Z}}',
                'Arrival check ran',
                'Passed',
              ],
              tone: 'good',
            },
            {
              cells: [
                '{{T:2000-01-02T09:10:00Z}}',
                'Content check ran',
                'Passed',
              ],
              tone: 'good',
            },
          ],
        },
      ],
    },
    resolve: {
      status: 'waiting',
      waitingOn: "the producer's answer on why the file was late",
      facts: [
        {
          label: 'Fixed by',
          value:
            'Nothing to fix in the data. The file arrived at {{T:2000-01-02T08:40:00Z}} and passed every check.',
        },
        {
          label: 'Checked again at',
          value:
            '{{T:2000-01-02T09:00:00Z}} (arrival) and {{T:2000-01-02T09:10:00Z}} (content check): both passed',
        },
        {label: 'Producer told', value: 'Yes, {{DT:2000-01-02T11:30:00Z}}'},
      ],
    },
    prevent: {
      status: 'done',
      facts: [
        {
          label: 'Proposed change',
          value:
            'Tell the team when the arrival check fails after {{T:2000-01-02T06:00:00Z}}, instead of waiting for a consumer to notice.',
        },
        {label: 'Tested on', value: 'The last 90 deliveries'},
        {
          label: 'Would have told',
          value: '1 time, at {{T:2000-01-02T06:00:00Z}} on 2 January',
        },
      ],
      tables: [
        {
          title: 'The change, tested on the days around the incident',
          columns: [
            'Delivery',
            'Arrival check at {{T:2000-01-02T06:00:00Z}}',
            'Tell the team?',
          ],
          rows: [
            {cells: ['31 December', 'Passed', 'No'], tone: 'good'},
            {cells: ['1 January', 'File not found', 'Yes'], tone: 'bad'},
            {cells: ['2 January', 'Passed', 'No'], tone: 'good'},
          ],
        },
      ],
      assessment: [
        {
          label: 'What this means',
          value:
            'The team would have known 4 hours before the consumer did, with no false alarms in 90 days.',
        },
      ],
    },
    report: {
      status: 'done',
      facts: [
        {label: 'Period', value: '1 January 2000 to 31 March 2000'},
        {label: 'Deliveries due', value: '90'},
      ],
      strip: {
        title: 'January deliveries, one square per day',
        year: 2000,
        month: 1,
        days: january(),
        notes: [
          {label: 'Late', value: '1 January'},
          {
            label: 'No passing run recorded',
            value: '18 January (the file could not be read)',
          },
        ],
      },
      tables: [
        {
          title: 'Each month',
          columns: [
            'Month',
            'Due',
            'On time and usable',
            'Late',
            'No passing run recorded',
          ],
          rows: [
            {cells: ['January 2000', '31', '29', '1', '1']},
            {cells: ['February 2000', '29', '27', '0', '2']},
            {cells: ['March 2000', '31', '31', '0', '0']},
          ],
        },
      ],
      assessment: [
        {
          label: 'What this means',
          value:
            'The producer was late once in the period. Three files could not be used as delivered: one could not be read, and two had changed columns.',
        },
      ],
    },
  },
};
