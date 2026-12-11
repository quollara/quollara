import {describe, expect, test} from 'claude-code/testing';
import {
  PANE,
  OPENED,
  HAPPENED,
  STORY,
  engine,
  call,
  opened,
  posted,
} from '../support/engine';

describe('open_incident', () => {
  test('opens only in a tracker and a time zone that the mod knows', async ($, on) => {
    engine(on);

    expect(await opened($, {...OPENED, tracker: 'unknown'})).toMatchObject({
      text: 'No tracker "unknown". The trackers are github.',
    });
    expect(
      await call($, 'open_incident', {...OPENED, timeZone: 'Mars/Olympus'}),
    ).toMatchObject({
      text: '"Mars/Olympus" is no IANA time zone; give an IANA name, such as UTC or Europe/London.',
    });
    expect(await call($, 'open_incident', OPENED)).toMatchObject({
      result:
        'The incident pane shows the incident. Record each part with record_finding. The parts stand as you recorded them. What happened, not started. Cause, not started. Resolve, not started. Prevent, not started.',
    });
  });

  test('takes the incident up with the parts as its ticket gives them', async ($, on) => {
    engine(on);
    const asked = {
      label: 'Tell the producer?',
      state: 'open',
      note: 'The data owner decides.',
    };
    const answer = await opened($, {
      ...OPENED,
      onTicket: {
        parts: [
          {
            part: 'happened',
            headline: 'one late file, no bad data',
            status: 'done',
          },
          {
            part: 'cause',
            headline: 'the producer wrote the file late',
            status: 'waiting',
            waitingOn: "the producer's answer",
          },
          {
            part: 'resolve',
            headline: 'the data passes again',
            status: 'passing',
          },
        ],
        actions: [asked],
      },
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    // The ticket's parts, read back as the agent gave them.
    expect(answer).toMatchObject({
      result:
        "The incident pane shows the incident. Record each part with record_finding. The parts stand as you recorded them. What happened, done. Cause, waits on the producer's answer. Resolve, data passes again, awaiting the team's confirmation. Prevent, not started.",
    });
    expect(
      await ui.find({type: 'Text', text: 'the producer wrote the file late'}),
    ).toBeDefined();
    expect(
      await ui.findAll({
        type: 'Text',
        text: 'On the ticket, from an earlier session.',
      }),
    ).toHaveLength(3);
    expect(
      await ui.find({type: 'Text', text: 'Tell the producer?'}),
    ).toBeDefined();
    await ui.unmount();

    await call($, 'update_action_items', {
      items: [
        asked,
        {
          label: 'Agree a deadline?',
          state: 'open',
          note: 'The producer decides.',
        },
      ],
    });
    await call($, 'record_finding', {
      ...HAPPENED,
      part: 'prevent',
      status: 'proposed',
      headline: 'an alert when the file is not there by 6 AM',
    });
    const {summary, update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain(
      '### Action items, new or changed\n\n- **Agree a deadline?**\n\n    > **Open.** The producer decides.',
    );
    expect(update).not.toContain('Tell the producer?');
    expect(summary).toContain(
      "**Where it is:**\n\n- **Investigate:** waits on the producer's answer.\n- **Resolve:** data passes again, awaiting the team's confirmation.\n- **Prevent:** proposed, awaiting the team.",
    );
  });

  test("refuses a ticket's part without a status it takes", async ($, on) => {
    engine(on);

    expect(
      await opened($, {
        ...OPENED,
        onTicket: {
          parts: [{part: 'happened', headline: 'the report had no data'}],
          actions: [],
        },
      }),
    ).toMatchObject({
      text: 'Give What happened in onTicket the status done or waiting.',
    });
  });

  test("refuses a ticket's status that rests on the team without the team's answer", async ($, on) => {
    engine(on);

    expect(
      await opened($, {
        ...OPENED,
        onTicket: {
          parts: [
            {part: 'resolve', headline: 'rerun done', status: 'resolved'},
          ],
          actions: [],
        },
      }),
    ).toMatchObject({
      text: "Give in onTicket the team's answer that Resolve resolved rests on, word for word.",
    });
  });

  test('heads the update of a part that the ticket held as updated', async ($, on) => {
    engine(on);
    await opened($, {
      ...OPENED,
      onTicket: {
        parts: [
          {
            part: 'happened',
            headline: 'one late file, no bad data',
            status: 'done',
          },
        ],
        actions: [],
      },
    });

    await call($, 'record_finding', HAPPENED);
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update.split('\n\n').slice(0, 2)).toEqual([
      '## What happened, updated: one late file, no bad data',
      'The file for 1 January arrived late. Nothing else was hit.',
    ]);
  });
});
