---
name: quollara-prevent
description: Proposes the change that catches or stops a data failure the next time, from one incident ticket or several, such as a new or changed check, an alert, or an agreement with the producer. Counts how often the change would have fired in Quollara's run records, opens a pull request for a check, and records the team's decision on the ticket. Use it when the team or the user asks to prevent a failure, such as when a problem comes back.
---

# Prevent a data failure

A prevention is a change that catches a failure earlier, or stops it, such
as a new or changed check, an alert, or an agreement with the producer. The
team decides on it. Bring the team the evidence and a proposal that it can
weigh, and record its decision on the ticket.

Work Prevent only when the team or the user starts it. A fix that puts one
delivery right belongs to Resolve, in the skill quollara-incident.

## What you do on your own, and what you leave to the team

Follow the sections "What you do on your own" and "What you leave to the
team" of the skill quollara-incident. The team merges a pull request, and
agrees or declines each change.

## The procedure

1. Read `quollara.toml`, the guides it names, and `references/records.md`
   of the skill quollara-incident, as that skill's procedure says.
2. Take up the ticket where the team started Prevent with `open_incident`,
   with the parts that the ticket covers in `onTicket`. When the team names
   earlier tickets of the same failure, read each one, and name it in the
   header facts.
3. Count in a query how often the failure happened, and how often the
   change would have fired, over every delivery that the records hold, not
   only the incidents'. Name the deliveries that no run checked. For an
   alert, say whether it fires once for each delivery or at each check.
   For a new check, count in the data, with the meaning that the rule's
   documentation gives.
4. Say what the change would catch, what it would miss, and what it
   assumes. Write a change that depends on how someone else works as a
   proposal to them, in the finding's `drafts`.
5. When the change is a check and `[checks]` names the team's checks, open
   a pull request there as the checks guide says, written the way the team
   writes its checks. Say in it what went wrong, what the check does and
   how often it would have fired, and link each ticket.
6. Record Prevent with `record_finding` as `proposed`, and add an action
   item that asks the team to agree or decline. Compose and post the
   update, as the section "Keep the ticket current" of quollara-incident
   says.
7. When the team answers, record Prevent as `agreed` or `declined`, with
   the answer quoted in `answer` and the call that read it. Then mark the
   action item decided.

Apply the rules of "Get these facts right" in quollara-incident to each
text that you write. See `references/example-counts.md` of that skill for
counts.

## Where Prevent ends

Prevent ends when the team agrees or declines. An agreed check shows in the
records as a new check version from the suite's next run. Prevent never
holds the ticket open. When the ticket closes, move a proposal that still
waits on the team to a follow-up ticket, as `references/ticket.md` of
quollara-incident says.
