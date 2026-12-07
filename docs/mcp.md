# Connecting a chat client to a local generator

## What was verified

- The desktop GUI submitted the actual LTX renders. A separate read-only MCP probe reached the Mac and returned engine status. No production MCP render submission or return of an MP4 through that same MCP path was verified.
- A native UI and paired LTX Remote client can share one queue, as documented in [LTX Desktop 1.3.3 Remote Explore](https://github.com/Lightricks/LTX-Desktop/blob/v1.3.3/docs/remote-lan.md). The test did not enable Remote pairing. The packaged app’s loopback backend has its own authentication; do not reuse internal app credentials.
- [ComfyUI’s native API](https://docs.comfy.org/development/comfyui-server/comms_routes) is a separate queue. Even a cross-engine dashboard cannot serialize manual submissions made in both native apps.

## Proposed next proof

```text
Chat → authenticated MCP job broker → authenticated Mac worker
          ↑                               ↓
          └── durable job status ← native generation queue
                                    ↓
                  authorized private video return
```

Use a durable request ID and preserve the native job ID. First verify permission and local-only processing, then submit one bounded test and confirm the same native job appears on Desktop. Reconnect, read the existing status without rerendering, fetch the authorized output, decode it, and return it to the original chat. Keep scheduler and engine time separate. Let the Mac worker initiate its connection rather than exposing the native API to the internet. For an authorized paired Remote session, signed asset URLs belong to the worker, not a public log. Treat interrupted submission as uncertain: reconcile the native queue before retrying. A worker-side busy check does not prevent users from starting concurrent native jobs.
