Use a workflow for this task. You are the orchestrator.

Task: {task}

Rules:
1. If the repository has a plan with waves and rows for this task, follow it. If it has none, split the task into independent rows first.
2. Give each row to one implementor agent. Use the opus model for implementors. Run a maximum of 5 implementors at the same time.
3. Each implementor works on its own files, runs the tests for its row, and reports what it changed.
4. After all implementors are complete, run one reviewer agent on your own model. The reviewer reads the full change, runs the tests, and reports each defect.
5. Correct the defects that the reviewer confirms. Then stop.
6. Do not push, publish or deploy.

When the work is complete, give a summary in two short sentences.
