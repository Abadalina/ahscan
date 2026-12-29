"""AHScan — aplicación de escritorio para exportar y analizar los escaneos de la casa de subastas.

Doble clic en "AHScan App.bat" (o en este archivo) para abrirla.
Usa solo Python estándar (tkinter), no hace falta instalar nada más.
"""
import contextlib
import glob
import io
import os
import statistics
import sys
import threading
import tkinter as tk
from collections import defaultdict
from tkinter import messagebox, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ahscan_export as exp  # noqa: E402
import cartera_datos as cartera  # noqa: E402

CSV_PATH = os.path.join(HERE, "historico.csv")
FARM_PATH = os.path.join(HERE, "farmeo.csv")
import ahscan_vps as vps  # noqa: E402
API_PATH = vps.API_CACHE
DAYS_API = int(os.environ.get("AHSCAN_DIAS", "7"))  # días de datos de la API que carga la app
AH_CUT = 0.05
AUTO_EXPORT_MS = 60 * 60 * 1000   # exportación automática cada hora mientras la app esté abierta

C = {
    "bg": "#0f1217", "side": "#0b0d11", "panel": "#171b22", "panel2": "#212731", "line": "#262c36", "line2": "#3a4250",
    "fg": "#eef1f5", "dim": "#8d96a5", "gold": "#f4b942", "green": "#4fca8d", "red": "#f2686f", "sel": "#2b3342",
}
FONT = "Segoe UI"
ICON = "Segoe MDL2 Assets"   # iconos que trae Windows


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------

def gold(copper):
    if copper is None:
        return "-"
    copper = int(round(copper))
    neg = copper < 0
    copper = abs(copper)
    g, rest = divmod(copper, 10000)
    s, c = divmod(rest, 100)
    if g:
        txt = f"{g:,}g {s:02d}s".replace(",", ".")
    elif s:
        txt = f"{s}s {c:02d}c"
    else:
        txt = f"{c}c"
    return ("-" if neg else "") + txt


def fmt_int(n):
    return f"{n:,}".replace(",", ".")


def load_drops(path):
    """Lee farmeo.csv (separado por ';', editable en Excel). Acepta 5,6 o 5.6 en el %."""
    import csv
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            try:
                rows.append({"mob": r["mob"].strip(), "zona": (r.get("zona") or "").strip(),
                             "nivel": (r.get("nivel") or "").strip(), "item_id": int(r["item_id"]),
                             "item": (r.get("item") or "").strip(),
                             "drop_pct": float(str(r["drop_pct"]).replace(",", ".").replace("%", "")),
                             "notas": (r.get("notas") or "").strip()})
            except (KeyError, TypeError, ValueError):
                continue  # fila incompleta: se ignora
    return rows


# --------------------------------------------------------------------------
# Datos y análisis
# --------------------------------------------------------------------------

class Data:
    def __init__(self, path, api_path=None, api_days=DAYS_API):
        self.names = {}
        self.api_path = api_path
        self._full = {}   # iid -> histórico completo (se lee del CSV de la API solo al pedirlo)
        self._pares = None
        self._norm, self._desde = {}, None   # precio normal de cada ítem (se calcula al pedirlo)
        self.realm = ""
        self.source = {}  # (fecha, hora) -> "addon" | "api"
        scans, fotos = defaultdict(dict), set()     # fotos: todas las descargas de la API, también las de antes de api_days
        try:
            self._leer_cache(path, api_path, api_days, scans, fotos)
        except Exception as ex:  # noqa: BLE001 - la caché solo es para ir rápido: sin ella se leen los CSV enteros
            print(f"caché: {ex.__class__.__name__}: {ex}", file=sys.stderr)
            self.names, self.realm, self.source = {}, "", {}
            scans.clear()
            fotos.clear()
            self._leer_csv(path, api_path, api_days, scans, fotos)
        self.n_api = sum(1 for v in self.source.values() if v == "api")
        self.n_addon = len(self.source) - self.n_api
        self.n_api_total = len(fotos)
        self.scans = dict(sorted(scans.items()))
        self.keys = list(self.scans)
        self.last = self.scans[self.keys[-1]] if self.keys else {}
        self.prev = self.scans[self.keys[-2]] if len(self.keys) >= 2 else None

    def _leer_cache(self, path, api_path, api_days, scans, fotos):
        import time as _t
        from datetime import datetime
        import cache_datos
        if os.path.exists(path):
            with cache_datos.Cache(path) as c:
                self.names = c.nombres
                for k, items in c.fotos():
                    f, h, reino, faccion = k.split("|")
                    self.realm = f"{reino} ({faccion})"
                    self.source[(f, h)] = "addon"
                    scans[(f, h)].update(items)
        if api_path and os.path.exists(api_path):
            with cache_datos.Cache(api_path, api=True) as c:
                fotos.update(int(k) for k in c.claves())
                for iid, n in c.nombres.items():      # los nombres del addon (inglés) tienen prioridad
                    if n and iid not in self.names:
                        self.names[iid] = n
                for k, items in c.fotos(desde=int(_t.time() - api_days * 86400)):
                    d = datetime.fromtimestamp(int(k))
                    key = (f"{d:%Y-%m-%d}", f"{d:%H:%M:%S}")
                    self.source[key] = "api"
                    scans[key].update(items)

    def _leer_csv(self, path, api_path, api_days, scans, fotos):
        """Lo mismo leyendo los CSV enteros (lento): por si la caché falla."""
        import csv
        from datetime import datetime
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    iid = int(r["item_id"])
                    self.names[iid] = r["nombre"]
                    self.realm = f'{r["reino"]} ({r["faccion"]})'
                    key = (r["fecha"], r["hora"])
                    self.source[key] = "addon"
                    scans[key][iid] = (
                        int(r["precio_min"]) if r["precio_min"] else None,
                        int(r["precio_mediana"]) if r["precio_mediana"] else None,
                        int(r["cantidad"] or 0),
                        int(r["subastas"] or 0),
                    )
        # Snapshots de la API (cada hora, bajados del VPS). Nombres del addon (inglés) tienen prioridad.
        if api_path and os.path.exists(api_path):
            import time as _t
            cutoff = _t.time() - api_days * 86400
            keycache = {}
            with open(api_path, encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    ts = int(r["ts"])
                    fotos.add(ts)
                    if ts < cutoff:
                        continue
                    key = keycache.get(ts)
                    if key is None:
                        d = datetime.fromtimestamp(ts)
                        key = keycache[ts] = (f"{d:%Y-%m-%d}", f"{d:%H:%M:%S}")
                        self.source[key] = "api"
                    iid = int(r["item_id"])
                    if iid not in self.names and r["nombre"]:
                        self.names[iid] = r["nombre"]
                    scans[key][iid] = (int(r["min"]) if r["min"] else None,
                                       int(r["median"]) if r["median"] else None,
                                       int(r["qty"] or 0), int(r["listings"] or 0))

    def name(self, iid):
        return self.names.get(iid, str(iid))

    def summary(self):
        last = self.last
        return {
            "escaneos": len(self.keys),
            "ultimo": f"{self.keys[-1][0]}  {self.keys[-1][1][:5]}" if self.keys else "-",
            "items": len(last),
            "subastas": sum(v[3] for v in last.values()),
            "valor": sum(v[0] * v[2] for v in last.values() if v[0]),
        }

    def normal(self, iid, minimo=12):
        """Precio normal: el mínimo habitual (el de en medio de los mínimos de los últimos 7 días, o desde
        «media_desde» si el juego ha cambiado). None con menos de `minimo` fotos."""
        if self._desde is None:
            self._desde = leer_json("avisos.json").get("media_desde") or ""
        if iid not in self._norm:
            v = [x[0] for k, items in self.scans.items() if k[0] >= self._desde and (x := items.get(iid)) and x[0]]
            self._norm[iid] = (statistics.median(v), len(v)) if v else (None, 0)
        n, fotos = self._norm[iid]
        return n if fotos >= minimo else None

    def opportunities(self, min_subs=10):
        """Lo que está ahora por debajo de su mínimo habitual lo bastante para ganar el margen de tus reglas."""
        margen, rows = leer_json("reglas.json").get("margen_min", 0.15), []
        for iid, (mn, _, q, s) in self.last.items():
            nor = self.normal(iid) if mn and s >= min_subs else None
            if nor:
                margin = nor * (1 - AH_CUT) - mn
                if margin >= margen * mn:
                    rows.append((iid, self.name(iid), mn, nor, margin, margin / mn, s, q))
        rows.sort(key=lambda r: r[4], reverse=True)
        return rows

    def movement(self):
        """Lo que más oro mueve en 24 h: ventas estimadas por el VPS, sin las subastas canceladas. Solo materiales y
        consumibles: en el equipo no se puede distinguir una venta de una cancelación."""
        import json
        try:
            with open(vps.VENTAS, encoding="utf-8") as f:
                v = json.load(f)
        except (OSError, ValueError):
            return []
        rows = []
        for iid, n in v["items"].items():
            iid = int(iid)
            cur = self.last.get(iid)
            if n and cur and cur[0]:
                rows.append((iid, self.name(iid), n, round(n / v["horas"]), cur[2], n * cur[0], cur[0]))
        rows.sort(key=lambda r: r[5], reverse=True)
        return rows

    def volume(self):
        rows = []
        for iid, (mn, _, q, s) in self.last.items():
            rows.append((iid, self.name(iid), q, s, mn, (mn or 0) * q))
        rows.sort(key=lambda r: r[5], reverse=True)
        return rows

    def history(self, iid):
        out = []
        for k, items in self.scans.items():
            v = items.get(iid)
            out.append((k, v[0] if v else None, v[1] if v else None, v[2] if v else 0))
        return out

    def history_since(self, iid, days=None):
        """[(datetime, min, mediana, cantidad)] desde hace `days` días (None = todo).
        Hasta DAYS_API usa lo ya cargado; para más, lee una vez del CSV de la API solo este ítem."""
        from datetime import datetime, timedelta
        rows = {}
        for (f, h), items in self.scans.items():
            v = items.get(iid)
            if v:
                rows[datetime.fromisoformat(f"{f} {h}")] = (v[0], v[1], v[2])
        if (days is None or days > DAYS_API) and self.api_path and os.path.exists(self.api_path):
            if iid not in self._full:
                import csv
                pref, full = f",{iid},", []
                with open(self.api_path, encoding="utf-8", newline="") as fh:
                    next(fh, None)
                    for line in fh:
                        if pref in line[:24]:   # filtro rápido antes de parsear
                            r = next(csv.reader([line]))
                            if r[1] == str(iid):
                                full.append((datetime.fromtimestamp(int(r[0])), int(r[3]) if r[3] else None,
                                             int(r[4]) if r[4] else None, int(r[5] or 0)))
                self._full[iid] = full
            for t, mn, md, q in self._full[iid]:
                rows.setdefault(t, (mn, md, q))
        out = sorted((t, *v) for t, v in rows.items())
        if days is not None and out:
            lim = out[-1][0] - timedelta(days=days)
            out = [r for r in out if r[0] >= lim]
        return out

    def ultimas(self, horas=None):
        """Claves de los escaneos de las últimas `horas` (None = todos), contando desde el último."""
        from datetime import datetime, timedelta
        if not horas or not self.keys:
            return self.keys
        lim = datetime.strptime(" ".join(self.keys[-1]), "%Y-%m-%d %H:%M:%S") - timedelta(hours=horas - 1)
        lim = (f"{lim:%Y-%m-%d}", f"{lim:%H}:00:00")     # horas enteras: que ayer a las 00 no se mezcle con hoy
        return [k for k in self.keys if k >= lim]

    def hours_available(self, horas=None):
        return sorted({int(h[:2]) for _, h in self.ultimas(horas)})

    def _por_orden(self, filas, horas):
        """Con `horas`, de la más antigua a la de ahora; si no, de 0 a 23."""
        fin = int(self.keys[-1][1][:2])
        return sorted(filas, key=lambda r: (r[0] - fin - 1) % 24 if horas else r[0])

    def days_loaded(self):
        return len({f for f, _ in self.keys})

    def best_hours(self, horas=None):
        """% del precio mínimo por hora respecto a la media de cada ítem (mediana entre ítems).
        horas=None → todos los datos cargados; horas=24 → solo las últimas 24 horas."""
        if len(self.hours_available(horas)) < 4:
            return None
        common = sorted((iid for iid, v in self.last.items() if v[3] >= 10 and v[0]),
                        key=lambda i: self.last[i][3], reverse=True)[:800]
        by_item = defaultdict(lambda: defaultdict(list))
        for k in self.ultimas(horas):
            items, hh = self.scans[k], int(k[1][:2])
            for iid in common:
                v = items.get(iid)
                if v and v[0]:
                    by_item[iid][hh].append(v[0])
        ratios = defaultdict(list)
        for hh in by_item.values():
            allp = [x for v in hh.values() for x in v]
            avg = statistics.mean(allp)
            for h, v in hh.items():
                ratios[h].append(statistics.mean(v) / avg)
        return self._por_orden([(h, (statistics.median(r) - 1) * 100) for h, r in ratios.items()], horas)

    def item_hours(self, iid, horas=None):
        by_h = defaultdict(list)
        for k in self.ultimas(horas):
            v = self.scans[k].get(iid)
            if v and v[0]:
                by_h[int(k[1][:2])].append(v[0])
        if len(by_h) < 2:
            return None
        return self._por_orden([(h, statistics.mean(v)) for h, v in by_h.items()], horas)

    def sold_per_hour(self, iid):
        """Unidades que desaparecen por hora (pares de escaneos separados como mucho 3 h)."""
        if self._pares is None:      # las parejas valen para todos los ítems: se calculan una vez
            from datetime import datetime
            t = [datetime.fromisoformat(" ".join(k)) for k in self.keys]
            self._pares = [(self.scans[a], self.scans[b], (tb - ta).total_seconds() / 3600)
                           for a, b, ta, tb in zip(self.keys, self.keys[1:], t, t[1:])
                           if 0 < (tb - ta).total_seconds() <= 3 * 3600]
        gone, hours = 0, 0.0
        for sa, sb, h in self._pares:
            hours += h
            pa, pb = sa.get(iid), sb.get(iid)
            if pa:
                gone += max(0, pa[2] - (pb[2] if pb else 0))
        return gone / hours if hours else None

    def farm(self, drops):
        """drops: filas de farmeo.csv. Devuelve (mobs, detalle) con el valor neto por mob."""
        by_mob = {}
        for r in drops:
            k = (r["mob"], r["zona"])
            by_mob.setdefault(k, {"nivel": r["nivel"], "items": []})["items"].append(r)
        mobs, detail = [], {}
        for i, ((mob, zona), m) in enumerate(by_mob.items()):
            total, rows, best = 0, [], (0, None, None)
            for r in m["items"]:
                iid, pct = r["item_id"], r["drop_pct"]
                cur = self.last.get(iid)
                mn = cur[0] if cur and cur[0] else None
                val = mn * (1 - AH_CUT) * pct / 100 if mn else 0
                sph = self.sold_per_hour(iid)
                total += val
                rows.append((iid, self.name(iid) if iid in self.names else r["item"], f"{pct:g}%",
                             round(100 / pct) if pct else None, mn, val or None,
                             None if sph is None else round(sph), cur[2] if cur else 0, r["notas"]))
                if val >= best[0]:
                    best = (val, rows[-1][1], sph)
            detail[i] = rows
            mobs.append((i, mob, zona, m["nivel"], total or None, best[1],
                         None if best[2] is None else round(best[2]), total * 100 or None))
        mobs.sort(key=lambda r: r[4] or 0, reverse=True)
        return mobs, detail

    def search(self, text):
        t = text.lower().strip()
        res = [(iid, n) for iid, n in self.names.items() if t in n.lower()] if t else []
        res.sort(key=lambda r: (not r[1].lower().startswith(t), -(self.last.get(r[0], (0, 0, 0, 0))[3])))
        return res[:300]


# --------------------------------------------------------------------------
# Componentes visuales
# --------------------------------------------------------------------------

K = 1.0                      # escala de la pantalla (1.25 = 125 %); la fija App al arrancar
_esquinas = {}               # (radio, color, fondo) -> las 4 imágenes de esquina suavizadas
ICO = {"inicio": "", "chollos": "", "vendido": "", "mercado": "", "farmeo": "",
       "buscar": "", "horas": "", "recargar": "", "exportar": "", "editar": "",
       "cartera": "\ue8c7", "mas": "\ue710", "deshacer": "\ue7a7"}


def px(n):
    return int(round(n * K))


def mezcla(a, b, t):
    """Color entre a (t=0) y b (t=1)."""
    ca, cb = ([int(x[i:i + 2], 16) for i in (1, 3, 5)] for x in (a, b))
    return "#%02x%02x%02x" % tuple(round(u + (v - u) * t) for u, v in zip(ca, cb))


def esquinas(radio, color, fondo):
    """Cuatro imágenes (arriba-izq, arriba-der, abajo-izq, abajo-der) con el borde redondo suavizado."""
    k = (radio, color, fondo)
    if k not in _esquinas:
        N, pix = 4, []
        for y in range(radio):
            fila = []
            for x in range(radio):
                dentro = sum((radio - x - (i + .5) / N) ** 2 + (radio - y - (j + .5) / N) ** 2 <= radio * radio
                             for i in range(N) for j in range(N))
                fila.append(mezcla(fondo, color, dentro / (N * N)))
            pix.append(fila)
        out = []
        for fv, fh in ((0, 0), (0, 1), (1, 0), (1, 1)):
            filas = [f[::-1] if fh else f for f in (pix[::-1] if fv else pix)]
            im = tk.PhotoImage(width=radio, height=radio)
            im.put(" ".join("{" + " ".join(f) + "}" for f in filas))
            out.append(im)
        _esquinas[k] = out
    return _esquinas[k]


class Panel(tk.Frame):
    """Marco con esquinas redondeadas. El contenido va en .body."""

    def __init__(self, master, color=None, fondo=None, radio=12, pad=(16, 14)):
        self.color, self.fondo, self.radio = color or C["panel"], fondo or C["bg"], px(radio)
        super().__init__(master, bg=self.color)
        self.body = tk.Frame(self, bg=self.color)
        self.body.pack(fill="both", expand=True, padx=px(pad[0]), pady=px(pad[1]))
        self._c = []
        for (rx, ry, an) in ((0, 0, "nw"), (1, 0, "ne"), (0, 1, "sw"), (1, 1, "se")):
            lb = tk.Label(self, bd=0, highlightthickness=0, padx=0, pady=0)
            lb.place(relx=rx, rely=ry, anchor=an)
            self._c.append(lb)
        self.pintar(self.color)

    def pintar(self, color):
        self.color = color
        self.configure(bg=color)
        self.body.configure(bg=color)
        for lb, im in zip(self._c, esquinas(self.radio, color, self.fondo)):
            lb.configure(image=im)


class Boton(Panel):
    def __init__(self, master, texto, cmd, icono=None, primario=False, fondo=None, pequeno=False):
        self.base = C["gold"] if primario else C["panel2"]
        self.encima = mezcla(self.base, "#ffffff", .18 if primario else .08)
        self.fg = "#1b1405" if primario else C["fg"]
        super().__init__(master, self.base, fondo, radio=8, pad=(10, 4) if pequeno else (14, 7))
        self.cmd, self.activo = cmd, True
        self.partes = []
        if icono:
            lb = tk.Label(self.body, text=ICO[icono], font=(ICON, 10), bg=self.base, fg=self.fg)
            lb.pack(side="left", padx=(0, px(8)))
            self.partes.append(lb)
        self.lbl = tk.Label(self.body, text=texto, font=(FONT, 9 if pequeno else 10, "bold"), bg=self.base, fg=self.fg)
        self.lbl.pack(side="left")
        self.partes.append(self.lbl)
        for w in (self, self.body, *self.partes, *self._c):
            w.configure(cursor="hand2")
            w.bind("<Enter>", lambda e: self.activo and self._fondo(self.encima))
            w.bind("<Leave>", lambda e: self._fondo(self.base))
            w.bind("<Button-1>", lambda e: self.activo and self.cmd())

    def _fondo(self, c):
        self.pintar(c)
        for p in self.partes:
            p.configure(bg=c)

    def habilitar(self, si, texto=None):
        self.activo = si
        for p in self.partes:
            p.configure(fg=self.fg if si else mezcla(self.fg, self.base, .5))
        if texto:
            self.lbl.configure(text=texto)

    def marcar(self, si):
        """Como botón de elegir: encendido o apagado."""
        self.base = C["gold"] if si else C["panel2"]
        self.encima = mezcla(self.base, "#ffffff", .12)
        self.fg = "#1b1405" if si else C["dim"]
        for p in self.partes:
            p.configure(fg=self.fg)
        self._fondo(self.base)


class Opciones(tk.Frame):
    """Fila de botones de los que solo hay uno encendido."""

    def __init__(self, master, opciones, valor, cmd, fondo):
        super().__init__(master, bg=fondo)
        self.valor, self.cmd, self.bts = valor, cmd, {}
        for o in opciones:
            b = Boton(self, o, lambda o=o: self.elegir(o), fondo=fondo, pequeno=True)
            b.pack(side="left", padx=(0, px(6)))
            self.bts[o] = b
            b.marcar(o == valor)

    def get(self):
        return self.valor

    def elegir(self, o):
        self.valor = o
        for k, b in self.bts.items():
            b.marcar(k == o)
        self.cmd()


class Campo(Panel):
    """Caja de texto redondeada con icono y texto de ayuda."""

    def __init__(self, master, ayuda, al_cambiar, fondo=None, ancho=26):
        super().__init__(master, C["panel2"], fondo, radio=8, pad=(10, 7))
        tk.Label(self.body, text=ICO["buscar"], font=(ICON, 9), bg=C["panel2"], fg=C["dim"]).pack(side="left")
        self.ayuda, self.vacio, self.al_cambiar = ayuda, True, al_cambiar
        self.e = tk.Entry(self.body, width=ancho, bd=0, bg=C["panel2"], fg=C["dim"], insertbackground=C["fg"],
                          font=(FONT, 10), highlightthickness=0)
        self.e.pack(side="left", fill="x", expand=True, padx=(px(8), 0))
        self.e.insert(0, ayuda)
        self.e.bind("<FocusIn>", self._entra)
        self.e.bind("<FocusOut>", self._sale)
        self.e.bind("<KeyRelease>", self._tecla)
        self.e.bind("<Escape>", lambda ev: self.poner(""))
        self._antes = ""

    def _tecla(self, _):
        if self.get() != self._antes:    # flechas, Intro o Ctrl no cambian el texto
            self._antes = self.get()
            self.al_cambiar()

    def _entra(self, _):
        if self.vacio:
            self.e.delete(0, "end")
            self.e.configure(fg=C["fg"])
            self.vacio = False

    def _sale(self, _):
        if not self.e.get():
            self.e.configure(fg=C["dim"])
            self.e.insert(0, self.ayuda)
            self.vacio = True

    def get(self):
        return "" if self.vacio else self.e.get()

    def poner(self, t):
        if t:
            self._antes = t
        self._entra(None)
        self.e.delete(0, "end")
        self.e.insert(0, t)
        if not t and self.e.focus_get() is not self.e:
            self._sale(None)


class Barra(tk.Canvas):
    """Barra de desplazamiento fina."""

    def __init__(self, master, cmd, fondo):
        super().__init__(master, width=px(8), height=1, bg=fondo, highlightthickness=0, bd=0)
        self.cmd, self.a, self.b, self.y0 = cmd, 0.0, 1.0, None
        self.bind("<Configure>", lambda e: self._pinta())
        self.bind("<Button-1>", self._click)
        self.bind("<B1-Motion>", self._mueve)

    def set(self, a, b):
        self.a, self.b = float(a), float(b)
        self._pinta()

    def _pinta(self):
        self.delete("all")
        if self.b - self.a >= 1:
            return
        w, h = self.winfo_width(), self.winfo_height()
        y0 = min(self.a * h, h - px(28))
        y1 = max(self.b * h, y0 + px(28))
        r = max(2, w - px(3))
        self.create_line(w / 2, y0 + r, w / 2, y1 - r, width=r, fill=C["line2"], capstyle="round")

    def _click(self, e):
        h = max(1, self.winfo_height())
        if not self.a * h <= e.y <= max(self.b * h, self.a * h + px(28)):
            self.cmd("moveto", max(0, e.y / h - (self.b - self.a) / 2))
        self.y0 = (e.y, self.a)

    def _mueve(self, e):
        if self.y0:
            self.cmd("moveto", max(0, self.y0[1] + (e.y - self.y0[0]) / max(1, self.winfo_height())))


class Table(tk.Frame):
    """Tabla con columnas ordenables y filtro por nombre. cols: (id, título, ancho, tipo) tipo = text|gold|int|pct.
    Las filas se van pintando según bajas, así abre al instante aunque haya miles."""
    LOTE = 150

    def __init__(self, master, cols, on_open=None, alto=None):
        super().__init__(master, bg=C["panel"])
        self.cols, self.on_open = cols, on_open
        self.todas, self.rows, self.pintadas, self.filtro = [], [], 0, ""
        self.sort_col, self.sort_rev, self._hover = None, True, None
        self.tree = ttk.Treeview(self, columns=[c[0] for c in cols], show="headings", selectmode="browse",
                                 **({"height": alto} if alto else {}))
        for cid, title, width, kind in cols:
            an = "w" if kind == "text" else "e"
            self.tree.heading(cid, text=self._sep(cid, title), anchor=an, command=lambda c=cid: self.sort(c))
            self.tree.column(cid, width=px(width), minwidth=px(50), anchor=an, stretch=kind == "text")
        self.sb = Barra(self, self.tree.yview, C["panel"])
        self.tree.configure(yscrollcommand=self._scroll)
        self.sb.pack(side="right", fill="y", padx=(px(4), 0))
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("hover", background=C["panel2"])
        self.tree.bind("<Double-1>", self._open)
        self.tree.bind("<Return>", self._open)
        self.tree.bind("<Motion>", lambda e: self._marca(self.tree.identify_row(e.y) or None))
        self.tree.bind("<Leave>", lambda e: self._marca(None))

    def _sep(self, cid, t):
        """Aire entre una columna de números y la de texto que va a su derecha."""
        i = next(i for i, c in enumerate(self.cols) if c[0] == cid)
        return f"     {t}" if i and self.cols[i][3] == "text" and self.cols[i - 1][3] != "text" else t

    def set_rows(self, rows):
        """rows: lista de (iid, valores...) en el orden de cols."""
        self.todas = list(rows)
        if self.sort_col:
            self._ordena()
        self._render()

    def filtrar(self, texto):
        t = texto.lower().strip()
        if t != self.filtro:
            self.filtro = t
            self._render()

    def _fmt(self, v, kind):
        if v is None:
            return "–"
        if kind == "gold":
            return gold(v)
        if kind == "int":
            return fmt_int(v)
        if kind == "pct":
            return f"{v * 100:+.0f}%" if v < 0 else f"{v * 100:.0f}%"
        return v

    def _render(self):
        self._hover = None
        self.tree.delete(*self.tree.get_children())
        self.rows = [r for r in self.todas if self.filtro in str(r[1]).lower()] if self.filtro else self.todas
        self.pintadas = 0
        self._mas()
        self.tree.yview_moveto(0)

    def _mas(self):
        fin = min(len(self.rows), self.pintadas + self.LOTE)
        for i in range(self.pintadas, fin):
            r = self.rows[i]
            self.tree.insert("", "end", iid=str(i), values=[self._sep(c[0], self._fmt(v, c[3]))
                                                            for v, c in zip(r[1:], self.cols)])
        self.pintadas = fin

    def _scroll(self, a, b):
        self.sb.set(a, b)
        if float(b) > .9 and self.pintadas < len(self.rows):
            self.after_idle(self._mas)

    def _marca(self, it):
        if it == self._hover:
            return
        if self._hover and self.tree.exists(self._hover):
            self.tree.item(self._hover, tags=())
        self._hover = it
        if it:
            self.tree.item(it, tags=("hover",))

    def _ordena(self):
        idx = [c[0] for c in self.cols].index(self.sort_col) + 1

        def key(r):
            v = r[idx]
            return (1, 0) if v is None else (0, v.lower() if isinstance(v, str) else v)
        self.todas.sort(key=key, reverse=self.sort_rev)
        if self.sort_rev:  # None siempre al final
            self.todas.sort(key=lambda r: r[idx] is None)

    def sort(self, cid):
        i = [c[0] for c in self.cols].index(cid)
        self.sort_rev = not self.sort_rev if self.sort_col == cid else self.cols[i][3] != "text"
        self.sort_col = cid
        for c, title, _, _ in self.cols:
            self.tree.heading(c, text=self._sep(c, title) + ((" ↓" if self.sort_rev else " ↑") if c == cid else ""))
        self._ordena()
        self._render()

    def elegida(self):
        sel = self.tree.selection()
        return self.rows[int(sel[0])] if sel else None

    def _open(self, e):
        if e.type == tk.EventType.ButtonPress and self.tree.identify_region(e.x, e.y) != "cell":
            return
        r = self.elegida()
        if r and self.on_open:
            self.on_open(r[0])


class Chart(tk.Canvas):
    """Gráfico de líneas o barras; al pasar el ratón enseña los valores del punto."""

    def __init__(self, master, fondo=None, **kw):
        self.fondo = fondo or C["panel"]
        super().__init__(master, bg=self.fondo, highlightthickness=0, **kw)
        self.spec, self.geo = None, None
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self.delete("hover"))

    def lines(self, labels, series, money=True, title=""):
        self.spec = ("lines", labels, series, money, title)
        self.redraw()

    def bars(self, labels, values, title="", money=False, signed=True, marca=None):
        self.spec = ("bars", labels, values, money, title, signed, marca)
        self.redraw()

    def message(self, text):
        self.spec = ("msg", text)
        self.redraw()

    def redraw(self):
        self.delete("all")
        self.geo = None
        if not self.spec:
            return
        w, h = self.winfo_width(), self.winfo_height()
        if w < 50 or h < 50:
            return
        if self.spec[0] == "msg":
            self.create_text(w / 2, h / 2, text=self.spec[1], fill=C["dim"], font=(FONT, 10), width=w - px(60),
                             justify="center")
            return
        L, R, T, B = px(70), px(12), px(36), px(26)
        pw, ph = w - L - R, h - T - B
        self.create_text(0, px(11), text=self.spec[4], fill=C["fg"], anchor="w", font=(FONT, 10, "bold"))
        (self._lineas if self.spec[0] == "lines" else self._barras)(w, h, L, T, pw, ph)

    def _lineas(self, w, h, L, T, pw, ph):
        _, labels, series, money, _ = self.spec
        vals = [v for _, _, data in series for v in data if v is not None]
        if not vals:
            self.create_text(w / 2, h / 2, text="Sin datos de precio", fill=C["dim"], font=(FONT, 10))
            return
        lo, hi = min(vals), max(vals)
        if lo == hi:
            lo, hi = lo * 0.9, hi * 1.1 + 1
        pad = (hi - lo) * 0.1
        lo, hi = max(0, lo - pad), hi + pad
        n = len(labels)

        def X(i):
            return L + (pw * i / (n - 1) if n > 1 else pw / 2)

        def Y(v):
            return T + ph - (v - lo) / (hi - lo) * ph
        name, color, data = series[0]   # relleno suave bajo la primera serie
        pts = [(X(i), Y(v)) for i, v in enumerate(data) if v is not None]
        if len(pts) >= 2:
            self.create_polygon(pts[0][0], T + ph, *[c for p in pts for c in p], pts[-1][0], T + ph,
                                fill=mezcla(self.fondo, color, .10), outline="")
        for k in range(5):
            v = lo + (hi - lo) * k / 4
            self.create_line(L, Y(v), L + pw, Y(v), fill=C["line"], dash=(2, 4) if k else ())
            self.create_text(L - px(10), Y(v), text=gold(v) if money else fmt_int(v), fill=C["dim"], anchor="e",
                             font=(FONT, 8))
        cada = max(1, round(n / max(2, pw // px(90))))
        for i in range(0, n, cada):
            self.create_text(X(i), T + ph + px(14), text=labels[i], fill=C["dim"], font=(FONT, 8),
                             anchor="w" if i == 0 else ("e" if i == n - 1 else "center"))
        lx = w - px(12)
        for name, color, data in reversed(series):
            pts = [(X(i), Y(v)) for i, v in enumerate(data) if v is not None]
            if len(pts) >= 2:
                self.create_line(*[c for p in pts for c in p], fill=color, width=px(2), joinstyle="round",
                                 capstyle="round")
            if pts:
                x, y = pts[-1]
                r = px(4)
                self.create_oval(x - r, y - r, x + r, y + r, fill=color, outline=self.fondo, width=2)
            t = self.create_text(lx, px(11), text=name, fill=C["dim"], anchor="e", font=(FONT, 9))
            x0 = self.bbox(t)[0]
            self.create_oval(x0 - px(13), px(7), x0 - px(5), px(15), fill=color, outline="")
            lx = x0 - px(28)
        self.geo = (n, X, Y, T, ph, L, pw)

    def _barras(self, w, h, L, T, pw, ph):
        _, labels, values, money, _, signed, marca = self.spec
        if not values:
            return
        n, bw = len(values), pw / len(values)
        if signed:
            m = max(abs(v) for v in values) or 1
            lo, hi = -m, m
        else:
            # Precios: el eje no empieza en 0 para que se vea la diferencia entre horas.
            a, b = min(values), max(values)
            lo, hi = max(0, a - max((b - a) * .6, b * .02)), b + (b - a) * .05 + 1e-9

        def Y(v):
            return T + ph - (v - lo) / (hi - lo) * ph
        for k in range(3):
            v = lo + (hi - lo) * k / 2
            self.create_line(L, Y(v), L + pw, Y(v), fill=C["line"], dash=(2, 4))
            self.create_text(L - px(10), Y(v), text=gold(v) if money else f"{v:+.1f}%", fill=C["dim"], anchor="e",
                             font=(FONT, 8))
        zero = Y(0) if signed else T + ph
        mn, mx = min(values), max(values)
        for i, (lab, v) in enumerate(zip(labels, values)):
            x0, x1 = L + i * bw + bw * .16, L + (i + 1) * bw - bw * .16
            if signed:
                base = C["green"] if v < 0 else C["red"]
            else:
                base = C["green"] if v == mn else (C["red"] if v == mx else C["gold"])
            y = Y(v)
            self.create_rectangle(x0, min(y, zero), x1, max(y, zero), outline="",
                                  fill=base if v in (mn, mx) else mezcla(self.fondo, base, .5))
            if bw >= px(30) or i % 3 == 0:
                self.create_text((x0 + x1) / 2, T + ph + px(14), text=lab, font=(FONT, 8, "bold" if lab == marca else
                                 "normal"), fill=C["fg"] if lab == marca else C["dim"])
        self.geo = (n, lambda i: L + (i + .5) * bw, Y, T, ph, L, pw)

    def _motion(self, e):
        self.delete("hover")
        if not self.geo:
            return
        n, X, Y, T, ph, L, pw = self.geo
        if not (L - 8 <= e.x <= L + pw + 8 and T - 8 <= e.y <= T + ph + px(20)):
            return
        i = min(range(n), key=lambda k: abs(X(k) - e.x))
        x, labels, money = X(i), self.spec[1], self.spec[3]
        if self.spec[0] == "lines":
            self.create_line(x, T, x, T + ph, fill=C["dim"], dash=(2, 3), tags="hover")
            filas = [(nm, c, d[i]) for nm, c, d in self.spec[2]]
            for _, c, v in filas:
                if v is not None:
                    r = px(4)
                    self.create_oval(x - r, Y(v) - r, x + r, Y(v) + r, fill=c, outline=C["fg"], width=2, tags="hover")
        else:
            v = self.spec[2][i]
            filas = [("Precio" if money else "vs media", C["gold"] if money else (C["green"] if v < 0 else C["red"]), v)]
        an, al = px(150), px(26) + px(18) * len(filas)
        bx = x + px(14) if x + px(14) + an < L + pw + 8 else x - px(14) - an
        by = max(2, min(e.y - al / 2, T + ph - al))
        self.create_rectangle(bx, by, bx + an, by + al, fill=C["panel2"], outline=C["line2"], tags="hover")
        self.create_text(bx + px(10), by + px(13), text=labels[i], fill=C["dim"], anchor="w", font=(FONT, 8, "bold"),
                         tags="hover")
        for j, (nm, c, v) in enumerate(filas):
            yy = by + px(31) + j * px(18)
            t = "–" if v is None else (gold(v) if money else f"{v:+.1f}%")
            self.create_text(bx + px(10), yy, text=nm, fill=c, anchor="w", font=(FONT, 9), tags="hover")
            self.create_text(bx + an - px(10), yy, text=t, fill=C["fg"], anchor="e", font=(FONT, 9, "bold"),
                             tags="hover")


class Mini(tk.Canvas):
    """Gráfico diminuto de una línea."""

    def __init__(self, master, ancho, alto, fondo):
        super().__init__(master, width=px(ancho), height=px(alto), bg=fondo, highlightthickness=0)
        self.w, self.h = px(ancho), px(alto)

    def dibuja(self, vals, color):
        self.delete("all")
        vals = [v for v in vals if v]
        if len(vals) < 2:
            return
        lo, hi = min(vals), max(vals)
        d, m = (hi - lo) or 1, px(4)
        pts = [(m + (self.w - 2 * m) * i / (len(vals) - 1), self.h - m - (v - lo) / d * (self.h - 2 * m))
               for i, v in enumerate(vals)]
        plano = [c for p in pts for c in p]
        self.create_polygon(pts[0][0], self.h, *plano, pts[-1][0], self.h,
                            fill=mezcla(self["bg"], color, .12), outline="")
        self.create_line(*plano, fill=color, width=max(1, px(1.6)), joinstyle="round")


class Card(Panel):
    """Cifra destacada."""

    def __init__(self, master, title, grande=16):
        super().__init__(master, C["panel"], pad=(16, 11))
        tk.Label(self.body, text=title, bg=self.color, fg=C["dim"], font=(FONT, 9), padx=0).pack(anchor="w")
        self.value = tk.Label(self.body, text="–", bg=self.color, fg=C["fg"], font=(FONT, grande, "bold"), padx=0)
        self.value.pack(anchor="w")
        self.sub = tk.Label(self.body, text="", bg=self.color, fg=C["dim"], font=(FONT, 9), padx=0)

    def set(self, text, color=None, sub=None, sub_color=None):
        self.value.configure(text=text, fg=color or C["fg"])
        if sub is not None:
            self.sub.configure(text=sub, fg=sub_color or C["dim"])
            self.sub.pack(anchor="w")


# --------------------------------------------------------------------------
# Aplicación
# --------------------------------------------------------------------------

def panel_juego(carpeta):
    """Rehace AHScan_Data.lua (panel /aht del juego) con addon_datos.py. True si lo ha escrito."""
    import subprocess
    if not os.path.isdir(carpeta):
        return False
    p = subprocess.run([sys.executable, os.path.join(HERE, "addon_datos.py"), carpeta], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=180, creationflags=vps.NO_WINDOW,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip().splitlines()[-1:] or p.returncode)
    return "ítems →" in p.stdout


def leer_json(*ruta):
    import json
    try:
        with open(os.path.join(HERE, "trader", *ruta), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


class Entrada(Panel):
    """Caja de texto con título encima."""

    def __init__(self, master, titulo, valor="", ayuda="", al_cambiar=None):
        self.caja = tk.Frame(master, bg=C["panel"])
        tk.Label(self.caja, text=titulo, bg=C["panel"], fg=C["dim"], font=(FONT, 9), padx=0).pack(anchor="w")
        super().__init__(self.caja, C["panel2"], C["panel"], radio=8, pad=(10, 7))
        Panel.pack(self, fill="x", pady=(px(3), 0))
        self.e = tk.Entry(self.body, bd=0, bg=C["panel2"], fg=C["fg"], insertbackground=C["fg"], font=(FONT, 11),
                          highlightthickness=0)
        self.e.pack(fill="x")
        self.e.insert(0, valor)
        self.pista = tk.Label(self.caja, text=ayuda, bg=C["panel"], fg=C["dim"], font=(FONT, 8), padx=0)
        if ayuda:
            self.pista.pack(anchor="w")
        if al_cambiar:
            self.e.bind("<KeyRelease>", lambda ev: al_cambiar())

    def get(self):
        return self.e.get()

    def poner(self, t):
        self.e.delete(0, "end")
        self.e.insert(0, t)


class Dialogo(tk.Toplevel):
    """Ventana pequeña con campos. `aceptar` devuelve el texto a mostrar o lanza CarteraError."""

    def __init__(self, app, titulo, boton, aceptar):
        super().__init__(app)
        self.app, self.aceptar = app, aceptar
        self.title(titulo)
        self.configure(bg=C["panel"])
        self.resizable(False, False)
        self.transient(app)
        self.c = tk.Frame(self, bg=C["panel"])
        self.c.pack(fill="both", expand=True, padx=px(22), pady=px(18))
        tk.Label(self.c, text=titulo, bg=C["panel"], fg=C["fg"], font=(FONT, 14, "bold"), padx=0).pack(anchor="w")
        self.zona = tk.Frame(self.c, bg=C["panel"])
        self.zona.pack(fill="both", expand=True)
        self.err = tk.Label(self.c, text="", bg=C["panel"], fg=C["red"], font=(FONT, 9), justify="left", padx=0,
                            wraplength=px(380), anchor="w")
        pie = tk.Frame(self.c, bg=C["panel"])
        pie.pack(side="bottom", fill="x", pady=(px(16), 0))
        self.ok = Boton(pie, boton, self._ok, primario=True, fondo=C["panel"])
        self.ok.pack(side="right")
        Boton(pie, "Cancelar", self.destroy, fondo=C["panel"]).pack(side="right", padx=px(8))
        self.err.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())

    def mostrar(self, foco):
        self.update_idletasks()
        w, h = max(px(430), self.winfo_reqwidth()), self.winfo_reqheight()
        a = self.app
        x = a.winfo_rootx() + (a.winfo_width() - w) // 2
        y = a.winfo_rooty() + max(px(20), (a.winfo_height() - h) // 3)
        self.geometry(f"{w}x{h}+{x}+{y}")
        App._barra_oscura(self)
        self.grab_set()
        foco.e.focus_set()
        foco.e.select_range(0, "end")

    def campo(self, *a, **k):
        c = Entrada(self.zona, *a, **k)
        c.caja.pack(fill="x", pady=(px(12), 0))
        return c

    def opciones(self, ops, cmd=lambda: None):
        o = Opciones(self.zona, ops, ops[0], cmd, C["panel"])
        o.pack(anchor="w", pady=(px(10), 0))
        return o

    def nota(self):
        n = tk.Label(self.zona, text="", bg=C["panel"], fg=C["gold"], font=(FONT, 10, "bold"), padx=0, justify="left",
                     wraplength=px(380))
        n.pack(anchor="w", pady=(px(12), 0))
        return n

    def _ok(self):
        try:
            self.aceptar()
        except cartera.CarteraError as ex:
            self.err.configure(text=str(ex))
            self.update_idletasks()
            self.geometry(f"{self.winfo_width()}x{self.winfo_reqheight()}")
            return
        except OSError as ex:
            self.err.configure(text=f"No pude guardar: {ex}")
            return
        self.destroy()


def _precio_unidad(texto, modo, cant):
    v = cartera.leer_oro(texto)
    if v <= 0:
        raise cartera.CarteraError("El precio tiene que ser mayor que cero.")
    return v if modo == "Por unidad" else v / cant


class CarteraMixin:
    """Página «Mi cartera»: cambiar el oro y apuntar compras, ventas y cobros."""

    def _pag_cartera(self, f):
        self._deshacer, self._subiendo, self._otra_subida = [], False, False
        fila = tk.Frame(f, bg=C["bg"])
        fila.pack(fill="x")
        self.ccards = {}
        for i, (k, t) in enumerate([("oro", "Tu oro"), ("valor", "En cartera"), ("ganado", "Ganancia realizada"),
                                    ("cobrar", "Por cobrar")]):
            card = Card(fila, t)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(12), 0))
            fila.columnconfigure(i, weight=1, uniform="k")
            self.ccards[k] = card
        bot = tk.Frame(f, bg=C["bg"])
        bot.pack(fill="x", pady=px(12))
        for t, cmd, ico, prim in (("Cambiar oro", self._d_oro, "editar", True), ("Apuntar compra", self._d_compra, "mas", False),
                                  ("Apuntar venta", self._d_venta, "exportar", False),
                                  ("Me deben oro", self._d_cobro, "mas", False)):
            Boton(bot, t, cmd, ico, primario=prim).pack(side="left", padx=(0, px(8)))
        self.b_des = Boton(bot, "Deshacer", self._deshaz, "deshacer")
        self.b_des.pack(side="left")
        self.b_des.habilitar(False)

        cuerpo = tk.Frame(f, bg=C["bg"])
        cuerpo.pack(fill="both", expand=True)
        cuerpo.columnconfigure(0, weight=1)
        cuerpo.rowconfigure((0, 1), weight=1, uniform="r")
        p = Panel(cuerpo, pad=(14, 12))
        p.grid(row=0, column=0, sticky="nsew")
        b = tk.Frame(p.body, bg=C["panel"])
        b.pack(fill="x", pady=(0, px(6)))
        tk.Label(b, text="Tus posiciones", bg=C["panel"], fg=C["fg"], font=(FONT, 11, "bold"), padx=0).pack(side="left")
        for t, cmd in (("Quitar", self._quita), ("Corregir", self._d_editar), ("Vender", self._d_venta)):
            Boton(b, t, cmd, fondo=C["panel"], pequeno=True).pack(side="right", padx=(px(6), 0))
        self.t_pos = Table(p.body, [
            ("n", "Ítem", 150, "text"), ("q", "Uds", 55, "int"), ("pc", "Pagado", 80, "gold"),
            ("mn", "Mínimo", 80, "gold"), ("nor", "Normal", 80, "gold"), ("g", "Ganancia", 85, "gold"),
            ("d", "Vender desde", 115, "text")], on_open=self.open_item, alto=4)
        self.t_pos.pack(fill="both", expand=True)

        p = Panel(cuerpo, pad=(14, 12))
        p.grid(row=1, column=0, sticky="nsew", pady=(px(12), 0))
        b = tk.Frame(p.body, bg=C["panel"])
        b.pack(fill="x", pady=(0, px(4)))
        tk.Label(b, text="Últimos cambios", bg=C["panel"], fg=C["fg"], font=(FONT, 11, "bold"), padx=0).pack(side="left")
        self.subida = tk.Label(b, text="", bg=C["panel"], fg=C["dim"], font=(FONT, 9))
        self.subida.pack(side="right")
        self.t_cam = Table(p.body, [("f", "Fecha", 105, "text"), ("o", "Desde", 70, "text"), ("t", "Qué", 520, "text")],
                           alto=4)
        for c, w in (("f", 130), ("o", 90)):
            self.t_cam.tree.column(c, width=px(w), stretch=False)
        self.t_cam.pack(fill="both", expand=True)

        p = Panel(cuerpo, pad=(16, 12))
        p.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(px(12), 0))
        tk.Label(p.body, text="Por cobrar", bg=C["panel"], fg=C["fg"], font=(FONT, 11, "bold"), padx=0, width=20,
                 anchor="w").pack(anchor="w", pady=(0, px(6)))
        self.l_cob = tk.Frame(p.body, bg=C["panel"])
        self.l_cob.pack(fill="both", expand=True)
        self._pon_cartera()

    # Pintar ------------------------------------------------------------------
    def _pon_cartera(self):
        try:
            c = cartera.leer()
        except cartera.CarteraError as ex:
            self.subida.configure(text=str(ex), fg=C["red"])
            return
        d, filas, inv, val = self.data, [], 0, 0
        for k, p in c["posiciones"].items():
            cur = d.last.get(int(k)) if d and d.keys else None
            mn = cur[0] if cur else None
            nor = d.normal(int(k), 1) if d and d.keys else None
            coste = p["precio"] * 1e4 * p["cant"]
            ya = mn or nor   # si vendes ya: al mínimo de ahora; si nadie vende, al mínimo habitual
            neto = ya * (1 - AH_CUT) * p["cant"] if ya else None
            inv, val = inv + coste, val + (coste if neto is None else neto)
            v = p.get("vender_desde")
            filas.append((int(k), p["nombre"], p["cant"], p["precio"] * 1e4, mn, nor,
                          None if neto is None else neto - coste, f"{v[8:10]}/{v[5:7]}/{v[:4]}" if v else "ya"))
        self.t_pos.set_rows(filas)
        if len(filas) == 1:
            self.t_pos.tree.selection_set("0")
        oro, cobros = c.get("oro"), c.get("por_cobrar") or []
        real = sum(h.get("ganancia") or 0 for h in c["historial"]) * 1e4
        self.ccards["oro"].set("–" if oro is None else gold(oro * 1e4), C["gold"], "lo que tienes apuntado")
        g = val - inv
        self.ccards["valor"].set(gold(val) if filas else "Vacía", None,
                                 f"{'+' if g >= 0 else ''}{gold(g)} al vender ya" if filas else "sin posiciones",
                                 (C["green"] if g >= 0 else C["red"]) if filas else None)
        self.ccards["ganado"].set(gold(real), C["green"] if real > 0 else None, "ventas apuntadas")
        self.ccards["cobrar"].set(gold(sum(x.get("oro") or 0 for x in cobros) * 1e4), None,
                                  f"{len(cobros)} pendiente{'s' if len(cobros) != 1 else ''}" if cobros else "nadie te debe")
        nombres = d.names if d else {}
        # Lo anterior a esta página solo está en "historial"; lo nuevo, en "cambios" (con más detalle).
        cam = [(x["fecha"], x.get("origen", ""), x["texto"]) for x in c.get("cambios") or []]
        for h in c["historial"]:
            if not h.get("origen") and "precio" in h:
                n = h.get("nombre") or nombres.get(h["item"], h["item"])
                cam.append((h["fecha"], "consola", f"{h['tipo'].capitalize()}: {h['cant']} {n} a {gold(h['precio'] * 1e4)}"))
        cam = [x for _, x in sorted(enumerate(cam), key=lambda t: (t[1][0], t[0]), reverse=True)]
        self.t_cam.set_rows([(None, f"{a[8:10]}/{a[5:7]}/{a[2:4]} {a[11:]}", b, t) for a, b, t in cam])
        for wd in self.l_cob.winfo_children():
            wd.destroy()
        for x in cobros:
            b = Panel(self.l_cob, C["panel2"], C["panel"], radio=8, pad=(12, 10))
            b.pack(fill="x", pady=(0, px(8)))
            tk.Label(b.body, text=self._corta(x["quien"], 28), bg=C["panel2"], fg=C["fg"], font=(FONT, 10), padx=0).pack(anchor="w")
            f = x.get("desde") or ""
            tk.Label(b.body, text=gold(x["oro"] * 1e4) + (f"  ·  desde el {f[8:10]}/{f[5:7]}" if f else ""), bg=C["panel2"],
                     fg=C["gold"], font=(FONT, 9), padx=0).pack(anchor="w", pady=(0, px(8)))
            r = tk.Frame(b.body, bg=C["panel2"])
            r.pack(fill="x")
            Boton(r, "Cobrado", lambda x=x: self._cierra(x, True), primario=True, fondo=C["panel2"], pequeno=True).pack(side="left")
            q = tk.Label(r, text="Quitar", bg=C["panel2"], fg=C["dim"], font=(FONT, 9), cursor="hand2")
            q.pack(side="left", padx=(px(12), 0))
            q.bind("<Button-1>", lambda e, x=x: self._cierra(x, False))
        if not cobros:
            self._vacio(self.l_cob, "Nada pendiente")

    # Guardar y subir -----------------------------------------------------------
    def _cambia(self, hacer):
        """Lee la cartera del disco, aplica el cambio, guarda, repinta y la sube al servidor."""
        antes = cartera.texto_actual()
        c = cartera.leer()
        r = hacer(c)
        self._deshacer.append((antes, cartera.guardar(c)))
        self._tras_cambio()
        return r

    def _tras_cambio(self):
        self.b_des.habilitar(bool(self._deshacer))
        self._pon_cartera()
        if self._ult:
            self._pon_inicio(self._ult)
        self._sube()

    def _deshaz(self):
        if not self._deshacer:
            return
        antes, puesto = self._deshacer[-1]
        if cartera.texto_actual() != puesto or antes is None:
            self._deshacer.clear()
            self.b_des.habilitar(False)
            messagebox.showinfo("Deshacer", "La cartera ha cambiado desde otro sitio, así que no la deshago desde aquí.")
            return self._pon_cartera()
        self._deshacer.pop()
        cartera.restaurar(antes)
        self._tras_cambio()

    def _sube(self):
        if self._subiendo:             # al acabar la subida en curso, sube otra vez
            self._otra_subida = True
            return
        self._subiendo = True
        self.subida.configure(text="Guardado · subiendo al servidor…", fg=C["gold"])

        def work():
            try:
                if not vps.configurado():
                    raise vps.VpsError("falta la clave del servidor")
                vps.subir_cartera()
                r = (f"Guardado y subido al servidor a las {self._hoy():%H:%M}", C["green"])
            except Exception as ex:  # noqa: BLE001 - guardado está; la subida se reintenta al exportar
                r = (f"Guardado en el PC. Sin subir ({str(ex)[:40]}): se reintenta al exportar", C["red"])
            self.after(0, lambda: self._subida_fin(*r))
        threading.Thread(target=work, daemon=True).start()

    def _subida_fin(self, t, col):
        self._subiendo = False
        self.subida.configure(text=t, fg=col)
        if self._otra_subida:
            self._otra_subida = False
            self._sube()

    # Diálogos ------------------------------------------------------------------
    def _elegida_pos(self):
        r = self.t_pos.elegida()
        if not r:
            messagebox.showinfo("Mi cartera", "Elige primero una posición de la lista." if self.t_pos.rows else
                                "No tienes ninguna posición apuntada.")
            return None
        return r[0]

    def _d_oro(self):
        c = cartera.leer()
        g = Dialogo(self, "Cambiar tu oro", "Guardar",
                    lambda: self._cambia(lambda k, v=cartera.leer_oro(e.get()): cartera.poner_oro(k, v)))

        def pinta():
            try:
                e.pista.configure(text=f"= {cartera.txt(cartera.leer_oro(e.get()))}", fg=C["gold"])
            except cartera.CarteraError:
                e.pista.configure(text="Por ejemplo: 1022 · 1.022g 50s", fg=C["dim"])
        e = g.campo("Oro que tienes", cartera.txt(c["oro"]) if c["oro"] is not None else "", ayuda=" ", al_cambiar=pinta)
        pinta()
        inv = [(n.rsplit("-", 1)[-1], p) for n, p in leer_json("inventario.json").items() if p.get("oro")]
        if inv:
            tk.Label(g.zona, text="Lo que llevaban tus personajes en la última lectura del juego:", bg=C["panel"], fg=C["dim"],
                     font=(FONT, 9), padx=0).pack(anchor="w", pady=(px(12), 0))
            from datetime import datetime
            for n, p in inv:
                tk.Label(g.zona, text=f"{n}: {gold(p['oro'] * 1e4)}  ({datetime.fromtimestamp(p['t']):%d/%m %H:%M})", bg=C["panel"],
                         fg=C["fg"], font=(FONT, 9), padx=0).pack(anchor="w")
            tot = sum(p["oro"] for _, p in inv)
            Boton(g.zona, f"Usar la suma: {gold(tot * 1e4)}", lambda: (e.poner(cartera.txt(tot)), pinta()), fondo=C["panel"],
                  pequeno=True).pack(anchor="w", pady=(px(8), 0))
        g.mostrar(e)

    def _d_compra(self):
        if not self.data:
            return messagebox.showinfo("Mi cartera", "Espera a que se carguen los datos.")
        elegido = {}

        def aceptar():
            if not elegido:              # pegado o escrito entero
                exacto = [x for x in self.data.search(it.get()) if x[1].lower() == it.get().strip().lower()]
                if exacto:
                    elegido.update(id=exacto[0][0], n=exacto[0][1])
            if not elegido:
                raise cartera.CarteraError("Escribe el ítem y elígelo de la lista.")
            q = cartera.leer_cant(cant.get())
            pu = _precio_unidad(pre.get(), modo.get(), q)
            vd = cartera.leer_fecha(fec.get())
            desc = paga.get() == "Descontar de mi oro"
            self._cambia(lambda c: cartera.comprar(c, elegido["id"], elegido["n"], q, pu, vd, desc))
        g = Dialogo(self, "Apuntar compra", "Guardar compra", aceptar)

        def busca():
            elegido.clear()
            res = self.data.search(it.get())[:6] if len(it.get().strip()) > 1 else []
            for wd in lista.winfo_children():
                wd.destroy()
            for iid, n in res:
                lb = tk.Label(lista, text=n, bg=C["panel"], fg=C["fg"], font=(FONT, 10), anchor="w", cursor="hand2",
                              padx=px(10), pady=px(3))
                lb.pack(fill="x")
                lb.bind("<Enter>", lambda e, lb=lb: lb.configure(bg=C["panel2"]))
                lb.bind("<Leave>", lambda e, lb=lb: lb.configure(bg=C["panel"]))
                lb.bind("<Button-1>", lambda e, iid=iid, n=n: elige(iid, n))
            if not res:
                tk.Frame(lista, bg=C["panel"], height=1).pack()      # sin esto el hueco no se encoge
            exacto = [x for x in res if x[1].lower() == it.get().strip().lower()]
            if exacto:
                elegido.update(id=exacto[0][0], n=exacto[0][1])
            ajusta()
            pinta()

        def elige(iid, n):
            it.poner(n)
            for wd in lista.winfo_children():
                wd.destroy()
            tk.Frame(lista, bg=C["panel"], height=1).pack()
            elegido.clear()
            elegido.update(id=iid, n=n)
            ajusta()
            pinta()
            cant.e.focus_set()

        def ajusta():
            g.update_idletasks()
            g.geometry(f"{g.winfo_width()}x{g.winfo_reqheight()}")

        def pinta():
            t = ""
            if elegido:
                cur = self.data.last.get(elegido["id"])
                t = f"Ahora: {gold(cur[0])} · lo normal: {gold(self.data.normal(elegido['id'], 1))}" if cur else "Ahora no está a la venta"
            try:
                q = cartera.leer_cant(cant.get())
                pu = _precio_unidad(pre.get(), modo.get(), q)
                t += f"\n{q} a {cartera.txt(pu)} = {cartera.txt(q * pu)}"
            except cartera.CarteraError:
                pass
            tot.configure(text=t.strip())
        it = g.campo("Ítem (en inglés)", al_cambiar=None)
        it.e.bind("<KeyRelease>", lambda ev: ev.keysym not in ("Tab", "Return", "Escape", "Shift_L") and busca())
        it.e.bind("<Return>", lambda ev: self._primero_de(lista, elegido, g))
        lista = tk.Frame(g.zona, bg=C["panel"])
        lista.pack(fill="x")
        cant = g.campo("Cantidad", al_cambiar=pinta)
        pre = g.campo("Precio", ayuda="Por ejemplo: 27s 88c · 1g 48s · 1,48", al_cambiar=pinta)
        modo = g.opciones(["Por unidad", "Total"], lambda: pinta())
        fec = g.campo("Vender a partir del (opcional)", ayuda="Por ejemplo: 6/12")
        paga = g.opciones(["Descontar de mi oro", "No descontar"])
        tot = g.nota()
        g.mostrar(it)

    @staticmethod
    def _primero_de(lista, elegido, g):
        """Intro en el buscador: coge el primer resultado en vez de guardar."""
        if not elegido:
            w = [x for x in lista.winfo_children() if isinstance(x, tk.Label)]
            if w:
                w[0].event_generate("<Button-1>")
        return "break"

    def _d_venta(self):
        iid = self._elegida_pos()
        if iid is None:
            return
        p = cartera.leer()["posiciones"].get(str(iid))
        if not p:
            return self._pon_cartera()

        def lee():
            q = cartera.leer_cant(cant.get())
            return q, _precio_unidad(pre.get(), modo.get(), q)

        def aceptar():
            q, pu = lee()
            mano, pend = donde.get() == "En mano (sin corte)", cobro.get() == "Aún no lo he cobrado"
            self._cambia(lambda c: cartera.vender(c, iid, q, pu, mano, pend))
        g = Dialogo(self, "Apuntar venta", "Guardar venta", aceptar)

        def pinta():
            try:
                q, pu = lee()
                neto = q * pu * (1 if donde.get() == "En mano (sin corte)" else 1 - AH_CUT)
                gan = neto - q * p["precio"]
                tot.configure(text=f"Cobras {cartera.txt(neto)} · {'ganas' if gan >= 0 else 'pierdes'} {cartera.txt(abs(gan))}",
                              fg=C["green"] if gan >= 0 else C["red"])
            except cartera.CarteraError:
                tot.configure(text="")
        tk.Label(g.zona, text=f"{p['nombre']}  ·  tienes {p['cant']}, pagadas a {cartera.txt(p['precio'])}", bg=C["panel"],
                 fg=C["dim"], font=(FONT, 10), padx=0).pack(anchor="w", pady=(px(4), 0))
        cant = g.campo("Cantidad vendida", str(p["cant"]), al_cambiar=pinta)
        pre = g.campo("Precio de venta (antes del 5 %)", ayuda="Por ejemplo: 32s · 1g 48s", al_cambiar=pinta)
        modo = g.opciones(["Por unidad", "Total"], lambda: pinta())
        donde = g.opciones(["Subasta (−5 %)", "En mano (sin corte)"], lambda: pinta())
        cobro = g.opciones(["Ya lo he cobrado", "Aún no lo he cobrado"])
        tot = g.nota()
        g.mostrar(pre)

    def _d_editar(self):
        iid = self._elegida_pos()
        p = cartera.leer()["posiciones"].get(str(iid)) if iid is not None else None
        if not p:
            return

        def aceptar():
            q, pu, vd = cartera.leer_cant(cant.get()), cartera.leer_oro(pre.get()), cartera.leer_fecha(fec.get())
            if pu <= 0:
                raise cartera.CarteraError("El precio tiene que ser mayor que cero.")
            if pre.get() == pre0:          # sin tocar: se conserva con todos sus decimales
                pu = p["precio"]
            self._cambia(lambda c: cartera.editar(c, iid, q, pu, vd))
        g = Dialogo(self, "Corregir posición", "Guardar", aceptar)
        tk.Label(g.zona, text=f"{p['nombre']}  ·  no cambia tu oro", bg=C["panel"], fg=C["dim"], font=(FONT, 10),
                 padx=0).pack(anchor="w", pady=(px(4), 0))
        pre0, v = cartera.txt(p["precio"]), p.get("vender_desde")
        cant = g.campo("Unidades que tienes", str(p["cant"]))
        pre = g.campo("Pagado por unidad", pre0)
        fec = g.campo("Vender a partir del (vacío = cuando quieras)", f"{v[8:10]}/{v[5:7]}/{v[:4]}" if v else "")
        g.mostrar(cant)

    def _quita(self):
        iid = self._elegida_pos()
        p = cartera.leer()["posiciones"].get(str(iid)) if iid is not None else None
        if p and messagebox.askyesno("Quitar posición", f"¿Quitar {p['cant']} × {p['nombre']} de tu cartera?\n\nNo cuenta como "
                                     "venta ni cambia tu oro. Puedes deshacerlo.", parent=self):
            self._seguro(lambda: self._cambia(lambda c: cartera.quitar(c, iid)))

    def _d_cobro(self):
        g = Dialogo(self, "Me deben oro", "Guardar",
                    lambda: self._cambia(lambda c, o=cartera.leer_oro(oro.get()): cartera.nuevo_cobro(c, quien.get(), o)))
        quien = g.campo("Quién o de qué", ayuda="Por ejemplo: amigo, subasta del cinturón")
        oro = g.campo("Cuánto", ayuda="Por ejemplo: 32 · 32g 50s")
        g.mostrar(quien)

    def _cierra(self, cobro, cobrado):
        self._seguro(lambda: self._cambia(lambda c: cartera.cerrar_cobro(c, cobro, cobrado)))

    def _seguro(self, f):
        try:
            f()
        except (cartera.CarteraError, OSError) as ex:
            messagebox.showerror("Mi cartera", str(ex), parent=self)
            self._pon_cartera()


class App(CarteraMixin, tk.Tk):
    PERIODOS = {"24 h": 1, "7 días": 7, "30 días": 30, "Todo": None}
    PAGINAS = [("inicio", "Inicio", "Tu oro y lo que vigilas"),
               ("cartera", "Mi cartera", "Cambia tu oro y apunta lo que compras y vendes"),
               ("chollos", "Oportunidades", "Comprar barato y revender, ya descontado el 5 %"),
               ("vendido", "Más vendido", "Lo que más oro mueve en 24 horas, sin contar las subastas canceladas"),
               ("mercado", "Mercado", "Todo lo que hay a la venta ahora mismo"),
               ("farmeo", "Farmeo", "Cuánto oro da cada mob en materiales"),
               ("buscar", "Buscar ítem", "Historial de precio de cualquier objeto"),
               ("horas", "Mejores horas", "Cuándo está todo más barato y más caro")]

    def __init__(self):
        global K
        super().__init__()
        K = max(1.0, self.winfo_fpixels("1i") / 96)
        self.title("AHScan")
        w = min(px(1300), self.winfo_screenwidth() - px(60))
        h = min(px(840), self.winfo_screenheight() - px(100))
        self.geometry(f"{w}x{h}+{max(0, (self.winfo_screenwidth() - w) // 2)}+"
                      f"{max(0, (self.winfo_screenheight() - h) // 2 - px(20))}")
        self.minsize(min(px(1180), w), min(px(780), h))
        self._icono()
        self.configure(bg=C["bg"])
        self._ult = None   # últimos cálculos, para repintar Inicio al cambiar la cartera
        self.data, self.cur_item, self.exportando, self.vig, self.opps = None, None, False, [], []
        self.subt, self.actual, self._aviso = {}, None, None
        self._style()
        self._build()
        self._barra_oscura()
        # Al abrir: enseña enseguida lo que ya hay y luego trae lo nuevo del juego y del VPS por detrás.
        self._abriendo = True
        self.reload()
        self.after(AUTO_EXPORT_MS, self._auto_export)

    # Estilo ----------------------------------------------------------------
    def _barra_oscura(self):
        """Barra de título de Windows en oscuro, del color de la app."""
        try:
            import ctypes
            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            rgb = int(C["side"][5:7] + C["side"][3:5] + C["side"][1:3], 16)
            for attr, val in ((20, 1), (35, rgb)):
                v = ctypes.c_int(val)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
        except Exception:  # noqa: BLE001 - solo es estético
            pass

    def _icono(self):
        """Moneda de oro como icono de la ventana."""
        n, filas = 32, []
        for y in range(n):
            fila = []
            for x in range(n):
                r = ((x - 15.5) ** 2 + (y - 15.5) ** 2) ** .5
                fila.append("#000000" if r > 15 else "#a8741a" if r > 13.5 or 9 < r < 10.5 else C["gold"])
            filas.append("{" + " ".join(fila) + "}")
        im = tk.PhotoImage(width=n, height=n)
        im.put(" ".join(filas))
        for y in range(n):
            for x in range(n):
                if ((x - 15.5) ** 2 + (y - 15.5) ** 2) ** .5 > 15:
                    im.tk.call(im, "transparency", "set", x, y, True)
        self._ico_img = im
        self.iconphoto(True, im)

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=C["bg"], foreground=C["fg"], font=(FONT, 10), borderwidth=0)
        s.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        s.configure("Treeview", background=C["panel"], fieldbackground=C["panel"], foreground=C["fg"],
                    rowheight=px(34), borderwidth=0, font=(FONT, 10))
        s.map("Treeview", background=[("selected", C["sel"])], foreground=[("selected", C["fg"])])
        s.configure("Treeview.Heading", background=C["panel"], foreground=C["dim"], relief="flat", borderwidth=0,
                    font=(FONT, 9), padding=(px(6), px(8)))
        s.map("Treeview.Heading", background=[("active", C["panel2"])], foreground=[("active", C["fg"])])

    def _build(self):
        # Menú lateral
        lado = tk.Frame(self, bg=C["side"], width=px(212))
        lado.pack(side="left", fill="y")
        lado.pack_propagate(False)
        logo = tk.Frame(lado, bg=C["side"])
        logo.pack(fill="x", padx=px(22), pady=px(22))
        for t, col in (("AH", C["gold"]), ("Scan", C["fg"])):
            tk.Label(logo, text=t, bg=C["side"], fg=col, font=(FONT, 19, "bold"), padx=0, bd=0).pack(side="left")
        self.nav = {}
        for i, (k, nombre, _) in enumerate(self.PAGINAS):
            p = Panel(lado, C["side"], C["side"], radio=8, pad=(12, 9))
            p.pack(fill="x", padx=px(12), pady=px(2))
            a = tk.Label(p.body, text=ICO[k], font=(ICON, 12), bg=C["side"], fg=C["dim"])
            a.pack(side="left")
            b = tk.Label(p.body, text=nombre, font=(FONT, 10), bg=C["side"], fg=C["dim"])
            b.pack(side="left", padx=(px(12), 0))
            self.nav[k] = (p, a, b)
            for wd in (p, p.body, a, b, *p._c):
                wd.configure(cursor="hand2")
                wd.bind("<Button-1>", lambda e, k=k: self.ir(k))
                wd.bind("<Enter>", lambda e, k=k: self._nav_color(k, True))
                wd.bind("<Leave>", lambda e, k=k: self._nav_color(k, False))
            self.bind(f"<Control-Key-{i + 1}>", lambda e, k=k: self.ir(k))
        pie = tk.Frame(lado, bg=C["side"])
        pie.pack(side="bottom", fill="x", padx=px(20), pady=px(18))
        f = tk.Frame(pie, bg=C["side"])
        f.pack(fill="x")
        self.punto = tk.Label(f, text="●", bg=C["side"], fg=C["dim"], font=(FONT, 9), padx=0)
        self.punto.pack(side="left")
        self.sinc = tk.Label(f, text="Cargando…", bg=C["side"], fg=C["fg"], font=(FONT, 9))
        self.sinc.pack(side="left", padx=(px(4), 0))
        self.realm_lbl = tk.Label(pie, text="", bg=C["side"], fg=C["dim"], font=(FONT, 8), justify="left",
                                  anchor="w", wraplength=px(176))
        self.realm_lbl.pack(fill="x", pady=(px(4), 0))

        # Zona principal
        main = tk.Frame(self, bg=C["bg"])
        main.pack(side="left", fill="both", expand=True)
        self.prog = tk.Canvas(main, height=px(2), bg=C["bg"], highlightthickness=0)
        self.prog.pack(fill="x")
        self._prog_x, self._prog_on = 0, False
        top = tk.Frame(main, bg=C["bg"])
        top.pack(fill="x", padx=px(26), pady=(px(16), px(14)))
        self.export_btn = Boton(top, "Exportar del juego", self.export, "exportar", primario=True)
        self.export_btn.pack(side="right")
        # «Recargar» también trae del juego lo escaneado y lo sube al VPS (antes solo releía el CSV
        # y el escaneo recién hecho no llegaba a Discord hasta la exportación de cada hora).
        Boton(top, "Recargar", lambda: None if self.exportando else self.export(auto="recargar"),
              "recargar").pack(side="right", padx=px(8))
        self.q = Campo(top, "Buscar ítem  (Ctrl+F)", self.do_search, ancho=24)
        self.q.pack(side="right", padx=(0, px(4)))
        self.q.e.bind("<Return>", lambda e: self._abre_primero())
        self.bind("<Control-f>", lambda e: (self.q.e.focus_set(), self.q.e.select_range(0, "end")))
        self.bind("<F5>", lambda e: self.reload())
        tt = tk.Frame(top, bg=C["bg"])
        tt.pack(side="left", fill="x")
        self.h1 = tk.Label(tt, text="", bg=C["bg"], fg=C["fg"], font=(FONT, 18, "bold"), anchor="w", padx=0)
        self.h1.pack(anchor="w")
        self.h2 = tk.Label(tt, text="", bg=C["bg"], fg=C["dim"], font=(FONT, 9), anchor="w", padx=0)
        self.h2.pack(anchor="w")

        self.status = tk.Label(main, text="", bg=C["bg"], fg=C["dim"], font=(FONT, 8), anchor="w", padx=0)
        self.status.pack(side="bottom", fill="x", padx=px(26), pady=(px(4), px(8)))
        zona = tk.Frame(main, bg=C["bg"])
        zona.pack(fill="both", expand=True, padx=px(26))
        self.pag = {}
        for k, _, _ in self.PAGINAS:
            f = tk.Frame(zona, bg=C["bg"])
            self.pag[k] = f
            getattr(self, "_pag_" + k)(f)
        self.ir("inicio")

    def _nav_color(self, k, encima):
        p, a, b = self.nav[k]
        act = k == self.actual
        fondo = C["panel2"] if act else (C["panel"] if encima else C["side"])
        p.pintar(fondo)
        a.configure(bg=fondo, fg=C["gold"] if act else (C["fg"] if encima else C["dim"]))
        b.configure(bg=fondo, fg=C["fg"] if act or encima else C["dim"], font=(FONT, 10, "bold" if act else "normal"))

    def ir(self, k):
        if self.actual:
            self.pag[self.actual].pack_forget()
        self.actual = k
        self.pag[k].pack(fill="both", expand=True)
        for n in self.nav:
            self._nav_color(n, False)
        self._titulo()

    def _titulo(self):
        _, t, s = next(p for p in self.PAGINAS if p[0] == self.actual)
        self.h1.configure(text=t)
        self.h2.configure(text=self.subt.get(self.actual, s))

    # Páginas ---------------------------------------------------------------
    def _pag_inicio(self, f):
        fila = tk.Frame(f, bg=C["bg"])
        fila.pack(fill="x")
        self.cards = {}
        for i, (key, title) in enumerate([("oro", "Tu oro"), ("cartera", "En cartera"), ("ganado", "Ganancia realizada"),
                                          ("subastas", "Subastas ahora"), ("valor", "Oro a la venta")]):
            card = Card(fila, title)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(12), 0))
            fila.columnconfigure(i, weight=1, uniform="k")
            self.cards[key] = card
        cuerpo = tk.Frame(f, bg=C["bg"])
        cuerpo.pack(fill="both", expand=True, pady=(px(12), 0))
        cuerpo.columnconfigure(0, weight=5, uniform="c")
        cuerpo.columnconfigure(1, weight=4, uniform="c")
        cuerpo.rowconfigure(0, weight=1)
        izq = Panel(cuerpo)
        izq.grid(row=0, column=0, sticky="nsew")
        self._cab(izq.body, "Vigilados", "precio mínimo · comparado con lo normal")
        self.l_vig = tk.Frame(izq.body, bg=C["panel"])
        self.l_vig.pack(fill="both", expand=True)
        der = tk.Frame(cuerpo, bg=C["bg"])
        der.grid(row=0, column=1, sticky="nsew", padx=(px(12), 0))
        self.listas = {}
        for k, t, s, pag in (("pos", "Tus posiciones", "", "cartera"), ("opp", "Mejores oportunidades", "", "chollos"),
                             ("mov", "Lo que más se vende", "", "vendido")):
            p = Panel(der)
            p.pack(fill="both", expand=k != "pos", pady=(0 if k == "pos" else px(12), 0))
            sub = self._cab(p.body, t, s, pag)
            fr = tk.Frame(p.body, bg=C["panel"])
            fr.pack(fill="both", expand=True)
            self.listas[k] = (fr, sub)

    def _cab(self, padre, titulo, sub="", pag=None):
        c = tk.Frame(padre, bg=C["panel"])
        c.pack(fill="x", pady=(0, px(6)))
        tk.Label(c, text=titulo, bg=C["panel"], fg=C["fg"], font=(FONT, 11, "bold"), padx=0).pack(side="left")
        if pag:
            v = tk.Label(c, text="Ver todo  ›", bg=C["panel"], fg=C["gold"], font=(FONT, 9), cursor="hand2", padx=0)
            v.pack(side="right")
            v.bind("<Button-1>", lambda e: self.ir(pag))
        lb = tk.Label(c, text=sub, bg=C["panel"], fg=C["dim"], font=(FONT, 9))
        lb.pack(side="left" if pag else "right", padx=(px(8), 0))
        return lb

    def _fila(self, padre, iid, textos, mini=None, alto=3):
        """Fila clicable. textos: (texto, color, negrita[, ancho]); el primero a la izquierda y el resto a la derecha."""
        r = tk.Frame(padre, bg=C["panel"], cursor="hand2")
        r.pack(fill="x")
        hijos = []
        for j, (t, col, neg, *an) in enumerate(textos):
            fuente = (FONT, 10 if j == 0 or neg else 9, "bold" if neg else "normal")
            hijos.append(tk.Label(r, text=t, bg=C["panel"], fg=col, font=fuente, anchor="w" if j == 0 else "e", padx=0,
                                  pady=px(alto), width=an[0] if an else 0))
        for lb in reversed(hijos[1:]):
            lb.pack(side="right", padx=(px(12), 0))
        if mini:
            m = Mini(r, 96, 26, C["panel"])
            m.pack(side="right", padx=(px(8), 0))
            m.dibuja(*mini)
        hijos[0].pack(side="left", fill="x", expand=True)

        def color(c):
            for wd in (r, *hijos):
                wd.configure(bg=c)
        r.bind("<Enter>", lambda e: color(C["panel2"]))
        r.bind("<Leave>", lambda e: color(C["panel"]))
        for wd in (r, *r.winfo_children()):
            wd.bind("<Button-1>", lambda e: self.open_item(iid))

    def _panel_tabla(self, f, cols, barra=None, on_open=None):
        p = Panel(f, pad=(14, 12))
        p.pack(fill="both", expand=True)
        b = tk.Frame(p.body, bg=C["panel"])
        b.pack(fill="x", pady=(0, px(8)))
        t = Table(p.body, cols, on_open=on_open or self.open_item)
        fil = Campo(b, "Filtrar por nombre", lambda: t.filtrar(fil.get()), fondo=C["panel"], ancho=22)
        fil.pack(side="right")
        if barra:
            barra(b)
        t.pack(fill="both", expand=True)
        return t

    def _nota(self, b, texto):
        tk.Label(b, text=texto, bg=C["panel"], fg=C["dim"], font=(FONT, 9)).pack(side="left", padx=(px(4), 0))

    def _minimo(self):
        """Precio mínimo por unidad con el que juegas (reglas.json), en cobre."""
        return (leer_json("reglas.json").get("min_precio") or 0) * 1e4

    def _pag_chollos(self, f):
        def barra(b):
            m = self._minimo()
            ops = ([f"Desde {gold(m).split(' ')[0]}"] if m else []) + ["Todos"]
            self.f_opp = Opciones(b, ops, ops[0], self._pon_opp, C["panel"])
            self.f_opp.pack(side="left")
            self._nota(b, "Mínimo de ahora frente al habitual. Mira cuántas hay. El equipo «of the …» mezcla variantes.")
        self.t_opp = self._panel_tabla(f, [
            ("n", "Ítem", 300, "text"), ("mn", "Mínimo", 100, "gold"), ("nor", "Normal", 100, "gold"),
            ("g", "Ganancia/ud", 110, "gold"), ("r", "Retorno", 80, "pct"), ("s", "Subastas", 80, "int"),
            ("q", "Unidades", 80, "int")], barra)

    def _pon_opp(self):
        m = 0 if self.f_opp.get() == "Todos" else self._minimo()
        self.t_opp.set_rows([r for r in self.opps if r[2] >= m])

    def _pag_vendido(self, f):
        self.t_mov = self._panel_tabla(f, [
            ("n", "Ítem", 280, "text"), ("d", "Vendidas 24 h", 110, "int"), ("h", "Por hora", 85, "int"),
            ("q", "En venta", 85, "int"), ("v", "Oro movido", 120, "gold"), ("mn", "Mínimo", 100, "gold")],
            lambda b: self._nota(b, "Materiales y consumibles. Cifra máxima: quita las canceladas que se pueden detectar."))

    def _pag_mercado(self, f):
        self.t_vol = self._panel_tabla(f, [
            ("n", "Ítem", 300, "text"), ("q", "Unidades", 90, "int"), ("s", "Subastas", 80, "int"),
            ("mn", "Mínimo", 100, "gold"), ("v", "Valor total", 120, "gold")],
            lambda b: self._nota(b, "Pulsa un encabezado para ordenar. Doble clic en un ítem para ver su gráfico."))

    def _pag_farmeo(self, f):
        def barra(b):
            Boton(b, "Editar drops", self.edit_drops, "editar", fondo=C["panel"], pequeno=True).pack(side="left")
            self._nota(b, "  % de drop × precio mínimo, menos el 5 %. Sin oro suelto ni grises.")
        abajo = Panel(f, pad=(14, 12))
        abajo.pack(side="bottom", fill="x", pady=(px(12), 0))
        arriba = tk.Frame(f, bg=C["bg"])
        arriba.pack(fill="both", expand=True)
        self.t_farm = self._panel_tabla(arriba, [
            ("m", "Mob", 170, "text"), ("z", "Zona", 200, "text"), ("l", "Nivel", 70, "text"),
            ("v", "Oro por mob", 110, "gold"), ("b", "Drop principal", 170, "text"),
            ("s", "Se vende/h", 90, "int"), ("c", "Por 100 mobs", 110, "gold")], barra, on_open=self.show_farm)
        self.t_farm.tree.bind("<<TreeviewSelect>>", self._farm_select)
        self.farm_title = tk.Label(abajo.body, text="Selecciona un mob para ver qué suelta", bg=C["panel"], fg=C["fg"],
                                   font=(FONT, 11, "bold"), anchor="w", padx=0)
        self.farm_title.pack(fill="x", pady=(0, px(4)))
        self.t_farm_d = Table(abajo.body, [
            ("n", "Ítem", 170, "text"), ("p", "Drop", 60, "text"), ("k", "Mobs por ud", 90, "int"),
            ("mn", "Mínimo", 90, "gold"), ("v", "Oro por mob", 100, "gold"), ("s", "Se vende/h", 85, "int"),
            ("q", "En venta", 80, "int"), ("f", "Fuente del %", 230, "text")], on_open=self.open_item, alto=4)
        self.t_farm_d.pack(fill="x")
        self.farm_detail = {}

    def _pag_buscar(self, f):
        izq = Panel(f, pad=(12, 12))
        izq.pack(side="left", fill="y")
        self.q2 = Campo(izq.body, "Nombre del ítem", lambda: self.do_search(self.q2), fondo=C["panel"], ancho=24)
        self.q2.pack(fill="x", pady=(0, px(8)))
        self.t_search = Table(izq.body, [("n", "Resultados", 230, "text")], on_open=self.open_item)
        self.t_search.pack(fill="both", expand=True)
        self.t_search.tree.bind("<<TreeviewSelect>>", self._search_select)
        der = tk.Frame(f, bg=C["bg"])
        der.pack(side="left", fill="both", expand=True, padx=(px(12), 0))
        cab = tk.Frame(der, bg=C["bg"])
        cab.pack(fill="x")
        self.period = Opciones(cab, list(self.PERIODOS), "7 días",
                               lambda: self.cur_item is not None and self.show_item(self.cur_item), C["bg"])
        self.period.pack(side="right")
        self.item_title = tk.Label(cab, text="Busca un ítem o haz doble clic en cualquier tabla", bg=C["bg"],
                                   fg=C["fg"], font=(FONT, 15, "bold"), anchor="w", padx=0)
        self.item_title.pack(side="left")
        fila = tk.Frame(der, bg=C["bg"])
        fila.pack(fill="x", pady=px(10))
        self.item_cards = {}
        for i, (k, t) in enumerate([("mn", "Mínimo ahora"), ("nor", "Lo normal"),
                                    ("vs", "Frente a lo normal"), ("q", "En venta")]):
            c = Card(fila, t, grande=13)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(10), 0))
            fila.columnconfigure(i, weight=1, uniform="i")
            self.item_cards[k] = c
        horas = tk.Frame(der, bg=C["bg"])
        horas.pack(side="bottom", fill="x", pady=(px(12), 0))
        a, b = Panel(horas), Panel(horas)
        a.grid(row=0, column=0, sticky="nsew")
        b.grid(row=0, column=1, sticky="nsew", padx=(px(12), 0))
        horas.columnconfigure((0, 1), weight=1, uniform="h")
        self.item_hours = Chart(a.body, height=px(130), width=px(100))
        self.item_hours.pack(fill="both", expand=True)
        self.item_hours_today = Chart(b.body, height=px(130), width=px(100))
        self.item_hours_today.pack(fill="both", expand=True)
        g = Panel(der)
        g.pack(fill="both", expand=True)
        self.item_period = tk.Label(g.body, text="", bg=C["panel"], fg=C["dim"], font=(FONT, 9), anchor="w", padx=0)
        self.item_period.pack(side="bottom", fill="x", pady=(px(6), 0))
        self.item_chart = Chart(g.body, height=px(160))
        self.item_chart.pack(fill="both", expand=True)

    def _pag_horas(self, f):
        fila = tk.Frame(f, bg=C["bg"])
        fila.pack(fill="x", pady=(0, px(12)))
        self.hcards = {}
        for i, (k, t) in enumerate([("barata", "Mejor hora para comprar"), ("cara", "Mejor hora para vender"),
                                    ("dias", "Datos")]):
            c = Card(fila, t)
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(12), 0))
            fila.columnconfigure(i, weight=1, uniform="h")
            self.hcards[k] = c
        for attr in ("hours_chart", "hours_today"):
            p = Panel(f)
            p.pack(fill="both", expand=True, pady=(0 if attr == "hours_chart" else px(12), 0))
            ch = Chart(p.body, height=px(120))
            ch.pack(fill="both", expand=True)
            setattr(self, attr, ch)

    # Avisos en pantalla ------------------------------------------------------
    def progreso(self, si):
        arranca = si and not self._prog_on
        self._prog_on = si
        if arranca:
            self._prog_tick()

    def _prog_tick(self):
        self.prog.delete("all")
        if not self._prog_on:
            return
        w = max(1, self.prog.winfo_width())
        self._prog_x = (self._prog_x + w // 70 + 1) % int(w * 1.3 + 1)
        x = self._prog_x - w * .3
        self.prog.create_rectangle(x, 0, x + w * .3, px(3), fill=C["gold"], outline="")
        self.after(25, self._prog_tick)

    def aviso(self, titulo, texto, ms=9000):
        """Mensaje en la esquina que se cierra solo (o con un clic)."""
        if self._aviso:
            self._aviso.destroy()
        p = self._aviso = Panel(self, C["panel2"], C["bg"], pad=(18, 14))
        tk.Label(p.body, text=titulo, bg=C["panel2"], fg=C["gold"], font=(FONT, 11, "bold"), padx=0).pack(anchor="w")
        tk.Label(p.body, text=texto, bg=C["panel2"], fg=C["fg"], font=(FONT, 9), justify="left", padx=0,
                 wraplength=px(420)).pack(anchor="w", pady=(px(4), 0))
        p.place(relx=1, rely=1, anchor="se", x=-px(26), y=-px(36))
        for wd in (p, p.body, *p.body.winfo_children()):
            wd.bind("<Button-1>", lambda e: p.destroy())
        self.after(ms, lambda: p.winfo_exists() and p.destroy())

    # Carga -----------------------------------------------------------------
    def reload(self, after=None):
        self.status.configure(text="Cargando datos…")
        self.sinc.configure(text="Cargando…")
        self.punto.configure(fg=C["gold"])
        self.progreso(True)

        def work():
            try:
                d = Data(CSV_PATH, API_PATH)
                r = self._calcula(d) if d.keys else None
                self.after(0, lambda: self._loaded(d, r, after))
            except Exception as ex:  # noqa: BLE001
                msg = f"No pude leer los datos:\n{ex}"
                self.after(0, lambda: self._error(msg))
            if self._abriendo:
                self._abriendo = False
                self.after(50, lambda: self.export(auto=True))
        threading.Thread(target=work, daemon=True).start()

    def _calcula(self, d):
        """Todo lo pesado, fuera del hilo de la ventana para que no se congele."""
        av, vistos, vig = leer_json("avisos.json"), set(), []
        for a in av.get("tendencia", []) + av.get("precio", []):
            iid = a.get("item")
            if iid in vistos:
                continue
            vistos.add(iid)
            vals = [r[1] for r in d.history_since(iid, 7) if r[1]]
            cur = d.last.get(iid)
            if vals and cur and cur[0]:
                paso = max(1, len(vals) // 48)
                vig.append((iid, a.get("nombre") or d.name(iid), cur[0],
                            cur[0] / (d.normal(iid, 1) or statistics.median(vals)) - 1,
                            vals[::paso]))
        vig.sort(key=lambda v: -v[2])
        return {"s": d.summary(), "opp": d.opportunities(), "mov": d.movement(), "vol": d.volume(),
                "farm": d.farm(load_drops(FARM_PATH)), "bh": d.best_hours(), "bt": d.best_hours(24), "vig": vig}

    def _error(self, msg):
        self.progreso(False)
        self.punto.configure(fg=C["red"])
        self.sinc.configure(text="Error")
        self.status.configure(text="Error")
        messagebox.showerror("AHScan", msg)

    def _loaded(self, d, r, after=None):
        if not self.exportando:
            self.progreso(False)
        self.data = d
        if not d.keys:
            self.sinc.configure(text="Sin datos")
            self.status.configure(text="No hay datos todavía. Pulsa «Exportar del juego».")
            return
        self.punto.configure(fg=C["green"])
        f, h = d.keys[-1]
        self.sinc.configure(text=f"Datos de las {h[:5]}" if f == f"{self._hoy():%Y-%m-%d}" else
                            f"Datos del {f[8:]}/{f[5:7]} {h[:5]}")
        self.realm_lbl.configure(text=d.realm + (f"\n{fmt_int(d.n_addon)} escaneos del juego\n"
                                                 f"{fmt_int(d.n_api_total)} de la API" if d.n_api_total else ""))
        self.opps, self.vig = r["opp"], r["vig"]
        self._pon_opp()
        self.t_mov.set_rows(r["mov"])
        self.t_vol.set_rows(r["vol"])
        self.subt["mercado"] = f"{fmt_int(r['s']['items'])} ítems distintos a la venta"
        self._titulo()
        self.load_farm(r["farm"])
        self._ult = r
        self._pon_inicio(r)
        self._pon_cartera()
        self._pon_horas(d, r)
        self.status.configure(text=after or f"{fmt_int(len(d.keys))} escaneos cargados · {CSV_PATH}")
        if self.cur_item is not None:
            self.show_item(self.cur_item)
        elif self.vig:
            self.show_item(self.vig[0][0])

    @staticmethod
    def _hoy():
        from datetime import datetime
        return datetime.now()

    def _pon_inicio(self, r):
        d, car = self.data, leer_json("cartera.json")
        inv = val = 0
        pos = []
        for k, p in (car.get("posiciones") or {}).items():
            cur = d.last.get(int(k))
            ahora = cur[0] if cur and cur[0] else d.normal(int(k), 1)   # mínimo de ahora (o el habitual si no hay)
            coste = p["precio"] * 1e4 * p["cant"]
            inv += coste
            val += (ahora * (1 - AH_CUT) * p["cant"]) if ahora else coste
            pos.append((int(k), p, ahora, coste))
        real = sum(h.get("ganancia") or 0 for h in car.get("historial", [])) * 1e4
        cobrar = sum(x.get("oro") or 0 for x in car.get("por_cobrar", [])) * 1e4
        oro = car.get("oro")
        self.cards["oro"].set("–" if oro is None else gold(oro * 1e4), C["gold"],
                              f"+ {gold(cobrar)} por cobrar" if cobrar else "según tu cartera")
        g = val - inv
        self.cards["cartera"].set(gold(val) if pos else "Vacía", None,
                                  f"{'+' if g >= 0 else ''}{gold(g)} al vender ya" if pos else "sin posiciones",
                                  (C["green"] if g >= 0 else C["red"]) if pos else None)
        self.cards["ganado"].set(gold(real), C["green"] if real > 0 else None, "ventas apuntadas")
        self.cards["subastas"].set(fmt_int(r["s"]["subastas"]), None, f"{fmt_int(r['s']['items'])} ítems distintos")
        v = r["s"]["valor"]
        self.cards["valor"].set(f"{fmt_int(round(v / 1e7))}k g" if v >= 1e8 else gold(v), None, "al precio mínimo")
        for fr in (self.l_vig, *(x[0] for x in self.listas.values())):
            for wd in fr.winfo_children():
                wd.destroy()
        for iid, n, mn, cam, vals in r["vig"][:14]:
            col = C["green"] if cam <= -.03 else (C["red"] if cam >= .03 else C["dim"])
            self._fila(self.l_vig, iid, [(n, C["fg"], False), (gold(mn), C["fg"], True, 9),
                                         (f"{cam * 100:+.0f} %", col, False, 6)], mini=(vals, C["gold"]), alto=8)
        if not r["vig"]:
            self._vacio(self.l_vig, "No hay ítems en trader/avisos.json")
        fr, _ = self.listas["pos"]
        for iid, p, ahora, coste in pos:
            neto = (ahora or 0) * (1 - AH_CUT) * p["cant"] - coste
            fin = ((f"{'+' if neto >= 0 else ''}{gold(neto)}", C["green"] if neto >= 0 else C["red"], False) if ahora
                   else ("no está a la venta", C["dim"], False))
            self._fila(fr, iid, [(f"{p['cant']} × {p['nombre']}", C["fg"], False), (gold(ahora), C["fg"], True), fin])
            if p.get("vender_desde"):
                v = p["vender_desde"]
                tk.Label(fr, text=f"Compradas a {gold(p['precio'] * 1e4)} · vender desde el {v[8:10]}/{v[5:7]}",
                         bg=C["panel"], fg=C["dim"], font=(FONT, 9), padx=0).pack(anchor="w")
        if not pos:
            self._vacio(fr, "No tienes nada comprado para revender")
        m = self._minimo()
        fr, sub = self.listas["opp"]
        sub.configure(text=f"desde {gold(m).split(' ')[0]}" if m else "")
        bu = [x for x in r["opp"] if x[2] >= m][:5]
        for iid, n, mn, nor, gan, ret, *_ in bu:
            self._fila(fr, iid, [(self._corta(n), C["fg"], False), (gold(mn), C["fg"], True, 10),
                                 (f"+{ret * 100:.0f} %", C["green"], False, 7)], alto=4)
        if not bu:
            self._vacio(fr, "Ahora mismo no hay ninguna")
        fr, sub = self.listas["mov"]
        sub.configure(text="últimas 24 h, aprox." if r["mov"] else "")
        for x in r["mov"][:5]:
            self._fila(fr, x[0], [(self._corta(x[1]), C["fg"], False), (f"{fmt_int(x[2])} uds", C["dim"], False),
                                  (gold(x[5]), C["fg"], True, 10)], alto=4)

    @staticmethod
    def _corta(t, n=30):
        return t if len(t) <= n else t[:n - 1] + "…"

    def _vacio(self, fr, t):
        tk.Label(fr, text=t, bg=C["panel"], fg=C["dim"], font=(FONT, 9), padx=0, pady=px(4)).pack(anchor="w")

    def _pon_horas(self, d, r):
        bh, bt, nd = r["bh"], r["bt"], d.days_loaded()
        ahora = f"{self._hoy().hour:02d}h"
        self.hcards["dias"].set(f"{nd} días", None, f"{len(d.hours_available())} horas distintas")
        if not bh:
            self.hours_today.message("")
            self.hours_chart.message(f"Aún no hay datos suficientes: escaneos en {len(d.hours_available())} hora(s) "
                                     "distinta(s) y hacen falta al menos 4.")
            return
        cheap, dear = min(bh, key=lambda t: t[1]), max(bh, key=lambda t: t[1])
        self.hcards["barata"].set(f"{cheap[0]:02d}:00", C["green"], f"{cheap[1]:+.1f} % respecto a la media")
        self.hcards["cara"].set(f"{dear[0]:02d}:00", C["red"], f"{dear[1]:+.1f} % respecto a la media")
        self.hours_chart.bars([f"{h:02d}h" for h, _ in bh], [v for _, v in bh], marca=ahora,
                              title=f"Todos los datos ({nd} días) · verde = más barato, rojo = más caro")
        if bt:
            self.hours_today.bars([f"{h:02d}h" for h, _ in bt], [v for _, v in bt], marca=ahora,
                                  title="Últimas 24 horas · de la más antigua (izquierda) a ahora (derecha)")
        else:
            self.hours_today.message(f"Últimas 24 horas: hay escaneos de {len(d.hours_available(24))} hora(s) distinta(s); "
                                     "hacen falta al menos 4.")

    # Exportar --------------------------------------------------------------
    def _auto_export(self):
        """Cada hora, mientras la app esté abierta: VPS + tooltip + panel del juego (luego basta /reload)."""
        if not self.exportando:   # no pisar una exportación en curso
            self.export(auto="hora")
        self.after(AUTO_EXPORT_MS, self._auto_export)

    def export(self, auto=False):
        self.exportando = True
        self.export_btn.habilitar(False, "Exportando…")
        self.progreso(True)
        self.punto.configure(fg=C["gold"])
        self.sinc.configure(text="Sincronizando…")
        self.status.configure(text="Trayendo escaneos nuevos del juego…" if auto else "Exportando…")

        def work():
            buf = io.StringIO()
            paths = []
            try:
                for g in exp.DEFAULT_GLOBS:
                    paths.extend(glob.glob(g))
                if not paths:
                    raise FileNotFoundError("No encontré AHScan.lua en la carpeta WTF del juego.")
                with contextlib.redirect_stdout(buf):
                    exp.export(paths, CSV_PATH)
                    print()
                    if exp.wow_running():
                        print("El juego está abierto: NO he vaciado su archivo (lo volvería a escribir).\n"
                              "Ciérralo y exporta otra vez para vaciarlo, o usa /ahscan limpiar.\n"
                              "No pasa nada: nunca se duplican escaneos.")
                    else:
                        for p in paths:
                            n = exp.clear_scans(p, HERE)
                            print(f"Archivo del juego vaciado: {n} escaneos (ya están en el CSV).")
                ok, msg = True, buf.getvalue()
            except FileNotFoundError as ex:
                ok, msg = True, str(ex)  # sin archivo del juego: igualmente se sincroniza con el VPS
            except PermissionError:
                ok, msg = False, "No puedo escribir en historico.csv. ¿Lo tienes abierto en Excel? Ciérralo."
            except Exception as ex:  # noqa: BLE001
                ok, msg = False, str(ex)
            if ok:
                try:
                    if paths:
                        n = exp.export_inventario(paths, os.path.join(HERE, "trader", "inventario.json"))
                        if n:
                            msg += f"\nInventario exportado ({n} personaje{'s' if n > 1 else ''})."
                except Exception as ex:  # noqa: BLE001
                    msg += f"\nInventario: error {ex}"
                self.after(0, lambda: self.status.configure(text="Sincronizando con el VPS…"))
                try:
                    msg += "\n" + vps.sincronizar()
                except Exception as ex:  # noqa: BLE001 - el VPS nunca debe impedir usar la app
                    msg += f"\nVPS: error {ex}"
                try:   # precios de la API para el tooltip del addon
                    for d_ in {exp.addon_dir(p) for p in paths}:
                        exp.write_api_prices(API_PATH, d_)
                except Exception as ex:  # noqa: BLE001
                    msg += f"\nPrecios para el addon: error {ex}"
                try:   # cartera, chollos, histórico y mercado para el panel del juego (/aht)
                    # En un proceso aparte: son varios segundos de cálculo y aquí congelaría la ventana.
                    for d_ in {exp.addon_dir(p) for p in paths}:
                        if panel_juego(d_):
                            msg += "\nPanel del juego (/aht) actualizado: haz /reload."
                except Exception as ex:  # noqa: BLE001
                    msg += f"\nPanel del juego: error {ex}"
            self.after(0, lambda: self._exported(ok, msg, auto))
        threading.Thread(target=work, daemon=True).start()

    def _exported(self, ok, msg, auto=False):
        self.exportando = False
        self.export_btn.habilitar(True, "Exportar del juego")
        lines = [ln for ln in msg.splitlines() if not ln.startswith("CSV:")]
        if auto:
            # Al abrir la app no se molesta con ventanas: el resultado va a la barra de abajo.
            if ok:
                first = next((ln.strip() for ln in lines if ln.strip()), "")
                extra = ("  ·  Juego abierto: su archivo se vaciará cuando exportes con el juego cerrado"
                         if "abierto" in msg else "  ·  Archivo del juego vaciado" if "vaciado" in msg else "")
                vline = next((ln.strip() for ln in lines if ln.startswith("VPS")), "")
                from datetime import datetime
                cuando = ("Al abrir" if auto is True else f"Recargado {datetime.now():%H:%M}"
                          if auto == "recargar" else f"Auto {datetime.now():%H:%M}")
                text = f"{cuando}: {first}{extra}" + (f"  ·  {vline}" if vline else "")
                if "Panel del juego (/aht) actualizado" in msg:
                    text += "  ·  Panel del juego listo (/reload)"
            else:
                text = f"No pude traer los escaneos del juego: {msg}"
            self.reload(after=text)
            return
        if ok:
            self.aviso("Exportado", "\n".join(lines).strip())
        else:
            self.progreso(False)
            messagebox.showerror("Exportar", "\n".join(lines).strip())
        self.reload()

    # Farmeo ----------------------------------------------------------------
    def load_farm(self, calculado):
        mobs, self.farm_detail = calculado
        self.t_farm.set_rows(mobs)
        self.t_farm_d.set_rows([])
        self.farm_title.configure(text="Selecciona un mob para ver qué suelta" if mobs else
                                  "No hay drops: pulsa «Editar drops» y añade filas a farmeo.csv")
        if self.t_farm.rows:
            self.t_farm.tree.selection_set("0")

    def _farm_select(self, _):
        r = self.t_farm.elegida()
        if r:
            self.show_farm(r[0])

    def show_farm(self, key):
        row = next(r for r in self.t_farm.todas if r[0] == key)
        self.farm_title.configure(text=f"{row[1]}  ·  {row[2]}  ·  {gold(row[4]) if row[4] else '–'} por mob")
        self.t_farm_d.set_rows(self.farm_detail.get(key, []))

    def edit_drops(self):
        if not os.path.exists(FARM_PATH):
            with open(FARM_PATH, "w", encoding="utf-8-sig", newline="") as f:
                f.write("mob;zona;nivel;item_id;item;drop_pct;notas\n")
        try:
            os.startfile(FARM_PATH)
        except OSError as ex:
            messagebox.showerror("AHScan", f"No pude abrir {FARM_PATH}:\n{ex}")
            return
        self.status.configure(text="Cuando guardes farmeo.csv, pulsa «⟳ Recargar» para recalcular.")

    # Ítem ------------------------------------------------------------------
    def do_search(self, campo=None):
        if not self.data:
            return
        campo = campo or self.q
        t = campo.get()
        self.t_search.set_rows([(iid, n) for iid, n in self.data.search(t)])
        if campo is self.q and t:
            self.q2.poner(t)
            if self.actual != "buscar":
                self.ir("buscar")

    def _abre_primero(self):
        if self.t_search.rows:
            self.t_search.tree.selection_set("0")

    def _search_select(self, _):
        r = self.t_search.elegida()
        if r:
            self.show_item(r[0])

    def open_item(self, iid):
        self.ir("buscar")
        self.show_item(iid)

    # Un punto por tramo de tiempo, según el periodo: así el gráfico no se llena de puntos y el eje es
    # proporcional al tiempo (los escaneos del addon y de la API no llegan a intervalos regulares).
    TRAMO_H = {"24 h": 1, "7 días": 3, "30 días": 12, "Todo": 24}

    def _tramos(self, hist, per):
        from datetime import timedelta
        if len(hist) < 2:
            return hist
        horas = self.TRAMO_H.get(per, 3)
        span_h = (hist[-1][0] - hist[0][0]).total_seconds() / 3600
        if per == "Todo" and span_h / horas < 20:   # poco histórico todavía: tramos más finos
            horas = max(1, int(span_h / 40) or 1)
        base = hist[0][0].replace(minute=0, second=0, microsecond=0)
        base -= timedelta(hours=base.hour % horas)
        n = int((hist[-1][0] - base).total_seconds() // (horas * 3600)) + 1
        tr = [[] for _ in range(n)]
        for r in hist:
            tr[int((r[0] - base).total_seconds() // (horas * 3600))].append(r)
        out = []
        for j, rs in enumerate(tr):
            t = base + timedelta(hours=j * horas)
            mn = sorted(r[1] for r in rs if r[1])
            out.append((t, mn[len(mn) // 2] if mn else None, None, rs[-1][3] if rs else None))
        return out

    def show_item(self, iid):
        d = self.data
        self.item_title.configure(text=self._corta(d.name(iid), 40))
        cur = d.last.get(iid)
        ic = self.item_cards
        ic["mn"].set(gold(cur[0]) if cur else "–", C["green"])
        nor = d.normal(iid, 1)
        ic["nor"].set(gold(nor) if nor else "–", C["gold"])
        ic["q"].set(fmt_int(cur[2]) if cur else "Nada")
        self.cur_item = iid
        per = self.period.get()
        hist = d.history_since(iid, self.PERIODOS[per])
        mins = [(r[0], r[1]) for r in hist if r[1]]   # las cifras, con todos los datos; el gráfico, por tramos
        if nor and cur and cur[0]:
            v = 100 * (cur[0] - nor) / nor
            ic["vs"].set(f"{v:+.0f} %", C["green"] if v <= -3 else (C["red"] if v >= 3 else C["fg"]))
        else:
            ic["vs"].set("–")
        if len(mins) >= 2:
            lo, hi = min(mins, key=lambda x: x[1]), max(mins, key=lambda x: x[1])
            span = (hist[-1][0] - hist[0][0]).total_seconds() / 86400
            dur = f"{span:.0f} días" if span >= 1.5 else f"{span * 24:.0f} h"
            self.item_period.configure(
                text=f"Datos de {dur}   ·   mínimo más bajo {gold(lo[1])} ({lo[0]:%d/%m %H:%M})   ·   más alto "
                     f"{gold(hi[1])} ({hi[0]:%d/%m %H:%M})   ·   ID {iid}")
        else:
            self.item_period.configure(text=f"No hay datos suficientes de este ítem   ·   ID {iid}")
        hist = self._tramos(hist, per)
        same_day = len({r[0].date() for r in hist}) == 1
        labels = [f"{r[0]:%H:%M}" if same_day else f"{r[0]:%d/%m %Hh}" for r in hist]
        self.item_chart.lines(labels, [("Mínimo", C["green"], [h[1] for h in hist]),
                                       ("Lo normal", C["gold"], [nor] * len(hist))],
                              title=f"Precio por unidad · {per}")
        ahora = f"{self._hoy().hour:02d}h"
        ih = d.item_hours(iid)
        if ih:
            self.item_hours.bars([f"{h:02d}h" for h, _ in ih], [v for _, v in ih], money=True, signed=False,
                                 marca=ahora, title=f"Por hora · {d.days_loaded()} días")
        else:
            self.item_hours.message("Hace falta tener escaneos a varias horas distintas.")
        it = d.item_hours(iid, 24)
        if it:
            self.item_hours_today.bars([f"{h:02d}h" for h, _ in it], [v for _, v in it], money=True, signed=False,
                                       marca=ahora, title="Por hora · últimas 24 h")
        else:
            self.item_hours_today.message("Últimas 24 h: no hay escaneos a varias horas.")


if __name__ == "__main__":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # texto nítido en pantallas con escalado
    except Exception:  # noqa: BLE001
        pass
    App().mainloop()
