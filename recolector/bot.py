"""Bot de Discord de AHScan: /precio, /chollos y, para cada persona del servidor, su perfil: /cartera, /oro,
/compra, /venta, /track, /consumibles y /deshacer (perfiles.py). Datos del recolector.

Solo biblioteca estándar (cliente WebSocket mínimo para el Gateway de Discord). Lee el token de
DISCORD_BOT_TOKEN en el .env de esta carpeta. Pensado para correr como servicio (ahbot.service).

    python3 bot.py            conectar y atender comandos
    python3 bot.py --probar "Devilsaur Leather"   ver la respuesta de /precio sin Discord
"""
import base64
import csv
import json
import os
import random
import socket
import ssl
import struct
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

import avisos as A
import botones as B
import cartera_datos as cd
import perfiles as P

API = "https://discord.com/api/v10"
UA = "DiscordBot (https://github.com/Abadalina/ahscan, 1.0)"
NOMBRES_EN = os.path.join(A.HERE, "nombres_en.csv")

ITEM = {"type": 3, "name": "item", "description": "Nombre del objeto (en inglés o en español)", "required": True, "autocomplete": True}

COMANDOS = [
    {"name": "precio", "description": "Precio de un ítem en la subasta (Horda JcJ)",
     "options": [{"type": 3, "name": "item", "description": "Nombre del ítem (en inglés o en español)",
                  "required": True, "autocomplete": True}]},
    {"name": "cartera", "description": "Tu oro y cómo van tus compras (solo lo ves tú)"},
    {"name": "oro", "description": "Apunta cuánto oro tienes",
     "options": [{"type": 3, "name": "cantidad", "description": "Por ejemplo 1500 o 1500g 20s", "required": True}]},
    {"name": "compra", "description": "Apunta algo que has comprado para revender",
     "options": [ITEM,
                 {"type": 4, "name": "cantidad", "description": "Cuántas unidades", "required": True, "min_value": 1},
                 {"type": 3, "name": "precio", "description": "Precio POR UNIDAD, por ejemplo 1g 08s o 27s 50c", "required": True},
                 {"type": 3, "name": "vender_desde", "description": "Desde qué día piensas vender, por ejemplo 7/12"},
                 {"type": 5, "name": "descontar_oro", "description": "Restarlo de tu oro apuntado (sí, si no dices nada)"}]},
    {"name": "venta", "description": "Apunta algo que has vendido",
     "options": [dict(ITEM, description="Lo que has vendido (sale de tu cartera)"),
                 {"type": 4, "name": "cantidad", "description": "Cuántas unidades", "required": True, "min_value": 1},
                 {"type": 3, "name": "precio", "description": "Precio POR UNIDAD al que lo vendiste", "required": True},
                 {"type": 5, "name": "en_mano", "description": "Venta en mano, sin el 5 % de la subasta"}]},
    {"name": "track", "description": "Los objetos que vigilas: salen en /consumibles y te avisan por privado",
     "options": [
         {"type": 1, "name": "agregar", "description": "Vigilar un objeto (y avisarte si baja o sube de un precio)",
          "options": [ITEM,
                      {"type": 3, "name": "avisar_si_baja_de", "description": "Te aviso si cuesta esto o menos (ej. 1g)"},
                      {"type": 3, "name": "avisar_si_sube_de", "description": "Te aviso si cuesta esto o más (ej. 2g 50s)"}]},
         {"type": 1, "name": "quitar", "description": "Dejar de vigilar un objeto",
          "options": [dict(ITEM, description="El objeto que quieres quitar de tu lista")]},
         {"type": 1, "name": "ver", "description": "Ver tu lista y tus avisos"}]},
    {"name": "deshacer", "description": "Deshace tu último cambio (oro, compra, venta o /track)"},
    {"name": "chollos", "description": "Lo que se vende más barato que sus materiales"},
    {"name": "consumibles", "description": "Tus consumibles: precio, cantidad y si está barato o caro",
     "options": [{"type": 3, "name": "agregar", "description": "Añadir un objeto a tu lista", "autocomplete": True},
                 {"type": 3, "name": "quitar", "description": "Quitar un objeto de tu lista", "autocomplete": True}]},
    {"name": "ayuda", "description": "Qué comandos tiene el bot y qué avisos manda"},
]

AYUDA = """**Comandos de AHScan** (subasta Horda JcJ)
• `/precio <ítem>` — cuánto cuesta, si está 🟢 barato / 🟡 normal / 🔴 caro y qué hacer, con gráfico de 7 días. Escribe parte del nombre (inglés o español) y elige de la lista.
• `/chollos` — productos comparados con lo que cuestan sus materiales (🧪 = más barato que fabricarlo). Solo recetas comprobadas.

**Tu perfil** (cada uno el suyo; solo lo ves tú):
• `/cartera` — tu oro, lo que pagaste, lo que vale ahora y tu objetivo de venta.
• `/oro 1500` · `/compra` · `/venta` — apunta tu oro, lo que compras para revender y lo que vendes (precio por unidad: `1g 08s`).
• `/consumibles` — tu lista, con precio y barra de barato a caro. Cámbiala con `agregar` o `quitar`.
• `/track agregar` · `quitar` · `ver` — te escribo si un objeto baja o sube del precio que digas.
• `/deshacer` — vuelve atrás tu último cambio.

**Avisos por privado**, con botones debajo:
🛒 **Ya lo compré** / ✅ **Ya lo vendí** · 🔕 **Silenciar 3 días** · 📈 **Ver gráfico**
{avisos}
**En el canal:** cada lunes a las 9:00, 📊 el informe semanal del mercado (en inglés).

-# Todo va con el precio más barato. Lo normal = el más barato habitual {periodo}. Datos de la API de Blizzard, una foto por hora."""


def ayuda(dueno=False):
    """Texto de /ayuda. El dueño ve además qué avisos automáticos tiene (salen de avisos.json)."""
    desde = A.media_desde()
    periodo = "de los últimos 7 días" if time.time() - 7 * 86400 >= desde else \
        f"desde el {datetime.fromtimestamp(desde):%d/%m}, por los últimos cambios del juego"
    av = "Te llegan los precios de `/track` y, de lo que has comprado, si alcanza tu objetivo o cae mucho.\n"
    lista = A.cargar(A.CONF, {}).get("precio", []) if dueno else []
    if lista:
        av += ("**Los tuyos:** " + ", ".join(x.get("nombre") or str(x["item"]) for x in lista) +
               ". Te aviso si bajan un 25 % de su precio normal, o si suben un 25 % y los tienes en la cartera. "
               "Tu oro y tus compras se apuntan en la app o con los botones.\n")
    return AYUDA.format(avisos=av, periodo=periodo)


def log(*a):
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- HTTP

def http(method, path, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    for intento in range(3):
        req = urllib.request.Request(API + path, data=data, method=method, headers={
            "Authorization": f"Bot {token}", "User-Agent": UA, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                t = r.read()
                return json.loads(t) if t else None
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            if e.code == 429 and intento < 2:
                time.sleep(float(json.loads(cuerpo or b"{}").get("retry_after", 1)) + 0.2)
                continue
            raise RuntimeError(f"Discord {e.code} en {path}: {cuerpo[:200]!r}")


def http_archivo(method, path, token, payload, nombre, datos, tipo="image/png"):
    """Petición multipart: payload_json + un archivo adjunto (files[0])."""
    frontera = "ahscan" + "%016x" % random.getrandbits(64)
    cuerpo = (f"--{frontera}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
              f"Content-Type: application/json\r\n\r\n").encode() + json.dumps(payload).encode() + (
        f"\r\n--{frontera}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{nombre}\"\r\n"
        f"Content-Type: {tipo}\r\n\r\n").encode() + datos + f"\r\n--{frontera}--\r\n".encode()
    for intento in range(3):
        req = urllib.request.Request(API + path, data=cuerpo, method=method, headers={
            "Authorization": f"Bot {token}", "User-Agent": UA,
            "Content-Type": f"multipart/form-data; boundary={frontera}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                t = r.read()
                return json.loads(t) if t else None
        except urllib.error.HTTPError as e:
            c = e.read()
            if e.code == 429 and intento < 2:
                time.sleep(float(json.loads(c or b"{}").get("retry_after", 1)) + 0.2)
                continue
            raise RuntimeError(f"Discord {e.code} en {path}: {c[:200]!r}")


# ---------------------------------------------------------------- WebSocket mínimo

class Cerrado(ConnectionError):
    def __init__(self, code, motivo=""):
        super().__init__(f"Discord cerró la conexión ({code}) {motivo}")
        self.code = code


class WS:
    def __init__(self, url):
        u = urllib.parse.urlparse(url)
        host = u.hostname
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        raw = socket.create_connection((host, 443), timeout=30)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: {UA}\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = self.s.recv(4096)
            if not c:
                raise ConnectionError("el Gateway cerró durante el saludo")
            buf += c
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0] + b" ":
            raise ConnectionError(f"saludo rechazado: {head[:120]!r}")
        self.s.settimeout(None)
        self.lock = threading.Lock()

    def _exacto(self, n):
        while len(self.buf) < n:
            c = self.s.recv(65536)
            if not c:
                raise ConnectionError("conexión cerrada")
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, obj, opcode=1):
        payload = json.dumps(obj).encode() if opcode == 1 else bytes(obj)
        hdr = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack("!H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack("!Q", n)
        mask = os.urandom(4)
        hdr += mask
        cuerpo = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self.lock:
            self.s.sendall(bytes(hdr) + cuerpo)

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._exacto(2)
            fin, op, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._exacto(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._exacto(8))[0]
            mask = self._exacto(4) if b2 & 0x80 else None
            data = self._exacto(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 9:          # ping → pong
                self.send(data, 10)
                continue
            if op == 10:
                continue
            if op == 8:
                code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 1000
                raise Cerrado(code, data[2:].decode(errors="replace"))
            msg += data
            if fin:
                return json.loads(msg.decode())

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


# ---------------------------------------------------------------- datos

class Nombres:
    """Nombres en inglés (del addon) y en español (de la API), recargados cada 10 min."""

    def __init__(self):
        self.t = 0
        self.lista = []   # (id, nombre_mostrar, texto_búsqueda)

    def get(self):
        if time.time() - self.t < 600 and self.lista:
            return self.lista
        en = {}
        if os.path.exists(NOMBRES_EN):
            with open(NOMBRES_EN, encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    en[int(r["item_id"])] = r["nombre"]
        import sqlite3
        db = sqlite3.connect(A.DB, timeout=60)
        es = {i: n for i, n in db.execute("SELECT item_id, name FROM items WHERE name IS NOT NULL")}
        db.close()
        lista = []
        for iid in set(en) | set(es):
            e, s = en.get(iid), es.get(iid)
            mostrar = e or s
            if e and s and s.lower() != e.lower():
                mostrar = f"{e} ({s})"
            lista.append((iid, mostrar[:100], f"{e or ''} | {s or ''}".lower()))
        self.lista, self.t = lista, time.time()
        return lista

    def nombre(self, iid):
        for i, m, _ in self.get():
            if i == iid:
                return m.split(" (")[0]
        return str(iid)

    def buscar(self, q, n=25):
        q = (q or "").strip().lower()
        if not q:
            return []
        empieza, contiene = [], []
        for iid, m, txt in self.get():
            partes = txt.split(" | ")
            if any(p.startswith(q) for p in partes):
                empieza.append((len(m), m, iid))
            elif q in txt:
                contiene.append((len(m), m, iid))
        return [(iid, m) for _, m, iid in sorted(empieza)[:n] + sorted(contiene)[:max(0, n - len(empieza))]][:n]


NOMBRES = Nombres()


def resolver(valor):
    valor = (valor or "").strip()
    if valor.isdigit():
        return int(valor)
    r = NOMBRES.buscar(valor, 1)
    return r[0][0] if r else None


def historia(M, iid, horas=50):
    return M.db.execute(
        "SELECT s.ts, st.min_price, st.median, st.quantity, "
        # Materiales y consumibles: ventas estimadas, sin canceladas. Equipo: las que desaparecen.
        "CASE WHEN c.snapshot_id IS NULL THEN st.gone_qty ELSE COALESCE(v.sold_qty,0) END, s.kind FROM item_stats st "
        "JOIN snapshots s ON s.id=st.snapshot_id LEFT JOIN ventas c ON c.snapshot_id=s.id AND c.item_id=0 "
        "LEFT JOIN ventas v ON v.snapshot_id=s.id AND v.item_id=st.item_id WHERE s.house_id=? AND s.kind IN ('items','commodities','addon') "
        "AND st.item_id=? AND s.ts>=? ORDER BY s.ts", (A.CASA, iid, M.ts - horas * 3600)).fetchall()



def mejores_horas(M, iid):
    """(hora más barata, hora más cara) del precio mínimo, si la diferencia es real (≥5 %) y hay ≥3 días."""
    filas = M.db.execute(
        "SELECT s.ts, st.min_price FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
        "WHERE s.house_id=? AND s.kind IN ('items','commodities') AND st.item_id=? AND st.min_price>0 "
        "AND s.ts>=?", (A.CASA, iid, M.ts - 14 * 86400)).fetchall()
    if len(filas) < 20 or (max(r[0] for r in filas) - min(r[0] for r in filas)) < 3 * 86400:
        return None
    por_hora = {}
    for ts, m in filas:
        por_hora.setdefault(datetime.fromtimestamp(ts).hour, []).append(m)
    medias = {h: sorted(v)[len(v) // 2] for h, v in por_hora.items() if len(v) >= 2}
    if len(medias) < 12:
        return None
    hb, ha = min(medias, key=medias.get), max(medias, key=medias.get)
    return (hb, ha) if medias[ha] >= medias[hb] * 1.05 else None


def resp_precio(valor):
    """Mensaje corto y fácil: precio, si está barato o caro, qué hacer. Sin jerga."""
    iid = resolver(valor)
    if iid is None:
        return f"❓ No encuentro «{valor}». Elige el objeto de la lista que sale al escribir."
    M = A.Mercado()
    nom = NOMBRES.nombre(iid)
    mn, med, q = M.stats.get(iid, (None, None, 0))
    h = historia(M, iid)
    pie = f"-# Datos de las {datetime.fromtimestamp(M.ts):%H:%M}"
    if mn is None:
        ult = next((r for r in reversed(h) if r[1]), None)
        extra = (f"\nLa última vez costaba **{A.g(ult[1] / 1e4)}** "
                 f"({datetime.fromtimestamp(ult[0]):%d/%m a las %H:%M}).") if ult else ""
        return f"## {nom}\n❌ **No hay ninguno a la venta ahora.**{extra}\n{pie}"

    lineas = [f"## {nom}", f"💰 Precio: **{A.g(mn)}**"]
    normal, n = M.mediana_rango(iid, 7 * 24, 0)
    if normal and n >= 6:
        r = mn / normal
        dif = abs(r - 1) * 100
        if r <= 0.9:
            lineas.append(f"🟢 **BARATO** · un {dif:.0f}% menos de lo normal ({A.g(normal)})")
            lineas.append("👉 **Buen momento para COMPRAR**")
        elif r >= 1.1:
            lineas.append(f"🔴 **CARO** · un {dif:.0f}% más de lo normal ({A.g(normal)})")
            lineas.append("👉 **Si tienes, VENDE. Si quieres comprar, espera**")
        else:
            lineas.append(f"🟡 **PRECIO NORMAL** · lo normal es {A.g(normal)}")
            lineas.append("👉 Ni chollo ni caro")
    else:
        lineas.append("🤷 Aún no hay datos suficientes para saber si está barato o caro")

    objetivo = M.ts - 86400
    cerca = min(h, key=lambda x: abs(x[0] - objetivo)) if h else None
    if cerca and abs(cerca[0] - objetivo) <= 2 * 3600 and cerca[1]:
        ayer = cerca[1] / 1e4
        flecha = "📈 Sube" if mn > ayer * 1.03 else ("📉 Baja" if mn < ayer * 0.97 else "➡️ Igual")
        lineas.append(f"{flecha} · ayer costaba {A.g(ayer)}")

    dia = [x for x in h if x[0] > M.ts - 86400 and x[5] != "addon"]   # ventas estimadas: solo la API
    if len(dia) >= 2 and dia[-1][0] > dia[0][0]:
        al_dia = sum(x[4] or 0 for x in dia[1:]) / ((dia[-1][0] - dia[0][0]) / 86400)
        if al_dia >= 24:
            lineas.append(f"🔥 Se mueve mucho (~{al_dia / 24:.0f} por hora) · hay {q} a la venta")
        elif al_dia >= 3:
            lineas.append(f"🛒 Se mueve normal (~{al_dia:.0f} al día) · hay {q} a la venta")
        else:
            lineas.append(f"🐢 Se mueve poco (~{al_dia:.0f} al día) · hay {q} a la venta")

    horas = mejores_horas(M, iid)
    if horas:
        lineas.append(f"⏰ Más barato a las **{horas[0]}:00** · más caro a las **{horas[1]}:00**")

    lineas.append(pie)
    return "\n".join(lineas)


def grafico_item(valor, dias=7):
    """PNG con el precio de los últimos `dias` (fotos de la API, un punto cada 3 h). None si no hay datos."""
    import grafico
    iid = resolver(valor)
    if iid is None:
        return None
    M = A.Mercado()
    filas = M.db.execute(
        "SELECT s.ts, st.min_price, NULL FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
        "WHERE s.house_id=? AND s.kind IN ('items','commodities') AND st.item_id=? AND st.min_price>0 AND s.ts>=? "
        "ORDER BY s.ts", (A.CASA, iid, M.ts - dias * 86400)).fetchall()
    if len(filas) < 3:
        return None
    pts = grafico.tramos(filas, 3 if dias > 2 else 1)
    normal, _ = M.mediana_rango(iid, 7 * 24, 0)      # la misma cifra que «lo normal» del texto
    return grafico.grafico_precio(pts, media=normal * 1e4 if normal else None, simple=True)


LEYENDA = "-# 📈 7 días · 🟢 precio más barato · 🔵 lo normal · ⚪ ahora"


def _oro(o):
    """Oro corto y con puntos de millar: 1.022g 50s."""
    c = int(round(abs(o) * 1e4))
    g_, s_, k = c // 10000, c // 100 % 100, c % 100
    t = (f"{g_:,}g".replace(",", ".") + (f" {s_:02d}s" if s_ else "")) if g_ else (f"{s_}s {k:02d}c" if s_ else f"{k}c")
    return ("-" if o < 0 else "") + t


def _signo(o):
    return ("+" if o >= 0 else "") + _oro(o)


def datos_cartera(M, cart):
    """Cada posición con su precio, valor neto y estado, de más a menos valor."""
    rec, hoy, out = A.recetas(), datetime.now().strftime("%Y-%m-%d"), []
    for k, p in cart.get("posiciones", {}).items():
        iid = int(k)
        mn, _, _ = M.stats.get(iid, (None, None, 0))
        ref = M.mediana_hist(iid)
        c_mat = A.coste(M, rec[iid][1], rec[iid][2]) if iid in rec else None
        objetivo = max(p["precio"] * 1.15 / (1 - A.CORTE), c_mat or 0)
        precio = ref or mn
        coste = p["cant"] * p["precio"]
        vd = p.get("vender_desde")
        if mn and mn >= objetivo:
            estado = "✅ **Vende ya:** ha llegado a tu objetivo"
        elif vd and hoy >= vd:
            estado = "🛒 **Ya puedes vender:** hazlo en tandas"
        elif ref and ref < p["precio"] * 0.75:
            estado = "⚠️ **Ojo:** ha caído más de un 25 %"
        elif vd:
            d = (datetime.strptime(vd, "%Y-%m-%d") - datetime.strptime(hoy, "%Y-%m-%d")).days
            estado = f"⏳ **Espera** al {vd[8:10]}/{vd[5:7]} · {'queda 1 día' if d == 1 else f'quedan {d} días'}"
        else:
            estado = "⏳ **Espera**"
        out.append({"iid": iid, "p": p, "mn": mn, "objetivo": objetivo, "coste": coste, "estado": estado,
                    "hay": bool(mn) or precio is not None, "normal": precio,
                    # «Si vendes ya» = al precio de ahora (el mínimo, menos el 5 %). Si no hay ninguno a la
                    # venta, al precio normal; y si tampoco hay, lo que pagaste.
                    "val": p["cant"] * mn * (1 - A.CORTE) if mn else
                           (coste if precio is None else p["cant"] * precio * (1 - A.CORTE)),
                    "val_normal": None if precio is None else p["cant"] * precio * (1 - A.CORTE)})
    out.sort(key=lambda x: -x["val"])
    return out


def embed_cartera(cart=None, titulo="💼 Tu cartera", vacio="Apunta lo que compres en la app, en «Mi cartera»."):
    """Tarjeta de /cartera. Sin cart, la del dueño (cartera.json de la app). Devuelve (embed, png o None)."""
    M = A.Mercado()
    if cart is None:
        cart = A.cartera_dueno()
    pos = datos_cartera(M, cart)
    tc, tv = sum(x["coste"] for x in pos), sum(x["val"] for x in pos)
    dif, oro = tv - tc, cart.get("oro")
    cobrar = sum(x.get("oro") or 0 for x in cart.get("por_cobrar") or [])
    ganado = sum(h.get("ganancia") or 0 for h in cart.get("historial") or [])
    campos = [("💰 Oro libre", "–" if oro is None else _oro(oro)),
              ("📦 En posiciones", _oro(tv) if pos else "nada"),
              ("💎 Total", _oro((oro or 0) + tv + cobrar)),
              ("📈 Si vendes ya" if dif >= 0 else "📉 Si vendes ya", f"{_signo(dif)} ({dif / tc * 100:+.0f} %)" if tc else "–"),
              ("🏆 Ya ganado", _signo(ganado)),
              ("🤝 Por cobrar", _oro(cobrar) if cobrar else "nada")]
    campos = [{"name": a, "value": f"**{b}**", "inline": True} for a, b in campos]
    for x in pos[:8]:
        p, mn = x["p"], x["mn"]
        gan = x["val"] - x["coste"]
        lineas = [f"Pagaste **{_oro(p['precio'])}** → ahora **{_oro(mn)}**" if mn else
                  f"Pagaste **{_oro(p['precio'])}** · ahora no hay a la venta"]
        if mn:
            av = min(1, mn / x["objetivo"])
            n = int(av * 10)
            lineas.append(f"`{'▰' * n}{'▱' * (10 - n)}` {av * 100:.0f} % del objetivo ({_oro(x['objetivo'])})")
        if x["hay"]:
            lineas.append(f"{'🟢' if gan >= 0 else '🔴'} **{_signo(gan)}** si vendes ya a {_oro(mn)}" if mn else
                          f"{'🟢' if gan >= 0 else '🔴'} **{_signo(gan)}** a su precio normal")
            vn = x["val_normal"]
            if mn and vn is not None and abs(vn - x["val"]) > 0.05 * x["coste"]:
                lineas.append(f"*Si baja a su precio normal ({_oro(x['normal'])}): {_signo(vn - x['coste'])}*")
        lineas.append(x["estado"])
        campos.append({"name": f"{p['cant']} × {p['nombre']}", "value": "\n".join(lineas), "inline": False})
    if len(pos) > 8:
        campos.append({"name": "…", "value": f"y {len(pos) - 8} posiciones más", "inline": False})
    if not pos:
        campos.append({"name": "Sin posiciones", "value": vacio, "inline": False})
    e = {"title": titulo, "color": 0xF4B942 if not pos else (0x4FCA8D if dif >= 0 else 0xF2686F), "fields": campos,
         "footer": {"text": f"Datos: {M.etiqueta()} · ya descontado el 5 % de la subasta"}}
    png = None
    try:
        png = png_cartera(M, pos, tc, tv)
    except Exception:
        log("ERROR gráfico cartera", traceback.format_exc())
    if png:
        e["image"] = {"url": "attachment://cartera.png"}
        campos.append({"name": "Últimos 7 días", "value": "Lo que valdría lo que tienes hoy, frente a lo que pagaste",
                       "inline": False})
    return e, png


def png_cartera(M, pos, tc, tv, dias=7):
    """Valor de las posiciones de hoy en cada foto de la API (precio mínimo, en tramos de 3 h)."""
    import grafico
    if not pos:
        return None
    series = []
    for x in pos:
        filas = M.db.execute(
            "SELECT s.ts, st.min_price FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
            "WHERE s.house_id=? AND s.kind IN ('items','commodities') AND st.item_id=? AND st.min_price>0 AND s.ts>=? "
            "ORDER BY s.ts", (A.CASA, x["iid"], M.ts - dias * 86400)).fetchall()
        tr = {}
        for ts, md in filas:
            tr.setdefault(int(ts // 10800), []).append(md)
        series.append((x["p"]["cant"], x["coste"] * 1e4, {t: sorted(v)[len(v) // 2] for t, v in tr.items()}))
    ult, pts = [None] * len(series), []
    for t in sorted(set().union(*(s[2] for s in series))):
        tot = 0
        for i, (cant, coste, d) in enumerate(series):
            ult[i] = d.get(t, ult[i])
            tot += coste if ult[i] is None else cant * ult[i] * (1 - A.CORTE)   # sin dato aún: lo que pagaste
        pts.append(((t + .5) * 10800, tot))
    pts = [x for x in pts if x[0] < M.ts] + [(M.ts, tv * 1e4)]     # el último punto es el de la tarjeta
    return grafico.grafico_cartera(pts, tc * 1e4) if len(pts) >= 4 else None


def resp_chollos():
    M = A.Mercado()
    filas = []
    for pid, (nom, mats, extra) in A.recetas().items():
        mn, _, q = M.stats.get(pid, (None, None, 0))
        c_mat = A.coste(M, mats, extra)
        if mn and c_mat and q >= 20:
            filas.append((mn / c_mat, nom, mn, c_mat, q))
    filas.sort()
    lineas = [f"**Precio frente a sus materiales** · {M.etiqueta()}"]
    for r, nom, mn, c_mat, q in filas:
        marca = "🧪 **chollo**" if r < 0.85 else ("≈ al coste" if r < 1.05 else "por encima")
        lineas.append(f"• {nom}: {A.g(mn)} vs materiales {A.g(c_mat)} → {marca}")
    if len(lineas) == 1:
        lineas.append("No hay datos suficientes ahora mismo.")
    return "\n".join(lineas)


CONSUMIBLES = [   # (id, nombre): la lista de /consumibles, en este orden
    (13452, "Elixir of the Mongoose"),
    (250943, "Major Frenzy Potion"),
    (13444, "Major Mana Potion"),
    (250072, "Swiftstrike Steak"),
    (9179, "Elixir of Greater Intellect"),
    (18588, "Ez-Thro Dynamite II"),
    (250335, "Elixir of Greater Fortitude"),
    (20520, "Dark Rune"),
    (18042, "Thorium Headed Arrow"),
]


def _periodo(M):
    return "7 días" if M.ts - 7 * 86400 >= M.desde else f"desde el {datetime.fromtimestamp(M.desde):%d/%m}"


def rango_7d(M, iid, dias=7):
    """(más barato, más caro) del precio mínimo en `dias` días, sin los extremos absurdos (percentiles 5 y 95)."""
    v = sorted(r[0] for r in M.db.execute(
        "SELECT st.min_price FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
        "WHERE s.house_id=? AND s.kind IN ('items','commodities') AND st.item_id=? AND st.min_price>0 AND s.ts>=?",
        (A.CASA, iid, max(M.desde, M.ts - dias * 86400))))
    if len(v) < 12:
        return None
    return v[int(len(v) * .05)] / 1e4, v[min(len(v) - 1, int(len(v) * .95))] / 1e4


def resp_consumibles(lista=None, titulo="🧪 Consumibles", pie_extra="", extra=None, nota=""):
    """Tarjeta: precio mínimo por unidad, cuántos hay a la venta y dónde está el precio entre lo más barato
    y lo más caro de 7 días (barra), para cada objeto de la lista."""
    M = A.Mercado()
    campos = []
    for iid, nom in (lista or CONSUMIBLES)[:25]:
        mn, _, q = M.stats.get(iid, (None, None, 0))
        if not (mn and q):
            campos.append({"name": nom, "value": "\n".join(["❌ Ninguno a la venta ahora"] + (extra or {}).get(iid, [])),
                           "inline": True})
            continue
        lineas = [f"**{_oro(mn)}** · {q:,} a la venta".replace(",", ".")]
        r = rango_7d(M, iid)
        if r and r[1] > r[0] * 1.02:
            bajo, alto = r
            pos = max(0.0, min(1.0, (mn - bajo) / (alto - bajo)))
            n = round(pos * 10)
            marca = "🟢 barato" if pos <= 0.33 else ("🟡 normal" if pos < 0.67 else "🔴 caro")
            lineas.append(f"`{'▰' * n}{'▱' * (10 - n)}` {pos * 100:.0f} %")
            lineas.append(marca)
            lineas.append(f"*{_periodo(M)}: {_oro(bajo)} – {_oro(alto)}*")
        elif r:
            lineas.append(f"➖ Estable ({_oro(r[0])})")
        lineas += (extra or {}).get(iid, [])
        campos.append({"name": nom, "value": "\n".join(lineas), "inline": True})
    return {"title": titulo, "color": 0x8E7CF0, "fields": campos,
            "description": (nota + "\n" if nota else "") +
                           "La barra dice dónde está el precio entre lo **más barato** (0 %) y lo **más caro** (100 %) "
                           "{0}.".format("de los últimos 7 días" if _periodo(M) == "7 días" else _periodo(M)),
            "footer": {"text": f"Precio mínimo por unidad · Horda · {M.etiqueta()}{pie_extra}"}}


# ---------------------------------------------------------------- perfiles

PRIVADO = 64   # flags: solo lo ve quien escribe el comando
DUENO_APP = ("Tu cartera la llevas en la **app del PC** («Mi cartera»): así el PC y Discord no se pisan. "
             "Aquí puedes verla con `/cartera` y usar `/track`.")


def quien(it):
    """(id, nombre visible) de quien escribe el comando."""
    m = it.get("member") or {}
    u = m.get("user") or it.get("user") or {}
    return str(u.get("id")), (m.get("nick") or u.get("global_name") or u.get("username") or "")


def opciones(d):
    """(subcomando o None, {opción: valor}) de una interacción."""
    ops = d.get("options") or []
    if ops and ops[0].get("type") == 1:
        return ops[0]["name"], {o["name"]: o.get("value") for o in ops[0].get("options") or []}
    return None, {o["name"]: o.get("value") for o in ops}


def enfocada(d):
    """La opción que se está escribiendo (para autocompletar)."""
    for o in d.get("options") or []:
        if o.get("focused"):
            return o
        for x in o.get("options") or []:
            if x.get("focused"):
                return x
    return {}


def objeto(valor):
    """(id, nombre) de lo que ha elegido; error claro si no existe."""
    iid = resolver(valor)
    if iid is None or not any(i == iid for i, _, _ in NOMBRES.get()):
        raise cd.CarteraError(f"No encuentro «{valor}». Escribe parte del nombre y elige de la lista.")
    return iid, NOMBRES.nombre(iid)


def autocompletar(token, it):
    d = it.get("data", {})
    sub, _ = opciones(d)
    q = str(enfocada(d).get("value") or "").strip().lower()
    uid, _ = quien(it)
    propias = None
    if d.get("name") == "venta":
        c = A.cartera_dueno() if es_dueno(token, it) else P.leer(uid)
        propias = [(int(k), p["nombre"]) for k, p in c.get("posiciones", {}).items()]
    elif d.get("name") == "track" and sub == "quitar":
        propias = [(t["item"], t["nombre"]) for t in P.leer(uid)["track"]]
    elif d.get("name") == "consumibles" and enfocada(d).get("name") == "quitar":
        propias = lista_consumibles(P.leer(uid), es_dueno(token, it))
    if propias is not None:
        res = [(i, n) for i, n in propias if q in n.lower()][:25]
    else:
        res = NOMBRES.buscar(q)
    responder(token, it, 8, {"choices": [{"name": n[:100], "value": str(i)} for i, n in res]})


def lista_consumibles(c, dueno):
    """[(id, nombre)] de su /consumibles: la suya; si nunca la ha tocado, la de ejemplo para el dueño y vacía
    para los demás."""
    if c.get("consumibles") is not None:
        return [(x["item"], x["nombre"]) for x in c["consumibles"]]
    return list(CONSUMIBLES) if dueno else []


def _oro_txt(c):
    return "sin apuntar (usa `/oro`)" if c.get("oro") is None else f"**{_oro(c['oro'])}**"


def comando_perfil(token, it, nombre, sub, opts):
    """Comandos que cambian o leen el perfil de quien escribe. Devuelve el texto de la respuesta."""
    uid, visible = quien(it)
    dueno = es_dueno(token, it)
    if nombre in ("oro", "compra", "venta") and dueno:
        return DUENO_APP
    with P.cerrojo(uid):
        c = P.leer(uid, visible, dueno)
        if nombre == "oro":
            oro = cd.leer_oro(opts.get("cantidad"))
            cd.poner_oro(c, oro, "discord")
            P.guardar(uid, c)
            return f"💰 Apuntado: tienes **{_oro(oro)}**."
        if nombre == "compra":
            iid, nom = objeto(opts.get("item"))
            cant, precio = int(opts["cantidad"]), cd.leer_oro(opts.get("precio"))
            desde = cd.leer_fecha(opts.get("vender_desde"))
            p = cd.comprar(c, iid, nom, cant, precio, desde, descontar=opts.get("descontar_oro", True) is not False,
                           origen="discord")
            P.guardar(uid, c)
            extra = f" · piensas vender desde el {desde[8:]}/{desde[5:7]}" if desde else ""
            return (f"🛒 Apuntado: **{cant} × {nom}** a **{_oro(precio)}** (total {_oro(cant * precio)}).\n"
                    f"Ahora tienes {p['cant']} a {_oro(p['precio'])} de media{extra}. Oro: {_oro_txt(c)}.\n"
                    "-# Te aviso por privado cuando llegue a tu objetivo o si cae mucho. ¿Error? `/deshacer`")
        if nombre == "venta":
            iid, nom = objeto(opts.get("item"))
            cant, precio = int(opts["cantidad"]), cd.leer_oro(opts.get("precio"))
            cobro, gan = cd.vender(c, iid, cant, precio, en_mano=bool(opts.get("en_mano")), origen="discord")
            P.guardar(uid, c)
            return (f"✅ Apuntado: vendidas **{cant} × {nom}** a **{_oro(precio)}**. Cobras {_oro(cobro)} → "
                    f"{'🟢' if gan >= 0 else '🔴'} **{_signo(gan)}**. Oro: {_oro_txt(c)}.\n-# ¿Error? `/deshacer`")
        if nombre == "deshacer":
            hecho = P.deshacer(uid)
            return f"↩️ Deshecho: {hecho}." if hecho else "No hay nada que deshacer."
        if nombre == "track":
            if sub == "ver":
                if not c["track"]:
                    return "Aún no vigilas nada. Añade objetos con `/track agregar`."
                extra = {}
                for t in c["track"]:
                    av = []
                    if t.get("menor") is not None:
                        av.append(f"🔔 si baja de {_oro(t['menor'])}")
                    if t.get("mayor") is not None:
                        av.append(f"🔔 si sube de {_oro(t['mayor'])}")
                    extra[t["item"]] = av or ["🔕 sin aviso de precio"]
                return resp_consumibles([(t["item"], t["nombre"]) for t in c["track"]], "👀 Lo que vigilas",
                                        " · quitar: /track quitar", extra,
                                        "Te escribo por privado cuando se cumple un 🔔.")
            iid, nom = objeto(opts.get("item"))
            if sub == "quitar":
                P.track_quitar(c, iid)
                P.guardar(uid, c)
                return f"🗑️ Ya no vigilas **{nom}**."
            menor = cd.leer_oro(opts["avisar_si_baja_de"]) if opts.get("avisar_si_baja_de") else None
            mayor = cd.leer_oro(opts["avisar_si_sube_de"]) if opts.get("avisar_si_sube_de") else None
            es_nuevo = P.track_poner(c, iid, nom, menor, mayor)
            P.guardar(uid, c)
            av = [f"🟢 si baja de **{_oro(menor)}**" if menor is not None else "",
                  f"🔴 si sube de **{_oro(mayor)}**" if mayor is not None else ""]
            av = " y ".join(x for x in av if x)
            return (f"👀 {'Vigilando' if es_nuevo else 'Actualizado'} **{nom}**." +
                    (f" Te escribo por privado {av}." if av else " Míralo con `/track ver`.") +
                    "\n-# Para que te lleguen los privados, deja abiertos los mensajes directos de este servidor.")
        if nombre == "consumibles":
            base = lista_consumibles(c, dueno)
            nota = ""
            if opts.get("agregar"):
                iid, nom = objeto(opts["agregar"])
                nota = (f"➕ Añadido **{nom}**." if P.consumible_poner(c, iid, nom, base)
                        else f"**{nom}** ya estaba en tu lista.")
            if opts.get("quitar"):
                iid, nom = objeto(opts["quitar"])
                P.consumible_quitar(c, iid, base)
                nota += (" " if nota else "") + f"🗑️ Quitado **{nom}**."
            if nota:
                P.guardar(uid, c)
            lista = lista_consumibles(c, dueno)
            if lista:
                return resp_consumibles(lista, "🧪 Tus consumibles", " · cambiar: /consumibles agregar o quitar",
                                        nota=nota)
            return resp_consumibles(None, "🧪 Consumibles (ejemplo)", "",
                                    nota=(nota + "\n" if nota else "") +
                                    "Esta es una lista de ejemplo. Pon **la tuya** con `/consumibles agregar`.")
    return "No conozco ese comando."


# ---------------------------------------------------------------- interacciones

def responder(token, it, tipo, data):
    http("POST", f"/interactions/{it['id']}/{it['token']}/callback", token, {"type": tipo, "data": data})


_dueno = None


def es_dueno(token, it):
    """True si quien escribe el comando es el dueño de la aplicación de Discord. Si no se puede saber, no."""
    global _dueno
    if not _dueno:
        app = http("GET", "/oauth2/applications/@me", token) or {}
        _dueno = (app.get("team") or {}).get("owner_user_id") or (app.get("owner") or {}).get("id")
    quien = ((it.get("member") or {}).get("user") or it.get("user") or {}).get("id")
    return bool(_dueno and quien and str(_dueno) == str(quien))


def boton(token, it):
    """Clics en los botones de los avisos y formularios de compra y venta (ver botones.py)."""
    d = it.get("data", {})
    _, accion, valor = d["custom_id"].split(":", 2)
    uid, visible = quien(it)
    log("botón", accion, valor, visible)

    def decir(texto, componentes=None):
        responder(token, it, 4, {"content": texto[:1990], "flags": PRIVADO, "components": componentes or []})

    if accion == "lista":
        iid, que = d["values"][0].split(":")
        nom = NOMBRES.nombre(int(iid))
        return decir(f"**{nom}**: ¿qué hago?", [B.fila(int(iid), nom, que == "v")])
    if accion == "x":      # deshacer un movimiento que la app aún no ha recogido
        if not es_dueno(token, it):
            return decir("Eso solo lo puede deshacer el dueño de la cartera.")
        hecho = B.quitar({valor})
        return decir("↩️ Deshecho." if hecho else "La app del PC ya lo ha recogido: corrígelo en «Mi cartera».")
    iid = int(valor)
    nom = NOMBRES.nombre(iid)
    if accion in ("c", "v"):
        return responder(token, it, 9, B.ventana(iid, nom, accion == "v"))
    if accion == "s":
        hasta = B.silenciar(uid, iid)
        return decir(f"🔕 No te aviso de **{nom}** hasta el {datetime.fromtimestamp(hasta):%d/%m a las %H:%M}.",
                     [{"type": 1, "components": [B._boton("🔔 Volver a avisarme", "r", iid)]}])
    if accion == "r":
        B.silenciar(uid, iid, 0)
        return decir(f"🔔 Vuelvo a avisarte de **{nom}**.")
    if accion == "g":
        responder(token, it, 5, {"flags": PRIVADO})
        return mandar_precio(token, it, valor)
    if accion in ("mc", "mv"):
        v = {x["custom_id"]: x.get("value") for f in d.get("components") or [] for x in f.get("components") or []}
        cant, precio = cd.leer_cant(v.get("cantidad")), cd.leer_oro(v.get("precio"))
        if precio <= 0:
            raise cd.CarteraError("El precio tiene que ser mayor que cero.")
        return decir(*apuntar(token, it, iid, nom, cant, precio, accion == "mv"))
    decir("Ese botón ya no funciona.")


def apuntar(token, it, iid, nom, cant, precio, vender):
    """Apunta la compra o venta de un formulario. Devuelve (texto, botones)."""
    uid, visible = quien(it)
    antes = A.cartera_dueno() if es_dueno(token, it) else P.leer(uid, visible)
    hay = (antes.get("posiciones", {}).get(str(iid)) or {}).get("cant", 0)
    if vender and hay < cant:
        raise cd.CarteraError(f"No puedo apuntar esa venta: en tu cartera hay {hay} de {nom}.")
    m = {"id": str(it["id"]), "tipo": "venta" if vender else "compra", "item": iid, "nombre": nom, "cant": cant,
         "precio": precio, "fecha": cd.ahora()}
    if es_dueno(token, it):
        c = B.anadir(A.cargar(A.CARTERA, {"posiciones": {}}), m)
        pie = "\n-# Ya cuenta en `/cartera`. Pasará a la app del PC la próxima vez que sincronice."
        deshacer = [{"type": 1, "components": [B._boton("↩️ Deshacer", "x", m["id"])]}]
    else:
        with P.cerrojo(uid):
            c = P.leer(uid, visible)
            B.aplicar(c, m)
            P.guardar(uid, c)
        pie, deshacer = "\n-# ¿Error? `/deshacer`", None
    total = _oro(cant * precio)
    if vender:
        gan = c["historial"][-1]["ganancia"]
        t = (f"✅ Apuntado: vendidas **{cant} × {nom}** a **{_oro(precio)}** → {'🟢' if gan >= 0 else '🔴'} "
             f"**{_signo(gan)}** (ya sin el 5 %).")
    else:
        p = c["posiciones"][str(iid)]
        t = (f"🛒 Apuntado: **{cant} × {nom}** a **{_oro(precio)}** (total {total}). "
             f"Ahora tienes {p['cant']} a {_oro(p['precio'])} de media.")
        if antes.get("oro") is not None and antes["oro"] + 1e-6 < cant * precio:
            t += "\n⚠️ Es más oro del que tenías apuntado, así que no lo he descontado: actualiza tu oro."
    return t + f" Oro: {_oro_txt(c)}." + pie, deshacer


def mandar_precio(token, it, valor):
    """Precio y gráfico de 7 días, en la respuesta que ya está en «pensando…». True si lleva gráfico."""
    ruta = f"/webhooks/{it['application_id']}/{it['token']}/messages/@original"
    texto, png = resp_precio(valor), None
    try:
        png = grafico_item(valor)
    except Exception:
        log("ERROR gráfico", traceback.format_exc())
    if png:
        texto = (texto + "\n" + LEYENDA)[:1990]
        http_archivo("PATCH", ruta, token, {"content": texto,
                     "attachments": [{"id": 0, "filename": "precio.png"}]}, "precio.png", png)
    else:
        http("PATCH", ruta, token, {"content": texto[:1990]})
    return bool(png)


def atender(token, it):
    try:
        if it["type"] in (3, 5) and str(it.get("data", {}).get("custom_id", "")).startswith("ah:"):
            try:
                return boton(token, it)
            except cd.CarteraError as ex:
                return responder(token, it, 4, {"content": f"❌ {ex}"[:1990], "flags": PRIVADO})
        d = it.get("data", {})
        nombre = d.get("name")
        sub, opts = opciones(d)
        if it["type"] == 4:   # autocompletar
            return autocompletar(token, it)
        if it["type"] != 2:
            return
        if nombre in ("oro", "compra", "venta", "track", "deshacer", "consumibles"):
            try:
                texto = comando_perfil(token, it, nombre, sub, opts)
            except cd.CarteraError as ex:
                texto = f"❌ {ex}"
            if isinstance(texto, dict):    # tarjeta (embed)
                responder(token, it, 4, {"embeds": [texto], "flags": PRIVADO})
            else:
                responder(token, it, 4, {"content": texto[:1990], "flags": PRIVADO})
            log("comando", nombre, sub or "", quien(it)[1], opts)
            return
        if nombre == "precio":
            # Con gráfico: primero «pensando…» (Discord da 3 s para contestar) y luego se edita el mensaje.
            responder(token, it, 5, {})
            png = mandar_precio(token, it, opts.get("item"))
            log("comando", nombre, opts, "con gráfico" if png else "sin gráfico")
            return
        elif nombre == "cartera":
            responder(token, it, 5, {"flags": 64})   # «pensando…»; 64 = solo lo ve quien lo escribe
            ruta = f"/webhooks/{it['application_id']}/{it['token']}/messages/@original"
            if es_dueno(token, it):
                e, png = embed_cartera()
            else:
                uid, visible = quien(it)
                c = P.leer(uid, visible)
                e, png = embed_cartera(c, f"💼 Cartera de {visible}" if visible else "💼 Tu cartera",
                                       "Apunta tu oro con `/oro` y lo que compres con `/compra`.")
            if png:
                http_archivo("PATCH", ruta, token, {"embeds": [e], "attachments": [
                    {"id": 0, "filename": "cartera.png"}]}, "cartera.png", png)
            else:
                http("PATCH", ruta, token, {"embeds": [e]})
            log("comando", nombre, opts)
            return
        elif nombre == "chollos":
            texto = resp_chollos()
        elif nombre == "ayuda":
            dueno = es_dueno(token, it)
            responder(token, it, 4, {"content": ayuda(dueno)[:1990], "flags": PRIVADO if dueno else 0})
            log("comando", nombre)
            return
        else:
            texto = "No conozco ese comando."
        responder(token, it, 4, {"content": texto[:1990]})
        log("comando", nombre, opts)
    except Exception:
        log("ERROR atendiendo", traceback.format_exc())
        aviso = {"content": "Algo ha fallado al buscar el dato. Prueba otra vez en un rato."}
        try:
            responder(token, it, 4, aviso)
        except Exception:
            try:   # ya se había contestado «pensando…»: se edita ese mensaje
                http("PATCH", f"/webhooks/{it['application_id']}/{it['token']}/messages/@original", token, aviso)
            except Exception:
                pass


# ---------------------------------------------------------------- Gateway

def sesion(token, app_id, url, registrados):
    ws = WS(url)
    hola = ws.recv()
    intervalo = hola["d"]["heartbeat_interval"] / 1000
    est = {"seq": None, "ack": True, "vivo": True}

    def latido():
        time.sleep(intervalo * random.random())
        while est["vivo"]:
            if not est["ack"]:
                log("sin respuesta al latido: reconecto")
                ws.close()
                return
            est["ack"] = False
            try:
                ws.send({"op": 1, "d": est["seq"]})
            except OSError:
                return
            time.sleep(intervalo)

    threading.Thread(target=latido, daemon=True).start()
    ws.send({"op": 2, "d": {"token": token, "intents": 1,
                            "properties": {"os": "linux", "browser": "ahscan", "device": "ahscan"}}})
    try:
        while True:
            m = ws.recv()
            if m.get("s") is not None:
                est["seq"] = m["s"]
            op = m.get("op")
            if op == 11:
                est["ack"] = True
            elif op == 1:
                ws.send({"op": 1, "d": est["seq"]})
            elif op in (7, 9):
                raise ConnectionError("Discord pide reconectar")
            elif op == 0:
                t = m.get("t")
                if t == "READY":
                    log("conectado como", m["d"]["user"]["username"])
                elif t == "GUILD_CREATE":
                    gid = m["d"]["id"]
                    if gid not in registrados:
                        http("PUT", f"/applications/{app_id}/guilds/{gid}/commands", token, COMANDOS)
                        registrados.add(gid)
                        log("comandos registrados en el servidor", m["d"].get("name"))
                elif t == "INTERACTION_CREATE":
                    threading.Thread(target=atender, args=(token, m["d"]), daemon=True).start()
    finally:
        est["vivo"] = False
        ws.close()


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "--grafico":   # bot.py --grafico ITEM salida.png
        png = grafico_item(sys.argv[2])
        if png:
            with open(sys.argv[3], "wb") as f:
                f.write(png)
        print(f"{len(png)} bytes" if png else "sin datos")
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "--probar":
        print(resp_precio(sys.argv[2]))
        print()
        print(json.dumps(embed_cartera()[0], ensure_ascii=False, indent=1))
        print()
        print(resp_chollos())
        print()
        print(json.dumps(resp_consumibles(), ensure_ascii=False, indent=1))
        return
    if len(sys.argv) >= 2 and sys.argv[1] == "--comandos":   # comprobar la lista de comandos sin Discord
        print(json.dumps(COMANDOS, ensure_ascii=False)[:3000])
        return
    token = A.leer_env().get("DISCORD_BOT_TOKEN")
    if not token:
        raise SystemExit("Falta DISCORD_BOT_TOKEN en el .env")
    app_id = http("GET", "/oauth2/applications/@me", token)["id"]
    url = http("GET", "/gateway/bot", token)["url"] + "/?v=10&encoding=json"
    log("aplicación", app_id)
    registrados = set()
    espera = 5
    while True:
        t0 = time.time()
        try:
            sesion(token, app_id, url, registrados)
        except Cerrado as e:
            log(str(e))
            if e.code in (4004, 4010, 4011, 4012, 4013, 4014):
                raise SystemExit(f"Error fatal del Gateway ({e.code}): revisa el token o el bot.")
        except Exception as e:  # noqa: BLE001
            log("conexión perdida:", e.__class__.__name__, e)
        # Discord corta la conexión cada pocas horas (normal): si la sesión ha durado, se reconecta
        # enseguida; la espera solo crece si falla una y otra vez nada más conectar.
        if time.time() - t0 > 60:
            espera = 2
        time.sleep(espera)
        espera = min(espera * 2, 120)


if __name__ == "__main__":
    main()
