"""Stand-ins for `lupin-vm.sh run`, shared by the VM access and ticket copier tests."""
import types

from lupin_mcp import vm_access


def runner_answering( returncode=0, stdout="", stderr="", raises=None ):
    """Ensures: a subprocess.run stand-in that records its argv and answers as given."""
    seen = []
    def run( argv, **kwargs ):
        """Ensures: records argv and answers, or raises."""
        seen.append( argv )
        if raises: raise raises
        return types.SimpleNamespace( returncode=returncode, stdout=stdout, stderr=stderr )
    run.seen = seen
    return run


def marked( value ):
    """Ensures: the stdout of `lupin-vm.sh run` printing the key line after the mark."""
    return f"[lupin-vm] + gcloud compute ssh lupin-vm --command ...\n{vm_access.KEY_MARK}{value}\n"
