#!/usr/bin/env bats
# Sandbox invariants of the compiled agent settings.  Each test builds a
# temporary HOME from the portable sources, runs harness-settings-apply
# for claude, pi, and srt, and checks the three outputs.  The live
# settings are never touched.
#
# Source layout: S/tests next to S/claude and S/pi (staged tree under
# tree/.config/agents, or the installed ~/.config/agents).

SRC="${BATS_TEST_DIRNAME}/.."
SCRIPT="${HARNESS_SETTINGS_APPLY:-${BATS_TEST_DIRNAME}/../../../.local/bin/harness-settings-apply}"

setup() {
	export HOME="${BATS_TEST_TMPDIR}/home"
	CFG="${HOME}/.config/agents"
	mkdir -p "${CFG}/claude" "${CFG}/pi" "${HOME}/.claude" "${HOME}/.pi/agent"
	cp "${SRC}/claude/portable.json" "${CFG}/claude/portable.json"
	if [ -f "${SRC}/claude/portable.local.json" ]; then
		cp "${SRC}/claude/portable.local.json" "${CFG}/claude/portable.local.json"
	fi
	cp "${SRC}/pi/portable.json" "${CFG}/pi/portable.json"
	CLAUDE="${HOME}/.claude/settings.json"
	SRT="${HOME}/.srt-settings.json"
	PI="${HOME}/.pi/agent/settings.json"
	# Start from stale live state that carries the relaxed values.
	printf '%s\n' '{"sandbox":{"allowUnsandboxedCommands":true,"filesystem":{"allowWrite":["~/.claude"]}}}' > "$CLAUDE"
	run "$SCRIPT"
	[ "$status" -eq 0 ]
}

@test "allowUnsandboxedCommands is false in the Claude and srt configs" {
	jq -e '.sandbox.allowUnsandboxedCommands == false' "$CLAUDE"
	jq -e '.allowUnsandboxedCommands == false' "$SRT"
}

@test "Pi and Claude share the filtered D-Bus address" {
	bus='unix:path=/run/user/1000/agents-dbus/bus'
	jq -e --arg b "$bus" '.env.DBUS_SESSION_BUS_ADDRESS == $b' "$CLAUDE"
	jq -e --arg b "$bus" '.shellCommandPrefix | contains($b)' "$PI"
	jq -e '.sandbox.filesystem.denyRead | index("/run/user/1000/bus")' "$CLAUDE"
	jq -e '.filesystem.denyRead | index("/run/user/1000/bus")' "$SRT"
}

@test "SSH_AUTH_SOCK reaches Claude and Pi, and the socket is not denied" {
	sock='/run/user/1000/gnupg/S.gpg-agent.ssh'
	jq -e --arg s "$sock" '.env.SSH_AUTH_SOCK == $s' "$CLAUDE"
	jq -e --arg s "$sock" '.shellCommandPrefix | contains("SSH_AUTH_SOCK=" + $s)' "$PI"
	jq -e --arg s "$sock" '.sandbox.filesystem.denyRead | index($s) | not' "$CLAUDE"
}

@test "the lamadist-podman socket directory is readable at user level" {
	d='/run/user/1000/lamadist-podman'
	jq -e --arg d "$d" '.sandbox.filesystem.allowRead | index($d)' "$CLAUDE"
	jq -e --arg d "$d" '.filesystem.allowRead | index($d)' "$SRT"
	jq -e --arg d "$d" '.sandbox.filesystem.denyRead | index($d) | not' "$CLAUDE"
}

@test "allowRead and denyRead are disjoint, known_hosts included" {
	for f in '.sandbox.filesystem' '.filesystem'; do
		src="$CLAUDE"
		[ "$f" = '.filesystem' ] && src="$SRT"
		run jq -r "${f} | .allowRead - (.allowRead - .denyRead) | .[]" "$src"
		[ "$status" -eq 0 ]
		[ -z "$output" ]
		jq -e "${f}.denyRead | index(\"~/.ssh/known_hosts\") | not" "$src"
	done
}

@test "no allowWrite entry covers a denyRead entry or a home root" {
	run jq -r '
		.sandbox.filesystem as $f
		| ($f.allowWrite[] | select(IN("~", "~/", "/", "~/.cache", "~/.config", "~/.local", "~/.claude", "/home"))),
		  ($f.allowWrite[] as $w | $f.denyRead[]
			| select(. == $w or startswith($w + "/")) | $w + " covers " + .)
	' "$CLAUDE"
	[ "$status" -eq 0 ]
	[ -z "$output" ]
}

@test "the srt sandbox matches the Claude sandbox on every filesystem list" {
	for k in allowRead allowWrite denyRead denyWrite; do
		a="$(jq -S -c ".sandbox.filesystem.${k}" "$CLAUDE")"
		b="$(jq -S -c ".filesystem.${k}" "$SRT")"
		[ "$a" = "$b" ]
	done
}

@test "the staged instruction files stay out of allowWrite reach" {
	jq -e '.sandbox.filesystem.denyWrite
		| (index("~/.agents/AGENTS.md") and index("~/.agents/AGENTS.local.md"))' "$CLAUDE"
}

@test "check: exits 0 after apply" {
	run "$SCRIPT" --check
	[ "$status" -eq 0 ]
}
