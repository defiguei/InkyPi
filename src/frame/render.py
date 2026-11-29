"""Photo rendering for the frame: fill (crop) or whole photo on a blurred / plain background."""

from PIL import Image, ImageFilter, ImageOps

BACKGROUND_COLORS = {"white": (255, 255, 255), "black": (0, 0, 0)}


def open_photo(path, size):
    img = Image.open(path)
    img.draft("RGB", (size[0] * 2, size[1] * 2))
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def fit_photo(img, size, fit="cover", background="blur"):
    if fit == "cover":
        return ImageOps.fit(img, size, Image.LANCZOS, centering=(0.5, 0.45))
    inner = img.copy()
    inner.thumbnail(size, Image.LANCZOS)
    if background == "blur":
        small = ImageOps.fit(img, (max(1, size[0] // 8), max(1, size[1] // 8)), Image.BILINEAR)
        canvas = small.filter(ImageFilter.GaussianBlur(3)).resize(size, Image.BILINEAR)
    else:
        canvas = Image.new("RGB", size, BACKGROUND_COLORS.get(background, (255, 255, 255)))
    canvas.paste(inner, ((size[0] - inner.width) // 2, (size[1] - inner.height) // 2))
    return canvas


def render_photo(path, size, fit="cover", background="blur"):
    with open_photo(path, size) as img:
        return fit_photo(img, size, fit, background)
