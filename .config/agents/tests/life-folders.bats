#!/usr/bin/env bats
# Life-folder read scoping: user settings deny three me-os folders, and
# agent-launch re-opens them per session for life-executive and the owning
# life coordinators.  No live herdr, claude, or settings file is touched.
# Env: AL_UNDER_TEST (agent-launch), PORTABLE_LOCAL (portable.local.json),
#      HSA (harness-settings-apply), PORTABLE (portable.json).
# Run under: choom -n 1000 -- bats <file>

AL="${AL_UNDER_TEST:-${BATS_TEST_DIRNAME}/../../../.local/bin/agent-launch}"

setup() {
	T="${BATS_TEST_TMPDIR}"
	mkdir -p "${T}/bin" "${T}/classes" "${T}/amend" "${T}/home" "${T}/data"
	for c in executive coordinator consultant; do echo R > "${T}/classes/${c}.md"; done
	printf '#!/bin/sh\ncase "$*" in "tab list"*) echo "{\\"result\\":{\\"tabs\\":[]}}";; esac\n' > "${T}/bin/herdr"
	printf '#!/bin/sh\nexit 9\n' > "${T}/bin/score.py"
	printf '#!/bin/sh\n' > "${T}/bin/claude"
	chmod +x "${T}/bin/"*
	echo '{"mcpServers":{}}' > "${T}/claude.json"
	export PATH="${T}/bin:${PATH}" HOME="${T}/home" TMPDIR="${T}"
	export XDG_DATA_HOME="${T}/data" XDG_STATE_HOME="${T}/st" XDG_CACHE_HOME="${T}/c"
	export AGENT_LAUNCH_CLASS_DIR="${T}/classes" AGENT_LAUNCH_AMEND_DIR="${T}/amend"
	export AGENT_LAUNCH_CLAUDE="${T}/bin/claude" AGENT_LAUNCH_SCORE="${T}/bin/score.py"
	export AGENT_LAUNCH_MCP_SOURCE="${T}/claude.json"
	export HERDR_ENV=1 HERDR_WORKSPACE_ID=wB HERDR_TAB_ID=wB:self CLAUDE_CODE_SESSION_ID=x
	unset TMUX TMUX_PANE
}

# _allow CLASS DOMAIN: the allowRead list of the --settings word, one per line.
_allow() {
	run "${AL}" "$1" "$2" --model sonnet --effort medium --dry-run
	[ "$status" -eq 0 ]
	line="$(grep '^command: ' <<< "$output")"
	json="$(grep -o -- "--settings '[^']*'" <<< "$line" | sed "s/^--settings '//; s/'\$//")"
	[ -n "$json" ] || return 1
	jq -r '.sandbox.filesystem.allowRead[]' <<< "$json"
}

_none() {
	run "${AL}" "$1" "$2" --model sonnet --effort medium --dry-run
	[ "$status" -eq 0 ]
	[[ "$output" != *--settings* ]]
}

M="${BATS_TEST_TMPDIR}/home/me-os/local"

@test "life executive may read career, money, and decisions" {
	run _allow executive life
	[ "$status" -eq 0 ]
	[ "$output" = "${M}/career"$'\n'"${M}/money"$'\n'"${M}/life/decisions" ]
}

@test "career, applications, and resume coordinators read career only" {
	for d in life-career life-applications life-resume; do
		run _allow coordinator "$d"
		[ "$status" -eq 0 ]
		[ "$output" = "${M}/career" ]
	done
}

@test "the money coordinator reads money only" {
	run _allow coordinator life-money
	[ "$status" -eq 0 ]
	[ "$output" = "${M}/money" ]
}

@test "the tools coordinator reads decisions only" {
	run _allow coordinator life-tools
	[ "$status" -eq 0 ]
	[ "$output" = "${M}/life/decisions" ]
}

@test "the demo coordinator gets no re-allow" {
	_none coordinator life-demo
}

@test "other executives, consultants, and coordinators get no re-allow" {
	_none executive homelab
	_none coordinator homelab-scheduling
	_none consultant life
	_none coordinator life
	_none executive life-money
}

@test "a pi launch carries no --settings" {
	run "${AL}" executive life --harness pi --model x/y --dry-run
	[[ "$output" != *--settings* ]]
}

# --- user settings -------------------------------------------------------

_apply() {
	CFG="${HOME}/.config/agents"
	mkdir -p "${CFG}/claude" "${CFG}/pi" "${HOME}/.claude" "${HOME}/.pi/agent"
	cp "${PORTABLE}" "${CFG}/claude/portable.json"
	cp "${PORTABLE_LOCAL}" "${CFG}/claude/portable.local.json"
	echo '{}' > "${CFG}/pi/portable.json"
	run "${HSA}" claude srt
	[ "$status" -eq 0 ]
}

@test "claude and srt user settings deny the three folders" {
	_apply
	for p in '~/me-os/local/career' '~/me-os/local/money' '~/me-os/local/life/decisions'; do
		jq -e --arg p "$p" '.sandbox.filesystem.denyRead | index($p)' "${HOME}/.claude/settings.json"
		jq -e --arg p "$p" '.filesystem.denyRead | index($p)' "${HOME}/.srt-settings.json"
	done
}

@test "user settings re-allow none of the three folders" {
	_apply
	run jq -r '.sandbox.filesystem.allowRead[] | select(test("me-os"))' "${HOME}/.claude/settings.json"
	[ -z "$output" ]
}
