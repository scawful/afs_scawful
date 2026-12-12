# Scawfulbot primary on Medical-Mechanica

## Serving path

The NEXUS gateway at loopback port 4100 resolves `scawfulbot-qwen35` using the [routing manifest](../config/routing_manifest.toml). Its `lmstudio_win` provider uses the existing reverse tunnel from NEXUS port 4124 to MM loopback 1234. On this host the compatibility API runs a separate llama.cpp worker. LM Studio provides the indexed file identity through AFS Hostd and continues to serve private Relay on 18767 behind the private gateway on 18766.

| Component | Current setting |
|---|---|
| Approved model | `qwen35-rtc-patch-4k`, Q8_0, SHA-256 `a92f2f5d9c360dd20102adcc7e2841aa7e1d76f13ead514bbdd76c3450f8919c` |
| Installed weights | `D:\models\gguf\lmstudio\scawfulbot\qwen35-rtc-patch-4k\qwen35-rtc-patch-4k-q8_0.gguf`. LM Studio sees the same file through the user's model junction. |
| Process | `AFS-Scawfulbot-Primary` runs `C:\Python312\python.exe -I -B D:\AFS\scawfulbot-primary\scawfulbot_primary.py` under the existing tunnel owner, limited S4U task, delayed boot, three restart attempts. |
| Worker | `D:\Tools\llama.cpp-qwen4-b12973\llama-server.exe`, port 18769 on loopback with a per-launch key. The model loads on demand with one 12,288-token slot. Reasoning is disabled for short visible replies. An idle worker expires after 120 seconds. |
| Backup | EVA-02 serves the same model and measured hash through its gaming guard. The gateway may retry this provider on a failed primary request. |

Only text chat and the two required metadata endpoints are supported. The MM service refuses a different model, a changed weights file, requests with a browser Origin and unsupported methods or paths. It never forwards arbitrary calls to LM Studio. The 400 W cap is checked before generation. A cold start needs at least 11 GiB free on the GPU. The primary declines when the card reaches 80 C, has insufficient free memory or is busy. The gateway should select the fallback on an upstream failure. A model listed as available may still be unloaded.

## Deployment and verification

1. Confirm the correct GGUF and matching full SHA-256 on disk and in the authenticated Hostd inventory. For a single offered model the gateway sends the authenticated query `/v1/lmstudio/models?include_sha256=true&model_key=qwen35-rtc-patch-4k`. Hostd restricts the indexed rows before opening files. A missing or ambiguous key returns no identities. A cold full-catalog scan can take several minutes. Preserve the approved file and full identity checks. Keep the older RTC startup and keep-warm tasks disabled. Leave `Halext-LMStudio-Server` on 18767 and `Halext-Tunnel-LMStudio` pointed at 1234.
2. Test the module from this repository with `.venv/bin/python -m pytest -q tests/test_scawfulbot_primary.py`. Copy [the upstream](../scripts/windows/scawfulbot_primary.py) and [registration script](../scripts/windows/register_scawfulbot_primary.ps1) into `D:\AFS\scawfulbot-primary`. Compare their hashes with the local source. On a new install, run the PowerShell registration script once. It refuses an existing task or listener.
3. Through NEXUS, verify `GET http://127.0.0.1:4124/v1/models` returns the one approved ID. Verify `GET /api/v0/models/qwen35-rtc-patch-4k` returns the expected hash and state. A request for `/api/v1/models` must fail. Check Relay's own `/health` separately on the established Mac localhost tunnel at 18766.
4. Run the NEXUS check from the Mac workspace. It passes the check program over SSH. The credential is resolved on NEXUS. Omit `--chat` for metadata only. Use a current matching release and interpreter. For a confirmed primary outage replace `lmstudio_win` with `lmstudio_eva02`. An echo alone cannot distinguish the two hosts. Require the model identity, echoed challenge, gateway process connection and matching service receipt.

```sh
cd ~/src
ssh -o BatchMode=yes halext-nj 'cd /home/halext/releases/afs_scawful-45600c4-clean && HALEXT_GATEWAY_ENV_FILE=/home/halext/.config/afs/secrets.env HALEXT_ROUTING_MANIFEST_PATH=$PWD/config/routing_manifest.toml HALEXT_CHAT_REGISTRY_PATH=$PWD/config/chat_registry.toml /home/halext/releases/afs_scawful-45600c4/.venv/bin/python -B - --expect lmstudio_win --chat' < scripts/nerv-scawfulbot-check.py
```

5. Check `D:\AFS\scawfulbot-primary\primary.log` for completion and idle release. It records counts and timing without conversation text. Verify the existing NEXUS timer's latest result in `~/.local/state/scawfulbot-health/checks.log`.

## Maintenance and rollback

For exclusive training, wait for idle release and stop the dedicated task. Keep the Windows Hostd identity service, reverse tunnel, EVA-02 guard and private Relay service under their own owners. Confirm no active clients and check VRAM before training. For a temporary outage, restart only this task after the window. To roll back the new upstream permanently, stop and unregister only `AFS-Scawfulbot-Primary` after the worker exits, retain the files and earlier training artifact, and verify that EVA-02 is eligible. This restores the previous fallback-only route. Never redirect the public tunnel to the private Relay port.

## Gateway identity and recovery

Use the same module and configuration as the running service. As of December 11 the user unit on NEXUS runs Python from `/home/halext/releases/afs_scawful-45600c4/.venv`. It imports the installed `lib/python3.12/site-packages/afs_scawful/halext_cloud_gateway.py`. The working directory `/home/halext/releases/afs_scawful-45600c4-clean` supplies the manifest and registry. A source-only edit there leaves the installed module unchanged. Verify the installed module and release source agree after deployment. Use the installed interpreter with the same manifest and registry to test it. A newer release should ship the change in its package.

For an identity regression first compare both deployed modules and the Hostd source with the repair commit. Save any subsequent work and check for active requests before replacing anything. Restore only the affected files and verify their digests. On NEXUS the originals are `~/.local/state/scawfulbot-health/gateway.installed.original.20261211.py` and `gateway.original.20261211.py` respectively. Both originally had SHA-256 `2882fce181ccdf4e90d68f232706bf3206301aaac1eb49af9e680c12c70842a9`. Restart only `systemctl --user restart halext-cloud-gateway.service`. MM's `D:\AFS\scawfulbot-primary\hostd.original.20261211.py` is the original `D:\src\lab\afs-scawful\src\afs_scawful\windows\hostd.py`, SHA-256 `ea4399377327876aba42a30cefb5e1643be5bcf6fe431438fefce5b454d36c60`. Cycle only the `AFS Hostd` task after restoring that file. Reverting either component can reintroduce slow full-catalog hashing. Recheck the gateway, the served hash, a synthetic reply and the private catalog.
