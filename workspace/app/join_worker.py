"""Joins videos into one. Runs on the processor, with ComfyUI's Python, which contains PyAV.

python -I join_worker.py OUTPUT.mp4   reads the job as JSON from its input:
{"clips": [{"path", "start", "end"}], "fade": seconds, "width", "height"}
Prints {"done": 0..1} while it works. Clips of another shape get black bars, never a distorted picture.
"""
import json
import sys
from fractions import Fraction

import av
import numpy as np

RATE = 48000


def facts(clip):
    """Frame rate, real length and sound of a clip, and the part of it that is wanted."""
    with av.open(clip["path"]) as f:
        v = f.streams.video[0]
        fps = v.average_rate or Fraction(16)
        length = float(v.duration * v.time_base) if v.duration else float(f.duration / av.time_base)
        start = min(max(0.0, float(clip.get("start") or 0)), max(0.0, length - 0.2))
        end = min(float(clip.get("end") or length), length)
        return {**clip, "fps": fps, "start": start, "end": max(end, start + 0.2), "sound": bool(f.streams.audio)}


def pictures(clip, fps, width, height):
    """The frames of the wanted part, at the common frame rate and size."""
    count, sent, last = round((clip["end"] - clip["start"]) * fps), 0, None
    with av.open(clip["path"]) as f:
        first = None
        for frame in f.decode(video=0):
            first = frame.time if first is None else first
            at = frame.time - first - clip["start"]
            scale = min(width / frame.width, height / frame.height)
            w, h = (max(2, round(frame.width * scale)), max(2, round(frame.height * scale)))
            # a frame is shown until the next one starts
            while last is not None and sent < count and sent / fps < at - 1e-6:
                yield last
                sent += 1
            if sent >= count:
                return
            small = frame.reformat(w, h, "rgb24").to_ndarray()
            last = np.zeros((height, width, 3), np.uint8)
            y, x = (height - h) // 2, (width - w) // 2
            last[y:y + h, x:x + w] = small
        while sent < count and last is not None:
            yield last
            sent += 1


def sound(clip, samples):
    out = np.zeros((2, samples), np.float32)
    if clip["sound"]:
        with av.open(clip["path"]) as f:
            change, parts = av.AudioResampler("fltp", "stereo", RATE), []
            for frame in f.decode(audio=0):
                parts += [p.to_ndarray() for p in change.resample(frame)]
            parts += [p.to_ndarray() for p in change.resample(None)]
        if parts:
            part = np.concatenate(parts, axis=1)[:, round(clip["start"] * RATE):][:, :samples]
            out[:, :part.shape[1]] = part
    return out


def main(target, job):
    clips = [facts(c) for c in job["clips"]]
    fps = max(c["fps"] for c in clips)
    width, height = job["width"] // 2 * 2, job["height"] // 2 * 2
    counts = [round((c["end"] - c["start"]) * fps) for c in clips]
    # a transition may take at most a third of the shorter neighbour, so that clips stay visible
    fades = [min(round(job["fade"] * fps), a // 3, b // 3) for a, b in zip(counts, counts[1:])]
    total, written = sum(counts) - sum(fades), 0
    with av.open(target, "w", options={"movflags": "faststart"}) as out:
        video = out.add_stream("libx264", rate=fps, options={"crf": "17", "preset": "medium"})
        video.width, video.height, video.pix_fmt = width, height, "yuv420p"
        loud = any(c["sound"] for c in clips)
        audio = out.add_stream("aac", rate=RATE) if loud else None
        if audio:
            audio.layout = "stereo"

        def write(picture):
            nonlocal written
            out.mux(video.encode(av.VideoFrame.from_ndarray(picture, "rgb24")))
            written += 1
            if written % 10 == 0:
                print(json.dumps({"done": round(written / total, 3)}), flush=True)

        held = []  # the end of the last clip, waiting to be mixed with the start of the next
        for n, clip in enumerate(clips):
            keep = fades[n] if n < len(fades) else 0
            mixing, held, tail = held, [], []
            for i, picture in enumerate(pictures(clip, fps, width, height)):
                if i < len(mixing):
                    part = (i + 1) / (len(mixing) + 1)
                    picture = (mixing[i] * (1 - part) + picture * part).round().astype(np.uint8)
                tail.append(picture)
                if len(tail) > keep:
                    write(tail.pop(0))
            held = tail
        for picture in held:
            write(picture)
        out.mux(video.encode())
        if audio:
            track, at = np.zeros((2, round(total / fps * RATE)), np.float32), 0
            for n, clip in enumerate(clips):
                piece = sound(clip, round(counts[n] / fps * RATE))
                for side, fade in ((0, fades[n - 1] if n else 0), (1, fades[n] if n < len(fades) else 0)):
                    size = round(fade / fps * RATE)
                    if size:
                        ramp = np.linspace(0, 1, size, dtype=np.float32)
                        if side:
                            piece[:, -size:] *= ramp[::-1]
                        else:
                            piece[:, :size] *= ramp
                begin = round(at / fps * RATE)
                room = min(piece.shape[1], track.shape[1] - begin)
                track[:, begin:begin + room] += piece[:, :room]
                at += counts[n] - (fades[n] if n < len(fades) else 0)
            for i in range(0, track.shape[1], 1024):
                frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(track[:, i:i + 1024].clip(-1, 1)), "fltp", "stereo")
                frame.sample_rate, frame.pts, frame.time_base = RATE, i, Fraction(1, RATE)
                out.mux(audio.encode(frame))
            out.mux(audio.encode())
    print(json.dumps({"done": 1, "seconds": round(float(written / fps), 2), "fps": float(fps)}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], json.loads(sys.stdin.buffer.read()))
