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
        'The incident pane shows the incident at Detect. Record each step with record_finding.',
    });
  });

  test('takes the incident up where its ticket left it', async ($, on) => {
    engine(on);
    const asked = {
      label: 'Tell the producer?',
      state: 'open',
      note: 'The data owner decides.',
    };
    const answer = await opened($, {
      ...OPENED,
      onTicket: {
        at: 'diagnose',
        steps: [
          {step: 'detect', headline: 'the report had no data at 7 AM'},
          {step: 'triage', headline: 'one late file, no bad data'},
          {step: 'diagnose', headline: 'the producer wrote the file late'},
        ],
        actions: [asked],
      },
    });
    const ui = await $.ui.mount({...PANE, surface: 'terminal'});

    expect(answer).toMatchObject({
      result:
        'The incident pane shows the incident at Diagnose. Record each step with record_finding.',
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
      at: 'resolve',
      headline: 'nothing to repair',
    });
    const {summary, update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(update).toContain(
      '### Action items, new or changed\n\n- **Agree a deadline?**\n\n    > **Open.** The producer decides.',
    );
    expect(update).not.toContain('Tell the producer?');
    // The ticket's steps count as done.
    expect(summary).toContain(
      '**Where it is:** Resolve, step 4 of 6. Detect, Triage and Diagnose are done.',
    );
  });

  test('takes the step from the ticket, not from the steps that it covers', async ($, on) => {
    engine(on);
    const answer = await opened($, {
      ...OPENED,
      onTicket: {
        at: 'resolve',
        steps: [
          {step: 'resolve', headline: 'no run has passed yet'},
          {step: 'prevent', headline: 'alert at 6 AM'},
        ],
        actions: [],
      },
    });

    expect(answer).toMatchObject({
      result: expect.stringContaining('the incident at Resolve.'),
    });
  });

  test('corrects an earlier step while the incident stays at the step of the ticket', async ($, on) => {
    engine(on);
    await opened($, {
      ...OPENED,
      onTicket: {
        at: 'prevent',
        steps: [{step: 'prevent', headline: 'alert at 6 AM'}],
        actions: [],
      },
    });

    const answer = await call($, 'record_finding', {...TRIAGE, at: 'prevent'});
    const {note, summary, update} = posted(
      await call($, 'compose_update', {story: STORY, update: true}),
    );

    expect(answer).toMatchObject({
      result: expect.stringContaining('The incident is at Prevent.'),
    });
    expect(note).toContain(
      'show on the ticket that the incident is at Prevent',
    );
    expect(summary).toContain('**Where it is:** Prevent, step 5 of 6.');
    expect(update.split('\n\n').slice(0, 3)).toEqual([
      '## Triage: one late file, no bad data',
      'The file for 1 January arrived late. Nothing else was hit.',
      'This corrects Triage. The incident is at Prevent.',
    ]);
  });
});
