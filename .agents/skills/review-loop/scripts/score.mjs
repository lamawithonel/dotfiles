#!/usr/bin/env node
// score.mjs: the review loop's gate for harnesses without the Workflow
// tool.  Run `node score.mjs RUN [fix|review]` after saving each agent
// reply in RUN; it replays every reply and prints the next step, or the
// exit as JSON.  The same pure logic runs inside workflow/review-loop.js.
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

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

export { apply, beats, containCommand, finish, levels, merge, next, pick, rescoreText, score, start, verifyText }

const SKILL = fileURLToPath(new URL('..', import.meta.url)).replace(/\/$/, '')

/** The first sentence of every printed step: read the run rules, with ROOT, RUN, and the skill folder named. */
const rulesLead = (root, run) =>
  `Read ${SKILL}/prompts/rules.md first and follow it (ROOT is ${root}, RUN is ${run}, and the skill folder is ${SKILL}).  Then `

/** The file a step's reply is saved under, without its extension.  A replacement fixer's reply gets -2. */
function replyName(act, state) {
  const again = state.replacedIn === state.round ? '-2' : ''
  if (act.step === 'rescore') return `rescore-${state.round + 1}`
  return `${act.step}-${state.round}${again}`
}

/** Tell the caller which fresh agent to start next and where to save its reply. */
function instruct(act, state) {
  const { run } = state
  if (act.step === 'review') {
    const tag = act.later ? 'later' : 'review'
    return act.chunks
      .map((chunk, i) => [chunk, join(run, `${tag}-${i + 1}.json`)])
      .filter(([, path]) => !existsSync(path))
      .map(([chunk, path]) => `review: start a fresh agent with "${rulesLead(state.plan.root, run)}read ${SKILL}/prompts/review.md, then review ${chunk} as it says.  Reply with JSON only."  Save its reply as ${path}.`)
      .join('\n')
  }
  const name = replyName(act, state)
  if (act.step === 'contain') {
    return `contain: run \`${containCommand(act, SKILL, run)}\` yourself and save the JSON it prints, unchanged, as ${join(run, `${name}.json`)}.`
  }
  const prompt = act.step === 'verify' ? 'verify-fix.md' : 'rescore.md'
  const text = act.step === 'verify' ? verifyText(act, SKILL, run, state.plan.root) : rescoreText(act, SKILL, run)
  writeFileSync(join(run, `${name}.md`), `${text}\n`)
  return `${act.step}: start a fresh agent with "${rulesLead(state.plan.root, run)}read ${SKILL}/prompts/${prompt} and follow it for the task in ${join(run, `${name}.md`)}.  Reply with JSON only."  Save its reply as ${join(run, `${name}.json`)}.`
}

function main([run, mode = 'fix']) {
  if (!run) {
    process.stderr.write('usage: node score.mjs RUN [fix|review]\n')
    process.exitCode = 2
    return
  }
  const read = name => {
    const path = join(run, name)
    if (!existsSync(path)) return undefined
    try {
      return JSON.parse(readFileSync(path, 'utf8'))
    } catch (err) {
      throw new Error(`${path} is not JSON; ask its agent again`, { cause: err })
    }
  }
  let { state, act } = next(start(read('plan.json'), { mode, run }))
  while (act.step !== 'exit') {
    const reply = act.step === 'review'
      ? act.chunks.map((_, i) => read(`${act.later ? 'later' : 'review'}-${i + 1}.json`))
      : read(`${replyName(act, state)}.json`)
    if (act.step === 'review' ? reply.some(r => !r) : !reply) {
      console.log(instruct(act, state))
      return
    }
    state = apply(state, act, reply)
    ;({ state, act } = next(state))
  }
  console.log(JSON.stringify(act, null, 2))
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main(process.argv.slice(2))
