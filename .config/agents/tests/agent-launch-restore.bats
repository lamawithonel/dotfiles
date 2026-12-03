#!/usr/bin/env bats
# Tests for `agent-launch restore`.  Run: bats <this dir>/restore.bats
#
# Rules:
# - herdr, socat, and claude are stubs on PATH.  They record their argv and
#   answer from fixture files.  No live herdr write, no real launch.
# - /proc is a fixture directory (AGENT_LAUNCH_PROC).
# - The script under test starts its own dry runs and launches, so those
#   reach only the stubs too.
# - Run under: choom -n 1000 -- nice -n 19 bats <file>, files on $TMPDIR.

if [ -x "${BATS_TEST_DIRNAME}/../agent-launch" ]; then
	AL="${BATS_TEST_DIRNAME}/../agent-launch"
else
	AL="${BATS_TEST_DIRNAME}/../../../.local/bin/agent-launch"
fi
[ -z "${AL_UNDER_TEST:-}" ] || AL="${AL_UNDER_TEST}"

setup() {
	T="${BATS_TEST_TMPDIR}"
	P="${T}/proj"
	H="${T}/home"
	J="${T}/data/agents/jj-workspaces"
	mkdir -p "${T}/bin" "${T}/classes" "${T}/amend" "${T}/tmp" "${T}/stub" \
		"${T}/proc" "${T}/handoffs" "${P}/a" "${P}/b" "${H}" "${J}/w/two"
	printf 'EXECUTIVE RULES\n' > "${T}/classes/executive.md"
	printf 'COORDINATOR RULES\n' > "${T}/classes/coordinator.md"
	printf 'CONSULTANT RULES\n' > "${T}/classes/consultant.md"
	export STUB_LOG="${T}/stub.log"
	export STUB_DIR="${T}/stub"
	: > "${STUB_LOG}"
	_make_stubs
	export PATH="${T}/bin:${PATH}"
	export HOME="${H}"
	export TMPDIR="${T}/tmp"
	export XDG_DATA_HOME="${T}/data"
	export XDG_CACHE_HOME="${T}/cache"
	export XDG_STATE_HOME="${T}/state"
	export AGENT_LAUNCH_CLASS_DIR="${T}/classes"
	export AGENT_LAUNCH_AMEND_DIR="${T}/amend"
	export AGENT_LAUNCH_CLAUDE="${T}/bin/claude"
	export AGENT_LAUNCH_SCORE="${T}/bin/score.py"
	export AGENT_LAUNCH_MCP_SOURCE="${T}/claude.json"
	export AGENT_LAUNCH_PROC="${T}/proc"
	export AGENT_LAUNCH_RESTORE_SETTLE=0
	export AGENT_LAUNCH_TRUST_WATCH_S=0
	export HERDR_SOCKET_PATH="${T}/nonexistent.sock"
	export HERDR_ENV=1 HERDR_WORKSPACE_ID=wB HERDR_TAB_ID=wB:self
	export CLAUDE_CODE_SESSION_ID=id-me
	unset TMUX TMUX_PANE
	printf '{"mcpServers":{"context7":{"type":"http","url":"https://c7.example/mcp"},"deepwiki":{"type":"http","url":"https://dw.example/mcp"},"paper-search":{"type":"stdio","command":"ps"},"huggingface":{"type":"http","url":"https://hf.example/mcp"}}}\n' > "${AGENT_LAUNCH_MCP_SOURCE}"
	_proc 16777216 3
	_fixture_main
}

_make_stubs() {
	cat > "${T}/bin/herdr" <<- 'EOF'
		#!/usr/bin/env bash
		echo "herdr $*" >> "${STUB_LOG}"
		D="${STUB_DIR}"
		_flag() {
			local _f="$1"
			shift
			while [ "$#" -gt 1 ]; do
				if [ "$1" = "${_f}" ]; then
					echo "$2"
					return 0
				fi
				shift
			done
		}
		_closed() { cat "${D}/closed.txt" 2> /dev/null || true; }
		_list() {
			touch "${D}/$1-$2.lines"
			jq -s --arg c "$(_closed)" --arg k "$1" \
				'{result: {($k): map(select(.tab_id as $t | ($c | split("\n") | any(. == $t)) | not))}}' \
				"${D}/$1-$2.lines"
		}
		_trust_screen() {
			if [ ! -f "${D}/trust-folder" ] || [ -f "${D}/trust-done" ]; then
				echo '{"result":{"type":"ok"}}'
				return 0
			fi
			printf 'Accessing workspace:\n\n%s\n\nQuick safety check: Is this a project you created or one you trust?\n\n' "$(cat "${D}/trust-folder")"
			if [ "$(cat "${D}/trust-sel" 2> /dev/null || echo 0)" = 0 ]; then
				printf ' \xe2\x9d\xaf 1. No, exit\n   2. Yes, I trust this folder\n'
			else
				printf '   1. No, exit\n \xe2\x9d\xaf 2. Yes, I trust this folder\n'
			fi
			printf '\nEnter to confirm\n'
		}
		_trust_key() {
			[ -f "${D}/trust-folder" ] || return 0
			case "$1" in
				down) echo 1 > "${D}/trust-sel" ;;
				enter)
					if [ "$(cat "${D}/trust-sel" 2> /dev/null || echo 0)" = 1 ]; then
						echo 'Yes, I trust this folder' >> "${D}/answers.txt"
					else
						echo 'No, exit' >> "${D}/answers.txt"
					fi
					touch "${D}/trust-done"
					;;
				*) ;;
			esac
			echo '{"result":{"type":"ok"}}'
		}
		case "$1 $2" in
			"workspace list") cat "${D}/workspaces.json" ;;
			"tab list") _list tabs "$(_flag --workspace "$@")" ;;
			"pane list") _list panes "$(_flag --workspace "$@")" ;;
			"tab close")
				echo "$3" >> "${D}/closed.txt"
				echo '{"result":{"type":"ok"}}'
				;;
			"tab create")
				w="$(_flag --workspace "$@")"
				l="$(_flag --label "$@")"
				printf '{"tab_id":"%s:n-%s","label":"%s","agent_status":"idle","workspace_id":"%s"}\n' "$w" "$l" "$l" "$w" >> "${D}/tabs-${w}.lines"
				printf '{"pane_id":"%s:p-%s","tab_id":"%s:n-%s","agent":"claude","agent_status":"idle"}\n' "$w" "$l" "$w" "$l" >> "${D}/panes-${w}.lines"
				if [ "${STUB_OOM_BUMP:-0}" = 1 ]; then
					sed -i 's/^oom_kill .*/oom_kill 9/' "${AGENT_LAUNCH_PROC}/vmstat"
				fi
				printf '{"result":{"tab":{"tab_id":"%s:n-%s"},"root_pane":{"pane_id":"%s:p-%s"}}}\n' "$w" "$l" "$w" "$l"
				;;
			"pane read") _trust_screen ;;
			"pane send-keys") _trust_key "$4" ;;
			*) echo '{"result":{"type":"ok"}}' ;;
		esac
	EOF
	cat > "${T}/bin/socat" <<- 'EOF'
		#!/usr/bin/env bash
		echo "socat $*" >> "${STUB_LOG}"
		cat >> "${STUB_DIR}/socat.log"
		echo '{"id":"restore:move","result":{"type":"tab_moved"}}'
	EOF
	# shellcheck disable=SC2016  # the stubs expand these when they run
	printf '#!/usr/bin/env bash\necho "claude $*" >> "${STUB_LOG}"\n' > "${T}/bin/claude"
	# shellcheck disable=SC2016
	printf '#!/usr/bin/env bash\necho "score $*" >> "${STUB_LOG}"\nexit 9\n' > "${T}/bin/score.py"
	chmod +x "${T}/bin/"*
}

_proc() {
	printf 'MemTotal: 33554432 kB\nMemAvailable: %s kB\n' "$1" > "${T}/proc/meminfo"
	printf 'nr_free_pages 1\noom_kill %s\n' "$2" > "${T}/proc/vmstat"
}

# _tab WS ID LABEL shell|agent: one live tab with one pane.
_tab() {
	local _agent=null _status=unknown
	if [ "$4" = agent ]; then
		_agent='"claude"'
		_status=working
	fi
	printf '{"tab_id":"%s","label":"%s","agent_status":"%s","workspace_id":"%s"}\n' "$2" "$3" "${_status}" "$1" >> "${STUB_DIR}/tabs-$1.lines"
	printf '{"pane_id":"%s-p","tab_id":"%s","agent":%s,"agent_status":"%s"}\n' "$2" "$2" "${_agent}" "${_status}" >> "${STUB_DIR}/panes-$1.lines"
}

_workspaces() {
	printf '{"result":{"workspaces":[{"workspace_id":"wA","label":"alpha"},{"workspace_id":"wB","label":"beta"},{"workspace_id":"wG","label":"gamma"},{"workspace_id":"wS","label":"solo"}]}}\n' > "${STUB_DIR}/workspaces.json"
}

# The main record: four workspaces, every class, and one of each skip case.
_fixture_main() {
	_workspaces
	cat > "${T}/manifest.json" <<- EOF
		{"taken":"2026-11-26","focused_workspace":["beta"],"rows":[
		 {"workspace":"alpha","workspace_id":"old1","active_tab":false,"position":1,"tab_id":"o:1","tab_label":"executive","session":"alpha-executive","session_id":"id-ae","cwd":"${P}/a","cls":"executive","launch":"env -C ${P}/a agent-launch executive alpha --resume id-ae --model opus --effort high"},
		 {"workspace":"alpha","workspace_id":"old1","active_tab":true,"position":2,"tab_id":"o:2","tab_label":"alpha-one-co","session":"alpha-one-co","session_id":"id-a1","cwd":"${P}/a","cls":"coordinator","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"alpha","workspace_id":"old1","active_tab":false,"position":3,"tab_id":"o:3","tab_label":"alpha-two-co","session":"alpha-two-co","session_id":"id-a2","cwd":"${P}/b","cls":"coordinator","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"alpha","workspace_id":"old1","active_tab":false,"position":4,"tab_id":"o:4","tab_label":"alpha-me-co","session":"alpha-me-co","session_id":"id-me","cwd":"${P}/a","cls":"coordinator","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"alpha","workspace_id":"old1","active_tab":false,"position":5,"tab_id":"o:5","tab_label":"alpha-old-consultant","session":"alpha-old-consultant","session_id":"id-ac","cwd":"${P}/a","cls":"consultant","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"alpha","workspace_id":"old1","active_tab":false,"position":6,"tab_id":"o:6","tab_label":"alpha-sec-consultant","session":"alpha-sec-consultant","session_id":"id-as","cwd":"${P}/a","cls":"consultant","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"beta","workspace_id":"old2","active_tab":true,"position":1,"tab_id":"o:7","tab_label":"beta-home-co","session":"beta-home-co","session_id":"id-bh","cwd":"${H}","cls":"coordinator","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"beta","workspace_id":"old2","active_tab":false,"position":2,"tab_id":"o:8","tab_label":"beta-bad-co","session":"beta-bad-co","session_id":"id-bb","cwd":"${P}/a","cls":"coordinator","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"gamma","workspace_id":"old3","active_tab":true,"position":1,"tab_id":"o:9","tab_label":"gamma-busy-co","session":"gamma-busy-co","session_id":"id-gb","cwd":"${P}/a","cls":"coordinator","launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"gamma","workspace_id":"old3","active_tab":false,"position":2,"tab_id":"o:10","tab_label":"gamma-ksm-co","session":"gamma-ksm-co","session_id":"id-gk","cwd":"${P}/a","cls":"coordinator","cohort":true,"launch":"from the executive handoff (exact agent-launch line)"},
		 {"workspace":"solo","workspace_id":"old4","active_tab":true,"position":1,"tab_id":"o:11","tab_label":"1","session":"solo-58","session_id":"id-s5","cwd":"${P}/a","cls":"standalone","launch":"env -C ${P}/a claude --resume id-s5 --name solo-58 --model claude-opus-5-5"}
		]}
	EOF
	cat > "${T}/handoffs/handoff-alpha.md" <<- EOF
		# Handoff alpha

		## Sessions and resume lines

		| Session | Id | Line |
		| --- | --- | --- |
		| alpha-one-co | id-a1 | \`env -C ${P}/a agent-launch coordinator alpha-one --resume id-a1 --model sonnet --effort medium\` |

		\`\`\`sh
		env -C ${P}/b agent-launch coordinator alpha-two --resume id-a2 --model sonnet --effort medium -- --add-dir ${J}/w/two
		env -C ${P}/a agent-launch coordinator alpha-me --resume id-me --model sonnet --effort medium
		\`\`\`

		## Consultants

		- alpha-old-consultant (session \`id-ac\`): closed since 2026-11-23.
		  No open question.  **Do not resume.**
		- alpha-sec-consultant, \`id-as\`, read-only:
		  \`env -C ${P}/a TMPDIR=${T}/tmp agent-launch consultant alpha --specialty sec --creator user:mythos:xhigh --model fable --effort xhigh --resume id-as\`
		  - Question still OPEN: RESUME IT.

		## In-process items to recreate

		- alpha-one-co: cron 0 9 * * 1-5, prompt "check the PR queue".
		- alpha-two-co: monitor, ARMED: alpha-two watch.

		## Must not resume on its own

		- alpha-two-co: no push without the user.

		## State at the stop

		Nothing here prints.
	EOF
	cat > "${T}/handoffs/handoff-beta.md" <<- EOF
		# Handoff beta

		- beta-home-co: \`env -C ${H} agent-launch coordinator beta-home --resume id-bh --model sonnet --effort medium\`
		- beta-bad-co: \`env -C ${P}/a agent-launch coordinator beta-wrong --resume id-bb --model sonnet --effort medium\`

		## In-process items to recreate

		- beta-home-co: none.
	EOF
	cat > "${T}/handoffs/handoff-gamma.md" <<- EOF
		# Handoff gamma

		- gamma-busy-co: \`env -C ${P}/a agent-launch coordinator gamma-busy --resume id-gb --model sonnet --effort medium\`
		- gamma-ksm-co: \`env -C ${P}/a agent-launch coordinator gamma-ksm --resume id-gk --model sonnet --effort medium\`
	EOF
	_tab wA wA:t1 executive shell
	_tab wA wA:t2 alpha-one-co shell
	_tab wA wA:t3 alpha-two-co shell
	_tab wA wA:t4 alpha-me-co shell
	_tab wA wA:t5 alpha-sec-consultant shell
	_tab wB wB:t1 beta-home-co shell
	_tab wB wB:t2 beta-bad-co shell
	_tab wB wB:self self agent
	_tab wG wG:t1 gamma-busy-co agent
	_tab wG wG:t2 gamma-ksm-co shell
	_tab wS wS:t1 1 agent
}

_restore() {
	run "${AL}" restore --manifest "${T}/manifest.json" --handoffs "${T}/handoffs" "$@"
}

# _fixture_n N: one workspace, N coordinators c1..cN, all shell tabs.
_fixture_n() {
	local _n="$1" _i _rows='' _hand='' _sep=''
	: > "${STUB_DIR}/tabs-wA.lines"
	: > "${STUB_DIR}/panes-wA.lines"
	for _i in $(seq 1 "${_n}"); do
		_rows+="${_sep}"'{"workspace":"alpha","workspace_id":"old1","active_tab":false,"position":'"${_i}"',"tab_id":"o:'"${_i}"'","tab_label":"c'"${_i}"'-co","session":"c'"${_i}"'-co","session_id":"id-c'"${_i}"'","cwd":"'"${P}"'/a","cls":"coordinator","launch":"x"}'
		_sep=','
		_hand+="env -C ${P}/a agent-launch coordinator c${_i} --resume id-c${_i} --model sonnet --effort medium"$'\n'
		_tab wA "wA:t${_i}" "c${_i}-co" shell
	done
	printf '{"focused_workspace":["alpha"],"rows":[%s]}\n' "${_rows}" > "${T}/manifest.json"
	rm -f "${T}/handoffs/"*.md
	printf '%s' "${_hand}" > "${T}/handoffs/handoff-n.md"
}

_log() { cat "${STUB_LOG}"; }

_has() { grep -qE -- "$1" "${STUB_LOG}"; }

# A negated command in a test body does not fail the test.  A function does.
_not_has() { ! grep -qE -- "$1" "${STUB_LOG}"; }

# --- requirement 1: arguments, plan is the default -----------------------------

@test "restore --help exits 0 and names the options" {
	run "${AL}" restore --help
	[ "${status}" -eq 0 ]
	[[ "${output}" == *--manifest* ]]
	[[ "${output}" == *--execute* ]]
}

@test "restore without --manifest exits 2" {
	run "${AL}" restore --plan
	[ "${status}" -eq 2 ]
}

@test "restore rejects --plan with --execute" {
	_restore --plan --execute
	[ "${status}" -eq 2 ]
}

@test "restore rejects a bad --batch" {
	_restore --batch 0
	[ "${status}" -eq 2 ]
}

@test "restore rejects an --only name that is not in the record" {
	_restore --only no-such-session
	[ "${status}" -eq 2 ]
}

@test "default is plan: prints the ordered procedure and changes nothing" {
	_restore
	[ "${status}" -eq 0 ]
	[[ "${output}" == *'restore plan'* ]]
	[[ "${output}" == *'batch size: 5'* ]]
	[[ "${output}" == *'batch 1 of 2'* ]]
	[[ "${output}" == *'alpha-one-co'* ]]
	_not_has 'tab (close|create|focus)|pane run|workspace focus'
	[ ! -e "${STUB_DIR}/socat.log" ]
}

@test "plan lists the executive first, then coordinators, then consultants" {
	_restore --plan
	[ "${status}" -eq 0 ]
	local _e _c _k
	_e="$(grep -n 'alpha-executive' <<< "${output}" | head -n 1 | cut -d: -f1)"
	_c="$(grep -n 'alpha-one-co (coordinator)' <<< "${output}" | head -n 1 | cut -d: -f1)"
	_k="$(grep -n 'alpha-sec-consultant (consultant)' <<< "${output}" | head -n 1 | cut -d: -f1)"
	[ "${_e}" -lt "${_c}" ]
	[ "${_c}" -lt "${_k}" ]
}

@test "--workspace and --only narrow the plan" {
	_restore --plan --workspace beta
	[ "${status}" -eq 0 ]
	[[ "${output}" == *beta-home-co* ]]
	[[ "${output}" != *alpha-one-co* ]]
	_restore --plan --only alpha-two-co
	[[ "${output}" == *alpha-two-co* ]]
	[[ "${output}" != *alpha-one-co* ]]
}

# --- requirement 3: resume lines from the record row and the handoff -------------

@test "resume lines carry the handoff flags, consultant creator flags, and harness flags" {
	_restore --plan
	[[ "${output}" == *"agent-launch coordinator alpha-two --resume id-a2 --model sonnet --effort medium -- --add-dir ${J}/w/two"* ]]
	[[ "${output}" == *"agent-launch consultant alpha --specialty sec --creator user:mythos:xhigh --model fable --effort xhigh --resume id-as"* ]]
}

@test "a bare claude --resume row is printed for the operator, not launched" {
	_restore --plan
	[[ "${output}" == *'Run by the operator'* ]]
	[[ "${output}" == *"claude --resume id-s5 --name solo-58"* ]]
	local _batches
	_batches="$(sed -n '/^batch 1 of/,/^Run by the operator/p' <<< "${output}")"
	[[ "${_batches}" != *solo-58* ]]
}

@test "execute never launches a bare claude row" {
	_restore --execute
	[[ "${output}" == *"claude --resume id-s5 --name solo-58"* ]]
	_not_has 'solo-58|id-s5'
}

# --- requirement 3: own row and closed consultants skipped -------------------------

@test "the session that runs restore is skipped" {
	_restore --execute
	[[ "${output}" == *'alpha-me-co: own session'* ]]
	_not_has 'tab close wA:t4'
	_not_has 'label alpha-me-co'
}

@test "never closes the tab the operator runs in" {
	# A row whose live tab is the operator's own tab, under another session id.
	: > "${STUB_DIR}/tabs-wA.lines"
	: > "${STUB_DIR}/panes-wA.lines"
	_tab wA wB:self alpha-one-co shell
	_restore --execute --only alpha-one-co
	_not_has 'tab close wB:self'
	[[ "${output}" == *"the operator's own tab"* ]]
}

@test "a consultant whose handoff marks its question closed is skipped" {
	_restore --execute
	[[ "${output}" == *'alpha-old-consultant: consultant question closed'* ]]
	_not_has 'label alpha-old-consultant'
}

@test "a consultant whose question is open is resumed" {
	_restore --execute
	_has 'label alpha-sec-consultant'
}

# --- requirement 2: shell-only check, close, dry run, compare, launch -------------

@test "a tab that runs an agent is not closed and the session is skipped" {
	_restore --execute
	[[ "${output}" == *'gamma-busy-co'*'runs an agent'* ]]
	_not_has 'tab close wG:t1'
	_not_has 'label gamma-busy-co'
}

@test "a shell-only tab is closed, then the session launches in its own workspace" {
	_restore --execute --only alpha-one-co
	[ "${status}" -eq 0 ]
	local _close _create
	_close="$(grep -n 'tab close wA:t2' "${STUB_LOG}" | cut -d: -f1)"
	_create="$(grep -n 'tab create --workspace wA --cwd .* --label alpha-one-co' "${STUB_LOG}" | cut -d: -f1)"
	[ -n "${_close}" ] && [ -n "${_create}" ]
	[ "${_close}" -lt "${_create}" ]
	[[ "${output}" == *'dry run matches'* ]]
}

@test "the launch types the resume line with model, effort, and resume id" {
	_restore --execute --only alpha-one-co
	_has 'pane run wA:p-alpha-one-co .*--model sonnet --effort medium --name alpha-one-co .*--resume id-a1'
}

@test "a dry run that disagrees with the record is reported and skipped" {
	_restore --execute --only beta-bad-co
	[ "${status}" -eq 7 ]
	[[ "${output}" == *'MISMATCH'* ]]
	[[ "${output}" == *'beta-bad-co'* ]]
	_not_has 'label beta-wrong-co|label beta-bad-co'
}

@test "a mismatch names the field that differs" {
	_restore --execute --only beta-bad-co
	[[ "${output}" == *"session: record 'beta-bad-co', dry run 'beta-wrong-co'"* ]]
}

@test "an executive keeps its tab: no close, the line goes to its shell pane" {
	_restore --execute --only alpha-executive
	[ "${status}" -eq 0 ]
	_not_has 'tab close'
	_not_has 'tab create'
	_has 'pane run wA:t1-p env -C .*agent-launch executive alpha --resume id-ae --model opus --effort high'
}

# --- requirement 4: batches and the memory gate --------------------------------------

@test "plan splits sessions into batches of the given size" {
	_fixture_n 7
	_restore --plan --batch 3
	[ "${status}" -eq 0 ]
	[[ "${output}" == *'batch 1 of 3'* ]]
	[[ "${output}" == *'batch 3 of 3'* ]]
	[[ "${output}" != *'batch 4 of'* ]]
}

@test "default batch size is 5" {
	_fixture_n 7
	_restore --plan
	[[ "${output}" == *'batch 2 of 2'* ]]
	[[ "${output}" != *'batch 3 of'* ]]
}

@test "execute reads the gate before each batch and starts every session" {
	_fixture_n 7
	_restore --execute --batch 3
	[ "${status}" -eq 0 ]
	[[ "${output}" == *'gate ok'*'batch 1 of 3'* ]]
	[[ "${output}" == *'gate ok'*'batch 3 of 3'* ]]
	[ "$(grep -c 'tab create' "${STUB_LOG}")" -eq 7 ]
}

@test "MemAvailable below 8 GiB stops before anything is closed" {
	_proc 8388607 3
	_restore --execute
	[ "${status}" -eq 6 ]
	[[ "${output}" == *'GATE FAILED'* ]]
	[[ "${output}" == *'MemAvailable'* ]]
	_not_has 'tab close|tab create|pane run'
}

@test "MemAvailable of exactly 8 GiB passes the gate" {
	_proc 8388608 3
	_restore --execute --only alpha-one-co
	[ "${status}" -eq 0 ]
	[[ "${output}" == *'gate ok'* ]]
}

@test "a new oom_kill stops the run before the next batch" {
	_fixture_n 4
	export STUB_OOM_BUMP=1
	_restore --execute --batch 2
	[ "${status}" -eq 6 ]
	[[ "${output}" == *'GATE FAILED'*'oom_kill'* ]]
	[ "$(grep -c 'tab create' "${STUB_LOG}")" -eq 2 ]
	[[ "${output}" == *'c3-co'* ]]
	_not_has 'socat'
}

# --- requirement 5: tab order, active tabs, focus ------------------------------------

@test "tab order is restored from the record, by label" {
	cat > "${T}/manifest.json" <<- EOF
		{"focused_workspace":["alpha"],"rows":[
		 {"workspace":"alpha","active_tab":false,"position":1,"tab_id":"o:1","tab_label":"cx-co","session":"cx-co","session_id":"id-cx","cwd":"${P}/a","cls":"coordinator","launch":"x"},
		 {"workspace":"alpha","active_tab":true,"position":2,"tab_id":"o:2","tab_label":"executive","session":"alpha-executive","session_id":"id-ae","cwd":"${P}/a","cls":"executive","launch":"env -C ${P}/a agent-launch executive alpha --resume id-ae --model opus --effort high"},
		 {"workspace":"alpha","active_tab":false,"position":3,"tab_id":"o:3","tab_label":"cy-co","session":"cy-co","session_id":"id-cy","cwd":"${P}/a","cls":"coordinator","launch":"x"}]}
	EOF
	printf 'env -C %s/a agent-launch coordinator cx --resume id-cx --model sonnet --effort medium\nenv -C %s/a agent-launch coordinator cy --resume id-cy --model sonnet --effort medium\n' "${P}" "${P}" > "${T}/handoffs/handoff-n.md"
	rm -f "${T}/handoffs/handoff-alpha.md" "${T}/handoffs/handoff-beta.md" "${T}/handoffs/handoff-gamma.md"
	: > "${STUB_DIR}/tabs-wA.lines"
	: > "${STUB_DIR}/panes-wA.lines"
	_tab wA wA:t1 executive shell
	_tab wA wA:t2 cx-co shell
	_tab wA wA:t3 cy-co shell
	_restore --execute
	[ "${status}" -eq 0 ]
	# Live order after the run: executive, cx-co (new), cy-co (new).
	local _moves
	_moves="$(jq -r 'select(.method == "tab.move") | "\(.params.tab_id) \(.params.insert_index)"' "${STUB_DIR}/socat.log")"
	[ "${_moves}" = "$(printf 'wA:n-cx-co 0\nwA:t1 1\nwA:n-cy-co 2')" ]
}

@test "the active tab of each workspace and the focused workspace are restored" {
	_restore --execute
	_has 'tab focus wA:n-alpha-one-co'
	_has 'tab focus wB:n-beta-home-co'
	_has 'workspace focus wB'
	# The focused workspace is focused last.
	[ "$(grep -n 'workspace focus' "${STUB_LOG}" | tail -n 1 | cut -d' ' -f4)" = wB ]
}

# --- requirement 6: the needs-the-user list ------------------------------------------

@test "plan lists sessions that stop at the trust prompt or the add-dir prompt" {
	_restore --plan
	local _list
	_list="$(sed -n '/^Needs the user/,/^$/p' <<< "${output}")"
	[[ "${_list}" == *'beta / beta-home-co'*'trust prompt'* ]]
	[[ "${_list}" == *'alpha / alpha-two-co'*'add-dir prompt'* ]]
	[[ "${_list}" != *alpha-one-co* ]]
}

@test "a jj workspace cwd also needs the user" {
	_restore --plan --only alpha-one-co
	[[ "${output}" == *'no session stops at a trust'* ]]
	jq --arg j "${J}/w/two" '(.rows[] | select(.session == "alpha-one-co") | .cwd) = $j' "${T}/manifest.json" > "${T}/m2.json"
	mv "${T}/m2.json" "${T}/manifest.json"
	_restore --plan --only alpha-one-co
	[[ "${output}" == *'alpha / alpha-one-co'*'add-dir prompt'* ]]
}

@test "execute prints the needs-the-user list before the first batch" {
	_restore --execute
	local _n _g
	_n="$(grep -n '^Needs the user' <<< "${output}" | head -n 1 | cut -d: -f1)"
	_g="$(grep -n 'gate ok' <<< "${output}" | head -n 1 | cut -d: -f1)"
	[ "${_n}" -lt "${_g}" ]
}

# --- requirement 7: the KSM warning and cohort sessions -----------------------------

@test "plan warns that a launched session loses a per-shell flag, and lists cohort sessions" {
	_restore --plan
	[[ "${output}" == *'WARNING'*'new tab'* ]]
	[[ "${output}" == *'memory-merge'* ]]
	[[ "${output}" == *'gamma-ksm-co'* ]]
}

@test "a cohort session is left for a manual restart" {
	_restore --execute
	_not_has 'label gamma-ksm-co|tab close wG:t2'
	[[ "${output}" == *'gamma-ksm-co: cohort session'* ]]
}

@test "the warning says so when the record marks no cohort" {
	_fixture_n 2
	_restore --plan
	[[ "${output}" == *'WARNING'* ]]
	[[ "${output}" == *'marks no cohort'* ]]
}

# --- requirement 8: in-process items and must-not-resume lists -----------------------

@test "execute ends with the handoff items for each resumed session" {
	_restore --execute
	local _tail
	_tail="$(sed -n '/^Items to recreate/,$p' <<< "${output}")"
	[[ "${_tail}" == *'handoff-alpha.md'* ]]
	[[ "${_tail}" == *'cron 0 9 * * 1-5, prompt "check the PR queue"'* ]]
	[[ "${_tail}" == *'ARMED: alpha-two watch'* ]]
	[[ "${_tail}" == *'no push without the user'* ]]
	[[ "${_tail}" != *'Nothing here prints'* ]]
}

@test "plan names the handoff files whose items execute will print" {
	_restore --plan
	[[ "${output}" == *'Items to recreate'*'handoff-alpha.md'* ]]
}

# --- a record derives everything: new workspaces, shell-only rows ----------------------

@test "a workspace with only shell rows or no session rows is planned and left alone" {
	printf '{"result":{"workspaces":[{"workspace_id":"wL","label":"life"},{"workspace_id":"wI","label":"ai-lab"}]}}\n' > "${STUB_DIR}/workspaces.json"
	: > "${STUB_DIR}/tabs-wL.lines"
	: > "${STUB_DIR}/panes-wL.lines"
	_tab wL wL:t1 1 shell
	_tab wL wL:t2 scratch shell
	_tab wI wI:t1 1 shell
	cat > "${T}/manifest.json" <<- 'EOF2'
		{"focused_workspace":["life"],"rows":[
		 {"workspace":"life","active_tab":true,"position":1,"tab_label":"1","session":"(shell)","session_id":"-","cwd":"-","cls":"shell","launch":""},
		 {"workspace":"life","active_tab":false,"position":2,"tab_label":"scratch","session":"","session_id":"","cwd":"","cls":"shell","launch":""},
		 {"workspace":"ai-lab","active_tab":true,"position":1,"tab_label":"1","session":null,"session_id":null,"cwd":null,"cls":"shell","launch":null}]}
	EOF2
	_restore --plan
	[ "${status}" -eq 0 ]
	[[ "${output}" == *'sessions: 0 started by agent-launch, 0 for the operator, 3 skipped'* ]]
	[[ "${output}" == *'a shell tab with no session'* ]]
	_restore --execute
	[ "${status}" -eq 0 ]
	_not_has 'tab close|tab create|pane run'
	[[ "${output}" != *'gate ok'* ]]
}

# --in-pane (item C3): type the command into an open pane, open no tab.

@test "in-pane: a coordinator is typed into the pane and no tab is created" {
	_tab wA wA:t9 alpha-new-co shell
	run "${AL}" coordinator alpha-new --in-pane wA:t9-p --model sonnet --effort medium
	[ "$status" -eq 0 ]
	[[ "$output" == *'started: alpha-new-co in pane wA:t9-p'* ]]
	grep -q '^herdr pane run wA:t9-p ' "${STUB_LOG}"
	! grep -q '^herdr tab create' "${STUB_LOG}"
}

@test "in-pane: an open tab of the same name is not an error" {
	_tab wB wB:t9 alpha-new-co shell
	run "${AL}" coordinator alpha-new --in-pane wB:t9-p --model sonnet --effort medium
	[ "$status" -eq 0 ]
}

@test "in-pane: a bad pane id exits 2" {
	run "${AL}" coordinator alpha-new --in-pane 'a b' --model sonnet --effort medium
	[ "$status" -eq 2 ]
}

@test "in-pane: without it, an open tab of the same name still refuses" {
	_tab wB wB:t9 alpha-new-co shell
	run "${AL}" coordinator alpha-new --model sonnet --effort medium
	[ "$status" -ne 0 ]
	[[ "$output" == *'already open'* ]]
}

# --in-pane resumes (item C3R): the prompt file survives a tmp clean, a dry
# run prints no relabel, a standalone session and a pinned name resume.

@test "prompt file: lives under XDG_STATE_HOME, not TMPDIR" {
	_tab wA wA:t9 alpha-new-co shell
	run "${AL}" coordinator alpha-new --in-pane wA:t9-p --model sonnet --effort medium
	[ "$status" -eq 0 ]
	_f="${T}/state/agents/agent-launch/prompts/alpha-new-co.prompt.md"
	[ -f "${_f}" ]
	grep -q 'COORDINATOR RULES' "${_f}"
	grep -q -- "--append-system-prompt-file ${_f} " "${STUB_LOG}"
	[ ! -e "${T}/tmp/agent-launch-$(id -u)" ]
}

@test "prompt file: a resume writes it again after a clean" {
	_tab wA wA:t9 alpha-new-co shell
	"${AL}" coordinator alpha-new --in-pane wA:t9-p --model sonnet --effort medium
	rm -rf "${T}/state"
	run "${AL}" coordinator alpha-new --in-pane wA:t9-p --model sonnet --effort medium --resume id-x
	[ "$status" -eq 0 ]
	[ -s "${T}/state/agents/agent-launch/prompts/alpha-new-co.prompt.md" ]
}

@test "dry run with --in-pane prints no relabel for an executive" {
	run "${AL}" executive alpha --in-pane wA:t9-p --model opus --effort high --dry-run
	[ "$status" -eq 0 ]
	[[ "$output" != *'relabel: herdr'* ]]
	[[ "$output" == *'relabel: none'* ]]
	[[ "$output" != *'command: exec'* ]]
}

@test "dry run without --in-pane still prints the executive relabel" {
	run "${AL}" executive alpha --model opus --effort high --dry-run
	[ "$status" -eq 0 ]
	[[ "$output" == *'relabel: herdr tab rename wB:self executive'* ]]
}

@test "in-pane: an executive resume is typed, never relabeled or exec'd" {
	run "${AL}" executive alpha --in-pane wA:t9-p --model opus --effort high --resume id-ae
	[ "$status" -eq 0 ]
	grep -q '^herdr pane run wA:t9-p .*--resume id-ae' "${STUB_LOG}"
	! grep -q 'herdr tab rename\|herdr workspace rename' "${STUB_LOG}"
}

@test "standalone: resumes in a pane with the name, model, effort, and no class file" {
	run "${AL}" standalone me-os-9e --in-pane wA:t9-p --model claude-opus-5-5 --effort medium --resume id-s
	[ "$status" -eq 0 ]
	_line="$(grep '^herdr pane run wA:t9-p ' "${STUB_LOG}")"
	[[ "${_line}" == *'--model claude-opus-5-5'*'--effort medium'*'--name me-os-9e'*'--resume id-s' ]]
	[[ "${_line}" != *'--append-system-prompt-file'* ]]
	! grep -q 'herdr tab create' "${STUB_LOG}"
}

@test "standalone: needs --in-pane and --resume" {
	run "${AL}" standalone me-os-9e --model claude-opus-5-5 --resume id-s
	[ "$status" -eq 2 ]
	run "${AL}" standalone me-os-9e --in-pane wA:t9-p --model claude-opus-5-5
	[ "$status" -eq 2 ]
}

@test "in-pane resume: flags after -- reach the harness after --resume (item C3S)" {
	run "${AL}" coordinator alpha-new --in-pane wA:t9-p --model sonnet --effort medium --resume id-x -- --worktree wt --add-dir /d1
	[ "$status" -eq 0 ]
	_line="$(grep '^herdr pane run wA:t9-p ' "${STUB_LOG}")"
	[[ "${_line}" == *'--model sonnet'*'--effort medium'*'--resume id-x --worktree wt --add-dir /d1' ]]
}

@test "--cwd types env -C DIR in front of the harness command (item C3S)" {
	run "${AL}" standalone pi-solo --harness pi --in-pane wA:t9-p --model openrouter/m1 --effort high --resume id-p --cwd /x/proj
	[ "$status" -eq 0 ]
	_line="$(grep '^herdr pane run wA:t9-p ' "${STUB_LOG}")"
	[[ "${_line}" == 'herdr pane run wA:t9-p env -C /x/proj '*'--session id-p' ]]
}

@test "--cwd must be an absolute path" {
	run "${AL}" standalone pi-solo --harness pi --in-pane wA:t9-p --model openrouter/m1 --resume id-p --cwd proj
	[ "$status" -eq 2 ]
}

@test "a Pi resume with a bare --model exits 2 (item C3S)" {
	run "${AL}" standalone pi-solo --harness pi --in-pane wA:t9-p --model m1 --resume id-p
	[ "$status" -eq 2 ]
	[[ "${output}" == *'provider/id'* ]]
	! grep -q '^herdr pane run' "${STUB_LOG}"
}

@test "standalone: a Pi resume uses --session" {
	run "${AL}" standalone pi-solo --harness pi --in-pane wA:t9-p --model openrouter/m1 --effort high --resume 01a22608
	[ "$status" -eq 0 ]
	grep -q '^herdr pane run wA:t9-p .*--name pi-solo --session 01a22608' "${STUB_LOG}"
}

@test "--name pins the session name of a numbered consultant resume" {
	run "${AL}" consultant alpha --in-pane wA:t9-p --name alpha-consultant-7 --model opus --effort high --resume id-c
	[ "$status" -eq 0 ]
	grep -q '^herdr pane run wA:t9-p .*--name alpha-consultant-7 .*--resume id-c' "${STUB_LOG}"
}

@test "--name without --in-pane exits 2" {
	run "${AL}" consultant alpha --name alpha-consultant-7 --model opus --effort high
	[ "$status" -eq 2 ]
}

@test "a resumed coordinator keeps its opus model without a charter line" {
	run "${AL}" coordinator alpha-new --in-pane wA:t9-p --model opus --effort high --resume id-co
	[ "$status" -eq 0 ]
	run "${AL}" coordinator alpha-new --in-pane wA:t9-p --model opus --effort high
	[ "$status" -eq 2 ]
}

# --- chief-of-staff: the system-prompt addition rides on its printed line -----------

# _cos_row: add the chief-of-staff row, which restore prints for the operator.
_cos_row() {
	local _launch="${1:-env -C ${P}/a claude --resume id-cos --name chief-of-staff --model claude-opus-5-5}"
	jq --arg l "${_launch}" --arg c "${P}/a" \
		'.rows += [{"workspace":"solo","workspace_id":"old4","active_tab":false,"position":2,"tab_id":"o:12","tab_label":"chief-of-staff","session":"chief-of-staff","session_id":"id-cos","cwd":$c,"cls":"chief-of-staff","launch":$l}]' \
		"${T}/manifest.json" > "${T}/manifest.new"
	mv "${T}/manifest.new" "${T}/manifest.json"
}

@test "the chief-of-staff line gains the amendment file and a live prompt when the file exists" {
	printf 'ROUTE FIRST\n' > "${T}/amend/chief-of-staff.md"
	_cos_row
	_restore --plan
	[ "${status}" -eq 0 ]
	[[ "${output}" == *"chief-of-staff (tab"*"claude --resume id-cos --name chief-of-staff --model claude-opus-5-5 --append-system-prompt-file ${T}/amend/chief-of-staff.md --system-prompt-snapshot off"* ]]
}

@test "the chief-of-staff line is unchanged when the amendment file is missing" {
	_cos_row
	_restore --plan
	[ "${status}" -eq 0 ]
	[[ "${output}" == *"--model claude-opus-5-5"$'\n'* ]]
	[[ "${output}" != *append-system-prompt-file* ]]
	[[ "${output}" != *system-prompt-snapshot* ]]
}

@test "the chief-of-staff line keeps one amendment flag when the record already has it" {
	printf 'ROUTE FIRST\n' > "${T}/amend/chief-of-staff.md"
	_cos_row "env -C ${P}/a claude --resume id-cos --name chief-of-staff --append-system-prompt-file ${T}/amend/chief-of-staff.md --system-prompt-snapshot off"
	_restore --plan
	[ "$(grep -o -- '--append-system-prompt-file' <<< "${output}" | wc -l)" -eq 1 ]
	[ "$(grep -o -- '--system-prompt-snapshot' <<< "${output}" | wc -l)" -eq 1 ]
}

@test "the chief-of-staff line quotes an amendment path that has a space" {
	mkdir -p "${T}/amend dir"
	printf 'ROUTE FIRST\n' > "${T}/amend dir/chief-of-staff.md"
	AGENT_LAUNCH_AMEND_DIR="${T}/amend dir"
	export AGENT_LAUNCH_AMEND_DIR
	_cos_row
	_restore --plan
	[[ "${output}" == *"--append-system-prompt-file '${T}/amend dir/chief-of-staff.md'"* ]]
}

@test "a standalone line gets no amendment flag, even when the chief-of-staff file exists" {
	printf 'ROUTE FIRST\n' > "${T}/amend/chief-of-staff.md"
	_cos_row
	_restore --plan
	local _solo
	_solo="$(grep 'solo-58 (tab' <<< "${output}")"
	[[ "${_solo}" == *"claude --resume id-s5 --name solo-58 --model claude-opus-5-5" ]]
}

@test "execute prints the chief-of-staff line with the flag and launches nothing for it" {
	printf 'ROUTE FIRST\n' > "${T}/amend/chief-of-staff.md"
	_cos_row
	_restore --execute
	[[ "${output}" == *"--name chief-of-staff --model claude-opus-5-5 --append-system-prompt-file ${T}/amend/chief-of-staff.md --system-prompt-snapshot off"* ]]
	_not_has 'id-cos'
}

# --- trust ruling (trust-recorded-path-ruling-2026-12-02) -------------------------
# A resumed Claude session answers its trust prompt as trusted only when the
# folder the prompt names equals the cwd recorded at shutdown and the launch cwd.

_trust_setup() {
	# _trust_setup RECORDED_CWD PROMPT_FOLDER
	mkdir -p "${H}/.claude/projects/-x"
	if [ -n "$1" ]; then
		printf '{"type":"user","cwd":"/old"}\n{"type":"user","cwd":"%s"}\n' "$1" > "${H}/.claude/projects/-x/id-r.jsonl"
	else
		printf '{"type":"user"}\n' > "${H}/.claude/projects/-x/id-r.jsonl"
	fi
	printf '%s\n' "$2" > "${STUB_DIR}/trust-folder"
	export AGENT_LAUNCH_TRUST_WATCH_S=3
}

_resume_in_pane() {
	run "${AL}" coordinator alpha-new --resume id-r --cwd "$1" --in-pane wA:t9-p --model sonnet --effort medium "${@:2}"
}

@test "trust: a prompt for the recorded folder is answered Yes" {
	_tab wA wA:t9 alpha-new-co shell
	_trust_setup "${P}/a" "${P}/a"
	_resume_in_pane "${P}/a"
	[ "$status" -eq 0 ]
	[ "$(cat "${STUB_DIR}/answers.txt")" = 'Yes, I trust this folder' ]
	[ "$(grep -c '^herdr pane send-keys wA:t9-p down' "${STUB_LOG}")" -eq 1 ]
	[ "$(grep -c '^herdr pane send-keys wA:t9-p enter' "${STUB_LOG}")" -eq 1 ]
}

@test "trust: the home folder is answered when it is the recorded one" {
	_tab wA wA:t9 alpha-new-co shell
	_trust_setup "${H}" "${H}"
	_resume_in_pane "${H}"
	[ "$status" -eq 0 ]
	[ "$(cat "${STUB_DIR}/answers.txt")" = 'Yes, I trust this folder' ]
}

@test "trust: a launch cwd that differs from the recorded one answers nothing" {
	_tab wA wA:t9 alpha-new-co shell
	_trust_setup "${P}/a" "${P}/b"
	_resume_in_pane "${P}/b"
	[ "$status" -ne 0 ]
	[[ "$output" == *"needs the user: trust prompt in wA:t9-p (folder ${P}/b)"* ]]
	_not_has 'send-keys'
}

@test "trust: a prompt for another folder than the recorded one answers nothing" {
	_tab wA wA:t9 alpha-new-co shell
	_trust_setup "${P}/a" "${P}/b"
	_resume_in_pane "${P}/a"
	[ "$status" -ne 0 ]
	[[ "$output" == *'needs the user: trust prompt in wA:t9-p'* ]]
	_not_has 'send-keys'
}

@test "trust: no recorded cwd answers nothing" {
	_tab wA wA:t9 alpha-new-co shell
	_trust_setup "" "${P}/a"
	_resume_in_pane "${P}/a"
	[ "$status" -ne 0 ]
	[[ "$output" == *'needs the user: trust prompt in wA:t9-p'* ]]
	_not_has 'send-keys'
}

@test "trust: a dry run reads no pane and sends no key" {
	_tab wA wA:t9 alpha-new-co shell
	_trust_setup "${P}/a" "${P}/a"
	_resume_in_pane "${P}/a" --dry-run
	[ "$status" -eq 0 ]
	_not_has 'pane read|send-keys|pane run'
}

@test "trust: --help states the rule and cites the ruling" {
	run "${AL}" --help
	[ "$status" -eq 0 ]
	[[ "$output" == *'trust-recorded-path-ruling-2026-12-02'* ]]
}
