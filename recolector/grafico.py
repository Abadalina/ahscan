"""Gráfico de precio en PNG sin librerías externas (solo zlib/struct), para el bot de Discord.

    png = grafico_precio(puntos, media, titulo_tiempo)   # puntos: [(ts, mín, mediana)] en cobre
"""
import struct
import zlib
from datetime import datetime

BG, PANEL = (22, 23, 27), (33, 35, 41)
GRID, DIM, FG = (53, 56, 65), (154, 160, 166), (232, 232, 232)
GOLD, GREEN, BLUE, RED = (240, 178, 50), (92, 196, 106), (90, 169, 230), (228, 91, 91)

# Fuente de 5x7 píxeles (solo lo que hace falta para precios, fechas y horas).
FUENTE = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "g": ["00000", "00000", "01111", "10001", "01111", "00001", "01110"],
    "s": ["00000", "00000", "01111", "10000", "01110", "00001", "11110"],
    "c": ["00000", "00000", "01110", "10000", "10000", "10001", "01110"],
    "h": ["10000", "10000", "10110", "11001", "10001", "10001", "10001"],
    "m": ["00000", "00000", "11010", "10101", "10101", "10001", "10001"],
    "e": ["00000", "00000", "01110", "10001", "11111", "10000", "01110"],
    "d": ["00001", "00001", "01101", "10011", "10001", "10001", "01111"],
    "i": ["00100", "00000", "01100", "00100", "00100", "00100", "01110"],
    "a": ["00000", "00000", "01110", "00001", "01111", "10001", "01111"],
    "n": ["00000", "00000", "10110", "11001", "10001", "10001", "10001"],
    "o": ["00000", "00000", "01110", "10001", "10001", "10001", "01110"],
    "r": ["00000", "00000", "10110", "11001", "10000", "10000", "10000"],
    "l": ["01100", "00100", "00100", "00100", "00100", "00100", "01110"],
    "í": ["00010", "00100", "01100", "00100", "00100", "00100", "01110"],
    "p": ["00000", "00000", "11110", "10001", "11110", "10000", "10000"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "+": ["00000", "00100", "00100", "11111", "00100", "00100", "00000"],
    "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
    " ": ["00000"] * 7,
}
# Resto del alfabeto (nombres de objetos en el informe semanal).
FUENTE.update({
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "00010", "00010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "10001", "11001", "10101", "10011", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "10101", "01010"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "b": ["10000", "10000", "10110", "11001", "10001", "10001", "11110"],
    "f": ["00110", "01001", "01000", "11100", "01000", "01000", "01000"],
    "j": ["00010", "00000", "00110", "00010", "00010", "10010", "01100"],
    "k": ["10000", "10000", "10010", "10100", "11000", "10100", "10010"],
    "q": ["00000", "00000", "01101", "10011", "01111", "00001", "00001"],
    "t": ["01000", "01000", "11100", "01000", "01000", "01001", "00110"],
    "u": ["00000", "00000", "10001", "10001", "10001", "10011", "01101"],
    "v": ["00000", "00000", "10001", "10001", "10001", "01010", "00100"],
    "w": ["00000", "00000", "10001", "10001", "10101", "10101", "01010"],
    "x": ["00000", "00000", "10001", "01010", "00100", "01010", "10001"],
    "y": ["00000", "00000", "10001", "10001", "01111", "00001", "01110"],
    "z": ["00000", "00000", "11111", "00010", "00100", "01000", "11111"],
    "á": ["00010", "00100", "01110", "00001", "01111", "10001", "01111"],
    "é": ["00010", "00100", "01110", "10001", "11111", "10000", "01110"],
    "ó": ["00010", "00100", "01110", "10001", "10001", "10001", "01110"],
    "ú": ["00010", "00100", "10001", "10001", "10001", "10011", "01101"],
    "ñ": ["01101", "10010", "10110", "11001", "10001", "10001", "10001"],
    "'": ["00100", "00100", "01000", "00000", "00000", "00000", "00000"],
    ",": ["00000", "00000", "00000", "00000", "01100", "00100", "01000"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
    "&": ["01100", "10010", "10100", "01000", "10101", "10010", "01101"],
    "·": ["00000", "00000", "00000", "01100", "01100", "00000", "00000"],
    "!": ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
    "?": ["01110", "10001", "00001", "00010", "00100", "00000", "00100"],
    "×": ["00000", "10001", "01010", "00100", "01010", "10001", "00000"],
    "=": ["00000", "00000", "11111", "00000", "11111", "00000", "00000"],
    ">": ["01000", "00100", "00010", "00001", "00010", "00100", "01000"],
    "→": ["00000", "00100", "00010", "11111", "00010", "00100", "00000"],
    "Á": ["00010", "00100", "01110", "10001", "11111", "10001", "10001"],
    "É": ["00010", "00100", "11111", "10000", "11110", "10000", "11111"],
    "Ó": ["00010", "00100", "01110", "10001", "10001", "10001", "01110"],
    "ü": ["01010", "00000", "10001", "10001", "10001", "10011", "01101"],
})


class Lienzo:
    def __init__(self, w, h, fondo):
        self.w, self.h = w, h
        self.px = bytearray(bytes(fondo) * (w * h))

    def punto(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(c)

    def rect(self, x0, y0, x1, y1, c):
        for y in range(max(0, int(y0)), min(self.h, int(y1))):
            i = (y * self.w + max(0, int(x0))) * 3
            n = max(0, min(self.w, int(x1)) - max(0, int(x0)))
            self.px[i:i + 3 * n] = bytes(c) * n

    def linea(self, x0, y0, x1, y1, c, grosor=2, discontinua=False):
        n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
        for k in range(n):
            if discontinua and (k // 6) % 2:
                continue
            t = k / max(1, n - 1)
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            self.rect(x - grosor / 2, y - grosor / 2, x + grosor / 2 + 0.5, y + grosor / 2 + 0.5, c)

    def circulo(self, cx, cy, r, c):
        for y in range(int(cy - r), int(cy + r) + 1):
            for x in range(int(cx - r), int(cx + r) + 1):
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    self.punto(x, y, c)

    def texto(self, x, y, s, c, esc=2, ancla="izq"):
        ancho = len(s) * 6 * esc
        if ancla == "der":
            x -= ancho
        elif ancla == "centro":
            x -= ancho / 2
        for ch in s:
            g = FUENTE.get(ch, FUENTE[" "])
            for fy, fila in enumerate(g):
                for fx, b in enumerate(fila):
                    if b == "1":
                        self.rect(x + fx * esc, y + fy * esc, x + (fx + 1) * esc, y + (fy + 1) * esc, c)
            x += 6 * esc

    def trazo(self, x0, y0, x1, y1, r, c):
        """Línea gruesa de puntas redondas."""
        x0, y0, x1, y1 = x0 - .5, y0 - .5, x1 - .5, y1 - .5
        dx, dy = x1 - x0, y1 - y0
        ll = dx * dx + dy * dy
        for y in range(int(min(y0, y1) - r), int(max(y0, y1) + r) + 2):
            for x in range(int(min(x0, x1) - r), int(max(x0, x1) + r) + 2):
                t = max(0, min(1, ((x - x0) * dx + (y - y0) * dy) / ll)) if ll else 0
                if (x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2 <= r * r:
                    self.punto(x, y, c)

    def texto_suave(self, x, y, s, c, esc=4, ancla="izq"):
        """Como texto(), pero uniendo los píxeles de cada letra con trazos redondos."""
        ancho = len(s) * 6 * esc - esc
        x -= ancho if ancla == "der" else (ancho / 2 if ancla == "centro" else 0)
        r = esc * .52
        for ch in s:
            g = FUENTE.get(ch, FUENTE[" "])

            def on(i, j):
                return 0 <= i < 5 and 0 <= j < 7 and g[j][i] == "1"
            for j in range(7):
                for i in range(5):
                    if not on(i, j):
                        continue
                    a, b = x + (i + .5) * esc, y + (j + .5) * esc
                    self.trazo(a, b, a, b, r, c)
                    for di, dj in ((1, 0), (0, 1), (1, 1), (-1, 1)):
                        if on(i + di, j + dj) and (not (di and dj) or not (on(i + di, j) or on(i, j + dj))):
                            self.trazo(a, b, a + di * esc, b + dj * esc, r, c)
            x += 6 * esc

    def png(self):
        filas = b"".join(b"\x00" + bytes(self.px[y * self.w * 3:(y + 1) * self.w * 3]) for y in range(self.h))

        def chunk(tipo, datos):
            return (struct.pack(">I", len(datos)) + tipo + datos
                    + struct.pack(">I", zlib.crc32(tipo + datos) & 0xffffffff))
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(filas, 6)) + chunk(b"IEND", b""))


def oro(cobre):
    c = int(round(cobre))
    g, s, k = c // 10000, (c // 100) % 100, c % 100
    if g:
        return f"{g}g {s}s" if s else f"{g}g"
    return f"{s}s {k}c" if s and k and s < 10 else (f"{s}s" if s else f"{k}c")


def tramos(puntos, horas):
    """Un punto por tramo de `horas`: el mínimo habitual del tramo (como la app)."""
    if not puntos:
        return []
    paso = horas * 3600
    base = puntos[0][0] - puntos[0][0] % paso
    grupos = {}
    for ts, mn, md in puntos:
        grupos.setdefault(int((ts - base) // paso), []).append((mn, md))
    out = []
    for j in sorted(grupos):
        g = grupos[j]
        mds = sorted(m for _, m in g if m)
        mns = sorted(m for m, _ in g if m)
        out.append((base + j * paso, mns[len(mns) // 2] if mns else None, mds[len(mds) // 2] if mds else None))
    return out


def grafico_precio(puntos, media=None, w=900, h=340, simple=False):
    """puntos: [(ts, mín, mediana)] en cobre, ordenados. Devuelve los bytes del PNG.
    simple: solo la línea del precio más barato, la raya de «normal» y el punto de «ahora»."""
    if simple:
        puntos = [(ts, mn, None) for ts, mn, _ in puntos]
    cv = Lienzo(w, h, PANEL)
    L, R, T, B = 110, 20, 18, 46
    pw, ph = w - L - R, h - T - B
    vals = [v for _, mn, md in puntos for v in (mn, md) if v]
    if len(puntos) < 2 or not vals:
        cv.texto(w / 2, h / 2, "sin datos", DIM, 3, "centro")
        return cv.png()
    # Un anuncio absurdo no debe aplastar el gráfico: techo en 1.8 veces la mediana típica.
    meds = sorted(md for _, _, md in puntos if md) or sorted(mn for _, mn, _ in puntos if mn)
    techo = meds[len(meds) // 2] * 1.8 if meds else max(vals)
    lo = min(vals + ([media] if media else []))
    hi = min(max(vals + ([media] if media else [])), max(techo, media or 0))
    if hi - lo < 1:
        hi, lo = hi + 1, max(0, lo - 1)
    pad = (hi - lo) * 0.1
    lo, hi = max(0, lo - pad), hi + pad
    t0, t1 = puntos[0][0], puntos[-1][0]

    def X(ts):
        return L + (ts - t0) / max(1, t1 - t0) * pw

    def Y(v):
        return T + ph - (min(v, hi) - lo) / (hi - lo) * ph

    for k in range(5):   # rejilla con precios
        v = lo + (hi - lo) * k / 4
        cv.rect(L, Y(v), L + pw, Y(v) + 1, GRID)
        cv.texto(L - 10, Y(v) - 7, oro(v), DIM, 2, "der")
    dias = (t1 - t0) / 86400
    for k in range(5):   # fechas
        ts = t0 + (t1 - t0) * k / 4
        dt = datetime.fromtimestamp(ts)
        etiqueta = f"{dt:%H}h" if dias < 1.5 else (f"{dt:%d/%m %H}h" if dias < 5 else f"{dt:%d/%m}")
        cv.texto(X(ts), T + ph + 14, etiqueta, DIM, 2,
                 "izq" if k == 0 else ("der" if k == 4 else "centro"))
    if media:
        cv.linea(L, Y(media), L + pw, Y(media), BLUE, 2, discontinua=True)
        cv.texto(L + 6, Y(media) - 18, "normal" if simple else "media", BLUE, 2 if not simple else 3)
    for idx, color in ((1, GREEN), (2, GOLD)):
        pts = [(X(p[0]), Y(p[idx]), p[idx] > hi) for p in puntos if p[idx]]
        for (x0, y0, _), (x1, y1, _) in zip(pts, pts[1:]):
            cv.linea(x0, y0, x1, y1, color, 4 if simple else 3)
        if len(pts) <= 60 and not simple:
            for x, y, fuera in pts:
                cv.circulo(x, y, 3.5, RED if fuera else color)
    k = 1 if simple else 2
    ult = next((p for p in reversed(puntos) if p[k]), None)
    if ult:
        cv.circulo(X(ult[0]), Y(ult[k]), 8 if simple else 7, GREEN if simple else GOLD)
        cv.circulo(X(ult[0]), Y(ult[k]), 4, FG)
        if simple:
            y = Y(ult[k])
            cv.texto(X(ult[0]) - 14, y - 34 if y > T + 40 else y + 14, "ahora", FG, 3, "der")
    return cv.png()


def _mezcla(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _reduce(cv):
    """El lienzo a la mitad de tamaño promediando de 4 en 4 píxeles: bordes suaves."""
    w, h = cv.w // 2, cv.h // 2
    out, src, ancho = Lienzo(w, h, PANEL), cv.px, cv.w * 3
    for y in range(h):
        f0 = src[2 * y * ancho:(2 * y + 1) * ancho]
        f1 = src[(2 * y + 1) * ancho:(2 * y + 2) * ancho]
        fila = bytearray(w * 3)
        for c in range(3):
            fila[c::3] = bytes((a + b + d + e + 2) >> 2 for a, b, d, e in
                               zip(f0[c::6], f0[c + 3::6], f1[c::6], f1[c + 3::6]))
        out.px[y * w * 3:(y + 1) * w * 3] = fila
    return out


def grafico_cartera(puntos, coste, w=900, h=320):
    """puntos: [(ts, valor)] de toda la cartera en cobre. Verde por encima de lo pagado y rojo por debajo."""
    w, h = w * 2, h * 2
    cv = Lienzo(w, h, PANEL)
    L, R, T, B = 200, 60, 130, 100
    pw, ph = w - L - R, h - T - B
    vals = [v for _, v in puntos]
    lo, hi = min(vals + [coste]), max(vals + [coste])
    pad = max((hi - lo) * .18, hi * .01, 1)
    lo, hi = max(0, lo - pad), hi + pad
    t0, t1 = puntos[0][0], puntos[-1][0]

    def X(ts):
        return L + (ts - t0) / max(1, t1 - t0) * pw

    def Y(v):
        return T + ph - (v - lo) / (hi - lo) * ph

    for k in range(4):
        v = lo + (hi - lo) * k / 3
        cv.rect(L, Y(v), L + pw, Y(v) + 2, GRID)
        cv.texto_suave(L - 24, Y(v) - 14, oro(round(v / 1e4) * 1e4 if hi > 2e5 else v), DIM, 4, "der")
    # Relleno: entre la línea y lo pagado, más intenso cerca de la línea
    yc, k = Y(coste), 0
    for x in range(int(L), int(L + pw)):
        ts = t0 + (x - L) / pw * (t1 - t0)
        while k < len(puntos) - 2 and puntos[k + 1][0] < ts:
            k += 1
        (a, va), (b, vb) = puntos[k], puntos[k + 1]
        y = Y(va + (vb - va) * min(1, max(0, (ts - a) / max(1, b - a))))
        col = GREEN if y < yc else RED
        y0, y1 = sorted((y, yc))
        for j in range(6):
            f = j / 6
            u0, u1 = y0 + (y1 - y0) * f, y0 + (y1 - y0) * (f + 1 / 6)
            cerca = 1 - f if y < yc else f + 1 / 6
            cv.rect(x, u0, x + 1, u1, _mezcla(PANEL, col, .08 + .34 * cerca))
    cv.linea(L, yc, L + pw, yc, BLUE, 4, discontinua=True)
    for (a, va), (b, vb) in zip(puntos, puntos[1:]):
        cv.linea(X(a), Y(va), X(b), Y(vb), GREEN if (va + vb) / 2 >= coste else RED, 7)
    cv.texto_suave(L + 16, yc + 14 if vals[0] >= coste else yc - 44, "pagado", BLUE, 4)
    dias = (t1 - t0) / 86400
    for k in range(5):
        ts = t0 + (t1 - t0) * k / 4
        dt = datetime.fromtimestamp(ts)
        cv.texto_suave(X(ts), T + ph + 34, f"{dt:%d/%m}" if dias > 2 else f"{dt:%d/%m %H}h", DIM, 4,
                 "izq" if k == 0 else ("der" if k == 4 else "centro"))
    x, y = X(t1), Y(vals[-1])
    col = GREEN if vals[-1] >= coste else RED
    cv.circulo(x, y, 18, col)
    cv.circulo(x, y, 9, FG)
    valor, pct = oro(vals[-1]), f"{(vals[-1] / coste - 1) * 100:+.0f}%" if coste else ""
    cv.texto_suave(L, 34, valor, FG, 8)
    cv.texto_suave(L + len(valor) * 48 + 36, 44, pct, col, 6)
    return _reduce(cv).png()


if __name__ == "__main__":   # prueba: python grafico.py salida.png
    import math
    import sys
    now = 1795268750
    pts = [(now - (56 - i) * 3 * 3600, 2500 + 400 * math.sin(i / 5), 2800 + 500 * math.sin(i / 5) + (9000 if i == 40 else 0))
           for i in range(57)]
    with open(sys.argv[1] if len(sys.argv) > 1 else "prueba.png", "wb") as f:
        f.write(grafico_precio(pts, media=2900))
