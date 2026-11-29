export const meta = {
  name: 'review-loop',
  description: 'Review a change, verify and fix important findings, and re-review each fix in a fresh agent, for three rounds at most.',
  whenToUse: 'Run by the review-loop skill through scriptPath, or nested by another workflow.  Args: { skill, run, mode, plan, bands, efforts, maxRounds, preamble }.',
  phases: [
    { title: 'Prep', detail: 'scope.sh --summary, only when no plan is given' },
    { title: 'Review', detail: 'one reviewer per chunk, then one per later chunk (files the cap cut)' },
    { title: 'Verify', detail: 'verify candidates, fix the confirmed ones' },
    { title: 'Re-score', detail: 'a fresh re-review of the fix' },
  ],
}

// BEGIN score
// Pure loop logic: merge, levels, S, keep-best, and exits.  The copies in
// scripts/score.mjs and workflow/review-loop.js stay byte-identical;
// tests/score.test.mjs fails when they differ.

const MARGIN = 0.4
const CAP = Object.freeze({ important: 8, minor: 2 })
const NEAR_LINES = 3
const CHECKS_KEY = 'checks:introduced'
const STATUS = Object.freeze({
  pass: 'pass', review: 'blocked', skip: 'skipped', escape: 'needs-human', 'needs-human': 'needs-human',
})

/** Only an important, introduced finding can gate. */
function gates(c) {
  return c.severity === 'important' && c.origin === 'introduced'
}

/** One defect: the same key, or one file and axis within three lines. */
function same(a, b) {
  return a.key === b.key
    || (a.file === b.file && a.axis === b.axis && Math.abs(a.line - b.line) <= NEAR_LINES)
}

function norm(c) {
  const axis = String(c.axis || 'correctness').toLowerCase()
  return {
    ...c,
    axis,
    key: String(c.key || `${axis}:${c.file}:${c.line}`),
    severity: c.severity === 'important' && axis !== 'maintainability' ? 'important' : 'minor',
    origin: c.origin === 'pre-existing' ? 'pre-existing' : 'introduced',
    line: Number(c.line) || 0,
  }
}

/** Fold a duplicate into a ledger entry: union, never vote. */
function union(o, c) {
  const u = {
    ...o,
    severity: o.severity === 'important' ? o.severity : c.severity,
    origin: o.origin === 'introduced' ? o.origin : c.origin,
  }
  if (o.status === 'closed') return { ...u, status: 'confirmed', closedAt: undefined }
  if (o.status === 'refuted' || (o.status === 'reported' && gates(u))) return { ...u, status: 'pending' }
  return u
}

/**
 * Merge candidate lists, one per review call, into the ledger.  Each list
 * keeps 8 important and 2 minor candidates at most; drops are returned.
 */
function merge(ledger, lists, rev) {
  const out = [...ledger]
  const dropped = []
  let reopened = false
  for (const list of lists) {
    const seen = { important: 0, minor: 0 }
    for (const c of list.map(norm)) {
      seen[c.severity] += 1
      const i = out.findIndex(o => same(o, c))
      if (seen[c.severity] > CAP[c.severity]) {
        dropped.push({ key: c.key, why: 'cap' })
      } else if (i < 0) {
        out.push({ ...c, status: gates(c) ? 'pending' : 'reported', foundAt: rev })
      } else {
        reopened = reopened || out[i].status === 'closed'
        dropped.push({ key: c.key, why: `same as ${out[i].key}` })
        out[i] = union(out[i], c)
      }
    }
  }
  return { ledger: out, dropped, reopened }
}

/** Level 0 to 4 per axis: 4 less its confirmed findings, or failing checks. */
function levels(rev, axes) {
  const out = {}
  for (const a of axes) {
    const n = a === 'checks' ? rev.checksFailed : rev.open.filter(o => o.axis === a).length
    out[a] = Math.max(0, 4 - n)
  }
  return out
}

/** S = sum(w x L) / sum(w) over the applicable axes. */
function score(rev, axes, weights) {
  const lv = levels(rev, axes)
  let num = 0
  let den = 0
  for (const a of axes) {
    const w = weights[a] ?? 1
    num += w * lv[a]
    den += w
  }
  return den ? num / den : 4
}

/** Keep-best order: fewer failing checks, then fewer findings, then S by the margin. */
function beats(a, b, axes, weights) {
  if (a.checksFailed !== b.checksFailed) return a.checksFailed < b.checksFailed
  if (a.open.length !== b.open.length) return a.open.length < b.open.length
  return score(a, axes, weights) >= score(b, axes, weights) + MARGIN - 1e-9
}

/** Index of the best revision; a later one must beat it to replace it. */
function pick(revs, axes, weights) {
  let best = 0
  revs.forEach((r, i) => {
    if (i > 0 && beats(r, revs[best], axes, weights)) best = i
  })
  return best
}

/** Always-on and fired axes, plus any axis with a confirmed finding. */
function axesOf(s, extra = []) {
  const out = new Set(s.plan.axes || [])
  for (const r of [...s.revs, ...extra]) for (const o of r.open) out.add(o.axis)
  return [...out]
}

function best(s) {
  return pick(s.revs, axesOf(s), s.plan.weights || {})
}

/** The revision under review, as its verified ledger stands now. */
function current(s) {
  const open = s.ledger.filter(c => gates(c) && c.status === 'confirmed')
  return {
    checksFailed: s.checksFailed,
    open: open.map(c => ({ key: c.key, axis: c.axis })),
    unsure: s.ledger.filter(c => gates(c) && c.status === 'unsure').map(c => c.key),
  }
}

/** A replaced fixer's call does not count against the cap. */
function callCap(s) {
  return 6 + Math.max(0, (s.plan.chunks || []).length - 1) + (s.plan.later || []).length + s.replaced
}

function owed(s) {
  const open = s.ledger.filter(c => gates(c) && c.status === 'confirmed')
  return s.checksFailed > 0 ? [...open, { key: CHECKS_KEY }] : open
}

function start(plan, opts = {}) {
  const rounds = Math.trunc(Number(opts.maxRounds)) || 3
  return {
    plan,
    run: opts.run || plan.run,
    mode: opts.mode === 'review' ? 'review' : 'fix',
    maxRounds: Math.min(3, Math.max(1, rounds)),
    round: 1,
    phase: 'review',
    ledger: [],
    revs: [],
    patches: [],
    checksFailed: Number(plan.checks?.introduced) || 0,
    calls: 0,
    laterDone: false,
    fixing: false,
    stuck: false,
    reopened: false,
    dropped: [],
    held: undefined,
    outside: [],
    replaced: 0,
    replacedIn: 0,
  }
}

/** Take the first exit that applies to the newest revision, else go on. */
function gate(s) {
  const last = s.revs.length - 1
  const rev = s.revs[last]
  if (!rev.checksFailed && !rev.open.length) return finish(s, 'pass')
  if (last > 0 && best(s) !== last) return finish(s, 'not-better')
  if (s.reopened) return finish(s, 'repeat')
  if (s.stuck) return finish(s, 'stuck')
  if (s.round >= s.maxRounds) return finish(s, 'cap')
  if (s.mode !== 'fix') return finish(s, 'review')
  if (!s.fixing || s.calls + 1 > callCap(s)) return finish(s, 'budget')
  const claims = s.ledger.filter(c => gates(c) && !['pending', 'unverifiable'].includes(c.status))
  return {
    step: 'rescore',
    claims: claims.map(c => ({ key: c.key, file: c.file, line: c.line, claim: c.claim, quote: c.quote })),
    axes: [...new Set(claims.map(c => c.axis))],
  }
}

/** The next step for state s: review, verify, rescore, or exit. */
function next(s) {
  if (s.phase === 'review') {
    const act = s.plan.skip ? finish(s, 'skip') : { step: 'review', chunks: s.plan.chunks || [] }
    return { state: s, act }
  }
  if (s.phase === 'failed') return { state: s, act: finish(s, 'no-reply') }
  if (s.phase === 'escaped') return { state: s, act: finish(s, 'escape') }
  // The fixer's reply waits until the contain step shows it stayed in the root.
  if (s.phase === 'held') return { state: s, act: { step: 'contain', force: Boolean(s.held.reply.outside?.length) } }
  // Run the discarded verify again, for a fresh agent.
  if (s.phase === 'replace') return { state: { ...s, phase: 'evaluated', held: undefined }, act: s.held.act }
  if (s.phase === 'evaluated') {
    // Files the chunk cap cut get one review of their own before any verify.
    if (!s.laterDone && s.plan.later?.length) {
      return { state: s, act: { step: 'review', later: true, chunks: s.plan.later.map(l => l.chunk) } }
    }
    const verify = s.ledger.filter(c => c.status === 'pending')
    const fixing = s.mode === 'fix' && s.round < s.maxRounds && !s.reopened && s.calls + 2 <= callCap(s)
    const fix = fixing ? owed(s) : []
    if (verify.length || fix.length) {
      const hope = current(s)
      const axes = axesOf(s, [hope])
      const weights = s.plan.weights || {}
      const cannotWin = s.revs.length && !beats(hope, s.revs[pick(s.revs, axes, weights)], axes, weights)
      if (cannotWin) return { state: s, act: finish(s, 'not-better') }
      if (s.calls + 1 > callCap(s)) return { state: s, act: finish(s, 'budget') }
      return { state: s, act: { step: 'verify', fixing, verify, fix } }
    }
  }
  const t = { ...s, revs: [...s.revs, current(s)] }
  return { state: t, act: gate(t) }
}

function verified(s, act, reply) {
  const said = new Map((reply.verdicts || []).map(v => [v.key, v]))
  const asked = new Set(act.verify.map(c => c.key))
  const ledger = s.ledger.map(c => {
    if (!asked.has(c.key)) return c
    const v = said.get(c.key)
    const grounded = v && ['confirmed', 'refuted'].includes(v.verdict) && String(v.evidence || '').trim()
    const needs = String(v?.needs || '').trim()
    if (v?.verdict === 'unverifiable' && needs) return { ...c, status: 'unverifiable', needs }
    return { ...c, status: grounded ? v.verdict : 'unsure' }
  })
  const confirmed = ledger.filter(c => asked.has(c.key) && c.status === 'confirmed')
  const due = act.fixing ? [...act.fix, ...confirmed].map(c => c.key) : []
  // The snapshot's own `changed` list decides whether the round has a patch,
  // never a verdict's `edited` claim.  A round with none keeps its slot as '',
  // so patches stay aligned with revisions; the next patch takes the next number.
  const patch = act.fixing && (reply.changed || []).length > 0 ? `${s.run}/round-${s.patches.filter(Boolean).length + 1}.patch` : ''
  return {
    ...s,
    ledger,
    calls: s.calls + 1,
    phase: 'verified',
    fixing: act.fixing,
    stuck: due.some(k => said.get(k)?.edited !== true),
    patches: act.fixing ? [...s.patches, patch] : s.patches,
  }
}

/**
 * The contain reply says whether the fixer escaped the root.  If not, take
 * its verify reply.  If so, discard that reply: replace the fixer once per
 * round, and end as needs-human on a second escape.
 */
function contained(s, reply) {
  const said = s.held.reply
  const paths = [...(reply.outside || []), ...(said.outside || [])]
  if (reply.escaped !== true && !paths.length) return verified({ ...s, held: undefined }, s.held.act, said)
  const base = { ...s, calls: s.calls + 1, outside: [...new Set([...s.outside, ...paths])] }
  if (s.replacedIn === s.round) return { ...base, phase: 'escaped', held: undefined }
  return { ...base, phase: 'replace', replaced: s.replaced + 1, replacedIn: s.round }
}

/** A re-score claim's state; `partial` without a remainder counts as present. */
function claimState(r) {
  const remainder = String(r.remainder || '').trim()
  return r.state === 'partial' && !remainder ? { state: 'present' } : { state: r.state, remainder }
}

/**
 * A claim's status after the re-reviewer says it is present, partial, or gone.
 * A partial claim stays confirmed, so it blocks pass and is fixed again; its
 * remainder and revision are kept for the result.
 */
function recheck(c, said, rev) {
  const back = said?.state === 'present' || said?.state === 'partial'
  const part = said?.state === 'partial' ? { remainder: said.remainder, partialAt: rev } : { remainder: undefined, partialAt: undefined }
  if (back && c.status === 'closed') return { ...c, ...part, status: 'confirmed', closedAt: undefined }
  if (back && c.status === 'refuted') return { ...c, status: 'pending' }
  if (back && c.status === 'confirmed') return { ...c, ...part }
  if (said?.state === 'gone' && ['confirmed', 'unsure'].includes(c.status)) return { ...c, ...part, status: 'closed', closedAt: rev }
  return c
}

function rescored(s, reply) {
  const rev = s.revs.length
  const quoted = (reply.claims || []).filter(r => String(r.quote || '').trim())
  const said = new Map(quoted.map(r => [r.key, claimState(r)]))
  const reopened = s.ledger.some(c => c.status === 'closed' && ['present', 'partial'].includes(said.get(c.key)?.state))
  const m = merge(s.ledger.map(c => recheck(c, said.get(c.key), rev)), [reply.candidates || []], rev)
  return {
    ...s,
    ledger: m.ledger,
    dropped: [...s.dropped, ...m.dropped],
    reopened: reopened || m.reopened,
    checksFailed: Number(reply.checks?.introduced) || 0,
    calls: s.calls + 1,
    round: s.round + 1,
    phase: 'evaluated',
    fixing: false,
    stuck: false,
  }
}

/** Fold one step's reply into the state.  A missing reply never passes. */
function apply(s, act, reply) {
  if (act.step === 'review') {
    const ok = Array.isArray(reply) && reply.length === act.chunks.length && reply.every(Boolean)
    if (!ok) return { ...s, phase: 'failed' }
    const m = merge(s.ledger, reply.map(r => r.candidates || []), 0)
    return { ...s, ledger: m.ledger, dropped: [...s.dropped, ...m.dropped], calls: s.calls + reply.length, laterDone: s.laterDone || Boolean(act.later), phase: 'evaluated' }
  }
  if (!reply) return { ...s, phase: 'failed' }
  if (act.step === 'contain') return contained(s, reply)
  if (act.step === 'verify') return act.fixing ? { ...s, phase: 'held', held: { act, reply } } : verified(s, act, reply)
  return rescored(s, reply)
}

function stateAt(c, b) {
  if (!gates(c)) return c.origin === 'pre-existing' ? 'pre-existing' : 'minor'
  if (c.closedAt !== undefined && c.closedAt <= b) return 'fixed'
  if (c.status === 'confirmed' && c.partialAt !== undefined && c.partialAt <= b) return 'partly fixed'
  return { unsure: 'needs-human', pending: 'unverified', unverifiable: 'unverifiable' }[c.status] || 'open'
}

/**
 * The exit: status, best revision, patches to reverse, and findings at the best revision.
 * A pass that leaves an unsure or unverifiable finding exits as needs-human.
 */
function finish(s, wanted) {
  const axes = axesOf(s)
  const weights = s.plan.weights || {}
  const b = s.revs.length ? pick(s.revs, axes, weights) : 0
  const atBest = s.ledger.filter(c => c.foundAt <= b && c.status !== 'refuted')
  const needsHuman = atBest.filter(c => gates(c) && c.status === 'unsure').map(c => c.key)
  const unverifiable = atBest.filter(c => gates(c) && c.status === 'unverifiable').map(c => ({ key: c.key, claim: c.claim, needs: c.needs }))
  const exit = wanted === 'pass' && (needsHuman.length || unverifiable.length) ? 'needs-human' : wanted
  return {
    step: 'exit',
    status: STATUS[exit] || 'unconverged',
    exit,
    best: b,
    reverse: s.patches.slice(b).filter(Boolean).reverse(),
    // Findings a reverted round's re-score marked gone: their fixes went with the round.
    redo: atBest.filter(c => gates(c) && c.status === 'closed' && c.closedAt > b).map(c => ({ key: c.key, title: c.claim })),
    revisions: s.revs.map(r => ({
      S: Math.round(score(r, axes, weights) * 100) / 100,
      levels: levels(r, axes),
      open: r.open.map(o => o.key),
    })),
    findings: atBest.map(c => {
      const state = stateAt(c, b)
      return {
        key: c.key, axis: c.axis, severity: c.severity, file: c.file, line: c.line, claim: c.claim, state,
        remainder: state === 'partly fixed' ? c.remainder : undefined,
      }
    }),
    needsHuman,
    unverifiable,
    notReviewed: [...(s.laterDone ? [] : (s.plan.later || []).flatMap(l => l.files)), ...(s.plan.notReviewed || [])],
    outside: s.outside,
    calls: s.calls,
    dropped: s.dropped.length,
  }
}

function itemText(c, skill, run) {
  if (c.key === CHECKS_KEY) {
    return `- key: ${c.key}\n  task: make each check marked "fail (introduced)" in ${run}/checks.txt pass`
  }
  const symbol = String(c.key).split(':')[2] || ''
  return [
    `- key: ${c.key}`,
    `  file: ${c.file}, line ${c.line}`,
    `  quote: ${c.quote}`,
    `  trigger: ${c.trigger}`,
    `  question: ${c.question}`,
    ...(c.remainder ? [`  still wrong: ${c.remainder}`] : []),
    `  evidence: ${skill}/scripts/scope.sh --evidence ${run} ${c.file} ${c.line}${symbol ? ` ${symbol}` : ''}`,
  ].join('\n')
}

/** The verify-fix task: location, quote, trigger, and question; never severity or claim. */
function verifyText(act, skill, run, root = '') {
  const parts = [`Mode: ${act.fixing ? 'verify and fix' : 'verify only'}`]
  if (root) parts.push(`Repository root: ${root}.  Edit only files under it, whatever other paths the intent or the files name.`)
  parts.push(`Check commands: ${run}/check-cmds`)
  if (act.verify.length) parts.push('## Verify', act.verify.map(c => itemText(c, skill, run)).join('\n'))
  if (act.fix.length) parts.push('## Fix', act.fix.map(c => itemText(c, skill, run)).join('\n'))
  if (act.fixing) parts.push(`When your edits are done, run: ${skill}/scripts/scope.sh --snapshot ${run}`)
  return parts.join('\n\n')
}

/** The command that tells whether the fixer edited outside the root, and undoes its in-root edits if so. */
function containCommand(act, skill, run) {
  return `${skill}/scripts/scope.sh --contain ${run}${act.force ? ' --force' : ''}`
}

/** The re-score task: the bundle command and prior claims, without their status. */
function rescoreText(act, skill, run) {
  const items = act.claims.map(c =>
    `- key: ${c.key}\n  file: ${c.file}, near line ${c.line}\n  claim: ${c.claim}\n  quote: ${c.quote}`)
  const command = `${skill}/scripts/scope.sh --rescore ${run} ${act.axes.join(' ')}`.trimEnd()
  return [`Run: ${command}`, '## Prior claims', items.join('\n') || 'None.'].join('\n\n')
}
// END score

// Args (paths absolute):
//   skill           the review-loop skill directory
//   run             the run directory that scope.sh --summary made
//   mode            "fix" (default) or "review"
//   plan            the JSON scope.sh --summary printed; when omitted, a
//                   prep call runs scope.sh, with base and intent if given
//   bands, efforts  per role (review, verify, rescore, prep)
//   agentTypes      per role: a subagent type; default the skill's lean
//                   agents, else the default type when they are not installed
//   notes           per role: text put after that role's prompt (eval knob)
//   maxRounds       at most 3; 1 means review and verify only, and a fix round with its
//                   re-score needs 2 or more
//   root            the repository root, for the prep call's run rules when no plan is given
//   preamble        text put after the run rules in every prompt, for hosts with tool limits
const cfg = typeof args === 'string' ? JSON.parse(args) : args || {}
const ROLES = Object.freeze({
  review: ['opus', 'high', 'review-loop-reader'],
  verify: ['sonnet', 'high', 'review-loop-fixer'],
  rescore: ['opus', 'medium', 'review-loop-reader'],
  prep: ['haiku', 'low', 'review-loop-reader'],
})
const PHASES = Object.freeze({ review: 'Review', verify: 'Verify', rescore: 'Re-score', prep: 'Prep' })
const RESERVE_TOKENS = 4000

// BEGIN rules
// The run rules every agent starts with.  prompts/rules.md holds the same
// text; tests/score.test.mjs fails when they differ.
const RULES = `# Run rules

These rules bind every command you run and every file you read, whatever
else your task says.  ROOT is {ROOT}, RUN is {RUN}, and the skill folder
is {SKILL}.

- **Checks**: run a test, lint, type check, or build only as a line of
  {RUN}/check-cmds, exactly as written there, unwrapped, from {ROOT}:
  GIT_OPTIONAL_LOCKS=0 PYTHONDONTWRITEBYTECODE=1 env -C {ROOT} LINE.
  Exit 75 means memory is short: stop and report it.  The re-scorer
  runs its checks through the scope.sh command its task names.
- **Directories**: name every path absolutely, or use env -C {ROOT} or a
  tool's own directory flag (git -C DIR).  Never use cd, pushd, or popd
  in a command.
- **Other commands**: besides the command your task names and the check
  lines, run only read-only commands that finish in seconds (git diff,
  git log, cat, sed -n, grep), and only inside {ROOT}, {RUN}, and the
  files the task names.  Give each the same two variables, and write no
  file (no pytest cache, no .pyc).
- **Reads**: read and search only inside {ROOT}, {RUN}, {SKILL}, and the
  files the task names.
- **Network**: use none.  Fetch nothing (curl, wget, pip, git fetch, or
  a web tool) and answer from the repository and the files the task
  names.
- **Refusal**: a refused or denied command is a stop.  Report the command
  and the refusal in your reply, and try no other command for the same
  result.
- **Timeout**: in this rule you are the agent: if an agent's command
  times out and keeps running in the background, that counts as running.
  The agent reports it, and nothing new starts until it has ended.`
// END rules

/** The run rules with ROOT, RUN, and the skill folder filled in, then the caller's preamble. */
function lead() {
  const values = {
    ROOT: plan?.root || cfg.root || 'the working directory',
    RUN: plan?.run || cfg.run || 'the run directory that scope.sh --summary prints',
    SKILL: cfg.skill,
  }
  const rules = RULES.replace(/\{(ROOT|RUN|SKILL)\}/g, (_, name) => values[name])
  return cfg.preamble ? `${rules}\n\n${cfg.preamble}\n\n` : `${rules}\n\n`
}

const STR = { type: 'string' }
const SHORT = { type: 'string', maxLength: 240 }
const INT = { type: 'integer' }
const CHECKS = {
  type: 'object',
  properties: { introduced: INT, preExisting: INT },
  required: ['introduced', 'preExisting'],
}
const CANDIDATE = {
  type: 'object',
  properties: {
    key: STR,
    axis: STR,
    severity: { enum: ['important', 'minor'] },
    origin: { enum: ['introduced', 'pre-existing'] },
    file: STR,
    line: INT,
    quote: STR,
    claim: SHORT,
    trigger: SHORT,
    question: SHORT,
  },
  required: ['key', 'axis', 'severity', 'origin', 'file', 'line', 'quote', 'claim', 'trigger', 'question'],
}
const CANDIDATES = { type: 'array', items: CANDIDATE, maxItems: 10 }
const EVIDENCE = {
  type: 'array',
  items: { type: 'object', properties: { axis: STR, examined: SHORT }, required: ['axis', 'examined'] },
}
const REVIEW = {
  type: 'object',
  properties: { candidates: CANDIDATES, evidence: EVIDENCE },
  required: ['candidates', 'evidence'],
}
const VERIFY = {
  type: 'object',
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          key: STR,
          verdict: { enum: ['confirmed', 'refuted', 'unsure', 'unverifiable'] },
          evidence: SHORT,
          needs: SHORT,
          edited: { type: 'boolean' },
        },
        required: ['key', 'verdict', 'evidence', 'edited'],
      },
    },
    changed: { type: 'array', items: STR },
    outside: { type: 'array', items: STR },
  },
  required: ['verdicts', 'changed'],
}
const CONTAIN = {
  type: 'object',
  properties: { escaped: { type: 'boolean' }, outside: { type: 'array', items: STR } },
  required: ['escaped', 'outside'],
}
const RESCORE = {
  type: 'object',
  properties: {
    claims: {
      type: 'array',
      items: {
        type: 'object',
        properties: { key: STR, state: { enum: ['present', 'partial', 'gone'] }, quote: STR, remainder: SHORT },
        required: ['key', 'state', 'quote'],
      },
    },
    checks: CHECKS,
    candidates: CANDIDATES,
    evidence: EVIDENCE,
  },
  required: ['claims', 'checks', 'candidates', 'evidence'],
}
const PLAN = {
  type: 'object',
  properties: {
    run: STR,
    root: STR,
    base: STR,
    skip: STR,
    lines: INT,
    small: { type: 'boolean' },
    axes: { type: 'array', items: STR },
    weights: { type: 'object', additionalProperties: { type: 'number' } },
    chunks: { type: 'array', items: STR },
    later: {
      type: 'array',
      items: { type: 'object', properties: { chunk: STR, files: { type: 'array', items: STR } }, required: ['chunk', 'files'] },
    },
    notReviewed: { type: 'array', items: STR },
    checks: CHECKS,
  },
  required: ['run', 'skip', 'axes', 'weights', 'chunks', 'checks'],
}

/** The one place a subagent starts; model and effort come from args, else the defaults. */
let leanMissing = false
async function ask(role, prompt, schema, label, effort) {
  const note = cfg.notes?.[role] ? `\n\n${cfg.notes[role]}` : ''
  const opts = {
    label: cfg.tag ? `${cfg.tag}:${label}` : label,
    phase: PHASES[role],
    schema,
    model: cfg.bands?.[role] || ROLES[role][0],
    effort: cfg.efforts?.[role] || effort || ROLES[role][1],
  }
  for (;;) {
    const type = cfg.agentTypes?.[role] ?? (leanMissing ? undefined : ROLES[role][2])
    try {
      return await agent(lead() + prompt + note, type ? { ...opts, agentType: type } : opts)
    } catch (e) {
      // The lean agents load about 80 percent less; without them, run the default type.
      if (!type || cfg.agentTypes?.[role] || !/not found/i.test(String(e))) throw e
      leanMissing = true
    }
  }
}

function step(act, state) {
  const { skill } = cfg
  if (act.step === 'review') {
    const effort = state.plan.small ? 'medium' : undefined
    const name = act.later ? 'later' : 'review'
    return parallel(act.chunks.map((chunk, i) => () =>
      ask('review', `Read ${skill}/prompts/review.md, then review ${chunk} as it says.`, REVIEW, `${name} ${i + 1}`, effort)))
  }
  if (act.step === 'verify') {
    const task = verifyText(act, skill, state.run, state.plan.root)
    return ask('verify', `Read ${skill}/prompts/verify-fix.md and follow it for this task.\n\n${task}`, VERIFY, 'verify-fix')
  }
  if (act.step === 'contain') {
    return ask('prep', `Run \`${containCommand(act, skill, state.run)}\` and return the JSON it prints, unchanged.`, CONTAIN, 'contain')
  }
  const task = rescoreText(act, skill, state.run)
  return ask('rescore', `Read ${skill}/prompts/rescore.md and follow it for this task.\n\n${task}`, RESCORE, 're-score')
}

let plan = typeof cfg.plan === 'string' ? JSON.parse(cfg.plan) : cfg.plan
if (!plan) {
  const flags = [
    cfg.run && `--run ${cfg.run}`,
    cfg.base && `--base ${cfg.base}`,
    cfg.intent && `--intent ${cfg.intent}`,
  ].filter(Boolean).join(' ')
  const command = `${cfg.skill}/scripts/scope.sh --summary ${flags}`.trimEnd()
  plan = await ask('prep', `Run \`${command}\` and return the JSON it prints, unchanged.`, PLAN, 'prep')
}
if (!plan) return { step: 'exit', status: 'unconverged', exit: 'no-reply' }

let { state, act } = next(start(plan, { mode: cfg.mode, maxRounds: cfg.maxRounds, run: cfg.run || plan.run }))
while (act.step !== 'exit') {
  if (budget.total && budget.remaining() < RESERVE_TOKENS) {
    act = finish(state, 'budget')
    break
  }
  const reply = await step(act, state)
  if (act.step === 'review' || act.step === 'rescore') {
    for (const r of [reply].flat().filter(Boolean)) for (const e of r.evidence || []) log(`examined ${e.axis}: ${e.examined}`)
  }
  const seen = state.dropped.length
  state = apply(state, act, reply)
  for (const d of state.dropped.slice(seen)) log(`dropped ${d.key}: ${d.why}`)
  if (state.phase === 'replace') log(`replacing the fixer: it edited outside the root: ${state.outside.join(' ')}`)
  ;({ state, act } = next(state))
}
log(`review-loop: ${act.status} (${act.exit}); best revision ${act.best}; ${act.calls} calls`)
return act
