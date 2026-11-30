#!/usr/bin/env bats
# Contract of ~/.local/bin/homelab-unload-helper: it unloads one idle,
# loaded model on a valid request, and nothing else.  A stub llama-swap
# API on a free loopback port stands in for the real one; every path is
# a temp dir.

setup() {
	HELPER="${HOMELAB_UNLOAD_HELPER:-${BATS_TEST_DIRNAME}/../../../.local/bin/homelab-unload-helper}"
	STUB="${BATS_TEST_DIRNAME}/stub-llama-swap.py"
	export HOME="${BATS_TEST_TMPDIR}/home"
	export HOMELAB_UNLOAD_ROOT="${BATS_TEST_TMPDIR}"
	export HOMELAB_UNLOAD_REQ="${BATS_TEST_TMPDIR}/local/unload-requests"
	export HOMELAB_UNLOAD_PRIV="${BATS_TEST_TMPDIR}/priv"
	export HOMELAB_UNLOAD_DB="${BATS_TEST_TMPDIR}/metrics.sqlite"
	export HOMELAB_UNLOAD_CGROUP="${BATS_TEST_TMPDIR}/cg"
	export HOMELAB_UNLOAD_CPU_WINDOW_S=0.2
	export HOMELAB_UNLOAD_MIN_INTERVAL=0
	REQ="$HOMELAB_UNLOAD_REQ"
	PRIV="$HOMELAB_UNLOAD_PRIV"
	RES="${PRIV}/results"
	S="${BATS_TEST_TMPDIR}/stub"
	mkdir -p "$HOME" "$REQ" "$S" "$HOMELAB_UNLOAD_CGROUP"
	chmod 700 "$REQ"
	echo '[{"model":"m1","state":"ready"}]' > "${S}/running.json"
	python3 -I "$STUB" "$S" > /dev/null 2>&1 3>&- &
	for _ in $(seq 50); do [ -e "${S}/port" ] && break; sleep 0.1; done
	export HOMELAB_UNLOAD_URL="http://127.0.0.1:$(cat "${S}/port")"
	printf 'usage_usec 1000000\n' > "${HOMELAB_UNLOAD_CGROUP}/cpu.stat"
	now="$(date +%s)"
	sqlite3 "$HOMELAB_UNLOAD_DB" "create table activity (id integer primary key, ts_created integer, duration_ms integer, model_id text); insert into activity (ts_created, duration_ms, model_id) values ($((now - 1200)), 1000, 'm1');"
}

teardown() {
	[ ! -e "${S}/port" ] || curl -s -m 1 -X POST "${HOMELAB_UNLOAD_URL}/__quit" > /dev/null || :
}

# $1 id, $2 model, $3 ts offset in s (default 0), $4 extra JSON key
req() {
	printf '{"v":1,"id":"%s","model":"%s","ts":%s%s}\n' "$1" "$2" "$(($(date +%s) + ${3:-0}))" "${4:-}" > "${REQ}/${1}.json"
}

status_of() { jq -r .status "${RES}/${1}.json"; }

@test "helper: an idle loaded model is unloaded" {
	req aaaaaaaa1 m1
	run "$HELPER" --once
	[ "$status" -eq 0 ]
	[ "$(status_of aaaaaaaa1)" = unloaded ]
	[ "$(cat "${S}/calls")" = m1 ]
	[ ! -e "${REQ}/aaaaaaaa1.json" ]
}

@test "helper: a recent request means active, so it refuses" {
	sqlite3 "$HOMELAB_UNLOAD_DB" "insert into activity (ts_created, duration_ms) values ($(($(date +%s) - 1)), 500);"
	req aaaaaaaa2 m1
	"$HELPER" --once
	[ "$(status_of aaaaaaaa2)" = refused ]
	[[ "$(jq -r .reason "${RES}/aaaaaaaa2.json")" == *'idle floor not met (600 s; llama-swap idle'* ]]
	[ ! -e "${S}/calls" ]
}

@test "helper: CPU use in the cgroup means active, so it refuses" {
	req aaaaaaaa3 m1
	export HOMELAB_UNLOAD_CPU_WINDOW_S=1
	(sleep 0.6 && printf 'usage_usec 9000000\n' > "${HOMELAB_UNLOAD_CGROUP}/cpu.stat") &
	"$HELPER" --once
	wait
	[ "$(status_of aaaaaaaa3)" = refused ]
	[ ! -e "${S}/calls" ]
}

@test "helper: a model that is not the loaded one is refused" {
	req aaaaaaaa4 other
	"$HELPER" --once
	[ "$(status_of aaaaaaaa4)" = refused ]
	[[ "$(jq -r .reason "${RES}/aaaaaaaa4.json")" == *'not loaded'* ]]
	[ ! -e "${S}/calls" ]
}

@test "helper: a model that is still loading is refused" {
	echo '[{"model":"m1","state":"starting"}]' > "${S}/running.json"
	req aaaaaaaa5 m1
	"$HELPER" --once
	[ "$(status_of aaaaaaaa5)" = refused ]
}

@test "helper: a stale request is refused" {
	req aaaaaaaa6 m1 -3600
	"$HELPER" --once
	[ "$(status_of aaaaaaaa6)" = refused ]
	[[ "$(jq -r .reason "${RES}/aaaaaaaa6.json")" == *stale* ]]
	[ ! -e "${S}/calls" ]
}

@test "helper: a malformed request is refused and removed" {
	echo 'not json' > "${REQ}/aaaaaaaa7.json"
	"$HELPER" --once
	[ "$(status_of aaaaaaaa7)" = refused ]
	[ ! -e "${REQ}/aaaaaaaa7.json" ]
	[ ! -e "${S}/calls" ]
}

@test "helper: a request over the size limit is refused" {
	{ printf '{"v":1,"id":"aaaaaaaa8","model":"m1","ts":%s,"pad":"' "$(date +%s)"; head -c 4000 /dev/zero | tr '\0' x; printf '"}\n'; } > "${REQ}/aaaaaaaa8.json"
	"$HELPER" --once
	[ "$(status_of aaaaaaaa8)" = refused ]
	[ ! -e "${S}/calls" ]
}

@test "helper: a model name with shell or path characters is refused" {
	printf '{"v":1,"id":"aaaaaaaa9","model":"m1; touch %s/pwned","ts":%s}\n' "$BATS_TEST_TMPDIR" "$(date +%s)" > "${REQ}/aaaaaaaa9.json"
	"$HELPER" --once
	[ "$(status_of aaaaaaaa9)" = refused ]
	[ ! -e "${BATS_TEST_TMPDIR}/pwned" ]
	[ ! -e "${S}/calls" ]
}

@test "helper: a file name that differs from the id is refused" {
	req aaaaaaab1 m1
	mv "${REQ}/aaaaaaab1.json" "${REQ}/bbbbbbbb2.json"
	"$HELPER" --once
	[ ! -e "${S}/calls" ]
	[ ! -e "${RES}/aaaaaaab1.json" ]
}

@test "helper: a dry request checks everything and unloads nothing" {
	req aaaaaaab3 m1 0 ',"dry":true'
	"$HELPER" --once
	[ "$(status_of aaaaaaab3)" = dry-ok ]
	[ ! -e "${S}/calls" ]
}

@test "helper: an unreadable metrics database is an error, never an unload" {
	rm -f "$HOMELAB_UNLOAD_DB"
	req aaaaaaab4 m1
	"$HELPER" --once
	[ "$(status_of aaaaaaab4)" = error ]
	[ ! -e "${S}/calls" ]
}

@test "helper: an unreachable llama-swap is an error" {
	HOMELAB_UNLOAD_URL=http://127.0.0.1:1 run "$HELPER" --once || true
	req aaaaaaab5 m1
	HOMELAB_UNLOAD_URL=http://127.0.0.1:1 "$HELPER" --once
	[ "$(status_of aaaaaaab5)" = error ]
}

@test "helper: an unload that leaves the model loaded is an error" {
	touch "${S}/keep"
	req aaaaaaab6 m1
	"$HELPER" --once
	[ "$(status_of aaaaaaab6)" = error ]
}

@test "helper: a second unload inside the rate limit is refused" {
	HOMELAB_UNLOAD_MIN_INTERVAL=300 "$HELPER" --once
	req aaaaaaab7 m1
	HOMELAB_UNLOAD_MIN_INTERVAL=300 "$HELPER" --once
	[ "$(status_of aaaaaaab7)" = unloaded ]
	echo '[{"model":"m1","state":"ready"}]' > "${S}/running.json"
	req aaaaaaab8 m1
	HOMELAB_UNLOAD_MIN_INTERVAL=300 "$HELPER" --once
	[ "$(status_of aaaaaaab8)" = refused ]
	[[ "$(jq -r .reason "${RES}/aaaaaaab8.json")" == *'rate limit'* ]]
}

@test "helper: it logs each decision to the jsonl file and makes owner-only results" {
	req aaaaaaab9 m1
	"$HELPER" --once
	[ "$(jq -r .event "${PRIV}/helper.jsonl")" = unloaded ]
	[ "$(stat -c %a "${RES}/aaaaaaab9.json")" = 600 ]
	[ "$(stat -c %a "$REQ")" = 700 ]
	[ "$(stat -c %a "$PRIV")" = 700 ]
}

@test "helper: it takes no argument but --once" {
	run "$HELPER" --evil
	[ "$status" -ne 0 ]
}

# --- the idle floor: a forged request cannot lower it ---------------------

@test "floor: a forged request 10 s after the last request is refused" {
	sqlite3 "$HOMELAB_UNLOAD_DB" "insert into activity (ts_created, duration_ms) values ($(($(date +%s) - 11)), 1000);"
	req ffffffff1 m1 0 ',"tier":"high","min_idle_s":1'
	"$HELPER" --once
	[ "$(status_of ffffffff1)" = refused ]
	[[ "$(jq -r .reason "${RES}/ffffffff1.json")" == *'idle floor not met (600 s'* ]]
	[ ! -e "${S}/calls" ]
}

@test "floor: a request after 600 s of idle is allowed" {
	sqlite3 "$HOMELAB_UNLOAD_DB" "delete from activity; insert into activity (ts_created, duration_ms) values ($(($(date +%s) - 602)), 1000);"
	req ffffffff2 m1
	"$HELPER" --once
	[ "$(status_of ffffffff2)" = unloaded ]
}

@test "floor: the setting is honored" {
	sqlite3 "$HOMELAB_UNLOAD_DB" "delete from activity; insert into activity (ts_created, duration_ms) values ($(($(date +%s) - 11)), 1000);"
	req ffffffff3 m1
	HOMELAB_UNLOAD_MIN_IDLE_SEC=5 "$HELPER" --once
	[ "$(status_of ffffffff3)" = unloaded ]
	echo '[{"model":"m1","state":"ready"}]' > "${S}/running.json"
	req ffffffff4 m1
	HOMELAB_UNLOAD_MIN_IDLE_SEC=3600 "$HELPER" --once
	[ "$(status_of ffffffff4)" = refused ]
}

# --- confinement: the request dir is sandbox-writable, so links are not
# followed and nothing outside the directories is touched ---------------

victim() { # makes ${BATS_TEST_TMPDIR}/victim with files that must survive
	mkdir -p "${BATS_TEST_TMPDIR}/victim"
	echo keep > "${BATS_TEST_TMPDIR}/victim/file"
	echo keep > "${BATS_TEST_TMPDIR}/victim/old.tmp"
	touch -d '2 hours ago' "${BATS_TEST_TMPDIR}/victim/file" "${BATS_TEST_TMPDIR}/victim/old.tmp"
	echo keep > "${BATS_TEST_TMPDIR}/victim/old.json"
	touch -d '2 hours ago' "${BATS_TEST_TMPDIR}/victim/old.json"
	for i in $(seq 25); do echo keep > "${BATS_TEST_TMPDIR}/victim/aaaaaa$(printf '%02d' "$i").json"; done
}

survives() {
	[ "$(cat "${BATS_TEST_TMPDIR}/victim/file")" = keep ]
	[ "$(cat "${BATS_TEST_TMPDIR}/victim/old.tmp")" = keep ]
	[ "$(cat "${BATS_TEST_TMPDIR}/victim/old.json")" = keep ]
	[ "$(find "${BATS_TEST_TMPDIR}/victim" -type f | wc -l)" -eq 28 ]
}

@test "confine: a request dir replaced by a symlink is not touched" {
	victim
	rm -rf "$REQ"
	ln -s "${BATS_TEST_TMPDIR}/victim" "$REQ"
	run "$HELPER" --once
	[ "$status" -ne 0 ]
	survives
	[ ! -e "${S}/calls" ]
}

@test "confine: a request dir with a symlinked parent is refused" {
	victim
	chmod 700 "${BATS_TEST_TMPDIR}/victim"
	mv "$REQ" "${BATS_TEST_TMPDIR}/victim/unload-requests"
	rm -rf "${BATS_TEST_TMPDIR}/local"
	ln -s "${BATS_TEST_TMPDIR}/victim" "${BATS_TEST_TMPDIR}/local"
	req ggggggg1 m1
	run "$HELPER" --once
	[ "$status" -ne 0 ]
	[ -e "${BATS_TEST_TMPDIR}/victim/unload-requests/ggggggg1.json" ]
	[ ! -e "${S}/calls" ]
}

@test "confine: a request dir with the wrong mode is refused whole" {
	req hhhhhhh1 m1
	chmod 755 "$REQ"
	run "$HELPER" --once
	[ "$status" -ne 0 ]
	[ -e "${REQ}/hhhhhhh1.json" ]
	[ ! -e "${S}/calls" ]
}

@test "confine: unknown entries in the request dir are left alone" {
	victim
	echo x > "${REQ}/notes.txt"
	echo x > "${REQ}/stale.tmp"
	touch -d '2 hours ago' "${REQ}/stale.tmp"
	ln -s "${BATS_TEST_TMPDIR}/victim/file" "${REQ}/linkedfile1.json"
	mkdir "${REQ}/adirectory1.json"
	req iiiiiii1 m1
	"$HELPER" --once
	[ "$(status_of iiiiiii1)" = unloaded ]
	[ -e "${REQ}/notes.txt" ] && [ -e "${REQ}/stale.tmp" ] && [ -d "${REQ}/adirectory1.json" ]
	[ -L "${REQ}/linkedfile1.json" ]
	survives
}

@test "confine: a symlinked results dir is not written or pruned" {
	victim
	mkdir -p "$PRIV"
	chmod 700 "$PRIV"
	ln -s "${BATS_TEST_TMPDIR}/victim" "$RES"
	req jjjjjjj1 m1
	run "$HELPER" --once
	[ "$status" -ne 0 ]
	survives
	[ ! -e "${S}/calls" ]
}

@test "confine: a symlinked private dir is refused" {
	victim
	mkdir -p "$PRIV"
	rm -rf "$PRIV"
	ln -s "${BATS_TEST_TMPDIR}/victim" "$PRIV"
	req kkkkkkk1 m1
	run "$HELPER" --once
	[ "$status" -ne 0 ]
	survives
	[ ! -e "${S}/calls" ]
}

@test "confine: a symlinked rate-limit file is not truncated and nothing unloads" {
	victim
	mkdir -p "$PRIV/results"
	chmod 700 "$PRIV" "$PRIV/results"
	ln -s "${BATS_TEST_TMPDIR}/victim/file" "${PRIV}/last"
	req lllllll1 m1
	"$HELPER" --once
	[ "$(status_of lllllll1)" = error ]
	survives
	[ ! -e "${S}/calls" ]
}

@test "confine: a symlinked log file is not appended to" {
	victim
	mkdir -p "$PRIV/results"
	chmod 700 "$PRIV" "$PRIV/results"
	ln -s "${BATS_TEST_TMPDIR}/victim/file" "${PRIV}/helper.jsonl"
	req mmmmmmm1 m1
	"$HELPER" --once
	[ "$(status_of mmmmmmm1)" = unloaded ]
	survives
}

@test "confine: a symlinked result tmp file is replaced, not followed" {
	victim
	mkdir -p "$PRIV/results"
	chmod 700 "$PRIV" "$PRIV/results"
	ln -s "${BATS_TEST_TMPDIR}/victim/file" "${PRIV}/results/nnnnnnn1.tmp"
	req nnnnnnn1 m1
	"$HELPER" --once
	[ "$(status_of nnnnnnn1)" = unloaded ]
	survives
	[ ! -L "${RES}/nnnnnnn1.json" ]
}

@test "confine: requests past the per-run cap are dropped, only as request files" {
	victim
	for i in $(seq 25); do cp "${BATS_TEST_TMPDIR}/victim/aaaaaa$(printf '%02d' "$i").json" "${REQ}/zzzzzz$(printf '%02d' "$i").json"; done
	echo x > "${REQ}/keepme.txt"
	"$HELPER" --once
	[ -e "${REQ}/keepme.txt" ]
	[ "$(find "$REQ" -name 'zzzzzz*.json' | wc -l)" -eq 0 ]
	survives
}

# --- zero-delay reclaim at high confidence (user ruling 2026-11-30) ------
# The helper re-checks every condition itself from llama-swap's state.

one_row() { # $1 model, $2 seconds ago (ts_created), replaces all rows
	sqlite3 "$HOMELAB_UNLOAD_DB" "delete from activity; insert into activity (ts_created, duration_ms, model_id) values ($(($(date +%s) - $2)), 1000, '$1');"
}

claim() { # $1 id, $2 last-use offset (s ago), $3 session
	req "$1" m1 0 ",\"last_use\":$(($(date +%s) - $2)),\"session\":\"${3:-sess}\""
}

setup_model_col() {
	:
}

@test "high: a confirmed claim unloads with no idle wait" {
	setup_model_col
	one_row m1 20
	claim oooooooo1 20 sess-a
	"$HELPER" --once
	[ "$(status_of oooooooo1)" = unloaded ]
	[ "$(jq -r .tier "${RES}/oooooooo1.json")" = high ]
	[ "$(jq -r .confirmed "${RES}/oooooooo1.json")" = true ]
	jq -e '.session == "sess-a" and .confirmed == true and .tier == "high"' "${PRIV}/helper.jsonl"
}

@test "high: the same claim with a model still starting is refused" {
	setup_model_col
	one_row m1 20
	echo '[{"model":"m1","state":"starting"}]' > "${S}/running.json"
	claim oooooooo2 20
	"$HELPER" --once
	[ "$(status_of oooooooo2)" = refused ]
	[ ! -e "${S}/calls" ]
}

@test "high: the same claim with a busy CPU sample is refused" {
	setup_model_col
	one_row m1 20
	claim oooooooo3 20
	export HOMELAB_UNLOAD_CPU_WINDOW_S=1
	(sleep 0.6 && printf 'usage_usec 9000000\n' > "${HOMELAB_UNLOAD_CGROUP}/cpu.stat") &
	"$HELPER" --once
	wait
	[ "$(status_of oooooooo3)" = refused ]
	[ ! -e "${S}/calls" ]
}

@test "high: another model served since drops to the medium wait" {
	setup_model_col
	one_row m1 20
	sqlite3 "$HOMELAB_UNLOAD_DB" "insert into activity (ts_created, duration_ms, model_id) values ($(($(date +%s) - 60)), 1000, 'm9');"
	claim oooooooo4 20
	"$HELPER" --once
	[ "$(status_of oooooooo4)" = refused ]
	[ "$(jq -r .tier "${RES}/oooooooo4.json")" = medium ]
	[[ "$(jq -r .reason "${RES}/oooooooo4.json")" == *'idle floor not met (600 s'* ]]
}

@test "high: another model served last is low confidence" {
	setup_model_col
	one_row m9 20
	claim oooooooo5 20
	"$HELPER" --once
	[ "$(jq -r .tier "${RES}/oooooooo5.json")" = low ]
	[ "$(status_of oooooooo5)" = refused ]
}

@test "high: a forged claim that does not match llama-swap's state is refused and logged" {
	setup_model_col
	one_row m1 30
	claim oooooooo6 1000 evil-session
	"$HELPER" --once
	[ "$(status_of oooooooo6)" = refused ]
	[ ! -e "${S}/calls" ]
	jq -e '.session == "evil-session" and .claimed_last_use == true and .confirmed == false and .event == "refused"' "${PRIV}/helper.jsonl"
}

@test "high: the request's tier claim is never read" {
	setup_model_col
	one_row m1 30
	req oooooooo7 m1 0 ',"tier":"high","confirmed":true,"last_use":1'
	"$HELPER" --once
	[ "$(status_of oooooooo7)" = refused ]
	[ ! -e "${S}/calls" ]
}

@test "high: the idle time comes from ts_created alone, never negative" {
	setup_model_col
	sqlite3 "$HOMELAB_UNLOAD_DB" "delete from activity; insert into activity (ts_created, duration_ms, model_id) values ($(date +%s), 600000, 'm1');"
	req oooooooo8 m1
	"$HELPER" --once
	# A second boundary can pass during the run, so 0 or 1 s are both right.
	[[ "$(jq -r .reason "${RES}/oooooooo8.json")" =~ 'llama-swap idle '[01]' s' ]]
}

@test "high: a bad model name, session, or last use is refused with nothing run" {
	setup_model_col
	one_row m1 20
	req oooooooo9 "m1' or '1'='1" 0 ',"last_use":1'
	req pppppppp1 m1 0 ',"session":"a b;c"'
	req pppppppp2 m1 0 ',"last_use":"soon"'
	req pppppppp3 m1 0 ',"last_use":9999999999'
	"$HELPER" --once
	for i in oooooooo9 pppppppp1 pppppppp2 pppppppp3; do [ "$(status_of $i)" = refused ]; done
	[ ! -e "${S}/calls" ]
	[ "$(sqlite3 "$HOMELAB_UNLOAD_DB" 'select count(*) from activity')" = 1 ]
}

@test "high: the rate limit still applies to a confirmed claim" {
	setup_model_col
	one_row m1 20
	claim qqqqqqqq1 20
	HOMELAB_UNLOAD_MIN_INTERVAL=300 "$HELPER" --once
	[ "$(status_of qqqqqqqq1)" = unloaded ]
	echo '[{"model":"m1","state":"ready"}]' > "${S}/running.json"
	claim qqqqqqqq2 20
	HOMELAB_UNLOAD_MIN_INTERVAL=300 "$HELPER" --once
	[ "$(status_of qqqqqqqq2)" = refused ]
	[[ "$(jq -r .reason "${RES}/qqqqqqqq2.json")" == *'rate limit'* ]]
}

@test "future: a request stamped later than now is in flight, even on the high path" {
	setup_model_col
	sqlite3 "$HOMELAB_UNLOAD_DB" "delete from activity; insert into activity (ts_created, duration_ms, model_id) values ($(($(date +%s) + 30)), 1000, 'm1');"
	req rrrrrrrr1 m1 0 ",\"last_use\":$(date +%s),\"session\":\"s-f\""
	"$HELPER" --once
	[ "$(status_of rrrrrrrr1)" = refused ]
	[[ "$(jq -r .reason "${RES}/rrrrrrrr1.json")" == *'request newer than now ('*'): treated as in flight'* ]]
	[ ! -e "${S}/calls" ]
	jq -e '.session == "s-f" and .event == "refused" and (.reason | test("treated as in flight"))' "${PRIV}/helper.jsonl"
}
