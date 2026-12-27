"""Draw icon.ico: a monitor with arrows stretching outwards. Needs Pillow."""
from PIL import Image, ImageDraw

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
GREEN, DARK = (118, 185, 0, 255), (20, 24, 28, 255)
d.rounded_rectangle((24, 120, 1000, 780), 90, fill=GREEN)
d.rounded_rectangle((94, 190, 930, 710), 40, fill=DARK)
d.rectangle((452, 780, 572, 870), fill=GREEN)
d.rounded_rectangle((300, 850, 724, 920), 35, fill=GREEN)
white = (255, 255, 255, 255)
d.rectangle((300, 410, 724, 490), fill=white)
d.polygon([(150, 450), (330, 300), (330, 600)], fill=white)
d.polygon([(874, 450), (694, 300), (694, 600)], fill=white)
img.resize((256, 256), Image.LANCZOS).save(
    "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
