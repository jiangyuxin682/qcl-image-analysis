# Working on QCL Image Analysis

Use English for all project documentation, including research notes, notebook prose, figures, report templates, generated reports and packaged copies. The user may discuss the work in another language.

## At the start of a task

1. Read [Project status](docs/PROJECT_STATUS.md) and [Next steps](docs/TODO.md). Check the working tree and recent commits. Preserve existing edits and local research files.
2. Read the relevant [processing](docs/PROCESSING.md), [segmentation](docs/SEGMENTATION.md) or [tracking](docs/TRACKING.md) notes and [decision history](docs/DESIGN_DECISIONS.md). Check current code and data when the notes may be stale.
3. For a catch-up request, summarize the last verified result, open questions and the next concrete action. Follow the user's current priorities.

## Maintain the record automatically

Before finishing substantive work, including experiments, design discussions and partial or blocked tasks, update the relevant records without waiting for a reminder.

- Refresh the short handoff in PROJECT_STATUS.md and add a dated entry for meaningful progress. Include what changed, evidence, checks run or skipped, blockers and where to resume.
- Update TODO.md when priorities, completion criteria or outstanding work change. Distinguish suggestions from commitments.
- Update the relevant module notes for changes to behavior, parameters, data formats or interpretation. Keep user-facing instructions in ui/ current.
- Append consequential choices to DESIGN_DECISIONS.md with date, rationale, alternatives, limitations and evidence. Mark superseded decisions and link their replacements. Preserve uncertainty and distinguish proposals from accepted choices.
- For experiments record dataset, frame range, bands, model/settings, units, comparison population and artifact paths. Separate estimates from human validation. Never infer identity from a frame-local label.
- Use repository-relative paths and flag local-only artifacts. Avoid secrets, raw data and chat transcripts. Verify links and report the checks performed. Do not commit or publish unless requested.

Leave documents unchanged for purely conversational or read-only tasks with no new findings. Respect explicit requests to avoid edits.
