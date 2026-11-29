# Report

Lead with the result's `status`: `pass`, `needs-human`, `blocked`
(review mode), `unconverged`, or `skipped`, and its `exit`.  A run that
leaves an unsure or unverifiable finding exits as `needs-human`, never
as `pass`.  Then give:

- **Score**: the score S (0 to 4) and each axis's level at the kept revision.
- **Findings by axis**, important first, each with its state, as in
  `[important] src/cart.ts:42 total skips the discount when qty is 0.  (correctness, open)`.
  A `partly fixed` finding carries a `remainder`: give it after the
  state.
- **Redo**: each entry in the result's `redo` (`key`, `title`): a fix
  the loop reversed with its round, for a person to apply again.
- **Needs human**: each unsure finding, for a person to judge.
- **Unverifiable**: each entry in the result's `unverifiable`, with its
  `needs`, for a person to settle from the outside source.
- **Not reviewed**: files in no bundle, past the later bundles; advise a split.
- **Hand-offs**: suggest `simplify` when two maintainability findings
  are open, and `security-review` when the security axis fired on an
  authentication or crypto path.
- **Outside the root**: list each path in the result's `outside` as
  changed outside the repository root, for the user to check, and mark
  each one in a `busy` directory as possibly another session's.  No
  agent restores them.
- **Close** with one line per axis: its count of open findings and its worst.
