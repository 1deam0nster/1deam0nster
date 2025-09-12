#!/usr/bin/env python3
import argparse
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Generator, Optional, List

try:
    import cv2  # type: ignore
    _HAS_CV2 = True
except Exception:
    _HAS_CV2 = False

from flask import Flask, Response, render_template_string


HTML_INDEX = """
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>OV5640 MJPEG Stream</title>
    <style>
      body { font-family: system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif; margin: 0; color: #222; background: #111; }
      header { padding: 12px 16px; background: #181818; border-bottom: 1px solid #222; color: #eaeaea; }
      main { display: grid; place-items: center; height: calc(100vh - 56px); }
      .frame { max-width: min(98vw, 1280px); max-height: calc(98vh - 80px); object-fit: contain; background: #000; border-radius: 8px; }
      .meta { position: fixed; bottom: 12px; left: 50%; transform: translateX(-50%); background: rgba(0,0,0,0.6); color: #ddd; padding: 6px 10px; border-radius: 999px; font-size: 12px; }
      a { color: #76b9ff; text-decoration: none; }
    </style>
  </head>
  <body>
    <header>
      <strong>OV5640 MJPEG Stream</strong>
    </header>
    <main>
      <img class="frame" src="/mjpeg" alt="OV5640 Stream" />
    </main>
    <div class="meta">Endpoint: <a href="/mjpeg">/mjpeg</a></div>
  </body>
  </html>
"""


class FrameHub:
    """Thread-safe hub for distributing the latest JPEG frame to many clients."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._latest_jpeg: Optional[bytes] = None
        self._frame_id: int = 0
        self._closed: bool = False

    def publish(self, jpeg_bytes: bytes) -> None:
        with self._lock:
            self._latest_jpeg = jpeg_bytes
            self._frame_id += 1
            self._cond.notify_all()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cond.notify_all()

    def subscribe(self) -> Generator[bytes, None, None]:
        last_seen = -1
        while True:
            with self._lock:
                while not self._closed and (self._latest_jpeg is None or self._frame_id == last_seen):
                    self._cond.wait(timeout=1.0)
                if self._closed:
                    break
                frame = self._latest_jpeg
                last_seen = self._frame_id
            if frame is not None:
                yield frame


def build_ffmpeg_cmd(
    device: str,
    width: int,
    height: int,
    fps: int,
    input_format: Optional[str],
) -> List[str]:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-f",
        "v4l2",
    ]
    if input_format:
        cmd += ["-input_format", input_format]
    cmd += [
        "-framerate",
        str(fps),
        "-video_size",
        f"{width}x{height}",
        "-i",
        device,
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-q:v",
        "4",
        "-",
    ]
    return cmd


class FFmpegCapture:
    """Capture JPEG frames from V4L2 using ffmpeg piping to stdout (image2pipe)."""

    def __init__(
        self,
        device: str,
        width: int,
        height: int,
        fps: int,
        input_format: Optional[str],
        hub: FrameHub,
    ) -> None:
        self._hub = hub
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._thread: Optional[threading.Thread] = None
        self._device = device
        self._width = width
        self._height = height
        self._fps = fps
        self._input_format = input_format
        self._stop_event = threading.Event()

    def start(self) -> None:
        if self._thread is not None:
            return
        cmd = build_ffmpeg_cmd(self._device, self._width, self._height, self._fps, self._input_format)
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._thread = threading.Thread(target=self._run, name="FFmpegCapture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.send_signal(signal.SIGTERM)
            except Exception:
                pass
        if self._thread:
            self._thread.join(timeout=2.0)
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.kill()
            except Exception:
                pass
        self._hub.close()

    def _run(self) -> None:
        assert self._proc is not None
        assert self._proc.stdout is not None
        buffer = bytearray()
        read_chunk = 4096
        soi = b"\xff\xd8"
        eoi = b"\xff\xd9"

        while not self._stop_event.is_set():
            chunk = self._proc.stdout.read(read_chunk)
            if not chunk:
                # Check if process ended
                if self._proc.poll() is not None:
                    break
                time.sleep(0.005)
                continue
            buffer.extend(chunk)

            # Extract complete JPEGs from buffer
            while True:
                start_idx = buffer.find(soi)
                if start_idx < 0:
                    # Keep buffer reasonable
                    if len(buffer) > 1_000_000:
                        del buffer[: len(buffer) - 2]
                    break
                end_idx = buffer.find(eoi, start_idx + 2)
                if end_idx < 0:
                    # Wait for more data
                    # Trim any leading noise before SOI
                    if start_idx > 0:
                        del buffer[:start_idx]
                    break
                frame = bytes(buffer[start_idx : end_idx + 2])
                # Remove consumed bytes
                del buffer[: end_idx + 2]
                self._hub.publish(frame)


class OpenCVCapture:
    """Capture frames via OpenCV VideoCapture and re-encode to JPEG in Python."""

    def __init__(self, device: str, width: int, height: int, fps: int, hub: FrameHub) -> None:
        self._hub = hub
        self._device = device
        self._width = width
        self._height = height
        self._fps = fps
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="OpenCVCapture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._hub.close()

    def _run(self) -> None:
        if not _HAS_CV2:
            print("OpenCV not available. Install opencv-python or use ffmpeg backend.", file=sys.stderr)
            return

        # Device index: try to parse /dev/videoN
        index = 0
        if self._device.startswith("/dev/video"):
            try:
                index = int(self._device.replace("/dev/video", ""))
            except Exception:
                index = 0

        cap = cv2.VideoCapture(index)
        try:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, float(self._width))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, float(self._height))
            cap.set(cv2.CAP_PROP_FPS, float(self._fps))
            quality = 80
            interval = 1.0 / max(self._fps, 1)
            while not self._stop_event.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.01)
                    continue
                ok2, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
                if not ok2:
                    continue
                self._hub.publish(buf.tobytes())
                # Pace according to FPS to avoid overloading CPU
                time.sleep(interval)
        finally:
            cap.release()


def create_app(hub: FrameHub) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def index() -> str:
        return render_template_string(HTML_INDEX)

    @app.get("/mjpeg")
    def mjpeg() -> Response:
        boundary = "frame"

        def generate() -> Generator[bytes, None, None]:
            for jpeg in hub.subscribe():
                yield (
                    b"--" + boundary.encode() + b"\r\n"
                    + b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                    + jpeg
                    + b"\r\n"
                )

        return Response(generate(), mimetype=f"multipart/x-mixed-replace; boundary={boundary}")

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="MJPEG streaming server for OV5640 on NanoPi (V4L2)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--device", default="/dev/video0", help="V4L2 device path")
    parser.add_argument("--width", type=int, default=1280, help="Frame width")
    parser.add_argument("--height", type=int, default=720, help="Frame height")
    parser.add_argument("--fps", type=int, default=15, help="Frame rate")
    parser.add_argument(
        "--backend",
        choices=["ffmpeg", "opencv"],
        default="ffmpeg",
        help="Capture backend",
    )
    parser.add_argument(
        "--input-format",
        default=None,
        choices=["mjpeg", "yuyv422", "rgb24", None],
        help="Preferred V4L2 input format (ffmpeg backend)",
    )
    parser.add_argument("--host", default="0.0.0.0", help="HTTP listen host")
    parser.add_argument("--port", type=int, default=8080, help="HTTP listen port")
    parser.add_argument("--workers", type=int, default=1, help="Flask threaded workers")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    hub = FrameHub()

    if args.backend == "opencv":
        if not _HAS_CV2:
            print("OpenCV backend requested but opencv-python not installed.", file=sys.stderr)
            return 2
        capture = OpenCVCapture(args.device, args.width, args.height, args.fps, hub)
    else:
        capture = FFmpegCapture(args.device, args.width, args.height, args.fps, args.input_format, hub)

    app = create_app(hub)

    def handle_sigterm(signum: int, frame: object) -> None:
        capture.stop()
        # Give Flask a moment to unwind
        threading.Timer(0.2, lambda: os._exit(0)).start()  # noqa: SLF001

    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigterm)

    capture.start()

    try:
        # Use Flask's built-in server in threaded mode; for production you can use gunicorn.
        app.run(host=args.host, port=args.port, threaded=True, use_reloader=False)
    finally:
        capture.stop()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

