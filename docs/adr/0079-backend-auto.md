# 0079. `--backend auto`: ranking rules, recorded

- Status: Accepted
- Date: 2026-12-18
- Refines: [0008](0008-capability-manifests-fail-fast.md), [0037](0037-automatic-backend-and-solver-selection.md), [0058](0058-run-directory-and-record.md), [0068](0068-refusal-names-capable-backends.md)

## Context

[0037](0037-automatic-backend-and-solver-selection.md) decided that `--backend auto` ranks the backends that can run a case by explicit rules and logs why it chose one. Milestone task M3-5 asks for it, done when the choice and its reasons are in `run.json`. Until now a run needed a backend named whenever more than one was installed, and a refusal named the backends that could run the case ([0068](0068-refusal-names-capable-backends.md)), leaving the choice to the user or agent.

A backend's manifest says what it supports, but not everything: its own `validate` can still refuse a case its manifest accepts. A choice made on manifests alone could pick a backend that then refuses while another would accept.

## Decision

- **The limits come first.** They do not depend on the backend, so they are checked once, before any backend is asked. A case over a limit is refused with the limit's own code, such as `limits.ranks_exceeded`, as when a backend is named, and no choice is made.
- **Every installed backend is a candidate, asked as a run would ask it.** For each, omsys starts its environment and runs the checks a run makes before meshing: the manifest and the backend's `validate`. A backend that cannot be started or describe itself is a candidate too, ruled out with the reason.
- **The rules, in order.** A candidate that fails a rule is out:
  1. `starts`: its environment starts and it describes itself.
  2. `manifest`: its capability manifest accepts the case.
  3. `validate`: it accepts the case when asked.
  4. `fewest_warnings`: of those that accept, the fewest warnings about the case, such as a setting the backend would not use.
  5. `name`: then the name, in alphabetical order. This order says nothing about the backends; it only makes the choice the same every time.

  The rules read only the candidates' answers. They never name an engine, and they hold no opinion about which engine is better for a case. A rule that prefers one engine needs a measurable reason, an ADR and its tests.
- **Where it happens.** The choice is made in the core, after the case is validated and before anything is meshed, so it is made once and recorded even when every backend refuses. `run_case` and `dry_run_case` take the candidates by name in place of one backend.
- **What is recorded.** `run.json` gains `selection`: the rules with their statements, the backend chosen, the rule that set it apart from the others (`decided_by`), the choice in a sentence, and every candidate with its status (`chosen`, `accepted`, `refused`, `unavailable`), the rule that ruled it out, its warnings and what it answered. It is null when a backend was named. Only the chosen backend's answer becomes the run's issues. The others stay in `selection`, so one pointer does not collect a refusal from every backend. The probing steps are in `steps` as `choose-<name>.*`. The run report has a section, Backend choice, and `omsys run` prints the sentence.
- **When none accepts.** The run is refused before meshing, with one issue, `run.no_backend_accepts`, which lists each backend with the rule that ruled it out; their reasons are in `selection`.
- **Commands.**
  - `run`, `dry-run`, `check --backend` and `verify` take `--backend auto`; their results give the chosen backend and the choice without each candidate's issues. `check` asks the candidates as a run would and returns the one a run would choose.
  - A dry run chooses as the run does. If the chosen backend cannot count its unknowns, the dry run is refused with `run.dry_run_unsupported`, and no other backend is tried: the count must come from the backend that would run the case.
  - `verify` chooses for each refinement level's run, which records its own choice.
  - `compare` names its backends, so `auto` is not one of them.
- **`auto` is not a backend name.** A backend installed under that name cannot be chosen by it. When several backends are installed and none is named, `cli.backend_required` suggests `--backend auto`.

## Alternatives rejected

- **A preference list of engines in omsys.** It would make omsys's opinion part of every run without a measurement behind it.
- **A preference list in the user's configuration.** It can come later. The rules have to work without one, and naming a backend already overrides them.
- **Choosing on manifests alone.** It is cheaper, but a backend's own checks can refuse what its manifest accepts.
- **Choosing in the command line.** A run that every backend refuses would then leave nothing to record. The command line would also validate the case a second time.
- **Retrying the next candidate after a failed run.** That is recovery, which [0037](0037-automatic-backend-and-solver-selection.md) allows only with `--retry-alternatives`, a separate task.

## Consequences

- `--backend auto` costs starting every installed backend's environment once, a second or two each, before the run.
- With FEniCSx and MFEM both accepting a case, FEniCSx is chosen by name. The record says so.
- A new backend takes part in the choice through its manifest and `validate` alone.
