Use a workflow to make a plan for this task. You are the orchestrator. Do not change code.

Task: {task}

Rules:
1. Start researcher agents to read the code and the documents that the task touches. For each researcher, select your own model for hard questions and the opus model for the others. Run a maximum of 5 at the same time.
2. Write the plan to `docs/plans/` as one Markdown file. The plan has waves. Each wave has rows. A row is one unit of work for one implementor, with the files it owns and the test that proves it.
3. Rows in the same wave must not touch the same files.
4. End the plan with the checks that a reviewer must do after all waves.

When the plan is complete, give its file path and a summary in two short sentences.
