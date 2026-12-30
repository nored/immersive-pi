"""Still pictures for the room: projector number and scan light, without font files."""
import numpy as np

# Seven segments: top, upper left, upper right, middle, lower left, lower right, bottom
SEGMENTS = {'0': '1110111', '1': '0010010', '2': '1011101', '3': '1011011', '4': '0111010',
            '5': '1101011', '6': '1101111', '7': '1010010', '8': '1111111', '9': '1111011'}


def make_check_picture(number, width, height):
    """RGBA bytes: white number and border on blue-free dark green.

    The projector's own no-signal screen is blue or black, so the background
    must be neither.
    """
    image = np.zeros((height, width, 4), dtype=np.uint8)
    image[:] = (0, 90, 40, 255)
    border = max(4, height // 60)
    for part in (image[:border], image[-border:], image[:, :border], image[:, -border:]):
        part[:, :] = 255
    text = str(number)
    digit_h = int(height * .6)
    digit_w, bar = digit_h // 2, digit_h // 8
    gap = digit_w // 3
    x = (width - len(text) * digit_w - (len(text) - 1) * gap) // 2
    y = (height - digit_h) // 2
    middle = y + (digit_h - bar) // 2
    for digit in text:
        boxes = ((x, y, digit_w, bar), (x, y, bar, digit_h // 2), (x + digit_w - bar, y, bar, digit_h // 2),
                 (x, middle, digit_w, bar), (x, y + digit_h // 2, bar, digit_h - digit_h // 2),
                 (x + digit_w - bar, y + digit_h // 2, bar, digit_h - digit_h // 2),
                 (x, y + digit_h - bar, digit_w, bar))
        for lit, (left, top, w, h) in zip(SEGMENTS[digit], boxes):
            if lit == '1':
                image[top:top + h, left:left + w] = 255
        x += digit_w + gap
    return image.tobytes()


def make_scan_black(number, width, height):
    """RGBA bytes: black, so that only the light the projector cannot switch off is left."""
    return make_scan_grey(number, width, height, 0)


def make_scan_grey(number, width, height, level=80):
    """RGBA bytes: even grey, the reference the leftover light is compared with."""
    image = np.full((height, width, 4), level, dtype=np.uint8)
    image[:, :, 3] = 255
    return image.tobytes()


def make_scan_light(number, width, height):
    """RGBA bytes: bright random texture, different on every projector.

    It lights the room for the scan camera and gives position tracking detail
    that never repeats. The seed is the projector number, so the Mac can rebuild
    the exact picture and match photos to projector pixels.

    Odd projectors use red and blue, even ones green. Neighbours, including 12
    and 1, therefore never share a colour channel, and one photo of an overlap
    contains both patterns separately.
    """
    random = np.random.RandomState(1000 + number)
    image = np.full((height, width), 255, dtype=np.uint8)
    for size in (80, 20):
        cells = random.randint(0, 100, (height // size + 1, width // size + 1)) < 30
        dark = np.repeat(np.repeat(cells, size, 0), size, 1)[:height, :width]
        image -= (dark * 100).astype(np.uint8)
    none = np.zeros_like(image)
    colour = [image, none, image] if number % 2 else [none, image, none]
    return np.dstack(colour + [np.full_like(image, 255)]).tobytes()
