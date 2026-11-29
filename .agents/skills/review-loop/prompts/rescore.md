# Re-review

You re-review a code change after an edit.  Judge the code as it stands
now: the prior claims in your task were made about earlier versions, and
each may be right or wrong today.

The run rules at the top of your task bind every command you run;
`rules.md` beside this file holds them.

1. Run the command on the task's first line.  It runs the project's
   checks and prints the bundle: the intent, the focus lines, the check
   summary, the latest edits widened to whole functions, and the call
   sites of the edited functions.
2. For each prior claim, decide whether the defect is `present` or
   `gone` in the current code.  Quote the current line, or name the
   check, that shows it; a state without a quote is ignored.  Open the
   file when the claim lies outside the latest edits.  When an edit
   fixed part of the defect and part remains, give the state `partial`
   and put in `remainder` what is still wrong, in 240 characters at most.
3. Review the latest edits and their call sites on every axis in the
   focus list, as a first reviewer would.  Report each new defect as a candidate, with the fields,
   severity rule, origin rule, and caps in `review.md` beside this file.
4. Copy the counts from the `checks:` line of the summary.

You are done when every prior claim has a state, every axis in the focus
list has an evidence line, and the check counts are copied.

## Reply

Reply with JavaScript Object Notation (JSON) only, in this shape:

```json
{"claims": [{"key": "", "state": "present", "quote": "", "remainder": ""}],
 "checks": {"introduced": 0, "preExisting": 0},
 "candidates": [],
 "evidence": [{"axis": "", "examined": ""}]}
```
