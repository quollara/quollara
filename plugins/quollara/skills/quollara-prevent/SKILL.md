---
name: quollara-prevent
description: Proposes a change that catches or stops a data failure the next time, from one incident ticket or several, such as a new or changed check, an alert, or an agreement with the producer. Counts in Quollara's run records how often the change would have fired, opens a pull request for a check, and records the team's decision on the ticket. Use it when the team or the user asks to prevent a failure, often when a problem comes back.
---

# Prevent a data failure

A prevention is a change that catches a failure earlier or stops it from
happening, such as a new or changed check, an alert, or an agreement with
the producer. The team decides whether to make it. Bring the team the
evidence and a proposal that it can weigh, and record its decision on the
ticket.

Start Prevent only when the team or the user asks for it. A fix that puts
one delivery right belongs to Resolve, in the skill quollara-incident.

## What you do and what you leave to the team

Follow the sections "What you do on your own" and "What you leave to the
team" of quollara-incident. The team also merges each pull request, and
agrees to or declines each change.

## The procedure

1. Read `quollara.toml`, the guides that it names, and
   `references/records.md` of quollara-incident, as that skill's procedure
   says.
2. Open the incident with `open_incident` on the ticket where the team
   started Prevent, and give in `onTicket` the parts that the ticket
   already covers. If the team names earlier tickets of the same failure,
   read each one and name it in the header facts.
3. Count in a query how often the failure happened and how often the
   change would have fired. Count over every delivery in the records, not
   only the incidents, and name the deliveries that no run checked. For an
   alert, say whether it fires once for each delivery or at each check.
   For a new check, count on the data, with the meaning that the rule's
   documentation gives.
4. Say what the change would catch, what it would miss, and what it
   assumes. If the change depends on how someone else works, write it as a
   proposal to them in the finding's `drafts`.
5. If the change is a check and `[checks]` names the team's checks
   repository, open a pull request there as the checks guide says. Write
   the check the way the team writes its checks. In the pull request, say
   what went wrong, what the check does and how often it would have fired,
   and link each ticket.
6. Record Prevent with `record_finding` as `proposed`, and add an action
   item that asks the team to agree or decline. Then compose and post an
   update, as "Keep the ticket current" in quollara-incident says.
7. When the team answers, record Prevent as `agreed` or `declined`. Quote
   the answer in `answer`, with the call that read it, and mark the action
   item decided.

Write every text by the rules of "Get these facts right" in
quollara-incident. For counts, see `references/example-counts.md` of that
skill.

## When Prevent ends

Prevent ends when the team agrees or declines. An agreed check shows in the
records as a new check version from the suite's next run. Prevent never
keeps the ticket open. If a proposal still waits on the team when the
ticket closes, move it to a follow-up ticket, as `references/ticket.md` of
quollara-incident says.
