#!/usr/bin/env bats
# The default model lives in portable.json.  An interactive /model choice
# that Claude Code saves to settings.json shows up as drift in --check,
# and an apply puts the default back.

SRC="${BATS_TEST_DIRNAME}/.."
SCRIPT="${HARNESS_SETTINGS_APPLY:-${BATS_TEST_DIRNAME}/../../../.local/bin/harness-settings-apply}"

setup() {
	export HOME="${BATS_TEST_TMPDIR}/home"
	mkdir -p "${HOME}/.config/agents/claude" "${HOME}/.claude"
	cp "${SRC}/claude/portable.json" "${HOME}/.config/agents/claude/portable.json"
	TARGET="${HOME}/.claude/settings.json"
	printf '{"model":"opus"}\n' > "$TARGET"
	"$SCRIPT" claude
}

@test "apply sets the default model and the Sonnet 5.5 effort" {
	jq -e '.model == "sonnet"' "$TARGET"
	jq -e '.modelSettings["claude-sonnet-5-5"].effortLevel == "high"' "$TARGET"
}

@test "apply keeps the 400000 compaction window" {
	jq -e '.autoCompactWindow == 400000' "$TARGET"
	jq -e '.modelSettings["claude-sonnet-5-5"].autoCompactWindow == 400000' "$TARGET"
}

@test "a saved /model choice is drift, and apply restores the default" {
	jq '.model = "opus"' "$TARGET" > "${TARGET}.new"
	mv "${TARGET}.new" "$TARGET"
	run "$SCRIPT" --check claude
	[ "$status" -eq 1 ]
	run "$SCRIPT" claude
	[ "$status" -eq 0 ]
	jq -e '.model == "sonnet"' "$TARGET"
}
