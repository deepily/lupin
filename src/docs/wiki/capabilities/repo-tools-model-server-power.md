---
capability: repo-tools-model-server-power
pin_algorithm: py3.13.xd4331a/ts5.9.3
pins: [
  cosa.repo.symindex.model_server_power.CloudRunService@2cccb2f036, cosa.repo.symindex.model_server_power.CloudRunService.read@bef01ec388, cosa.repo.symindex.model_server_power.CloudRunService.set_instances@e228f8cc90,
  cosa.repo.symindex.model_server_power.Power@39e6ee910e, cosa.repo.symindex.model_server_power.PowerError@21a40f1bcb, cosa.repo.symindex.model_server_power.ServerOff@14954b24a1,
  cosa.repo.symindex.model_server_power.Refused@600d8de996, cosa.repo.symindex.model_server_power.PoweredClient@4dae2b08a9, cosa.repo.symindex.model_server_power.from_config@9035af0b31,
  cosa.repo.symindex.model_server_power.wrap@3ad457c378, cosa.repo.symindex.model_server_power.read_setting@a7148b6528, cosa.repo.symindex.model_server_power.is_off@8c60b3c4a5,
  cosa.repo.symindex.model_server_power.serves@e278d514b9, cosa.repo.symindex.model_server_power.process_started@07ca79720a, cosa.repo.symindex.model_server_power.finish@7496975c04,
  cosa.repo.symindex.model_server_power.repair@9c0fad59b9, cosa.repo.symindex.model_server_power.restore@be9757e1a6, cosa.repo.symindex.model_server_power.watch@bc31e292e8,
  cosa.repo.symindex.model_server_power.main@d132772d1e,
]
---
# Model server power

Switches the Cloud Run model server on for a scheduled embed job, then puts it back. A server that was already on stays on. The index build and the duplicate check use it.

## Wiring a job
- The INI key `model server cloud run service` reads `region/service`; `read_setting` returns it. `from_config` returns `None` for blank and raises `PowerError` for a bad shape.
- `wrap( client )` gives a `PoweredClient`. It switches only when `upstream()` names that service's `run.app` host (`serves`). So a host with its own server is never touched.
- `PoweredClient.embed` switches on at the first text, and `switch_on` does it for a caller with none yet. `info` switches nothing and raises `ServerOff` when the server is off.
- `finish( client )` releases after the last embed. `repair( client )` fixes what a dead job left.

## The hold
- `CloudRunService.read` and `set_instances` use `gcloud run services`. A refused permission raises `Refused` and says Rick grants it. `is_off` is manual scaling with no instance.
- `Power.acquire` records that it found the server off, starts a watcher and waits up to 900 seconds for an answer.
- `Power.release` restores when the last holder leaves. `repair` restores when none is left. A setting somebody else changed is left alone and named.
- An unconfirmed switch-on is rechecked for 900 seconds, because it may still land.
- State lives under `~/.lupin/model-server-power`, locked and shared by every build. `process_started` stops a reused pid counting as a holder.
- `restore` runs a release or repair and returns the failure text, warning the server may still be billed.

## Watcher and command line
- `watch` waits for the build to end, then repairs, giving up after 10 failures.
- `python -m cosa.repo.symindex.model_server_power` repairs now; with `--watch PID STARTED` it watches. It exits 1 on failure or no service.
