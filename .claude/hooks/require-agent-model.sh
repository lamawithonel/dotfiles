#!/bin/sh
#
# PreToolUse hook: deny Agent calls that name no model or no effort, and
# deny an unruled mythos-band dispatch.  This guard fails closed.
#
# Reads the hook JSON on stdin.  Denies an Agent call whose tool_input.model
# or tool_input.effort is missing, not a string, or blank after trimming
# spaces, tabs, and newlines, unless subagent_type is "fork" (forks inherit
# the parent model and effort).  A missing model is reported first.
#
# Mythos gate: when the model name holds "fable", "mythos", or "astra"
# (any case), the prompt must cite the path of an existing .pact ruling
# under ~/.local/state/agents/ or <repo>/.local/state/agents/.  The file
# must name fable or mythos, and its decision must not be a freeze (a
# freeze authorizes nothing).  Any other mythos dispatch is denied.
#
# Input must be exactly one JSON object whose tool_input is an object.
# Anything else (empty, concatenated objects, a non-object top level, or a
# non-object tool_input) is malformed and is denied.  With neither jq nor
# python3 the hook cannot read the input and denies the call.  The jq and
# python3 paths return the same verdict for every case.
#
# Also usable by a wrapper: "require-agent-model.sh --mythos-gate MODEL
# TEXT" prints a reason and exits 1 when MODEL is mythos-band and TEXT
# cites no authorizing ruling; it exits 0 otherwise.  It needs no jq.
#
# Exit codes: hook mode 0 always (a deny prints the PreToolUse decision
# JSON on stdout); gate mode 0 or 1.

set -o nounset

readonly DENY_REASON='Agent call has no model.  Run ~/.agents/skills/model-selection/scripts/score.py --pick --band <band> and pass its model_param as model and its effort as effort.'
readonly EFFORT_REASON='Agent call has no effort.  Run ~/.agents/skills/model-selection/scripts/score.py --pick --band <band> and pass its model_param as model and its effort as effort.'
readonly MALFORMED_REASON='Agent call input is malformed or unreadable (no jq or python3), so the model check fails closed.'
readonly MYTHOS_REASON='Mythos-band dispatch (fable, mythos, or astra) is frozen.  Cite an existing .pact ruling path under ~/.local/state/agents/ that authorizes mythos for this work, or take a model from score.py --pick in a lower band.'
readonly NL='
'

_warn() {
	echo "require-agent-model: warning: $*" >&2
}

_verdict_jq() {
	printf '%s' "$1" | jq -r -s '
		def blank: type != "string" or gsub("^[ \t\n\r]+|[ \t\n\r]+$"; "") == "";
		if length != 1 then "malformed"
		else .[0] as $d
		| if ($d | type) != "object" then "malformed"
		elif ($d.tool_input | type) != "object" then "malformed"
		elif $d.tool_name != "Agent" then "allow"
		elif $d.tool_input.subagent_type == "fork" then "allow"
		elif ($d.tool_input.model | blank) then "deny"
		elif ($d.tool_input.effort | blank) then "deny-effort"
		elif ($d.tool_input.model | ascii_downcase | test("fable|mythos|astra")) then
			"mythos\n" + (if ($d.tool_input.prompt | type) == "string" then $d.tool_input.prompt else "" end)
		else "allow" end
		end
	' 2> /dev/null
}

_verdict_python() {
	printf '%s' "$1" | python3 -I -c '
import json
import re
import sys

WHITESPACE = " \t\n\r"

try:
	data = json.load(sys.stdin)
except ValueError:
	print("malformed")
	sys.exit(0)
if not isinstance(data, dict):
	print("malformed")
	sys.exit(0)
tool_input = data.get("tool_input")
if not isinstance(tool_input, dict):
	print("malformed")
	sys.exit(0)
if data.get("tool_name") != "Agent" or tool_input.get("subagent_type") == "fork":
	print("allow")
	sys.exit(0)
def blank(value):
	return not isinstance(value, str) or value.strip(WHITESPACE) == ""

if blank(tool_input.get("model")):
	print("deny")
elif blank(tool_input.get("effort")):
	print("deny-effort")
elif re.search("fable|mythos|astra", tool_input["model"].lower()):
	prompt = tool_input.get("prompt")
	print("mythos\n" + (prompt if isinstance(prompt, str) else ""))
else:
	print("allow")
' 2> /dev/null
}

# Succeed when MODEL names a mythos-band model.  Pure shell patterns.
_is_mythos() {
	case "$1" in
		*[Ff][Aa][Bb][Ll][Ee]* | *[Mm][Yy][Tt][Hh][Oo][Ss]* | *[Aa][Ss][Tt][Rr][Aa]*) return 0 ;;
		*) return 1 ;;
	esac
}

# Succeed when ruling file $1 is a readable, non-freeze ruling that names
# fable or mythos.
_ruling_names_mythos() {
	_text="$(cat "$1" 2> /dev/null)" || return 1
	case "${_text}" in
		*'<org:decision>Freeze'*) return 1 ;;
		*[Ff][Aa][Bb][Ll][Ee]* | *[Mm][Yy][Tt][Hh][Oo][Ss]*) return 0 ;;
		*) return 1 ;;
	esac
}

# Succeed when TEXT cites an existing authorizing .pact ruling path.
_cites_ruling() {
	_home="${HOME:-}"
	set -o noglob
	for _word in $1; do
		# Trim wrapping punctuation, then require a .pact suffix.
		_word="${_word#[\(\"\'\`<\[]}"
		_word="${_word%[\)\"\'\`>\],.;:]}"
		case "${_word}" in
			*.pact) ;;
			*) continue ;;
		esac
		# The patterns match literal text from a prompt; nothing should expand.
		# shellcheck disable=SC2088,SC2016
		case "${_word}" in
			'~/'*) _word="${_home}/${_word#'~/'}" ;;
			'$HOME/'*) _word="${_home}/${_word#'$HOME/'}" ;;
			'${HOME}/'*) _word="${_home}/${_word#'${HOME}/'}" ;;
		esac
		case "${_word}" in
			/*) ;;
			*) continue ;;
		esac
		case "${_word}" in
			*/../* | */./*) continue ;;
			*/.local/state/agents/*) ;;
			*) continue ;;
		esac
		[ -f "${_word}" ] || continue
		if _ruling_names_mythos "${_word}"; then
			return 0
		fi
	done
	return 1
}

_deny() {
	printf '%s\n' '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "'"$1"'"}}'
}

if [ "${1:-}" = '--mythos-gate' ]; then
	if _is_mythos "${2:-}" && ! _cites_ruling "${3:-}"; then
		printf '%s\n' "${MYTHOS_REASON}"
		exit 1
	fi
	exit 0
fi

input=''
verdict=''

if command -v jq > /dev/null 2>&1; then
	input="$(cat)"
	verdict="$(_verdict_jq "${input}")" || verdict='malformed'
elif command -v python3 > /dev/null 2>&1; then
	input="$(cat)"
	verdict="$(_verdict_python "${input}")" || verdict='malformed'
else
	_warn 'neither jq nor python3 found; denying the call'
	_deny "${MALFORMED_REASON}"
	exit 0
fi

kind="${verdict%%"${NL}"*}"
case "${kind}" in
	deny)
		_deny "${DENY_REASON}"
		;;
	deny-effort)
		_deny "${EFFORT_REASON}"
		;;
	allow)
		;;
	mythos)
		if ! _cites_ruling "${verdict#*"${NL}"}"; then
			_deny "${MYTHOS_REASON}"
		fi
		;;
	*)
		# Covers "malformed" and any output that is not one clean verdict.
		_warn 'malformed hook input; denying the call'
		_deny "${MALFORMED_REASON}"
		;;
esac

exit 0
