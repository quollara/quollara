import {describe, expect, test} from 'claude-code/testing';
import {
  PANE,
  OPENED,
  TRIAGE,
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
        'The incident pane shows the incident. Record each step with record_finding. As you recorded it: Detect not started. Triage not started. Diagnose not started. Resolve not started. Prevent not started. Report not started.',
    });
  });

  test('takes the incident up with the steps as its ticket gives them', async ($, on) => {
    engine(on);
    const asked = {
      label: 'Tell the producer?',
      state: 'open',
      note: 'The data owner decides.',
    };
    const answer = await opened($, {
      ...OPENED,
      onTicket: {
        steps: [
          {
            step: 'detect',
            headline: 'the report had no data at 7 AM',
            status: 'done',
          },
          {
            step: 'triage',
            headline: 'one late file, no bad data',
            status: 'done',
          },
          {
            step: 'diagnose',
            headline: 'the producer wrote the file late',
            status: 'waiting',
            waitingOn: "the producer's answer",
          },
        ],
        actions: [asked],
      },
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    // The ticket's steps, read back as the agent gave them.
    expect(answer).toMatchObject({
      result:
        "The incident pane shows the incident. Record each step with record_finding. As you recorded it: Detect done. Triage done. Diagnose waits on the producer's answer. Resolve not started. Prevent not started. Report not started.",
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
      ...TRIAGE,
      step: 'resolve',
      headline: 'nothing to repair',
    });
    const {summary, update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain(
      '### Action items, new or changed\n\n- **Agree a deadline?**\n\n    > **Open.** The producer decides.',
    );
    expect(update).not.toContain('Tell the producer?');
    expect(summary).toContain(
      "**Where it is:**\n\n- Detect: done.\n- Triage: done.\n- Diagnose: waits on the producer's answer.\n- Resolve: done.",
    );
  });

  test("refuses a ticket's step without its status", async ($, on) => {
    engine(on);

    expect(
      await opened($, {
        ...OPENED,
        onTicket: {
          steps: [{step: 'detect', headline: 'the report had no data'}],
          actions: [],
        },
      }),
    ).toMatchObject({
      text: 'Give the status of detect in onTicket: done, or waiting with what it waits on.',
    });
  });

  test('heads the update of a step that the ticket held as updated', async ($, on) => {
    engine(on);
    await opened($, {
      ...OPENED,
      onTicket: {
        steps: [
          {
            step: 'triage',
            headline: 'one late file, no bad data',
            status: 'done',
          },
        ],
        actions: [],
      },
    });

    await call($, 'record_finding', TRIAGE);
    const {update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update.split('\n\n').slice(0, 2)).toEqual([
      '## Triage, updated: one late file, no bad data',
      'The file for 1 January arrived late. Nothing else was hit.',
    ]);
  });
});
