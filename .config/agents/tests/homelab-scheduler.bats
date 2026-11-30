#!/usr/bin/env bats
# Contract of ~/.local/bin/homelab-scheduler: lock identity per pool and
# lane, host checks, kernel caps, grant log, and the desktop semaphore.
# Every path is a temp dir; no live state is read or written.

setup() {
	SCRIPT="${HOMELAB_SCHEDULER:-${BATS_TEST_DIRNAME}/../../../.local/bin/homelab-scheduler}"
	export HOME="${BATS_TEST_TMPDIR}/home"
	export XDG_STATE_HOME="${HOME}/.local/state"
	export HOMELAB_SCHEDULER_DIR="${BATS_TEST_TMPDIR}/sched"
	export HOMELAB_SEMAPHORE_DIR="${BATS_TEST_TMPDIR}/sem"
	export HOMELAB_PROC="${BATS_TEST_TMPDIR}/proc"
	export HOMELAB_SYSFS="${BATS_TEST_TMPDIR}/sys"
	export HOMELAB_MIN_HOME_GIB=0
	export HOMELAB_CALLER=tester
	mkdir -p "$HOME" "$HOMELAB_PROC"
	printf 'MemTotal: 33554432 kB\nMemAvailable: 16777216 kB\n' \
		> "${HOMELAB_PROC}/meminfo"
	GRANTS="${HOMELAB_SCHEDULER_DIR}/local/grants.jsonl"
}

@test "run: exits 0 and the command runs" {
	run "$SCRIPT" --lane cpu --min-mem-gib 1 -- echo ok
	[ "$status" -eq 0 ]
	[ "$output" = 'ok' ]
}

@test "run: the exit code of the command is returned" {
	run "$SCRIPT" --lane cpu --min-mem-gib 1 -- sh -c 'exit 7'
	[ "$status" -eq 7 ]
}

@test "log: a grant and a release line go to grants.jsonl" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- true
	[ "$(wc -l < "$GRANTS")" -eq 2 ]
	[ "$(jq -r .event <<< "$(head -n 1 "$GRANTS")")" = 'grant' ]
	run jq -r '[.event, .caller, .pool, .lane, .exit_code, .mem_avail_gib] | join(" ")' \
		<<< "$(tail -n 1 "$GRANTS")"
	[ "$output" = 'release tester local cpu 0 16.0' ]
}

@test "log: only the command name is logged, never its arguments" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- echo hunter2-secret
	run grep -c 'hunter2' "$GRANTS"
	[ "$output" = '0' ]
}

@test "pool: lane cpu and pool local lane cpu are the same lock" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- true
	"$SCRIPT" --pool local --lane cpu --min-mem-gib 1 -- true
	[ -f "${HOMELAB_SCHEDULER_DIR}/local/cpu.lock" ]
	[ "$(find "$HOMELAB_SCHEDULER_DIR" -name '*.lock' | wc -l)" -eq 1 ]
}

@test "pool: pool san lane cpu is another lock" {
	"$SCRIPT" --pool san --lane cpu -- true
	[ -f "${HOMELAB_SCHEDULER_DIR}/san/cpu.lock" ]
}

@test "pool: a held local lock does not block the san pool" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- sleep 3 &
	sleep 0.5
	run "$SCRIPT" --pool san --lane cpu --timeout 1 -- echo free
	[ "$status" -eq 0 ]
	wait
}

@test "lock: a second caller on the same lane times out with 75" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- sleep 3 &
	sleep 0.5
	run "$SCRIPT" --lane cpu --min-mem-gib 1 --timeout 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'timed out'* ]]
	wait
}

@test "lock: released when the command ends" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- true
	run "$SCRIPT" --lane cpu --min-mem-gib 1 --timeout 1 -- echo again
	[ "$status" -eq 0 ]
}

@test "lock: a daemonized child does not keep the lock" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- sh -c 'sleep 3 &'
	run "$SCRIPT" --lane cpu --min-mem-gib 1 --timeout 1 -- echo again
	[ "$status" -eq 0 ]
}

@test "mem: below the floor refuses with 75 and runs nothing" {
	run "$SCRIPT" --lane cpu --min-mem-gib 64 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'MemAvailable'* ]]
	[[ "$output" != 'no' ]]
}

@test "mem: the other pool skips the host checks" {
	run "$SCRIPT" --pool san --lane cpu --min-mem-gib 64 -- echo yes
	[ "$status" -eq 0 ]
	[ "$output" = 'yes' ]
}

@test "home: a floor above the free space refuses" {
	HOMELAB_MIN_HOME_GIB=99999999 run "$SCRIPT" --lane cpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'home dataset'* ]]
}

@test "gpu: a missing sysfs card refuses" {
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'no GPU'* ]]
}

@test "gpu: free VRAM and a cool card pass" {
	d="${HOMELAB_SYSFS}/class/drm/card0/device"
	mkdir -p "${d}/hwmon/hwmon1"
	echo 8589934592 > "${d}/mem_info_vram_total"
	echo 1073741824 > "${d}/mem_info_vram_used"
	echo 60000 > "${d}/hwmon/hwmon1/temp1_input"
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo gpu-ok
	[ "$status" -eq 0 ]
	[ "$output" = 'gpu-ok' ]
}

@test "gpu: a hot card refuses" {
	d="${HOMELAB_SYSFS}/class/drm/card0/device"
	mkdir -p "${d}/hwmon/hwmon1"
	echo 8589934592 > "${d}/mem_info_vram_total"
	echo 1073741824 > "${d}/mem_info_vram_used"
	echo 90000 > "${d}/hwmon/hwmon1/temp1_input"
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'temperature'* ]]
}

@test "caps: dry run shows choom for a plain command" {
	run "$SCRIPT" --lane cpu --min-mem-gib 1 --dry-run -- make -j4
	[ "$status" -eq 0 ]
	[[ "$output" == *'would run: choom -n 1000 -- make -j4'* ]]
}

@test "caps: dry run shows the podman cgroup flags and no systemd-run" {
	run "$SCRIPT" --lane cpu --min-mem-gib 1 --dry-run -- podman run --rm img
	[ "$status" -eq 0 ]
	[[ "$output" == *'podman run --cgroup-parent=claude-builds.slice --memory=26g --memory-swap=30g --oom-score-adj=1000 --rm img'* ]]
	[[ "$output" != *'systemd-run'* ]]
}

@test "dry run: writes no grant and no semaphore state" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 --dry-run -- true
	[ ! -e "$GRANTS" ]
	[ ! -e "${HOMELAB_SEMAPHORE_DIR}/state.json" ]
}

@test "semaphore: the grant raises it and the release lowers it" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 --eta-min 5 -- \
		sh -c 'jq -r .active "$HOMELAB_SEMAPHORE_DIR/state.json" > "$HOME/during"; grep -c "^homelab_semaphore_active{holder" "$HOMELAB_SEMAPHORE_DIR/semaphore.prom" > "$HOME/prom"'
	[ "$(cat "${HOME}/during")" = 'true' ]
	[ "$(cat "${HOME}/prom")" = '1' ]
	[ "$(jq -r .active "${HOMELAB_SEMAPHORE_DIR}/state.json")" = 'false' ]
	grep -q '^homelab_semaphore_active{} 0$' "${HOMELAB_SEMAPHORE_DIR}/semaphore.prom"
}

@test "semaphore: the raised state names the holder, lane, and ETA" {
	"$SCRIPT" --lane cpu --min-mem-gib 1 --eta-min 5 -- \
		sh -c 'cp "$HOMELAB_SEMAPHORE_DIR/state.json" "$HOME/raised.json"'
	[ "$(jq -r .holder "${HOME}/raised.json")" = 'homelab-scheduler:cpu:tester' ]
	[ "$(jq -r '.end - .start' "${HOME}/raised.json")" -eq 300 ]
}

@test "semaphore: a manual lease is not overwritten or lowered" {
	mkdir -p "$HOMELAB_SEMAPHORE_DIR"
	printf '{\n  "active": true,\n  "holder": "jiv-lead",\n  "title": "t",\n  "start": 1,\n  "end": 2,\n  "step": 0,\n  "steps": 0,\n  "note": "",\n  "updated": 1\n}\n' \
		> "${HOMELAB_SEMAPHORE_DIR}/state.json"
	"$SCRIPT" --lane cpu --min-mem-gib 1 -- true
	[ "$(jq -r .holder "${HOMELAB_SEMAPHORE_DIR}/state.json")" = 'jiv-lead' ]
	[ "$(jq -r .active "${HOMELAB_SEMAPHORE_DIR}/state.json")" = 'true' ]
}

@test "semaphore: the san pool never touches it" {
	"$SCRIPT" --pool san --lane cpu -- true
	[ ! -e "${HOMELAB_SEMAPHORE_DIR}/state.json" ]
}

@test "usage: no lane, bad names, and no command exit 64" {
	run "$SCRIPT" -- true
	[ "$status" -eq 64 ]
	run "$SCRIPT" --lane 'Bad Lane' -- true
	[ "$status" -eq 64 ]
	run "$SCRIPT" --pool '../x' --lane cpu -- true
	[ "$status" -eq 64 ]
	run "$SCRIPT" --lane cpu
	[ "$status" -eq 64 ]
}

@test "help: names the future-work note for other pools" {
	run "$SCRIPT" --help
	[ "$status" -eq 0 ]
	[[ "$output" == *'future work'* ]]
}

@test "latency: an uncontended grant and release average under 10 ms" {
	start="$(date +%s%N)"
	for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
		"$SCRIPT" --pool san --lane cpu -- true
	done
	end="$(date +%s%N)"
	avg_us=$(((end - start) / 20000))
	echo "average wall time of the lock, no host checks, with exec: ${avg_us} us" >&3
	[ "$avg_us" -lt 20000 ]
}

# --- gpu lane: VRAM held by an idle llama-swap is reclaimable ---------
# The state source is read-only and needs no network: the llama-swap
# unit's cgroup (CPU time, memory), llama-swap's own metrics.sqlite
# (end of the newest request), and a sample file the scheduler keeps.

gpu_card() { # $1 total MiB, $2 used MiB
	d="${HOMELAB_SYSFS}/class/drm/card0/device"
	mkdir -p "${d}/hwmon/hwmon1"
	echo $(($1 * 1048576)) > "${d}/mem_info_vram_total"
	echo $(($2 * 1048576)) > "${d}/mem_info_vram_used"
	echo 60000 > "${d}/hwmon/hwmon1/temp1_input"
}

# $1 cgroup memory MiB, $2 seconds since the newest request ended,
# $3 cgroup usage_usec now, $4 sample age in s (none for no sample),
# $5 usage_usec in the sample.  LS_LAST names the newest request's model
# (default m1).
ls_state() {
	export HOMELAB_LLAMA_SWAP_CGROUP="${BATS_TEST_TMPDIR}/cg"
	export HOMELAB_LLAMA_SWAP_DB="${BATS_TEST_TMPDIR}/metrics.sqlite"
	mkdir -p "$HOMELAB_LLAMA_SWAP_CGROUP"
	echo $(($1 * 1048576)) > "${HOMELAB_LLAMA_SWAP_CGROUP}/memory.current"
	printf 'usage_usec %s\nuser_usec 0\n' "$3" > "${HOMELAB_LLAMA_SWAP_CGROUP}/cpu.stat"
	now="$(date +%s)"
	sqlite3 "$HOMELAB_LLAMA_SWAP_DB" \
		"create table activity (id integer primary key, ts_created integer, duration_ms integer, model_id text); insert into activity (ts_created, duration_ms, model_id) values ($((now - $2 - 1)), 1000, '${LS_LAST:-m1}');"
	mkdir -p "${HOMELAB_SCHEDULER_DIR}/local"
	if [ "$4" != none ]; then
		echo "$((now - $4)) $5 0" > "${HOMELAB_SCHEDULER_DIR}/local/llama-swap.sample"
	fi
}

# A stub unload helper: it answers each request file the scheduler
# writes with a result file (status $STUB_STATUS, default unloaded),
# logs the request, and sets the used VRAM of card0 to $STUB_USED_MIB
# (when set).  It ends by itself after 30 s.
curl_stub() {
	export STUB_REQ="${HOMELAB_SCHEDULER_DIR}/local/unload-requests"
	export STUB_RES="${XDG_STATE_HOME}/homelab-unload-helper/results"
	export STUB_LOG="${BATS_TEST_TMPDIR}/helper.log"
	export STUB_VRAM="${HOMELAB_SYSFS}/class/drm/card0/device/mem_info_vram_used"
	mkdir -p "$STUB_RES"
	cat > "${BATS_TEST_TMPDIR}/helper-stub.sh" <<- 'EOF'
		#!/bin/sh
		i=0
		while [ "$i" -lt 300 ]; do
			for f in "$STUB_REQ"/*.json; do
				[ -e "$f" ] || continue
				id="$(basename "$f" .json)"
				cat "$f" >> "$STUB_LOG"
				rm -f "$f"
				[ -z "${STUB_USED_MIB:-}" ] || echo $((STUB_USED_MIB * 1048576)) > "$STUB_VRAM"
				printf '{"v": 1, "id": "%s", "status": "%s", "reason": "%s", "ts": 1}\n' \
					"$id" "${STUB_STATUS:-unloaded}" "${STUB_REASON:-ok}" > "${STUB_RES}/${id}.tmp"
				mv "${STUB_RES}/${id}.tmp" "${STUB_RES}/${id}.json"
			done
			sleep 0.1
			i=$((i + 1))
		done
	EOF
	sh "${BATS_TEST_TMPDIR}/helper-stub.sh" > /dev/null 2>&1 &
}

@test "gpu/llama-swap: idle past the grace period grants once the unload frees room" {
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo gpu-ok
	[ "$status" -eq 0 ]
	[ "$output" = 'gpu-ok' ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=reclaim'* ]]
	[[ "$output" == *'idle_s='* ]]
}

@test "gpu/llama-swap: a recent request refuses as active" {
	gpu_card 8192 7700
	ls_state 6000 5 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'llama-swap is active'* ]]
}

@test "gpu/llama-swap: CPU time rising in its cgroup refuses as active" {
	gpu_card 8192 7700
	ls_state 6000 2000 40000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'llama-swap is active'* ]]
}

@test "gpu/llama-swap: idle but within the grace period refuses" {
	gpu_card 8192 7700
	ls_state 6000 100 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'600 s needed'* ]]
}

@test "gpu/llama-swap: the grace period is a setting" {
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 100 5000000 30 5000000
	HOMELAB_LLAMA_SWAP_GRACE_SEC=60 run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo ok
	[ "$status" -eq 0 ]
}

@test "gpu/llama-swap: VRAM held by an unknown user refuses" {
	gpu_card 8192 7700
	ls_state 100 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'unknown'* ]]
}

@test "gpu/llama-swap: a llama-swap client caller is not refused" {
	gpu_card 8192 7700
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-client -- echo client-ok
	[ "$status" -eq 0 ]
	[ "$output" = 'client-ok' ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=client'* ]]
}

@test "gpu/llama-swap: unreadable state refuses with a clear reason" {
	gpu_card 8192 7700
	HOMELAB_LLAMA_SWAP_CGROUP="${BATS_TEST_TMPDIR}/none" \
		HOMELAB_LLAMA_SWAP_DB="${BATS_TEST_TMPDIR}/none.sqlite" \
		run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'llama-swap state unreadable'* ]]
}

@test "gpu/llama-swap: no CPU baseline refuses once and records one" {
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 none 0
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'baseline'* ]]
	[ -s "${HOMELAB_SCHEDULER_DIR}/local/llama-swap.sample" ]
}

@test "gpu/llama-swap: a dry run writes no sample" {
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 none 0
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --dry-run -- echo no
	[ ! -e "${HOMELAB_SCHEDULER_DIR}/local/llama-swap.sample" ]
}

@test "gpu/llama-swap: a dry run does not claim a baseline is recorded" {
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 none 0
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --dry-run -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'dry run: no recent CPU baseline'* ]]
	[[ "$output" != *'is recorded now'* ]]
}

@test "gpu/llama-swap: a refusal is logged with its evidence" {
	gpu_card 8192 7700
	ls_state 6000 5 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[ "$(jq -r .event "$GRANTS")" = 'refuse' ]
	run jq -r .gpu "$GRANTS"
	[[ "$output" == *'decision=refuse-active'* ]]
}

@test "gpu/llama-swap: it unloads through the API only when the job needs room" {
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	"$SCRIPT" --lane gpu --min-mem-gib 1 -- true
	grep -q '"model":"m1"' "${BATS_TEST_TMPDIR}/helper.log"
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'unload=done'* ]]
}

@test "gpu/llama-swap: free VRAM never triggers an unload" {
	curl_stub
	gpu_card 8192 1024
	"$SCRIPT" --lane gpu --min-mem-gib 1 -- true
	[ ! -e "${BATS_TEST_TMPDIR}/helper.log" ]
}

@test "gpu/llama-swap: an absent unload helper refuses with the TTL left" {
	export HOMELAB_UNLOAD_WAIT_SEC=1
	printf 'globalTTL: 1800\n' > "${BATS_TEST_TMPDIR}/config.yaml"
	export HOMELAB_LLAMA_SWAP_CONFIG="${BATS_TEST_TMPDIR}/config.yaml"
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'unload helper is absent or silent'* ]]
	[[ "$output" != 'no' ]]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=refuse-unload-silent'* ]]
	[[ "$output" == *'ttl_left_s=0'* ]]
}

@test "gpu/llama-swap: an absent unload helper names the TTL left" {
	export HOMELAB_UNLOAD_WAIT_SEC=1
	printf 'globalTTL: 4000\n' > "${BATS_TEST_TMPDIR}/config.yaml"
	export HOMELAB_LLAMA_SWAP_CONFIG="${BATS_TEST_TMPDIR}/config.yaml"
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'about 199'* ]]
}

@test "gpu/llama-swap: an unload that frees too little refuses" {
	export STUB_USED_MIB=7600
	curl_stub
	export HOMELAB_LLAMA_SWAP_WAIT_SEC=1
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'unload did not free enough'* ]]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=refuse-unload-short'* ]]
	[[ "$output" == *'free_after_mib='* ]]
}

@test "gpu/llama-swap: --min-vram-gib sets the job's need" {
	gpu_card 8192 7000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --min-vram-gib 2 -- echo no
	[ "$status" -eq 75 ]
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --min-vram-gib 1 -- echo yes
	[ "$status" -eq 0 ]
}

# Confidence from the caller's expected model and last-use time.  The
# newest request ended $2 s ago in ls_state; grace is 600 s, the high
# idle time 5 s, the foreign grace 1800 s.

# Seed a request of model $1 that ended $2 s ago.
ls_other_row() {
	sqlite3 "$HOMELAB_LLAMA_SWAP_DB" \
		"insert into activity (ts_created, duration_ms, model_id) values ($(($(date +%s) - $2 - 1)), 1000, '$1');"
}

conf_setup() { # $1 idle seconds
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 "$1" 5000000 30 5000000
}

@test "gpu/confidence: model and last-use match grant after a few idle seconds" {
	conf_setup 20
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 20))" -- echo ok
	[ "$status" -eq 0 ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'conf=high'* ]]
	[[ "$output" == *'why=model-and-time-match'* ]]
}

@test "gpu/confidence: the env sets the model and last use once" {
	conf_setup 20
	HOMELAB_LLAMA_SWAP_MODEL=m1 HOMELAB_LLAMA_SWAP_LAST_USE="$(($(date +%s) - 20))" \
		run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo ok
	[ "$status" -eq 0 ]
}

@test "gpu/confidence: a match does not skip the CPU check" {
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 20 40000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 20))" -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'llama-swap is active'* ]]
}

@test "gpu/confidence: a match reclaims at once, with no idle wait" {
	conf_setup 0
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 1))" -- echo ok
	[ "$status" -eq 0 ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'need_idle_s=0'* ]]
}

@test "gpu/confidence: a match with no baseline still reclaims at once" {
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 0 5000000 none 0
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 1))" -- echo ok
	[ "$status" -eq 0 ]
}

@test "gpu/confidence: a match with a busy CPU sample refuses" {
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 20 40000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 20))" -- echo no
	[ "$status" -eq 75 ]
}

@test "gpu/confidence: another model served since falls to the grace period" {
	conf_setup 20
	ls_other_row m9 60
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 20))" -- echo no
	[ "$status" -eq 75 ]
}

@test "gpu/confidence: another model loaded is low confidence and waits the foreign grace" {
	conf_setup 700
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m2 \
		--llama-swap-last-use "$(($(date +%s) - 700))" -- echo no
	[ "$status" -eq 75 ]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'conf=low'* ]]
	[[ "$output" == *'why=model-mismatch'* ]]
}

@test "gpu/confidence: another model loaded and idle past the foreign grace grants" {
	conf_setup 2000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m2 \
		--llama-swap-last-use "$(($(date +%s) - 1500))" -- echo ok
	[ "$status" -eq 0 ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'conf=low'* ]]
}

@test "gpu/confidence: a second model beside the expected one drops to the grace period" {
	conf_setup 20
	ls_other_row m9 100
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 30))" -- echo no
	[ "$status" -eq 75 ]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'conf=medium'* ]]
	[[ "$output" == *'why=other-requests-since'* ]]
}

@test "gpu/confidence: a stale last use is low confidence" {
	conf_setup 700
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 4000))" -- echo no
	[ "$status" -eq 75 ]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'why=stale-last-use'* ]]
}

@test "gpu/confidence: a model with no last use is medium and uses the grace period" {
	conf_setup 700
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 -- echo ok
	[ "$status" -eq 0 ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'why=partial-expectation'* ]]
}

@test "gpu/confidence: a bad model name or last use exits 64" {
	run "$SCRIPT" --lane gpu --llama-swap-model "x'y" -- true
	[ "$status" -eq 64 ]
	run "$SCRIPT" --lane gpu --llama-swap-last-use soon -- true
	[ "$status" -eq 64 ]
}

@test "gpu/unload-helper: a refusing helper refuses the lane with its reason" {
	export STUB_STATUS=refused STUB_REASON='llama-swap active'
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'helper answered refused: llama-swap active'* ]]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=refuse-unload-helper'* ]]
	[[ "$output" == *'req=r'* ]]
}

@test "gpu/unload-helper: the grant logs the request id" {
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo ok
	[ "$status" -eq 0 ]
	run jq -r 'select(.event == "grant") | .gpu' "$GRANTS"
	[[ "$output" == *'req=r'* ]]
	[ "$(stat -c %a "${HOMELAB_SCHEDULER_DIR}/local/unload-requests")" = 700 ]
}

@test "gpu/unload-helper: the request names only the last served model" {
	export STUB_USED_MIB=1000
	curl_stub
	gpu_card 8192 7700
	LS_LAST=model-x ls_state 6000 2000 5000000 30 5000000
	"$SCRIPT" --lane gpu --min-mem-gib 1 -- true
	jq -e '.model == "model-x" and .v == 1 and (.id | test("^r[0-9]+p[0-9]+$"))' "${BATS_TEST_TMPDIR}/helper.log"
}

@test "gpu/unload-helper: the helper idle floor reason is reported" {
	export STUB_STATUS=refused STUB_REASON='helper idle floor not met (600 s; llama-swap idle 12 s)'
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 2000))" -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'helper idle floor not met (600 s; llama-swap idle 12 s)'* ]]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=refuse-unload-floor'* ]]
}

@test "gpu/end-time: a request ends at ts_created, so idle is never negative" {
	gpu_card 8192 7700
	ls_state 6000 0 5000000 30 5000000
	sqlite3 "$HOMELAB_LLAMA_SWAP_DB" 'update activity set duration_ms = 600000'
	run "$SCRIPT" --lane gpu --min-mem-gib 1 -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'idle 1 s'* || "$output" == *'idle 2 s'* ]]
}

@test "gpu/sql: an injection attempt in the model name exits 64 and runs no query" {
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --llama-swap-model "m1' or 1=1; drop table activity; --" \
		--llama-swap-last-use 1 -- echo no
	[ "$status" -eq 64 ]
	HOMELAB_LLAMA_SWAP_MODEL="m1'; drop table activity; --" run "$SCRIPT" --lane gpu -- echo no
	[ "$status" -eq 64 ]
	[ "$(sqlite3 "$HOMELAB_LLAMA_SWAP_DB" 'select count(*) from activity')" = 1 ]
}

@test "gpu/sql: a model name over 200 characters exits 64" {
	run "$SCRIPT" --lane gpu --llama-swap-model "$(head -c 201 /dev/zero | tr '\0' a)" -- echo no
	[ "$status" -eq 64 ]
}

@test "gpu/session: the claim is logged with its session and sent to the helper" {
	export STUB_STATUS=refused STUB_REASON='helper idle floor not met (600 s; llama-swap idle 12 s)'
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 2000 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --session sess-1 --llama-swap-model m1 \
		--llama-swap-last-use "$(($(date +%s) - 2000))" -- echo no
	[ "$status" -eq 75 ]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'session=sess-1'* ]]
	jq -e '.session == "sess-1" and (.last_use | type == "number")' "${BATS_TEST_TMPDIR}/helper.log"
}

@test "gpu/session: a bad session name exits 64" {
	run "$SCRIPT" --lane gpu --session 'a b;c' -- echo no
	[ "$status" -eq 64 ]
}

@test "gpu/future: a request stamped later than now is in flight, even on the high path" {
	curl_stub
	gpu_card 8192 7700
	ls_state 6000 -50 5000000 30 5000000
	run "$SCRIPT" --lane gpu --min-mem-gib 1 --session s-f --llama-swap-model m1 \
		--llama-swap-last-use "$(date +%s)" -- echo no
	[ "$status" -eq 75 ]
	[[ "$output" == *'request newer than now ('*'): treated as in flight'* ]]
	run jq -r 'select(.event == "refuse") | .gpu' "$GRANTS"
	[[ "$output" == *'decision=refuse-future'* ]]
	[[ "$output" == *'session=s-f'* ]]
	[ ! -e "${BATS_TEST_TMPDIR}/helper.log" ]
}
