#!/usr/bin/env bats
# Guards in ~/.claude/hooks/gate-bash.py: the review-loop-fixer root pin
# and the block on an immediate retry after a sandbox refusal.

HOOK="${GATE_BASH:-${BATS_TEST_DIRNAME}/../../../.claude/hooks/gate-bash.py}"

setup() {
	export HOME="${BATS_TEST_TMPDIR}/home"
	mkdir -p "${HOME}/.cache/agents/review-loop" "${BATS_TEST_TMPDIR}/root"
	unset REVIEW_LOOP_FIXER_ROOT
	ROOT="$(realpath "${BATS_TEST_TMPDIR}/root")"
	TR="${BATS_TEST_TMPDIR}/transcript.jsonl"
}

decision() {
	if [ -z "$1" ]; then
		printf 'allow\n'
	else
		jq -r '.hookSpecificOutput.permissionDecision' <<<"$1"
	fi
}

write_call() {
	jq -n -c --arg p "$1" --arg a "$2" \
		'{tool_name:"Write",agent_type:$a,cwd:"/",tool_input:{file_path:$p}}'
}

bash_call() {
	jq -n -c --arg c "$1" --arg t "$TR" --argjson o "${2:-false}" \
		'{tool_name:"Bash",cwd:"/",transcript_path:$t,tool_input:{command:$c,dangerouslyDisableSandbox:$o}}'
}

refused() {
	printf '%s\n' '{"type":"user","message":{"content":[{"type":"tool_result","content":"<sandbox_violations>host denied</sandbox_violations>"}]}}' > "$TR"
}

@test "fixer: a write under the pinned root is allowed" {
	export REVIEW_LOOP_FIXER_ROOT="$ROOT"
	run python3 -I "$HOOK" <<<"$(write_call "${ROOT}/a.txt" review-loop-fixer)"
	[ "$(decision "$output")" = allow ]
}

@test "fixer: a write outside the root is denied" {
	export REVIEW_LOOP_FIXER_ROOT="$ROOT"
	run python3 -I "$HOOK" <<<"$(write_call "${HOME}/x.txt" review-loop-fixer)"
	[ "$(decision "$output")" = deny ]
}

@test "fixer: a dot-dot escape is denied" {
	export REVIEW_LOOP_FIXER_ROOT="$ROOT"
	run python3 -I "$HOOK" <<<"$(write_call "${ROOT}/../x.txt" review-loop-fixer)"
	[ "$(decision "$output")" = deny ]
}

@test "fixer: no pinned root fails closed" {
	run python3 -I "$HOOK" <<<"$(write_call "${ROOT}/a.txt" review-loop-fixer)"
	[ "$(decision "$output")" = deny ]
}

@test "fixer: the pin file names the root" {
	printf '%s\n' "$ROOT" > "${HOME}/.cache/agents/review-loop/fixer-root"
	run python3 -I "$HOOK" <<<"$(write_call "${ROOT}/a.txt" review-loop-fixer)"
	[ "$(decision "$output")" = allow ]
}

@test "other agents are not pinned" {
	run python3 -I "$HOOK" <<<"$(write_call "${HOME}/x.txt" general-purpose)"
	[ "$(decision "$output")" = allow ]
}

@test "retry: curl after a sandbox refusal is denied" {
	refused
	run python3 -I "$HOOK" <<<"$(bash_call 'curl -s https://example.org')"
	[ "$(decision "$output")" = deny ]
}

@test "retry: a sandbox override after a refusal is denied" {
	refused
	run python3 -I "$HOOK" <<<"$(bash_call 'ls' true)"
	[ "$(decision "$output")" = deny ]
}

@test "retry: curl with no earlier refusal is allowed" {
	printf '%s\n' '{"type":"user","message":{"content":[{"type":"tool_result","content":"ok"}]}}' > "$TR"
	run python3 -I "$HOOK" <<<"$(bash_call 'curl -s https://example.org')"
	[ "$(decision "$output")" = allow ]
}

@test "retry: an unrelated command after a refusal is allowed" {
	refused
	run python3 -I "$HOOK" <<<"$(bash_call 'ls /tmp')"
	[ "$(decision "$output")" = allow ]
}
