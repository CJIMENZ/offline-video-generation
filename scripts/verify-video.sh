#!/bin/sh
# Probe duration, codecs, and frame metadata, then decode all video and any audio.
set -eu
if [ "$#" -ne 1 ] || [ ! -f "$1" ]; then
  printf 'Usage: %s /path/to/clip.mp4\n' "$0" >&2
  exit 2
fi
case "$1" in /*) clip=$1 ;; *) clip="./$1" ;; esac
command -v ffprobe >/dev/null
command -v ffmpeg >/dev/null
ffprobe -v error -show_entries 'format=duration,size:stream=codec_name,codec_type,width,height,channels,r_frame_rate,nb_frames' -of json "$clip"
ffmpeg -nostdin -v error -xerror -i "$clip" -map 0:v:0 -map '0:a?' -f null -
printf 'Decoded video and any present audio without errors. Inspect content and synchronization separately.\n'
