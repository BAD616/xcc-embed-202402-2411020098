"""Generate ASCII 8x16 / 12x24 / 16x32 bitmap fonts for the ILI9341 LCD driver.

Cells: 8x16 (1 byte per row), 12x24 (2 bytes per row, 12 bits left justified in 16),
       16x32 (2 bytes per row).  Char range 0x20..0x7E, 95 glyphs.
"""
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_H = os.path.join(ROOT, "Core", "Inc", "lcdfont.h")
PREVIEW = os.path.join(HERE, "font_preview.png")
TTF = r"C:\Windows\Fonts\consola.ttf"
TTFB = r"C:\Windows\Fonts\consolab.ttf"


def render_cell(ch, cw, chh, px):
    """Return list of chh rows, each a list of cw bits (1 = pixel on)."""
    img = Image.new("L", (cw, chh), 0)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(TTF, px)
    try:
        bbox = draw.textbbox((0, 0), ch, font=font)
    except Exception:
        bbox = (0, 0, cw, chh)
    gw = bbox[2] - bbox[0]
    gh = bbox[3] - bbox[1]
    x = (cw - gw) // 2 - bbox[0]
    y = (chh - gh) // 2 - bbox[1]
    draw.text((x, y), ch, font=font, fill=255)
    pix = img.load()
    rows = []
    for yy in range(chh):
        row = []
        for xx in range(cw):
            row.append(1 if pix[xx, yy] > 110 else 0)
        rows.append(row)
    return rows


def pack(rows, cw):
    out = []
    for row in rows:
        if cw <= 8:
            b = 0
            for i, bit in enumerate(row):
                if bit:
                    b |= 1 << (cw - 1 - i)
            out.append([b])
        else:
            val = 0
            for i, bit in enumerate(row):
                if bit:
                    val |= 1 << (15 - i)  # left justified in 16 bits
            out.append([(val >> 8) & 0xFF, val & 0xFF])
    return out


def emit(name, cw, chh, px):
    lines = ["const unsigned char %s[95][%d] = {" % (name, chh * (1 if cw <= 8 else 2))]
    glyphs = []
    for code in range(0x20, 0x7F):
        rows = pack(render_cell(chr(code), cw, chh, px), cw)
        glyphs.append(rows)
        parts = []
        for r in rows:
            if cw <= 8:
                parts.append("0x%02X" % r[0])
            else:
                parts.append("0x%02X,0x%02X" % (r[0], r[1]))
        label = "space" if code == 0x20 else (chr(code) if code != 0x7F else "DEL")
        lines.append("/* %s 0x%02X */ %s," % (label, code, ",".join(parts)))
    lines.append("};")
    return "\r\n".join(lines), glyphs


def draw_preview(glyphs16, glyphs24, glyphs32, path):
    W, H = 720, 170
    img = Image.new("RGB", (W, H), (0, 0, 0))
    px = img.load()

    def put(rows, cw, text, ox, oy, color):
        x = ox
        for c in text:
            i = ord(c) - 0x20
            if i < 0 or i > 94:
                i = 0
            g = rows[i]
            for yy, row in enumerate(g):
                if cw <= 8:
                    bits = [(row[0] >> (7 - k)) & 1 for k in range(cw)]
                else:
                    v = (row[0] << 8) | row[1]
                    bits = [(v >> (15 - k)) & 1 for k in range(cw)]
                for xx, b in enumerate(bits):
                    if b:
                        px[x + xx, oy + yy] = color
            x += cw

    put(glyphs16, 8, "2026-11-28 Saturday", 8, 4, (60, 120, 255))
    put(glyphs24, 12, "Temp: 25.6C  Humi: 45%", 8, 26, (255, 255, 255))
    put(glyphs32, 16, "09:41:33", 8, 60, (255, 40, 40))
    put(glyphs16, 8, "DHT11: OK  ack=255  frames=40", 8, 104, (255, 255, 255))
    img.save(path)


def main():
    t16, g16 = emit("asc2_1608", 8, 16, 15)
    t24, g24 = emit("asc2_2412", 12, 24, 23)
    t32, g32 = emit("asc2_3216", 16, 32, 31)
    header = [
        "/* lcdfont.h - ASCII 0x20..0x7E bitmap fonts for the ILI9341 driver  */",
        "/*   asc2_1608 :  8 x 16  (LCD_ShowChar size = 16)                    */",
        "/*   asc2_2412 : 12 x 24  (LCD_ShowChar size = 24)                    */",
        "/*   asc2_3216 : 16 x 32  (LCD_ShowChar size = 32)                    */",
        "#ifndef __LCDFONT_H",
        "#define __LCDFONT_H",
        "",
        '#include "main.h"',
        "",
        t16,
        "",
        t24,
        "",
        t32,
        "",
        "#endif",
        "",
    ]
    with open(OUT_H, "w", encoding="ascii", newline="") as f:
        f.write("\r\n".join(header))
    draw_preview(g16, g24, g32, PREVIEW)
    print("wrote", OUT_H)
    print("wrote", PREVIEW)


if __name__ == "__main__":
    main()
