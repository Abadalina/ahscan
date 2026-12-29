"""Caché de los escaneos: cada foto se lee del CSV una sola vez y se guarda lista para usar.

historico.csv (addon) y api_<casa>.csv solo crecen por el final, así que aquí se lee únicamente lo añadido desde la
última vez. La caché (cache_datos.sqlite) se puede borrar sin perder nada: se rehace sola a partir de los CSV.
"""
import csv
import marshal
import mmap
import os
import sqlite3
import sys

VERSION = f"1-{sys.version_info[0]}.{sys.version_info[1]}"   # marshal depende de la versión de Python
COLA = 256     # bytes que se comparan para saber dónde nos quedamos (aunque se haya podado el principio)


def _int(x):
    return int(x) if x else None


def _abrir(path):
    db = sqlite3.connect(os.path.join(os.path.dirname(os.path.abspath(path)), "cache_datos.sqlite"), timeout=60)
    db.execute("CREATE TABLE IF NOT EXISTS fotos(n INTEGER PRIMARY KEY AUTOINCREMENT, fuente TEXT, clave TEXT, "
               "datos BLOB, UNIQUE(fuente, clave))")
    db.execute("CREATE TABLE IF NOT EXISTS meta(fuente TEXT PRIMARY KEY, version TEXT, cola BLOB, nombres BLOB)")
    return db


class Cache:
    """api=False: historico.csv (clave «fecha|hora|reino|facción»). api=True: CSV de la API (clave = ts)."""

    def __init__(self, path, api=False):
        self.path, self.api, self.fuente = path, api, os.path.basename(path)
        self.db = _abrir(path)
        try:
            self._poner_al_dia()
        except BaseException:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.db.close()

    def _poner_al_dia(self):
        db = self.db
        db.execute("BEGIN IMMEDIATE")       # la app y ahtrader.py no la actualizan a la vez
        with db:
            m = db.execute("SELECT version, cola, nombres FROM meta WHERE fuente=?", (self.fuente,)).fetchone()
            self.nombres = {}
            with open(self.path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                cab = mm.find(b"\n") + 1
                fin = mm.rfind(b"\n") + 1       # una línea a medio escribir se deja para la próxima
                desde = cab
                pos = mm.rfind(m[1]) if m and m[0] == VERSION and m[1] else -1
                if pos >= 0:
                    desde = pos + len(m[1])
                    self.nombres = marshal.loads(m[2])
                elif m:                          # el CSV no es la continuación de lo guardado: se rehace
                    db.execute("DELETE FROM fotos WHERE fuente=?", (self.fuente,))
                if desde < fin:
                    cols = mm[:cab].decode("utf-8-sig").strip().split(",")
                    mm.seek(desde)
                    self._leer(cols, _Lineas(mm, fin))
                    cola = mm[max(cab, fin - COLA):fin]
                    db.execute("INSERT OR REPLACE INTO meta VALUES(?,?,?,?)",
                               (self.fuente, VERSION, cola, marshal.dumps(self.nombres)))
                if self.api and fin > cab:       # fotos que ya se han podado del CSV
                    primero = int(mm[cab:mm.find(b",", cab)])
                    db.execute("DELETE FROM fotos WHERE fuente=? AND CAST(clave AS INTEGER)<?", (self.fuente, primero))

    def _leer(self, cols, lineas):
        ix = {c: i for i, c in enumerate(cols)}
        if self.api:
            kc, campos = [ix["ts"]], ("item_id", "nombre", "min", "median", "qty", "listings")
        else:
            kc = [ix[c] for c in ("fecha", "hora", "reino", "faccion")]
            campos = ("item_id", "nombre", "precio_min", "precio_mediana", "cantidad", "subastas")
        i, n, a, b, c, d = (ix[x] for x in campos)
        actual, items, nombres = None, {}, self.nombres
        for r in csv.reader(lineas):
            k = r[kc[0]] if self.api else "|".join([r[j] for j in kc])
            if k != actual:
                self._guardar(actual, items)
                actual, items = k, {}
            iid = int(r[i])
            # Addon: manda el último nombre. API: el primero que llegue.
            if (r[n] and not (self.api and nombres.get(iid))) or iid not in nombres:
                nombres[iid] = r[n]
            items[iid] = (_int(r[a]), _int(r[b]), int(r[c] or 0), int(r[d] or 0))
        self._guardar(actual, items)

    def _guardar(self, clave, items):
        if clave is None:
            return
        v = self.db.execute("SELECT datos FROM fotos WHERE fuente=? AND clave=?", (self.fuente, clave)).fetchone()
        if v:                                    # el resto de una foto que se leyó a medias
            items = {**marshal.loads(v[0]), **items}
            self.db.execute("UPDATE fotos SET datos=? WHERE fuente=? AND clave=?",
                            (marshal.dumps(items), self.fuente, clave))
        else:
            self.db.execute("INSERT INTO fotos(fuente, clave, datos) VALUES(?,?,?)",
                            (self.fuente, clave, marshal.dumps(items)))

    def claves(self):
        return [k for k, in self.db.execute("SELECT clave FROM fotos WHERE fuente=? ORDER BY n", (self.fuente,))]

    def fotos(self, desde=None, hasta=None):
        """(clave, {item: (mín, mediana, unidades, subastas)}) en el orden del CSV. desde/hasta: ts, solo API."""
        q, v = "SELECT clave, datos FROM fotos WHERE fuente=?", [self.fuente]
        if desde is not None:
            q, v = q + " AND CAST(clave AS INTEGER)>=?", v + [desde]
        if hasta is not None:
            q, v = q + " AND CAST(clave AS INTEGER)<?", v + [hasta]
        for k, d in self.db.execute(q + " ORDER BY n", v):
            yield k, marshal.loads(d)


class _Lineas:
    """Líneas de texto de un mmap hasta `fin`, para csv.reader."""

    def __init__(self, mm, fin):
        self.mm, self.fin = mm, fin

    def __iter__(self):
        while self.mm.tell() < self.fin:
            yield self.mm.readline().decode("utf-8")


def podar_api(path, desde):
    """Quita del principio del CSV de la API las filas con ts < desde (el fichero está ordenado por ts)."""
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        cab = mm.find(b"\n") + 1
        lo, hi = cab, len(mm)
        while lo < hi:                           # búsqueda binaria de la primera línea que se queda
            ini = mm.rfind(b"\n", cab, (lo + hi) // 2) + 1 or cab
            sig = mm.find(b"\n", ini) + 1 or len(mm)
            if int(mm[ini:mm.find(b",", ini)]) < desde:
                lo = sig
            else:
                hi = ini
        if lo == cab:
            return False
        with open(path + ".tmp", "wb") as o:
            o.write(mm[:cab])
            for p in range(lo, len(mm), 1 << 24):
                o.write(mm[p:min(len(mm), p + (1 << 24))])
    os.replace(path + ".tmp", path)
    return True
