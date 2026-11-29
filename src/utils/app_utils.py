import logging
import os
from pathlib import Path

from PIL import ImageFont

logger = logging.getLogger(__name__)

FONT_FILES = {"normal": "Jost.ttf", "bold": "Jost-SemiBold.ttf"}


def resolve_path(file_path):
    src_dir = os.getenv("SRC_DIR")
    if src_dir is None:
        src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return str(Path(src_dir) / file_path)


def get_font(font_name="Jost", font_size=50, font_weight="normal"):
    """Jost at `font_size` (normal or bold); the only font the frame uses."""
    file = FONT_FILES.get(font_weight, FONT_FILES["normal"])
    return ImageFont.truetype(resolve_path(os.path.join("static", "fonts", file)), int(font_size))
