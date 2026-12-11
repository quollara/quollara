import {describe, expect, test} from 'claude-code/testing';
import {
  OPENED,
  HAPPENED,
  happenedCiting,
  STORY,
  engine,
  recordsServer,
  query,
  trackerServer,
  comment,
  call,
  opened,
  posted,
} from '../support/engine';

const NOTHING_NEW =
  'Nothing is new to post. The ticket holds every finding and action item as they read now.';

/** An action item that waits on the team. */
function open(label: string) {
  return {label, state: 'open', note: 'The data owner decides.'};
}

describe('compose_update', () => {
  test(
    'leads with the news, then tells each part in full',
    {options: {hide: 'acme-prod=example'}},
    async ($, on) => {
      engine(on);
      recordsServer(on, 2);
      await opened($);

      await query($, 'SELECT * FROM `acme-prod.records.delivery_steps`');
      await call($, 'record_finding', {
        ...HAPPENED,
        facts: [
          {
            label: 'File arrived',
            value: {at: '2000-01-02T08:40:00Z'},
            calls: [1],
          },
        ],
        tables: [
          {
            title: 'Checks of the delivery',
            columns: ['Time', 'What happened', 'Result'],
            rows: [
              {
                cells: [
                  {at: '2000-01-02T06:00:00Z'},
                  'Arrival check | first try',
                  'File not found',
                ],
                tone: 'bad',
              },
            ],
            calls: [1],
          },
        ],
        assessment: [
          {
            label: 'What this means',
            value: 'No data for 1 January until 9:10 AM.',
          },
        ],
      });
      await call($, 'update_action_items', {
        items: [open('Tell the producer?')],
      });
      const {note, update} = posted(
        await call($, 'compose_update', {story: STORY, update: true}),
      );

      // How to post is the same for every tracker; how to act in one is the guide's.
      expect(note).toContain(
        "Post the two texts below on the incident's ticket with the tracker's MCP server",
      );
      expect(note).toContain(
        "Put the summary in place of the ticket's summary, where the tracker's guide",
      );
      expect(note).toContain(
        'show the stages that have not ended, and whether an action item is open',
      );
      expect(note).not.toMatch(/label|GitHub/);
      expect(update).toMatch(
        new RegExp(
          `^${[
            '## What happened: one late file, no bad data',
            'The file for 1 January arrived late. Nothing else was hit.',
            '\\*\\*Status:\\*\\* done\\.',
            '### Action items, new or changed',
            '- \\*\\*Tell the producer\\?\\*\\*',
            '    > \\*\\*Open.\\*\\* The data owner decides.',
            '### What happened',
            '- \\*\\*File arrived:\\*\\* 2 Jan 2000, 8:40 AM \\(call 1\\)',
            '\\*\\*Checks of the delivery\\*\\*',
          ].join('\\n\\n')}`,
        ),
      );
      // A bar in a cell is escaped, so that it does not end the cell.
      expect(update).toContain(
        '| 2 Jan 2000, 6:00 AM | Arrival check \\| first try | File not found |\n\n<sub>From call 1.</sub>',
      );
      expect(update).toContain(
        '**Assessment**\n\n- **What this means:** No data for 1 January until 9:10 AM.',
      );
      expect(update).toContain(
        '<details><summary>Evidence: 1 call, as they ran</summary>',
      );
      expect(update.endsWith('<sub>Times are in UTC.</sub>')).toBe(true);
      // The ticket keeps what the pane hides: the team reads its own names.
      expect(update).toContain('acme-prod.records.delivery_steps');
      expect(update).not.toContain('example');
    },
  );

  test('names only the action items that are new or changed', async ($, on) => {
    engine(on);
    trackerServer(on);
    await opened($);
    const asked = open('Tell the producer?');

    await call($, 'update_action_items', {items: [asked]});
    await call($, 'record_finding', HAPPENED);
    await comment(
      $,
      posted(await call($, 'compose_update', {story: STORY, update: true}))
        .update,
    );
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'cause',
      status: 'done',
      headline: 'the producer wrote the file late',
    });
    const same = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );
    await comment($, same.update);
    await call($, 'update_action_items', {
      items: [
        asked,
        {label: 'Agree a deadline?', state: 'decided', note: 'Yes, 6:00 AM.'},
      ],
    });
    const added = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(same.update).not.toContain('Action items');
    // Only the changed item: the finding was posted already, so it is not again.
    expect(added.update).toBe(
      [
        '## Action items, new or changed',
        '- **Agree a deadline?**\n\n    > **Decided.** Yes, 6:00 AM.',
        '<sub>Times are in UTC.</sub>',
      ].join('\n\n'),
    );
    // The summary keeps every item.
    expect(added.summary).toContain(
      [
        '### Action items',
        '- **Tell the producer?**\n\n    > **Open.** The data owner decides.',
        '- **Agree a deadline?**\n\n    > **Decided.** Yes, 6:00 AM.',
      ].join('\n\n'),
    );
  });

  test('writes the summary alone, and leaves every finding for the next update', async ($, on) => {
    engine(on);
    trackerServer(on);
    await opened($);

    await call($, 'record_finding', HAPPENED);
    const alone = posted(
      await call($, 'compose_update', {story: STORY, update: false}),
    );
    // Posting the summary puts no finding on the ticket.
    await comment($, alone.summary);
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );
    await comment($, update);

    expect(alone.note).toContain(
      "Post the summary below on the incident's ticket",
    );
    expect(alone.note).not.toContain('The update:');
    expect(alone.summary).toContain(`## Incident summary\n\n${STORY}`);
    expect(alone.update).toBe('');
    expect(update).toContain('## What happened: one late file, no bad data');
    // With nothing new, the summary alone is still written.
    expect(
      posted(await call($, 'compose_update', {story: STORY, update: false}))
        .summary,
    ).toContain('**Where it is:**\n\n- **Investigate:** in progress.');
  });

  test('refuses when nothing is new', async ($, on) => {
    engine(on);
    trackerServer(on);
    await opened($, {
      ...OPENED,
      onTicket: {
        parts: [
          {
            part: 'prevent',
            headline: 'an alert when the file is not there by 6 AM',
            status: 'proposed',
          },
        ],
        actions: [],
      },
    });

    expect(
      await call($, 'compose_update', {story: STORY, update: true}),
    ).toMatchObject({
      text: NOTHING_NEW,
    });
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'prevent',
      status: 'proposed',
    });
    await comment(
      $,
      posted(await call($, 'compose_update', {story: STORY, update: true}))
        .update,
    );
    expect(
      await call($, 'compose_update', {story: STORY, update: true}),
    ).toMatchObject({
      text: NOTHING_NEW,
    });
  });

  test('tells the incident as a story in the summary, and ends it with a hidden line', async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', {
      ...HAPPENED,
      headline: 'the report had no data at 7 AM',
    });
    await call($, 'record_finding', {
      part: 'cause',
      status: 'done',
      headline: 'the producer wrote the file late',
      summary: 'Late.',
      facts: [],
      drafts: [
        {
          title: 'Question for the producer',
          text: 'Hello,\n\nwhy was the file late?',
        },
      ],
    });
    const {summary, update} = posted(
      await call($, 'compose_update', {
        story: 'The producer wrote the file at 8:40 AM. The data was complete.',
        update: true,
      }),
    );

    expect(summary.split('\n\n')).toEqual([
      '## Incident summary',
      'The producer wrote the file at 8:40 AM. The data was complete.',
      '**Where it is:**',
      '- **Investigate:** done.\n- **Resolve:** not started.\n- **Prevent:** not started.',
      '### Action items',
      'No action items.',
      '<sub>The agent keeps this summary current. The comments below tell each part in full.</sub>',
      '<!-- end of the incident summary -->',
    ]);
    // The summary names no other comment: each text stands on its own.
    expect(summary).not.toMatch(/update|Draft/);
    // A draft is a quote, ready to send, line by line.
    expect(update).toContain(
      '### Draft: Question for the producer\n\n> Hello,\n>\n> why was the file late?',
    );
    // A part that adds nothing to the update's lead gets no section.
    expect(update).not.toContain('### Cause');
    expect(update).not.toContain('<details>');
  });

  test("shows each stage's status in the summary as the agent gave it", async ($, on) => {
    engine(on);
    await opened($);

    await call($, 'record_finding', HAPPENED);
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'cause',
      status: 'waiting',
      waitingOn: "the producer's answer",
    });
    await call($, 'record_finding', {
      part: 'resolve',
      status: 'waiting',
      waitingOn: "the team's rerun of the delivery",
      headline: 'no run of the delivery has passed',
      facts: [],
    });
    await call($, 'record_finding', {
      part: 'prevent',
      status: 'proposed',
      headline: 'an earlier alert would have helped',
      facts: [],
    });
    const {summary} = posted(
      await call($, 'compose_update', {story: STORY, update: false}),
    );

    expect(summary).toContain(
      "**Where it is:**\n\n- **Investigate:** waits on the producer's answer.\n- **Resolve:** waits on the team's rerun of the delivery.\n- **Prevent:** proposed, awaiting the team.",
    );
  });

  test('counts the update as posted only once a call posts it', async ($, on) => {
    engine(on);
    trackerServer(on);
    await opened($);
    const settled = {
      label: 'Alert at 6 AM?',
      state: 'decided',
      note: 'Yes, to the on-call.',
    };

    // Composed, then composed again without posting: the second still names
    // the item, and carries the finding.
    await call($, 'update_action_items', {items: [settled]});
    await call($, 'compose_update', {story: STORY, update: true});
    await call($, 'record_finding', HAPPENED);
    const second = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(second.update).toContain(
      '- **Alert at 6 AM?**\n\n    > **Decided.** Yes, to the on-call.',
    );
    expect(second.update).toContain(
      '## What happened: one late file, no bad data',
    );

    // Posted with the agent's own words around it: on the ticket from then on.
    await comment($, `Posting the update.\n\n${second.update}`);
    expect(
      await call($, 'compose_update', {story: STORY, update: true}),
    ).toMatchObject({
      text: NOTHING_NEW,
    });
  });

  test('leaves the update pending when the post fails, or posts another comment', async ($, on) => {
    engine(on);
    trackerServer(on, true);
    await opened($);

    await call($, 'record_finding', HAPPENED);
    const first = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );
    await comment($, first.update);
    await comment($, 'An unrelated comment.');
    const again = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(again.update).toContain(
      '## What happened: one late file, no bad data',
    );
  });

  test("leads with the incident's news, not with a proposal to prevent it", async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    await call($, 'record_finding', {
      part: 'cause',
      status: 'done',
      headline: 'the producer sent the file of the day before',
      summary: 'The file held the trips of 31 December.',
      facts: [],
    });
    await call($, 'record_finding', {
      part: 'prevent',
      status: 'proposed',
      headline: 'an alert when the file is not there by 6 AM',
      summary: 'The alert would have told the team at 6 AM.',
      facts: [
        {label: 'Would have fired', value: '1 of 90 deliveries', calls: [1]},
      ],
    });
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update.split('\n\n').slice(0, 7)).toEqual([
      '## Cause: the producer sent the file of the day before',
      'The file held the trips of 31 December.',
      '**Status:** done.',
      '### Prevent: an alert when the file is not there by 6 AM',
      'The alert would have told the team at 6 AM.',
      '**Status:** proposed, awaiting the team.',
      '- **Would have fired:** 1 of 90 deliveries (call 1)',
    ]);
  });

  test('writes a draft once, as the later part gives it', async ($, on) => {
    engine(on);
    await opened($);

    const question = (text: string) => [
      {title: 'Question for the producer', text},
    ];
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'cause',
      status: 'done',
      drafts: question('Why was the file late?'),
    });
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'resolve',
      status: 'waiting',
      waitingOn: "the team's rerun of the delivery",
      drafts: question('Why was the file late, and will it be late again?'),
    });
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update.match(/### Draft: /g)).toHaveLength(1);
    expect(update).toContain(
      '### Draft: Question for the producer\n\n> Why was the file late, and will it be late again?',
    );
  });

  test('shows a long query whole in the evidence', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    // One query of over 2,000 characters, longer than the pane shows.
    const columns = Array.from({length: 150}, (_, i) => `column_${i}`);
    const sql = `SELECT ${columns.join(', ')} FROM daily_file`;
    await query($, sql);
    await call($, 'record_finding', happenedCiting([1]));
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain(`"query": "${sql}"`);
    expect(update).not.toContain('more characters');
  });

  test("names a file read by its path in the workspace, never the machine's folders", async ($, on) => {
    engine(on);
    on(
      'tool.call',
      {tool: 'Read'} as never,
      (() => ({
        result: '{}',
        text: 'file',
      })) as never,
    );
    await opened($);

    await $.tool.call({
      tool: 'Read',
      file_path: '/work/records/run-1.json',
    } as never);
    await $.tool.call({
      tool: 'Read',
      file_path: '/home/someone/shared/records/run-2.json',
    } as never);
    await call($, 'record_finding', happenedCiting([1, 2]));
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain('"file_path": "records/run-1.json"');
    expect(update).toContain('"file_path": "records/run-2.json"');
    expect(update).not.toContain('/work/');
    expect(update).not.toContain('/home/');
  });

  test('gives as evidence each call that a fact or a table cites, once', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    await opened($);

    await query($, 'SELECT 1');
    await query($, 'SELECT 2');
    await query($, 'SELECT 3');
    await call($, 'record_finding', {
      ...HAPPENED,
      facts: [
        {label: 'Deliveries hit', value: '1', calls: [1]},
        {label: 'Rows', value: '20', calls: [1]},
      ],
      tables: [
        {
          title: 'Runs of the delivery',
          columns: ['Run', 'Result'],
          rows: [{cells: ['First', 'Failed']}],
          calls: [3],
        },
      ],
    });
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain(
      '<details><summary>Evidence: 2 calls, as they ran</summary>',
    );
    expect(update).toContain('**Call 1**');
    expect(update).toContain('**Call 3**');
    expect(update).not.toContain('**Call 2**');
  });

  test('covers every part that the ticket does not hold yet', async ($, on) => {
    engine(on);
    recordsServer(on, 1);
    trackerServer(on);
    await opened($);

    await query($, 'SELECT 1');
    await query($, 'SELECT 2');
    await query($, 'SELECT 3');
    await call($, 'record_finding', happenedCiting([1, 2]));
    await call($, 'record_finding', {
      ...happenedCiting([2, 3]),
      part: 'cause',
      headline: 'the producer wrote the file late',
      summary: 'The producer wrote the file at 8:40 AM.',
    });
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    // The newest part leads; each earlier part tells its own headline,
    // summary and status.
    expect(update.split('\n\n').slice(0, 8)).toEqual([
      '## Cause: the producer wrote the file late',
      'The producer wrote the file at 8:40 AM.',
      '**Status:** done.',
      '### What happened: one late file, no bad data',
      'The file for 1 January arrived late. Nothing else was hit.',
      '**Status:** done.',
      '- **Deliveries hit:** 1 (the file for 1 January) (calls 1 and 2)',
      '### Cause',
    ]);
    // Each call once, with the parts that cite it.
    expect(update).toContain(
      '<details><summary>Evidence: 3 calls, as they ran</summary>',
    );
    expect(
      [...update.matchAll(/^\| (\d) \|.*\| ([^|]+) \|$/gm)].map(
        one => `${one[1]}: ${one[2]}`,
      ),
    ).toEqual(['1: What happened', '2: What happened, Cause', '3: Cause']);

    // Posted once, both parts are on the ticket.
    await comment($, update);
    expect(
      await call($, 'compose_update', {story: STORY, update: true}),
    ).toMatchObject({
      text: NOTHING_NEW,
    });
  });
});
