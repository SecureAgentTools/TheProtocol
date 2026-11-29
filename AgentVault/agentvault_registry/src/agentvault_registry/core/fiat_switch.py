"""The fiat on-ramp's master switch, read per call (V0669 T7): ONE helper for the router that refuses with 503 where it is off, the MCP listing that does not list the
fiat tools there, and the registry-config view. FIAT_ONRAMP_ENABLED, default false."""
import os


def fiat_onramp_enabled() -> bool:
    return os.getenv("FIAT_ONRAMP_ENABLED", "false").strip().lower() == "true"
