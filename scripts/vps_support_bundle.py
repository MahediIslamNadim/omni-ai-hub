#!/usr/bin/env python3
"""VPS CLI: One-Command Secret-Sanitized Diagnostic Support Bundle Exporter (v2.26.19).

Usage:
  python3 scripts/vps_support_bundle.py
  python3 scripts/vps_support_bundle.py --out /tmp/omni_diag.zip --probe-bridge
  python3 scripts/vps_support_bundle.py --hours 48 --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import Database  # noqa: E402
from app.support_bundle import export_support_bundle_zip  # noqa: E402


def _resolve_db_path(explicit: str | None) -> str:
    if explicit:
        return explicit
    return os.environ.get("OMNI_DB_PATH", str(ROOT_DIR / "data" / "omni_ai_hub.db"))


def _default_output_path() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    return ROOT_DIR / "data" / "diagnostics" / f"omni_support_bundle_{stamp}.zip"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a secret-sanitized diagnostic .zip bundle for Omni AI Hub."
    )
    parser.add_argument("--db", default=None, help="Path to SQLite database file.")
    parser.add_argument(
        "--out",
        default=None,
        help="Destination .zip file path (default: data/diagnostics/omni_support_bundle_<utc>.zip).",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=24,
        help="Telemetry lookback window in hours (default: 24).",
    )
    parser.add_argument(
        "--probe-bridge",
        action="store_true",
        help="Actively probe local WhatsApp QR Bridge HTTP /status endpoint.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary.",
    )
    args = parser.parse_args(argv)

    db_path = _resolve_db_path(args.db)
    out_path = Path(args.out) if args.out else _default_output_path()
    db = Database(db_path=Path(db_path))

    result = export_support_bundle_zip(
        db,
        out_path,
        probe_bridge=args.probe_bridge,
        window_hours=args.hours,
    )

    if args.as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(
            f"[Omni AI Hub Support Bundle] status={result['overall_health_status'].upper()} "
            f"score={result['overall_health_score']}/100"
        )
        print(f"Archive: {result['output_path']} ({result['size_bytes']} bytes)")
        print(
            f"Included: {', '.join(result['files'])} | "
            f"Redactions applied: {result['redactions_applied']}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
