# The harness-run verb of lupin-vm.sh, which sources this file. It is not run on its own.
# It uses lupin-vm.sh's log, die, remote_script and VM_ names.

# Where the clone, the run folders and the files harness-run names are on the VM.
VM_EXPERIMENT_DIR="${LUPIN_VM_EXPERIMENT_DIR:-/mnt/lupin-data/reuse-experiment}"

case "$SUBCMD" in
    harness-run)
        # Start one run of the harness on the VM, as a detached user unit, so a dropped SSH session stops
        # nothing. The roots, the hold folder, the workflow stamp and the sheet config are added here, after the
        # caller's arguments, so the driver takes these values and a run cannot be started without them.
        #   harness-run <run-id> --arm <arm> --model-id <id> --frozen-sha <sha> (--pilot | --cap-working-days N) --start-reds <file>
        HR_ID="${1:-}"
        [[ "$HR_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ ]] || die "harness-run needs a run id of 1 to 64 letters, digits, '.', '_' or '-' first, got '$HR_ID'"
        shift
        HR_CLONE="$VM_EXPERIMENT_DIR/lupin"
        HR_ARGS=""
        [ "$#" -gt 0 ] && HR_ARGS="$( printf '%q ' "$@" )"
        remote_script "harness-run $HR_ID" "export XDG_RUNTIME_DIR=/run/user/\$(id -u)
systemd-run --user --collect --unit=reuse-run-$HR_ID --property=EnvironmentFile=$VM_EXPERIMENT_DIR/variables.env --working-directory=$HR_CLONE --setenv=LUPIN_ROOT=$HR_CLONE --setenv=PYTHONPATH=$HR_CLONE/src $HR_CLONE/.venv/bin/python -m lupin_mcp.reuse_harness $HR_ARGS--run-id $HR_ID --repo-root $HR_CLONE --data-root $VM_EXPERIMENT_DIR/runs --hold-dir $VM_HOLD_DIR --workflow-stamp $VM_PIP_ROOT.source-ref --sheet-config $VM_EXPERIMENT_DIR/sheet-config.json"
        ;;

esac
