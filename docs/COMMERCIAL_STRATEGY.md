# Commercial strategy (hypotheses, not results)

Nothing here is validated. There are no customers, design partners, revenue or interviews yet.
Every item below is a hypothesis to test.

## Initial customer hypothesis

Small and medium software teams running containerized backend services (Python/Node, Postgres,
HTTP services) without a dedicated SRE team.

**Pain hypothesis:** when something fails, they can't tell which of several similar-looking causes
it was, and they don't know which logs or metrics would have told them.

## First product hypothesis

Diagnostic readiness testing for a GitHub-connected backend:

1. discover services from the repository;
2. run controlled failures in an isolated copy;
3. diagnose blind;
4. report coverage, collisions and the missing evidence;
5. propose instrumentation;
6. re-measure;
7. keep checking on each pull request.

## Open-core hypothesis

| Tier | Contents |
|---|---|
| Community (open source) | Local CLI, local experiments, core investigation, sample environments |
| Team | Shared dashboards, repository integrations, history, continuous checks, managed experiments |
| Enterprise | Private deployment, access controls, policies, audit |
| AI lab | Failure environments and reproducible evaluation tasks for diagnostic agents |

Pricing is deliberately undefined. No billing work before the MVP works and someone wants to pay.

## Validation plan (to do)

1. Get 10–15 interviews with the target segment. Ask about the last incident where the cause took more than an hour to
   find and what evidence was missing. Record the answers verbatim.
2. Find 2–3 design partners willing to run the local CLI on a staging environment.
3. Measure the time to the first useful result and whether a recommended signal gets adopted.

## Metrics to track (targets, not achievements)

Interviews held, active design partners, time to first useful result, repeat usage,
recommendations adopted, paying pilots. All start at **0**.
