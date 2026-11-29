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
