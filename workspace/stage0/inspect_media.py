"""Decode a picture or video completely and print facts about it as JSON.

Runs with ComfyUI's own Python, which has PyAV and numpy: python inspect_media.py FILE
"""
import json
import sys

import av
import numpy as np


def main(path):
    count, contrast, motion, last, size, rate = 0, 0.0, 0.0, None, (0, 0), None
    with av.open(path) as f:
        stream = f.streams.video[0]
        rate = float(stream.average_rate or 0)
        for frame in f.decode(stream):
            grey = frame.to_ndarray(format="gray").astype(np.float32)
            size = (frame.width, frame.height)
            contrast = max(contrast, float(grey.std()))
            if last is not None:
                motion += float(np.abs(grey - last).mean())
            last, count = grey, count + 1
    return {"width": size[0], "height": size[1], "frames": count, "fps": round(rate, 2),
            "seconds": round(count / rate, 2) if rate else 0, "contrast": round(contrast, 1),
            "motion": round(motion / max(count - 1, 1), 2)}


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1])))
    except Exception as e:  # the caller needs the reason, whatever it is
        print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
