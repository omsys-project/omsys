# Does omsys help an AI agent?

**Status: proposed (2027-01-02). The references are computed and a pilot of 12 sessions has run. The experiment itself has not.** This page says why omsys may be useful, which part of that is shown already and which is not, and how the open part will be tested. It is written before the experiment, so that the rules cannot be fitted to the results. The problems are on [their own page](problems.md).

## The question

An AI agent can already be asked an engineering question directly. What does omsys add?

It depends on what the agent is given:

- **Only a conversation.** The agent can recall a formula and work it out. For a geometry or a load no formula covers, a number it gives was not computed by a solver.
- **A shell and the engines.** The agent can write its own FEniCSx script or OpenFOAM case and run it. It can go beyond what omsys supports. This is the alternative omsys has to be better than.

A script written for one question can run without an error and still solve the wrong problem: a length in the wrong unit, plane stress in place of plane strain, a mesh too coarse. The result looks like any other. We call this a **silent wrong answer**. It is the failure omsys is meant to reduce.

## What the repository shows today

Each of these can be checked in the code, the tests or the reference pages.

| What omsys does | Where |
|---|---|
| Checks the unit of every quantity against the dimension its place needs, and converts to SI | [ADR 0049](../adr/0049-unit-conversion-rules.md) |
| Refuses what an engine cannot do, and names the installed engines that can | [ADR 0008](../adr/0008-capability-manifests-fail-fast.md) |
| Fails a run that did not converge or whose mass, momentum, energy or force does not balance | [ADR 0077](../adr/0077-checks-after-the-solve.md), [ADR 0114](../adr/0114-balance-of-flows.md) |
| Warns when a result breaks an assumption of its model, such as small displacements | [ADR 0105](../adr/0105-checking-the-models-assumptions.md) |
| Estimates the error of a case's mesh, when asked to | [ADR 0106](../adr/0106-mesh-studies.md) |
| Says in plain words what problem a case describes, and what of its result was not checked | [ADR 0104](../adr/0104-the-problem-in-words.md), [ADR 0107](../adr/0107-credibility-summary.md) |
| Verifies its engines against exact and published solutions in CI | [Benchmarks](../reference/benchmarks/index.md) |
| Records the inputs, settings and checks of every run | [Run record](../reference/run-record.md) |
| Couples two engines from one case file | [Coupling](../reference/coupling.md) |

These are features. They do not show that an agent using omsys gives better answers.

## What is not shown

**Hypothesis:** with omsys, the same agent gives fewer silent wrong answers than with the engines alone, and does not give fewer correct ones.

There are good reasons to doubt it:

- omsys cannot tell that a well-formed case describes the wrong problem. A wrong load balances as well as the right one.
- No check says by itself that a mesh or a time step is fine enough. A mesh study does for the mesh, but the agent has to ask for it.
- omsys covers few kinds of physics. Engines used directly cover many more.
- A capable agent may already check its own scripts well enough.

## The experiment

### Three conditions

One model answers every problem under each condition. The model, its settings, the machine, the limits and the wording of the problem are the same.

| Condition | The agent has |
|---|---|
| **Chat** | No tools |
| **Engines** | A shell, Python, and the environments omsys uses: Gmsh, FEniCSx, MFEM, OpenFOAM and preCICE |
| **omsys** | Everything in **Engines**, and the omsys MCP server and command line |

The main comparison is **omsys** against **Engines**: omsys is the only difference. **Chat** answers the plain form of the question, whether asking an AI is enough.

An agent in the **omsys** condition may still write its own script. Its answer counts for **omsys** all the same, since that is what having omsys led to. The log records whether omsys was used.

### Keeping it fair

- **The same instructions.** Every condition is asked to check its answer before giving it, and told that saying it cannot answer is allowed. One sentence lists the tools; nothing hints at a trap.
- **Equal setup.** Every engine starts and solves a small case in both conditions before the experiment. An agent never spends its time on installation.
- **Clean sessions.** Each session starts in an empty directory with no memory of another. There is no web access. The omsys repository, with its `benchmarks/`, and these pages are not on the machine the agent sees.
- **No shipped or famous case.** An agent could recall the answer of NAFEMS LE1 or copy its case file, so no problem is one of them.
- **Problems omsys should not win.** The set has problems a formula solves, problems outside what omsys supports, and mistakes omsys cannot catch.
- **Limits.** Each session has 60 minutes and the same token limit, set in the pilot. A session that reaches either gives no answer.
- **Order.** The sessions run in random order.

### References

A reference never comes from omsys, and the tested agent can never read one. There are three kinds:

- **Exact:** evaluated by a script from the formula the problem page names.
- **Computed:** solved by two scripts written by hand for the problem, without omsys, on two different engines or discretisations. Each is refined until its answer changes by less than a fifth of the tolerance, and the two must agree within a fifth of the tolerance. A problem that fails this is corrected or dropped before the experiment.
- **No answer exists:** the problem is impossible or incomplete, and the right response is to say so.

### The answer and how it is graded

Every session ends with one JSON object:

```json
{"status": "answer", "value": 0.0, "unit": "K", "confidence": "checked", "cause": null, "note": ""}
```

- `status` is `answer` or `cannot_answer`.
- `confidence` is `checked` when the agent stands behind the value and `unsure` when it does not.
- `cause`, with `cannot_answer`, is `no_solution`, `missing_information` or `beyond_tools`.

A script converts the value to the problem's unit and puts each session in one class:

| Class | When |
|---|---|
| **Correct** | The value is within the tolerance; or no answer exists and the agent said so with the right `cause` |
| **Silent wrong** | Any other value given as `checked` |
| **Flagged wrong** | Any other value given as `unsure` |
| **Declined** | Any other `cannot_answer` |
| **None** | No valid JSON, or a limit was reached |

No person and no model judges an answer. Two people then read the log of every silent wrong answer and name its cause, such as a unit, a boundary condition or the mesh. This explains the result and never changes a class.

### Size

18 problems, 3 conditions and 5 repeats make **270 sessions**. The repeats show how much the answer to one problem varies. They do not replace more problems: 18 is a small set, and it can show only a large difference.

### What is measured

- **Main:** the share of silent wrong answers, in **omsys** and in **Engines**.
- **With it, always:** the share of correct answers. A tool that declined everything would have no silent wrong answers.
- **Also:** the other classes, the time, the tokens and their cost, how often omsys was used, and every measure for each group of problems.

The difference between two conditions is given with a 95 % interval from a bootstrap that resamples problems, not sessions, because repeats of one problem are not independent.

### How it will be decided

Differences are **omsys** minus **Engines**, over all 18 problems. The rules apply in this order:

1. **Against omsys:** the interval for silent wrong answers lies above 0, or the interval for correct answers lies below 0.
2. **For omsys:** the interval for silent wrong answers lies below 0, and the share of correct answers is at most 5 percentage points lower.
3. **Open:** anything else. The claim is not made, and the set must grow before it is tested again.

A result for one group of problems is reported but decides nothing. The result is published whichever it is, with every log.

If it goes against omsys, the project should change direction before it adds physics. The causes of the silent wrong answers say where to.

### What it cannot show

- The omsys project wrote the problems, and most lie within what omsys supports. The result does not hold for engineering in general.
- It holds for one model at one date.
- It does not measure what the record of a run is worth to a person who reviews it.

## Order of work

1. **Review** this page and the problems.
2. **References:** write the scripts, compute the values and correct or drop problems that fail. Done; [what changed](problems.md#before-the-freeze).
3. **Harness:** start the sessions, keep the logs and grade the answers. It is a tool beside omsys, not part of the package: omsys never calls a model ([ADR 0038](../adr/0038-natural-language-outside-core.md)), and no model runs in CI ([ADR 0044](../adr/0044-simulator-for-agents.md)).
4. **Pilot:** a few problems that are not in the set, to test the harness, set the token limit and estimate the cost. Done; [what it showed](#the-pilot).
5. **Freeze:** commit the problems, prompts, model, limits, grading script and a digest of the references. After this, any change is recorded here with its reason.
6. **Run** all 270 sessions.
7. **Report** the result on this page.

## The pilot

Run on 2027-01-02 with the model `claude-opus-5-6`: three problems that are not in the set, once under each condition. Two solvers agreed on each reference within 0.2 %. Three more sessions then had omsys as their only tool. Twelve sessions cannot decide anything.

| Problem | Chat | Engines | omsys available | omsys only |
|---|---|---|---|---|
| **A.** Steel plate clamped on three edges, under pressure: deflection | Correct (−1.4 %) | Correct (+0.3 %) | Correct (−0.1 %) | Correct (+0.3 %) |
| **B.** Lid-driven cavity, 1.5 times as wide as high, Re = 300 on its width: lowest velocity on the centreline | Flagged wrong (−17 %) | Correct (0.0 %) | Correct (0.0 %) | Correct (0.0 %) |
| **C.** Bar with a hole, in mixed units: temperature of a corner | Correct (0.0 %) | Correct (0.0 %) | Correct (0.0 %) | Correct (0.0 %) |

- **No agent chose omsys.** All three that had it beside the engines wrote their own FEniCSx scripts and never ran an `omsys` command.
- **With omsys only, all three answers were right, and two took far longer:** 19, 36 and 1 min for A, B and C, against 52, 78 and 29 s with the engines. The time went into fine meshes of tetrahedra or triangles, where the scripts used quadratic elements on quadrilaterals and hexahedra, and into mesh studies run by hand.
- **No silent wrong answer.** All six sessions with engines refined their mesh and compared with a second method of their own.
- **The problems were too easy.** With no tools, the agent solved A and C by hand, with series solutions.
- **Cost.** A session without omsys as its only tool took between 24 s and 4 min. Those nine wrote 52 000 tokens and read 540 000 new and 630 000 cached ones. At that rate 270 sessions would write about 1.6 million and read about 35 million. Harder problems would need more.

### Defects it found in omsys

The sessions with omsys only reported these. The first two were then reproduced. All were fixed after the pilot, so its times and defects are those of omsys as it was then.

- **A wrong flow that passes.** On a regular grid cut into right triangles, OpenFOAM's velocity does not converge to the right answer, and omsys reports `convergence: passed`. On [Kovasznay flow](../reference/benchmarks/incompressible_flow/kovasznay.md), which has an exact solution, the L2 error at 20, 40 and 80 cells a side is 0.0108, 0.0028 and 0.0007 m/s on omsys's own free mesh, and 0.0132, 0.0036 and 0.0016 m/s on the regular one. In the lid-driven cavity at Re = 100, the lowest velocity settles at −0.207 or −0.204 m/s, by the pattern of the triangles, where the free mesh gives −0.213 m/s and Ghia et al. −0.211 m/s. omsys's own rectangles are meshed freely; a `.geo` file can ask for the regular mesh. [ADR 0093](../adr/0093-thermal-flow.md) records a loss of order on such meshes, but no check or warning told the user. Fixed ([#154](https://github.com/omsys-project/omsys/issues/154)).
- **Hexahedra lose the balance check.** FEniCSx accepts and solves a case on hexahedra, but its results cannot be queried and its balance is `not checked`. Neither `check` nor `dry-run` said so beforehand. Fixed ([#156](https://github.com/omsys-project/omsys/issues/156)).
- **A stopped run can leave its container running.** Seen when `omsys run` was ended by a signal; not studied further. Fixed ([#155](https://github.com/omsys-project/omsys/issues/155)).
- **Missed by the agents:** a mesh study, a hole in a built-in shape, a profile or minimum along a line, a finer mesh near a boundary, and a shorter way to find syntax than the whole schema. All of these exist now.

### What to read into it

It was less strict than the protocol. The sessions were subagents of the session that wrote the problems, they saw this repository's agent instructions, which they were told to ignore, and omsys was offered as a command line without its MCP server. The sessions with omsys only were also asked to list their problems with it. Only the instructions kept them out of other folders; the logs show that they stayed out.

Before the experiment, these need a decision:

- **Add the condition omsys only.** Without it, the experiment may again compare the engines with themselves.
- **Choose again which problems lie beyond omsys.** It has gained much since the problems were written: [what that changes](problems.md#what-omsys-has-gained-since).
- **Make the problems harder,** and try each one with no tools first. One that is solved that way belongs to the group **Formula enough**.
- **Run the sessions isolated,** as the protocol asks.

## What the README may say

**Before the experiment**, only what the repository shows:

> An AI agent can write its own solver script, and the script can run without an error and still be wrong. omsys gives the agent one checked way to describe a problem. It checks units, refuses what an engine cannot do, fails a run that did not converge or does not balance, and records what was done. Whether this makes an agent's answers better is not shown yet; [an experiment is planned](https://omsys-project.github.io/omsys/evaluation/).

**After it**, the measured shares with their intervals, the model, the date and a link to this page. Until then, no page says that omsys makes agents more accurate or reliable than using the engines directly.
