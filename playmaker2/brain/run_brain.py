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

Pairing (M4): the app generates a pairing token (Security section);
pass it here so only your phone can drive this brain:
  python3 run_brain.py --backend mock --token <token-from-app>
Without --token the brain accepts any LAN client (dev only, warned).
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from playmaker_brain.backends import MockBackend, OpenAICompatBackend
from playmaker_brain.vision import (MockVisionBackend,
                                    OpenAICompatVisionBackend)
from playmaker_brain.agent import purge_traces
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
    ap.add_argument("--token", default=None,
                    help="pairing token shown in the app (default env "
                         "PLAYMAKER_BRAIN_TOKEN; unset = unauthenticated "
                         "LAN dev mode)")
    ap.add_argument("--trace-max-files", type=int, default=50,
                    help="trace retention: keep at most N trace files "
                         "(0 = no count cap)")
    ap.add_argument("--trace-max-days", type=float, default=14,
                    help="trace retention: delete traces older than N "
                         "days (0 = no age cap)")
    ap.add_argument("--purge-traces", action="store_true",
                    help="apply trace retention now and exit")
    ap.add_argument("--max-session-minutes", type=float, default=0,
                    help="brain-side session cap in minutes "
                         "(0 = phone grant only)")
    ap.add_argument("--max-steps", type=int, default=25)
    ap.add_argument("--vision-backend", choices=["mock", "openai", "none"],
                    default=None,
                    help="Tier-2 vision fallback for thin trees "
                         "(default: mock with --backend mock, openai "
                         "with --backend openai)")
    ap.add_argument("--vision-url", default=None,
                    help="OpenAI-compatible vision base URL (default env "
                         "PLAYMAKER_VISION_URL or the model URL)")
    ap.add_argument("--vision-model", default=None,
                    help="vision model name, e.g. gui-owl-1.5-4b-instruct "
                         "or mimo-vl-7b-rl-2508 (default env "
                         "PLAYMAKER_VISION_MODEL)")
    args = ap.parse_args()

    if args.purge_traces:
        removed = purge_traces(args.trace_dir,
                               max_files=args.trace_max_files,
                               max_days=args.trace_max_days)
        print(f"[brain] purged {removed} trace file(s) from "
              f"{args.trace_dir}")
        return

    token = args.token or os.environ.get("PLAYMAKER_BRAIN_TOKEN", "")
    if token:
        print("[brain] pairing token required (X-PlayMaker-Token)")
    else:
        print("[brain] WARNING: no pairing token — any device on this "
              "LAN can connect. Pass --token <token-from-app> "
              "(M4 pairing) for real use.")

    if args.backend == "mock":
        factory = MockBackend
        print("[brain] backend: mock (deterministic, no model)")
    else:
        backend = OpenAICompatBackend(args.model_url, args.model)
        factory = lambda: backend  # noqa: E731 - shared, stateless enough
        print(f"[brain] backend: {backend.model} @ {backend.base_url}")

    vision_kind = args.vision_backend or (
        "mock" if args.backend == "mock" else "openai")
    if vision_kind == "mock":
        vision_factory = MockVisionBackend
        print("[brain] vision: mock (deterministic grounding double)")
    elif vision_kind == "openai":
        vision = OpenAICompatVisionBackend(args.vision_url,
                                           args.vision_model)
        vision_factory = lambda: vision  # noqa: E731
        print(f"[brain] vision: {vision.model} @ {vision.base_url}")
    else:
        vision_factory = None
        print("[brain] vision: disabled (tree-only)")

    server = serve(args.host, args.port, factory,
                   trace_dir=args.trace_dir, max_steps=args.max_steps,
                   vision_factory=vision_factory, token=token,
                   trace_max_files=args.trace_max_files,
                   trace_max_days=args.trace_max_days,
                   max_session_s=args.max_session_minutes * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[brain] stopped")


if __name__ == "__main__":
    main()
