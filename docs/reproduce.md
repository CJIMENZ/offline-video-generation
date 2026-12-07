# Reproduce the benchmark

1. Start with the official [LTX Desktop v1.3.3 release](https://github.com/Lightricks/LTX-Desktop/releases/tag/v1.3.3) or choose the [official project](https://github.com/Lightricks/LTX-Desktop) to see currently supported platforms. On a compatible Apple Silicon Mac download the macOS Apple Silicon build, install it normally, launch it, and finish its model setup. Do not disable Gatekeeper as a setup step. Allow for substantial model storage and working space.
2. Choose **Text to Video** and **LTX 2.5 Fast**. Confirm local generation and local text encoding rather than adding an API key. In Settings → General, turn **Auto-enhance on local generation** off for verbatim tests. We restored the original preference afterward. See the [pinned tools guide](https://github.com/Lightricks/LTX-Desktop/blob/v1.3.3/docs/tools-and-options.md) and [pinned model guide](https://github.com/Lightricks/LTX-Desktop/blob/v1.3.3/docs/models-and-loras.md).
3. Paste the exact positive and negative prompts from [prompts.md](prompts.md). For the rally match, choose landscape (16:9), 3 s, 24 fps and lock seed 1946757267. Run 540p and 360p one at a time. The benchmark ran 540p first. For stronger comparisons, alternate order and repeat under similar memory load.
4. Watch the native queue. Record queue wait separately from time in the local render lane. These results use local lane occupancy from start to exit. Record app version, model, chosen preset, actual output dimensions, frames and duration. Output size can differ from the preset label and the internal inference canvas.
5. Use Reveal in Finder on the completed job. With FFmpeg installed, run the helper to probe and fully decode both media streams:

```sh
sh scripts/verify-video.sh /path/to/your-clip.mp4
```

6. Inspect early, middle and late frames, plus the transition that matters. For dance, leave shoes and hands inside a locked frame if footwork is the priority. For dialogue, listen for exact words and compare each mouth against its own speech onset and offset. A valid stereo stream and separated audio bursts do not prove intelligibility or lip-sync. A fixed audio conditioning track in local Audio to Video is a useful follow-up that separates speech quality from mouth animation.

## Engine comparison

MiniMax H3’s [open-weight license](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) excludes U.S. use under the community grant. Check rights for your location and the exact model before running or redistributing it. The successful earlier H3 test (22:39, 5.17 s, 352×608 at 24 fps with stereo and 21 GB swap, per operator) used a different prompt and concurrent load, and is not a speed ratio or a fresh benchmark. A one-second smoke took 150 seconds including queue wait, not a matched comparison or MCP submission. A permitted hosted endpoint would measure a cloud turnaround, not local Apple Silicon speed. Match prompts and practical output settings; record service queue and render time separately where available.
