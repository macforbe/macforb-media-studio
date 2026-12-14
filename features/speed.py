"""Encoding speed (1.29.0): how hard the NVIDIA encoder works on each frame.

NVENC has presets p1 (fastest) to p7 (slowest). macenc always used p5 with quarter-resolution multipass:
on these cards it made the same size files as p7 in half the time (benchmarked). This choice lets you trade:
  fast      p3, quarter-res multipass   finishes the backlog sooner; files come out somewhat bigger at the same CQ
  balanced  p5, quarter-res multipass   the default
  slowest   p7, full-res multipass      about half the speed of balanced; a little extra fine detail, same size
encode.sh asks `macenc_core.py encoder-preset` once per file, so a change applies from each GPU's next file
(for a GPU already encoding: after it restarts, since a running encode.sh keeps its old code).
"""
from macenc_features import Feature

PRESETS = {                      # speed -> (NVENC preset, multipass)
    "fast": ("p3", "qres"),
    "balanced": ("p5", "qres"),
    "slowest": ("p7", "fullres"),
}


def encoder_preset(cfg):
    """'p5 qres' and friends, for encode.sh."""
    preset, multipass = PRESETS.get(cfg["encode_speed"].get("speed"), PRESETS["balanced"])
    return f"{preset} {multipass}"


FEATURE = Feature(
    name="speed", title="Encoding speed",
    description=("How much time the graphics card spends on each frame. Balanced is what macenc has always used: on "
                 "RTX cards the slowest setting made the same size files at half the speed. Faster finishes the backlog "
                 "sooner but the files come out somewhat bigger; Slowest adds a little fine detail. Applies from each "
                 "GPU's next file (a GPU that's already encoding picks it up after it restarts)."),
    settings="encode_speed", defaults={"speed": "balanced"},
    fields=[{"key": "speed", "type": "select", "label": "Speed",
             "options": [["fast", "Faster (bigger files)"], ["balanced", "Balanced (recommended)"], ["slowest", "Slowest (a little more detail)"]]}],
    settings_page="encoding",
)
