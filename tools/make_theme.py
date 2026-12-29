"""
Makes the "Super Earth" theme out of the dark Azure theme: darker greys, and
yellow in place of blue. Run it from the repository after changing the colors.

    python tools/make_theme.py
"""
import glob
import os
import re

import numpy as np
from PIL import Image

THEMES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "theme")
NAME = "super_earth"
OLD_BACKGROUND, OLD_ACCENT = (0x33, 0x33, 0x33), (0x00, 0x7F, 0xFF)
BACKGROUND, ACCENT, ON_ACCENT = (0x17, 0x1A, 0x1F), (0xF5, 0xD0, 0x20), (0x17, 0x1A, 0x1F)
BUTTON, TEXT = (0x3A, 0x40, 0x4A), (0xE8, 0xEA, 0xED)


def grey_to_theme(values: np.ndarray) -> np.ndarray:
    """black - old background - buttons - white becomes black - new background - new buttons - text color"""
    result = np.empty(values.shape + (3,))
    for channel in range(3):
        result[..., channel] = np.interp(values, [0, OLD_BACKGROUND[0], 0x73, 255], [0, BACKGROUND[channel], BUTTON[channel], TEXT[channel]])
    return result


def convert_image(source: str, destination: str):
    image = np.asarray(Image.open(source).convert("RGBA")).astype(float)
    rgb = image[..., :3]
    # A pixel is a mix of a grey and the accent color, whose red part is 0 and blue part 255
    accent = ((rgb.max(axis=-1) - rgb.min(axis=-1)) / 255)[..., None]
    grey = np.clip(rgb[..., 0] / np.maximum(1 - accent[..., 0], 1e-3), 0, 255)
    name = os.path.basename(source)
    has_symbol = name.startswith(("check-accent", "check-hover", "check-tri", "radio-accent", "radio-hover", "radio-tri", "on-accent"))
    other = np.where((grey[..., None] > 200) & has_symbol & (accent.max() > 0.5), np.array(ON_ACCENT, float), grey_to_theme(grey))
    image[..., :3] = accent*np.array(ACCENT) + (1 - accent)*other
    Image.fromarray(np.clip(image, 0, 255).round().astype(np.uint8), "RGBA").save(destination)


def to_hex(color) -> str:
    return "#%02x%02x%02x" % color


def main():
    folder = os.path.join(THEMES, NAME)
    os.makedirs(folder, exist_ok=True)
    for source in glob.glob(os.path.join(THEMES, "dark", "*.png")):
        convert_image(source, os.path.join(folder, os.path.basename(source)))

    with open(os.path.join(THEMES, "dark.tcl"), encoding="utf-8") as f:
        script = f.read()
    script = script.replace("azure-dark", "azure-super-earth").replace("[info script]] dark]", f"[info script]] {NAME}]")
    colors = {"fg": TEXT, "bg": BACKGROUND, "disabledfg": (0x7A, 0x80, 0x88), "disabledbg": (0x2A, 0x2E, 0x35), "selectfg": ON_ACCENT, "selectbg": ACCENT}
    for name, color in colors.items():
        script = re.sub(rf'(-{name}\s+)"#\w+"', rf'\g<1>"{to_hex(color)}"', script)
    script = script.replace("ttk::style configure Accent.TButton ", f"ttk::style configure Accent.TButton -foreground \"{to_hex(ON_ACCENT)}\" ")
    script = script.replace("# The Azure theme is", "# Generated from dark.tcl by tools/make_theme.py\n# The Azure theme is", 1)
    with open(os.path.join(THEMES, f"{NAME}.tcl"), "w", encoding="utf-8", newline="\n") as f:
        f.write(script)


if __name__ == "__main__":
    main()
