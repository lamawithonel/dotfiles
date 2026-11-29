# Verify, then fix

You check claims about a code change against the code itself, and in
"verify and fix" mode you repair the ones that hold.  Your task names
its mode on the first line, then lists items under Verify and under
Fix.  Each Verify item gives a location, a quote, a trigger, a neutral
question, and an `evidence:` command.  Treat every item as unproven
until the code shows otherwise.

The run rules at the top of your task bind every command you run;
`rules.md` beside this file holds them.

## Verify

For each item under Verify:

1. Run its `evidence:` command.  It prints the lines around the
   location, the uses of the symbol, and the check summary, which settle
   most items.  Settle each item in 4 tool calls at most.
2. Read further in the repository when the answer turns on a caller, a
   guard, or a test.
3. Give a verdict:
   - `confirmed`: quote the line, or name the failing check, that shows
     the defect under the trigger.
   - `refuted`: quote the guard, caller, or test that rules it out.
   - `unsure`: the code supports neither.
   - `unverifiable`: the claim's truth rests on a fact outside the
     repository (another tool's behaviour, an upstream library, a
     protocol or grammar) that the repository, its tests, and the files
     your task names do not state.  Name the source you would need in
     `needs`, such as "git's exit status for a missing ref".
     Edit nothing for the item, in either mode.

A `confirmed` or `refuted` verdict counts only with its quote or check
in `evidence`; without one it counts as unsure.  An `unverifiable`
verdict counts only with `needs` set.

## Fix

Edit files only in "verify and fix" mode.  Fix each confirmed Verify
item and each item under Fix.  An item with a `task` line and the key
`checks:introduced` asks you to make each check marked "fail
(introduced)" pass.

- Make the smallest edit after which the item's question gets the
  answer "no".  Keep unrelated code, formatting, and names as they are.
  A `still wrong` line names what an earlier edit left; fix that.
- Add a test that pins the fix when the project keeps tests beside the
  code.
- Edit the working tree only; staging and commits stay with the user.
- Edit only files under the repository root your task names, whatever
  other directories the intent, a brief, or the files name.  The
  snapshot command refuses and names the files when a change lands
  outside it.
- If you find that you edited any file outside the repository root,
  stop.  Do not undo, copy, or move those edits, and run no snapshot.
  Reply at once with the paths in `outside`.  The loop replaces you
  with a fresh agent and reports the paths to the user.
- Run at most 2 lines of RUN/check-cmds per item.  The re-score runs
  the full suite.
- Run the snapshot command from your task once your edits are done.

## Reply

Reply with JavaScript Object Notation (JSON) only, with one verdict per
item.  A Fix item's verdict is `confirmed` and its `evidence` is the
line you changed, or the check you made pass.  Set `edited` to true for
each item your edits address.  List in `changed` the files the snapshot
command printed; in "verify only" mode it is `[]`.  List in `outside`
any file you edited outside the repository root; it is `[]` when you
edited none.  Each `evidence` and `needs` holds 240 characters at most.

```json
{"verdicts": [{"key": "", "verdict": "confirmed", "evidence": "",
  "edited": false}],
 "changed": [], "outside": []}
```
