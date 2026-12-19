"""Keep historical `python -m tools.rail_*` and `tools.v2_*` commands importable."""
from pathlib import Path

# Single-file research commands moved here. Modules in the root take precedence.
__path__.append(str(Path(__file__).parent / 'research' / 'archive'))
