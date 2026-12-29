"""Informe semanal del mercado para el canal de Discord (webhook), con gráficos. Solo biblioteca estándar.
Todo lo que se publica va en inglés (textos, gráficos y nombres de objetos).

Lo llama avisos.py los lunes a la hora del resumen. Para probarlo:
    python3 semanal.py --seco [carpeta]   genera los PNG y muestra el texto, sin mandar nada
    python3 semanal.py --mandar           lo publica ya en el canal
"""
import csv
import json
import os
import statistics as st
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime

import grafico as G

API_KINDS = ("items", "commodities")
DIAS = ["M", "T", "W", "T", "F", "S", "S"]
DIAS_LARGO = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
CONSUMIBLES = [   # por defecto; se cambia con "semanal_items" en avisos.json
    (13452, "Elixir of the Mongoose"), (250943, "Major Frenzy Potion"), (13444, "Major Mana Potion"),
    (250072, "Swiftstrike Steak"), (9179, "Elixir of Greater Intellect"), (18588, "Ez-Thro Dynamite II"),
    (250335, "Elixir of Greater Fortitude"), (20520, "Dark Rune"), (18042, "Thorium Headed Arrow"),
]
SEMANA = 7 * 86400
AQUI = os.path.dirname(os.path.abspath(__file__))


def nombres_en():
    """{id: nombre en inglés} (lo exporta el addon). En el VPS está junto a este fichero; en el PC, en trader/."""
    for ruta in (os.path.join(AQUI, "nombres_en.csv"), os.path.join(AQUI, "..", "trader", "nombres_en.csv")):
        if os.path.exists(ruta):
            with open(ruta, encoding="utf-8", newline="") as f:
                return {int(x["item_id"]): x["nombre"] for x in csv.DictReader(f) if x["nombre"]}
    return {}


def oro(cobre):
    if cobre is None:
        return "-"
    return f"{round(cobre / 1e4):,}g" if cobre >= 1e7 else G.oro(cobre)


def _med(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


# ---------------------------------------------------------------- datos

class Datos:
    def __init__(self, db, casa, fin):
        self.db, self.casa, self.fin = db, casa, fin
        self.en = nombres_en()
        self.ini = fin - 2 * SEMANA
        self.corte = fin - SEMANA
        self.fotos = db.execute(
            f"SELECT id, ts, kind, auctions FROM snapshots WHERE house_id=? AND kind IN {API_KINDS} AND ts>? AND ts<=? "
            "ORDER BY ts", (casa, self.ini, fin)).fetchall()
        self.ts_de = {sid: ts for sid, ts, _, _ in self.fotos}

    def actividad(self):
        """[(fecha 0h, subastas de media por foto, valor en venta de media en cobre)] de los 14 días."""
        val = dict(self.db.execute(
            f"SELECT s.id, SUM(st.quantity * COALESCE(st.min_price, st.median)) FROM snapshots s "
            f"JOIN item_stats st ON st.snapshot_id=s.id WHERE s.house_id=? AND s.kind IN {API_KINDS} "
            "AND s.ts>? AND s.ts<=? GROUP BY s.id", (self.casa, self.ini, self.fin)).fetchall())
        por_foto = {}
        for sid, ts, _, n in self.fotos:   # objetos + materiales de la misma hora
            a = por_foto.setdefault(ts, [0, 0])
            a[0] += n or 0
            a[1] += val.get(sid) or 0
        dias = {}
        for ts, (n, v) in por_foto.items():
            d = datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0)
            dias.setdefault(d, []).append((n, v))
        return [(d, st.mean(x[0] for x in l), st.mean(x[1] for x in l)) for d, l in sorted(dias.items())][-14:]

    def todo(self):
        """Por material/consumible (lo que se apila): precios mínimos y unidades de cada semana, y vendidas
        (aprox., sin las canceladas: ver ventas_de en recolector.py) de cada semana. Los objetos sueltos (equipo) se cancelan y reponen tanto que engañan."""
        out = {}
        for sid, iid, mn, q, vend in self.db.execute(
                f"SELECT st.snapshot_id, st.item_id, st.min_price, st.quantity, v.sold_qty "
                "FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id LEFT JOIN ventas v "
                "ON v.snapshot_id=st.snapshot_id AND v.item_id=st.item_id WHERE s.house_id=? "
                "AND s.kind='commodities' AND s.ts>? AND s.ts<=?", (self.casa, self.ini, self.fin)):
            k = 1 if self.ts_de[sid] > self.corte else 0
            o = out.setdefault(iid, ([[], []], [[], []], [0, 0]))
            if mn:
                o[0][k].append(mn)
            o[1][k].append(q or 0)
            o[2][k] += vend or 0
        return out

    def serie(self, iid, desde):
        return self.db.execute(
            f"SELECT s.ts, st.min_price FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
            f"WHERE s.house_id=? AND s.kind IN {API_KINDS} AND st.item_id=? AND s.ts>? AND s.ts<=? "
            "AND st.min_price>0 ORDER BY s.ts", (self.casa, iid, desde, self.fin)).fetchall()

    def tiene_nombre(self, iid):
        if iid in self.en:
            return True
        r = self.db.execute("SELECT name FROM items WHERE item_id=?", (iid,)).fetchone()
        return bool(r and r[0])

    def nombre(self, iid):
        if iid in self.en:
            return self.en[iid]
        r = self.db.execute("SELECT name FROM items WHERE item_id=?", (iid,)).fetchone()
        return r[0] if r and r[0] else str(iid)


def analizar(D, items):
    n_fotos = [len({ts for _, ts, kind, _ in D.fotos if kind == "commodities" and (ts > D.corte) == bool(k)})
               for k in (0, 1)]
    todo = D.todo()
    mov, vendido = [], []
    for iid, (precios, qs, vend) in todo.items():
        antes, ahora = _med(precios[0]), _med(precios[1])
        if ahora and vend[1] and len(precios[1]) >= n_fotos[1] * 0.8 and D.tiene_nombre(iid):
            vendido.append((vend[1] * ahora, iid, vend[1], ahora))
        # Solo lo que se vende de verdad las dos semanas: ≥ 20s, ≥ 100 vendidas y casi siempre a la venta
        if not (antes and ahora) or min(antes, ahora) < 2000 or min(vend) < 100 or min(map(st.mean, qs)) < 20:
            continue
        if len(precios[0]) < n_fotos[0] * 0.8 or len(precios[1]) < n_fotos[1] * 0.8 or not D.tiene_nombre(iid):
            continue
        mov.append((ahora / antes - 1, iid, antes, ahora))
    mov.sort()
    sube = [m for m in reversed(mov) if m[0] >= 0.05][:6]
    baja = [m for m in mov if m[0] <= -0.05][:6]
    vendido.sort(reverse=True)

    tarjetas, dia_rel = [], {}
    for iid, nom in items:
        pts = D.serie(iid, D.corte)
        precios = todo.get(iid, ([[], []],))[0]
        antes, ahora = _med(precios[0]), _med(precios[1])
        ult = pts[-1][1] if pts else None
        tarjetas.append(dict(iid=iid, nombre=nom, pts=pts, ahora=ult, media=ahora,
                             cambio=(ahora / antes - 1) if antes and ahora else None,
                             lo=min((p for _, p in pts), default=None), hi=max((p for _, p in pts), default=None)))
        # Qué día de la semana sale más barato: cada precio frente a la mediana de sus 14 días
        todos = D.serie(iid, D.ini)
        base = _med([p for _, p in todos])
        for ts, p in todos:
            dia_rel.setdefault(datetime.fromtimestamp(ts).weekday(), []).append(p / base)
    dias = {d: st.median(v) for d, v in dia_rel.items() if len(v) >= 20}
    return dict(sube=sube, baja=baja, vendido=vendido[:8], tarjetas=tarjetas,
                dia_barato=min(dias, key=dias.get) if len(dias) == 7 else None,
                dia_caro=max(dias, key=dias.get) if len(dias) == 7 else None, dias=dias)


# ---------------------------------------------------------------- gráficos

def _corta(s, n):
    return s if len(s) <= n else s[:n - 1].rstrip() + "."


def png_actividad(act, w=1000, h=340):
    """Barras de subastas por día (14 días): esta semana en oro, la anterior en gris."""
    w2, h2 = w * 2, h * 2
    cv = G.Lienzo(w2, h2, G.PANEL)
    L, R, T, B = 150, 40, 70, 110
    pw, ph = w2 - L - R, h2 - T - B
    if not act:
        cv.texto_suave(w2 / 2, h2 / 2, "no data", G.DIM, 6, "centro")
        return G._reduce(cv).png()
    hi = max(a for _, a, _ in act) * 1.12
    paso = pw / len(act)
    for k in range(4):
        y = T + ph - ph * k / 3
        cv.rect(L, y, L + pw, y + 2, G.GRID)
        cv.texto_suave(L - 20, y - 14, "0" if not k else (f"{round(hi * k / 3 / 1000)}k" if hi > 3000
                                                          else f"{round(hi * k / 3)}"), G.DIM, 4, "der")
    hoy = datetime.now().date()
    for i, (d, a, v) in enumerate(act):
        x0 = L + i * paso + paso * .18
        x1 = L + (i + 1) * paso - paso * .18
        y = T + ph - a / hi * ph
        nueva = i >= len(act) - 7
        col = G.GOLD if nueva else G._mezcla(G.PANEL, G.DIM, .45)
        cv.rect(x0, y + 8, x1, T + ph, col)
        cv.trazo(x0 + 8, y + 8, x1 - 8, y + 8, 8, col)
        cx = (x0 + x1) / 2
        cv.texto_suave(cx, T + ph + 22, DIAS[d.weekday()], G.FG if nueva else G.DIM, 4, "centro")
        cv.texto_suave(cx, T + ph + 62, f"{d:%d}", G.DIM, 3, "centro")
        cv.texto_suave(cx, y - 30, f"{a / 1000:.0f}k" if a >= 1000 else f"{a:.0f}", G.FG if nueva else G.DIM,
                       3, "centro")
    cv.texto_suave(L, 18, "average auctions per day", G.DIM, 4)
    cv.texto_suave(L + pw, 18, "this week", G.GOLD, 4, "der")
    return G._reduce(cv).png()


def png_movimientos(sube, baja, nombre, w=1000):
    """Barras horizontales: lo que más sube (verde) y lo que más baja (rojo) frente a la semana anterior."""
    filas = [("Biggest risers", None)] + [(None, m) for m in sube] + \
            [("Biggest fallers", None)] + [(None, m) for m in baja]
    alto_f = 78
    w2, h2 = w * 2, 40 + alto_f * len(filas) + 20
    cv = G.Lienzo(w2, h2, G.PANEL)
    tope = max([abs(m[0]) for m in sube + baja] + [.1])
    NX, BX, BW = 40, 760, 640   # nombre, inicio de barra, ancho máximo de barra
    y = 40
    for titulo, m in filas:
        if titulo:
            cv.texto_suave(NX, y + 22, titulo, G.FG, 5)
            if titulo == "Biggest fallers" and not baja or titulo == "Biggest risers" and not sube:
                cv.texto_suave(BX, y + 26, "nothing moved more than 5%", G.DIM, 4)
            y += alto_f
            continue
        r, iid, antes, ahora = m
        col = G.GREEN if r > 0 else G.RED
        cv.texto_suave(NX, y + 22, _corta(nombre(iid), 28), G.FG, 4)
        largo = max(16, abs(r) / tope * BW)
        cv.rect(BX, y + 14, BX + largo, y + 50, G._mezcla(G.PANEL, col, .85))
        cv.trazo(BX + largo, y + 32, BX + largo, y + 32, 18, G._mezcla(G.PANEL, col, .85))
        cv.texto_suave(BX + largo + 34, y + 18, f"{r * 100:+.0f}%", col, 5)
        cv.texto_suave(w2 - 40, y + 22, f"{oro(antes)} → {oro(ahora)}", G.DIM, 4, "der")
        y += alto_f
    return G._reduce(cv).png()


def png_tarjetas(tarjetas, w=1000, cols=3):
    """Una tarjeta por consumible: nombre, precio de ahora, cambio de la semana y su línea de 7 días."""
    filas = (len(tarjetas) + cols - 1) // cols
    cw, ch, gap = (w * 2 - 40 - (cols - 1) * 24) / cols, 300, 24
    w2, h2 = w * 2, 20 + filas * (ch + gap)
    cv = G.Lienzo(w2, h2, G.BG)
    for i, t in enumerate(tarjetas):
        x0 = 20 + (i % cols) * (cw + gap)
        y0 = 20 + (i // cols) * (ch + gap)
        fondo = G.PANEL
        cv.rect(x0, y0, x0 + cw, y0 + ch, fondo)
        cv.texto_suave(x0 + 26, y0 + 24, _corta(t["nombre"], 30), G.DIM, 3)
        if not t["ahora"]:
            cv.texto_suave(x0 + 26, y0 + 70, "none for sale", G.DIM, 6)
            continue
        cv.texto_suave(x0 + 26, y0 + 64, oro(t["ahora"]), G.FG, 7)
        c = t["cambio"]
        if c is not None:
            col = G.GREEN if c <= -0.03 else (G.RED if c >= 0.03 else G.DIM)
            cv.texto_suave(x0 + cw - 26, y0 + 74, f"{c * 100:+.0f}%", col, 5, "der")
        # Línea de 7 días (tramos de 3 h), con relleno suave debajo
        pts = [(ts, mn) for ts, mn, _ in G.tramos([(ts, p, None) for ts, p in t["pts"]], 3) if mn]
        if len(pts) < 2:
            continue
        vals = sorted(v for _, v in pts)
        lo, hi = vals[0], min(vals[-1], vals[len(vals) // 2] * 1.8)
        if hi - lo < 1:
            hi, lo = hi + 1, max(0, lo - 1)
        gx0, gx1, gy0, gy1 = x0 + 26, x0 + cw - 26, y0 + 150, y0 + ch - 26
        t0, t1 = pts[0][0], pts[-1][0]

        def X(ts):
            return gx0 + (ts - t0) / max(1, t1 - t0) * (gx1 - gx0)

        def Y(v):
            return gy1 - (min(v, hi) - lo) / (hi - lo) * (gy1 - gy0)
        col = G.GOLD
        k = 0
        for x in range(int(gx0), int(gx1)):
            ts = t0 + (x - gx0) / (gx1 - gx0) * (t1 - t0)
            while k < len(pts) - 2 and pts[k + 1][0] < ts:
                k += 1
            (a, va), (b, vb) = pts[k], pts[k + 1]
            y = Y(va + (vb - va) * min(1, max(0, (ts - a) / max(1, b - a))))
            for j in range(4):
                u0 = y + (gy1 - y) * j / 4
                cv.rect(x, u0, x + 1, y + (gy1 - y) * (j + 1) / 4 + 1, G._mezcla(fondo, col, .22 - .05 * j))
        for (a, va), (b, vb) in zip(pts, pts[1:]):
            cv.linea(X(a), Y(va), X(b), Y(vb), col, 5)
        cv.circulo(X(t1), Y(pts[-1][1]), 10, col)
        cv.circulo(X(t1), Y(pts[-1][1]), 5, G.FG)
    return G._reduce(cv).png()


# ---------------------------------------------------------------- informe

def informe(db, casa, items=None, fin=None):
    """(mensaje para Discord, {nombre_png: bytes})."""
    fin = fin or db.execute(f"SELECT MAX(ts) FROM snapshots WHERE house_id=? AND kind IN {API_KINDS}",
                            (casa,)).fetchone()[0]
    D = Datos(db, casa, fin)
    R = analizar(D, items or CONSUMIBLES)
    act = D.actividad()
    nuevos, viejos = act[-7:], act[:-7]
    ini_s = datetime.fromtimestamp(D.corte + 1)
    fin_s = datetime.fromtimestamp(fin)
    titulo = f"📊 Weekly market report · {ini_s:%d %b} – {fin_s:%d %b}"

    lineas = []
    if nuevos and viejos:
        a1, a0 = st.mean(x[1] for x in nuevos), st.mean(x[1] for x in viejos)
        lineas.append(f"**{round(a1):,}** auctions on average ({a1 / a0 - 1:+.0%} vs last week)")
        pico = max(nuevos, key=lambda x: x[1])
        lineas.append(f"Busiest day: **{DIAS_LARGO[pico[0].weekday()]}**")
    tend = [t["cambio"] for t in R["tarjetas"] if t["cambio"] is not None]
    if tend:
        m = st.median(tend)
        lineas.append(f"Consumables: **{m:+.0%}** overall " +
                      ("(getting pricier)" if m >= 0.03 else "(getting cheaper)" if m <= -0.03 else "(stable)"))
    if R["dia_barato"] is not None:
        b, c = R["dia_barato"], R["dia_caro"]
        lineas.append(f"💡 Consumables are cheapest on **{DIAS_LARGO[b]}** ({R['dias'][b] - 1:+.0%}) and priciest on "
                      f"**{DIAS_LARGO[c]}** ({R['dias'][c] - 1:+.0%})")

    vend = "\n".join(f"`{i + 1}.` **{D.nombre(iid)}** — up to {n:,} sold · ≈ {oro(v)}"
                     for i, (v, iid, n, p) in enumerate(R["vendido"]))
    cons = []
    for t in R["tarjetas"]:
        if not t["ahora"]:
            cons.append(f"**{t['nombre']}** · none for sale")
            continue
        c = t["cambio"]
        flecha = "🟢" if c is not None and c <= -0.03 else ("🔴" if c is not None and c >= 0.03 else "⚪")
        cons.append(f"{flecha} **{t['nombre']}** {oro(t['ahora'])}" +
                    (f" ({c:+.0%})" if c is not None else "") +
                    (f" · week {oro(t['lo'])}–{oro(t['hi'])}" if t["lo"] else ""))

    COL = 0xF0B232
    embeds = [
        {"title": titulo, "color": COL, "description": "\n".join(lineas) or "Not enough data yet (two weeks needed).",
         "image": {"url": "attachment://actividad.png"},
         "footer": {"text": "Bars: average number of auctions listed each day (this week in gold)"}},
        {"title": "📈📉 Weekly trends", "color": COL,
         "description": "Materials and consumables: cheapest price, this week vs last week. Only items that "
                        "really sell (100+ sold per week, 20s or more).",
         "image": {"url": "attachment://tendencias.png"}},
        {"title": "🧪 Consumables", "color": COL, "description": "\n".join(cons),
         "image": {"url": "attachment://consumibles.png"},
         "footer": {"text": "🟢 cheaper than last week · 🔴 pricier · ⚪ same · price = cheapest right now"}},
    ]
    if vend:
        embeds.append({"title": "🔥 Top items by gold traded", "color": COL, "description": vend,
                       "footer": {"text": "Materials and consumables · estimate: cancelled auctions are left out when we can tell · "
                                          "use /precio to check any item"}})
    pngs = {"actividad.png": png_actividad(act),
            "tendencias.png": png_movimientos(R["sube"], R["baja"], D.nombre),
            "consumibles.png": png_tarjetas(R["tarjetas"])}
    return {"username": "AHScan", "embeds": embeds, "allowed_mentions": {"parse": []}}, pngs


def _multipart(payload, pngs):
    limite = uuid.uuid4().hex
    partes = [f"--{limite}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
              f"Content-Type: application/json\r\n\r\n".encode() + json.dumps(payload).encode() + b"\r\n"]
    for i, (nom, datos) in enumerate(pngs.items()):
        partes.append(f"--{limite}\r\nContent-Disposition: form-data; name=\"files[{i}]\"; filename=\"{nom}\"\r\n"
                      f"Content-Type: image/png\r\n\r\n".encode() + datos + b"\r\n")
    return b"".join(partes) + f"--{limite}--\r\n".encode(), f"multipart/form-data; boundary={limite}"


def publicar(webhook, M, seco=False, carpeta=None):
    """Genera el informe con la base de datos del Mercado M y lo manda al canal (o lo guarda, si seco)."""
    import avisos
    conf = avisos.cargar(avisos.CONF, {})
    en = nombres_en()
    items = [(int(x["item"]), en.get(int(x["item"])) or x.get("nombre") or M.nombre(int(x["item"]))) for x in conf.get("semanal_items", [])]
    payload, pngs = informe(M.db, avisos.CASA, items or None)
    if seco or not webhook:
        for nom, datos in pngs.items() if carpeta else ():
            with open(os.path.join(carpeta, nom), "wb") as f:
                f.write(datos)
        print("[SECO] informe semanal:\n" + json.dumps(payload["embeds"], ensure_ascii=False, indent=1))
        return
    cuerpo, tipo = _multipart(payload, pngs)
    req = urllib.request.Request(webhook, data=cuerpo, method="POST",
                                 headers={"Content-Type": tipo, "User-Agent": "AHScan-avisos/1.0"})
    for intento in range(3):
        try:
            urllib.request.urlopen(req, timeout=60).read()
            return
        except urllib.error.HTTPError as e:
            if e.code == 429 and intento < 2:
                time.sleep(float(e.headers.get("Retry-After", "2")))
                continue
            raise


if __name__ == "__main__":
    import avisos
    M = avisos.Mercado(con_addon=False)
    if "--mandar" in sys.argv:
        publicar(avisos.leer_env().get("DISCORD_WEBHOOK"), M)
        print("publicado")
    else:
        resto = [a for a in sys.argv[1:] if not a.startswith("--")]
        publicar(None, M, seco=True, carpeta=resto[0] if resto else os.path.dirname(os.path.abspath(__file__)))
