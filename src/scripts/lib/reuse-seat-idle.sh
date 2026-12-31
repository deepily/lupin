# Sourced by reuse-seat-lockout.sh and reuse-seat-install.sh, which change what a running build reads and runs.
# The caller defines die. Every harness program, the failing-test list included, is started with "-m lupin_mcp.reuse_harness".
HARNESS_PROGRAMS='-m lupin_mcp\.reuse_harness'

refuse_while_running() {    # <seat account>
    local found
    found=0; pgrep -u "$1" >/dev/null || found=$?
    [ "$found" != 0 ] || die "a process of $1 is alive: wait for the build to end"
    [ "$found" = 1 ] || die "could not list the processes of $1, so nothing is changed"
    found=0; pgrep -f -- "$HARNESS_PROGRAMS" >/dev/null || found=$?
    [ "$found" != 0 ] || die "a harness program is running: wait for it to end"
    [ "$found" = 1 ] || die "could not look for a harness program, so nothing is changed"
}
