#!/usr/bin/env python3
"""Run the PlayMaker 2.0 brain.

Examples:
  # Mock backend (no model; proves loop + phone executor):
  python3 run_brain.py --backend mock

  # Real model via Ollama on this machine / M3 (open models only):
  ollama pull qwen3:4b        # or the Nemotron 3 Nano 4B build
  python3 run_brain.py --backend openai \
      --model-url http://localhost:11434/v1 --model qwen3:4b

Phone connects to ws://<this-machine-LAN-IP>:8765/session
(set the same URL in the app's Brain URL field).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from playmaker_brain.backends import MockBackend, OpenAICompatBackend
from playmaker_brain.server import serve


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--backend", choices=["mock", "openai"], default="mock")
    ap.add_argument("--model-url", default=None,
                    help="OpenAI-compatible base URL "
                         "(default env PLAYMAKER_MODEL_URL or "
                         "http://localhost:11434/v1)")
    ap.add_argument("--model", default=None,
                    help="model name (default env PLAYMAKER_MODEL or qwen3:4b)")
    ap.add_argument("--trace-dir", default="traces")
    ap.add_argument("--max-steps", type=int, default=25)
    args = ap.parse_args()

    if args.backend == "mock":
        factory = MockBackend
        print("[brain] backend: mock (deterministic, no model)")
    else:
        backend = OpenAICompatBackend(args.model_url, args.model)
        factory = lambda: backend  # noqa: E731 - shared, stateless enough
        print(f"[brain] backend: {backend.model} @ {backend.base_url}")

    server = serve(args.host, args.port, factory,
                   trace_dir=args.trace_dir, max_steps=args.max_steps)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[brain] stopped")


if __name__ == "__main__":
    main()
