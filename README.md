# Offline Video Generation

An Apple Silicon field guide to **local**, short text-to-video tests. [Open the benchmark site](https://cjimenz.github.io/offline-video-generation/).

**Bench machine:** M4 Max with 64 GB unified memory. **App:** LTX Desktop 1.3.3, LTX 2.5 Fast. Model setup needs an internet connection; these renders and local text encoding ran on the Mac. These are single observations, not throughput or energy guarantees.

- [Vibe directing workflow](docs/workflow.md)
- [Run the experiment](docs/reproduce.md)
- [Exact prompts](docs/prompts.md)
- [Benchmark CSV](data/benchmarks.csv) · [JSON](data/benchmarks.json)
- [Inspect your own clip](scripts/verify-video.sh)
- [Preflight a cut or an entire folder and review caption, audio and picture timing](docs/video-qc.md)
- [MCP integration notes](docs/mcp.md)

The most comparable pair used the same 3-second rally prompt, negative prompt, seed, duration, frame rate and aspect ratio. The 360p preset took **204.4 s** vs **302.2 s** for 540p (**32.4% less elapsed time**). Runs were sequential, lower resolution second; cache, load, and internal preset behavior were not independently controlled. A user-reported successful 22:39 MiniMax H3 observation (5.17 s, 352×608, 24 fps, stereo, 21 GB swap) used a different shot and Mac load, so it is not a head-to-head comparison. No fresh H3 test or H3 assets are published here.

This repository contains documentation and inspection code, not videos, model weights, private logs, credentials or deployed services.
