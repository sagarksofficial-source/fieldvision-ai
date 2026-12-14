"""Make a short sample video for testing without a camera.

It slides a window over a still photo (the bus photo that ships inside the Ultralytics package), so people and a bus
move through the picture. It is a SIMULATED feed, not a real camera recording.

    python scripts/make_sample_video.py --out storage/sample.mp4
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2


def find_image(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    import ultralytics

    return Path(ultralytics.__file__).parent / "assets" / "bus.jpg"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="storage/sample.mp4")
    p.add_argument("--image", default=None, help="any photo with people or vehicles")
    p.add_argument("--frames", type=int, default=60)
    p.add_argument("--fps", type=int, default=15)
    args = p.parse_args()

    img = cv2.imread(str(find_image(args.image)))
    if img is None:
        raise SystemExit("Could not read the image. Pass --image path/to/photo.jpg")
    width, height = 640, 480
    scale = width / img.shape[1]
    img = cv2.resize(img, (width, max(height + 1, int(img.shape[0] * scale))))
    travel = img.shape[0] - height

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(out), cv2.VideoWriter.fourcc(*"mp4v"), args.fps, (width, height))
    for i in range(args.frames):
        top = int(travel * i / max(1, args.frames - 1))
        writer.write(img[top : top + height, 0:width])
    writer.release()
    print(f"Wrote {out} ({args.frames} frames, {args.fps} fps, {width}x{height})")


if __name__ == "__main__":
    main()
