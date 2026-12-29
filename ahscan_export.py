"""Exporta los escaneos de AHScan (SavedVariables) a historico.csv sin duplicar.

Uso:
    python ahscan_export.py                      # busca AHScan.lua en las rutas habituales
    python ahscan_export.py RUTA\\AHScan.lua      # o le indicas el archivo
    python ahscan_export.py RUTA\\AHScan.lua --csv otro.csv
    python ahscan_export.py --limpiar            # además vacía los escaneos del archivo del juego

Los precios están en cobre (10000 = 1 de oro).
"""
import argparse
import csv
import glob
import os
import re
import shutil
import subprocess
import sys

COLUMNS = ["fecha", "hora", "reino", "faccion", "item_id", "nombre",
           "precio_min", "precio_mediana", "cantidad", "subastas"]

DEFAULT_GLOBS = [
    r"C:\Program Files (x86)\World of Warcraft\_forever_\WTF\Account\*\SavedVariables\AHScan.lua",
    r"C:\Program Files\World of Warcraft\_forever_\WTF\Account\*\SavedVariables\AHScan.lua",
    r"D:\World of Warcraft\_forever_\WTF\Account\*\SavedVariables\AHScan.lua",
]

# --- Lector mínimo de tablas Lua (formato SavedVariables) -------------------

TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<comment>--[^\n]*)
  | (?P<string>"(?:\\.|\\\n|[^"\\])*")
  | (?P<number>-?(?:0[xX][0-9a-fA-F]+|\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<punct>[{}\[\]=,;])
""", re.VERBOSE | re.DOTALL)

ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'",
           "a": "\a", "b": "\b", "f": "\f", "v": "\v", "\n": "\n"}


def unescape(s):
    out, i = [], 0
    raw = bytearray()
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            if n.isdigit():
                m = re.match(r"\d{1,3}", s[i + 1:])
                raw.append(int(m.group()))
                i += 1 + len(m.group())
                continue
            if raw:
                out.append(raw.decode("utf-8", "replace")); raw = bytearray()
            out.append(ESCAPES.get(n, n))
            i += 2
        else:
            if raw:
                out.append(raw.decode("utf-8", "replace")); raw = bytearray()
            out.append(c)
            i += 1
    if raw:
        out.append(raw.decode("utf-8", "replace"))
    return "".join(out)


def tokenize(text):
    pos = 0
    for m in TOKEN_RE.finditer(text):
        if m.start() != pos:
            raise ValueError(f"Carácter inesperado en la posición {pos}: {text[pos:pos+20]!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind in ("ws", "comment"):
            continue
        yield kind, m.group()
    if pos != len(text):
        raise ValueError(f"Carácter inesperado en la posición {pos}")


class Parser:
    def __init__(self, text):
        self.toks = list(tokenize(text))
        self.i = 0

    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else (None, None)

    def take(self, expected=None):
        tok = self.peek()
        if expected is not None and tok[1] != expected:
            raise ValueError(f"Se esperaba {expected!r} y llegó {tok[1]!r}")
        self.i += 1
        return tok

    def value(self):
        kind, v = self.take()
        if v == "{":
            return self.table()
        if kind == "string":
            return unescape(v[1:-1])
        if kind == "number":
            n = float(int(v, 16)) if v.lower().startswith(("0x", "-0x")) else float(v)
            return int(n) if n.is_integer() else n
        if v == "true":
            return True
        if v == "false":
            return False
        if v == "nil":
            return None
        raise ValueError(f"Valor inesperado: {v!r}")

    def table(self):
        result, idx = {}, 1
        while self.peek()[1] != "}":
            if self.peek()[1] == "[":
                self.take("[")
                key = self.value()
                self.take("]")
                self.take("=")
                result[key] = self.value()
            elif self.peek()[0] == "name" and self.peek(1)[1] == "=":
                key = self.take()[1]
                self.take("=")
                result[key] = self.value()
            else:
                result[idx] = self.value()
                idx += 1
            if self.peek()[1] in (",", ";"):
                self.take()
        self.take("}")
        return result

    def chunk(self):
        out = {}
        while self.peek()[0] is not None:
            name = self.take()[1]
            self.take("=")
            out[name] = self.value()
        return out


def as_list(t):
    if isinstance(t, list):
        return t
    if not isinstance(t, dict):
        return []
    return [t[k] for k in sorted(k for k in t if isinstance(k, int))]


# --- Exportación ------------------------------------------------------------

# Desde el 21-nov el cliente de Forever devuelve GetRealmName() vacío. El addon guarda entonces
# "Servidor <id>" (id del GUID). El servidor de tu personaje principal (el de más nivel) es este reino;
# los de otros servidores (alters en otros reinos) se quedan como "Servidor <id>" y el VPS los ignora.
REINO_DEFECTO = "CAMWOW EU4 Realm 4 PvP"
_SV_CACHE = {}


def load_db(path):
    st = os.stat(path)
    k = (path, st.st_mtime, st.st_size)
    if k not in _SV_CACHE:
        with open(path, encoding="utf-8", errors="replace") as f:
            _SV_CACHE.clear()
            _SV_CACHE[k] = Parser(f.read()).chunk().get("AHScanDB") or {}
    return _SV_CACHE[k]


def servidor_principal(sv_paths):
    """Id del servidor del personaje de más nivel (tu cazador). AHSCAN_SERVIDOR en el entorno lo fuerza."""
    if os.environ.get("AHSCAN_SERVIDOR"):
        return os.environ["AHSCAN_SERVIDOR"]
    mejor = (-1, None)
    for p in sv_paths:
        for inv in (load_db(p).get("inventario") or {}).values():
            if isinstance(inv, dict) and inv.get("srv") and (inv.get("nivel") or 0) > mejor[0]:
                mejor = (inv.get("nivel") or 0, str(inv["srv"]))
    return mejor[1]


def reino(r, srv=None, principal=None):
    """Reino de un escaneo. None = de un servidor que aún no se sabe si es el tuyo (no exportar todavía)."""
    if not r:
        return REINO_DEFECTO                     # escaneos del 21 al 25-nov: solo jugabas en tu reino
    if not r.startswith("Servidor "):
        return r
    srv = str(srv or r.split()[-1])
    if principal is None:
        return None
    return REINO_DEFECTO if srv == principal else r


def load_scans(path):
    return as_list(load_db(path).get("scans"))


def existing_keys(csv_path):
    keys = set()
    if not os.path.exists(csv_path):
        return keys
    try:
        import cache_datos
        with cache_datos.Cache(csv_path) as c:
            for k in c.claves():
                fecha, hora, r, faccion = k.split("|")
                keys.add((fecha, hora, reino(r, principal=""), faccion))
        return keys
    except Exception:  # noqa: BLE001 - sin caché: se lee el CSV entero
        keys.clear()
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            keys.add((row["fecha"], row["hora"], reino(row["reino"], principal=""), row.get("faccion", "")))
    return keys


def export(sv_paths, csv_path):
    seen = existing_keys(csv_path)
    new_file = not os.path.exists(csv_path)
    added_scans = added_rows = skipped = esperando = otros = 0
    principal = servidor_principal(sv_paths)

    scans = []
    for p in sv_paths:
        scans.extend(load_scans(p))
    scans.sort(key=lambda s: s.get("t", 0))

    with open(csv_path, "a", newline="", encoding="utf-8-sig" if new_file else "utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(COLUMNS)
        for s in scans:
            r = reino(s.get("reino", ""), s.get("srv"), principal)
            if r is None:
                esperando += 1
                continue
            if r.startswith("Servidor "):        # subasta de un alter en otro reino: no se mezcla
                otros += 1
                continue
            key = (s.get("fecha", ""), s.get("hora", ""), r, s.get("faccion", ""))
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            items = s.get("items") or {}
            for item_id in sorted(items, key=lambda k: (not isinstance(k, int), k)):
                it = items[item_id]
                w.writerow([key[0], key[1], key[2], key[3], item_id, it.get("n", ""),
                            it.get("m", ""), it.get("d", ""), it.get("q", 0), it.get("a", 0)])
                added_rows += 1
            added_scans += 1

    print(f"Escaneos nuevos: {added_scans} ({added_rows} filas). Ya estaban: {skipped}.")
    if otros:
        print(f"{otros} escaneos de alters en otros reinos: no se guardan (no son tu subasta).")
    if esperando:
        print(f"{esperando} escaneos esperan: entra con tu personaje principal y haz /reload para saber cuál es tu reino.")
    print(f"CSV: {os.path.abspath(csv_path)}")


# --- Inventario y precios para el tooltip ------------------------------------

def export_inventario(sv_paths, json_path):
    """AHScanDB.inventario (bolsas, banco y oro de cada personaje) → JSON. Devuelve el nº de personajes."""
    import json
    out = {}
    principal = servidor_principal(sv_paths)
    for p in sv_paths:
        db = load_db(p)
        todos = db.get("inventario") or {}
        con_guid = any(isinstance(v, dict) and v.get("guid") for v in todos.values())
        # Desde el 29-nov la clave lleva "#id" para separar personajes con el mismo nombre. El de más nivel se
        # queda con el nombre a secas; los demás llevan el id. Las claves sin "#" mezclaban personajes.
        por_nombre = {}
        for k, v in todos.items():
            if isinstance(v, dict) and "#" in str(k):
                por_nombre.setdefault(str(k).split("#")[0], []).append((v.get("nivel") or 0, str(k)))
        mejor = {base: max(l)[1] for base, l in por_nombre.items()}
        for pj, inv in todos.items():
            if not isinstance(inv, dict):
                continue
            base, _, pid = str(pj).partition("#")
            if pid:
                viejo = todos.get(base)
                if mejor[base] == pj and not inv.get("banco_t") and isinstance(viejo, dict) and viejo.get("banco_t")                         and (inv.get("nivel") or 0) >= 60:
                    # Banco leído antes de separar personajes (era del principal) hasta que lo vuelva a abrir.
                    inv = dict(inv, banco=viejo.get("banco"), banco_t=viejo["banco_t"],
                               nombres={**(viejo.get("nombres") or {}), **(inv.get("nombres") or {})})
                pj = base if mejor[base] == pj else "%s (%s)" % (base, pid)
            elif base in por_nombre:
                continue                         # entrada mezclada: ya hay una buena con id
            if not inv.get("guid"):
                if con_guid:
                    continue                     # entrada antigua (del 21 al 25-nov mezclaba personajes)
                if str(pj).startswith("-"):
                    pj = REINO_DEFECTO + pj
            elif str(pj).startswith("Servidor ") and principal and str(inv.get("srv")) == principal:
                pj = REINO_DEFECTO + "-" + str(pj).split("-", 1)[1]
            nuevo = {
                "t": inv.get("t") or 0, "oro": (inv.get("oro") or 0) / 1e4, "nivel": inv.get("nivel"),
                "banco_t": inv.get("banco_t"),
                "bolsas": {str(k): v for k, v in (inv.get("bolsas") or {}).items()},
                "banco": {str(k): v for k, v in (inv.get("banco") or {}).items()},
                "nombres": {str(k): v for k, v in (inv.get("nombres") or {}).items() if v},
                "equipo": {str(k): v for k, v in (inv.get("equipo") or {}).items() if isinstance(v, dict)},
                "fichas": {str(k): v for k, v in (inv.get("fichas") or {}).items() if isinstance(v, dict)},
                "hoja": inv.get("hoja") or {},
            }
            prev = out.get(pj)
            if not prev:
                out[pj] = nuevo
                continue
            # Mezcla parte a parte: bolsas/oro/equipo del más reciente que no esté vacío (al cerrar sesión
            # el juego guardaba todo vacío) y banco del que se leyó más tarde.
            a, b = sorted((prev, nuevo), key=lambda x: x["t"])
            res = dict(b)
            if not b["bolsas"] and not b["oro"]:
                res.update(t=a["t"], oro=a["oro"], bolsas=a["bolsas"])
            if not b["equipo"]:
                res["equipo"] = a["equipo"]
            res["fichas"] = b["fichas"] or a["fichas"]
            res["hoja"] = b["hoja"] or a["hoja"]
            if (a.get("banco_t") or 0) > (b.get("banco_t") or 0):
                res.update(banco=a["banco"], banco_t=a["banco_t"])
            res["nombres"] = {**a["nombres"], **b["nombres"]}
            out[pj] = res
    if out:
        os.makedirs(os.path.dirname(json_path), exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False)
    return len(out)


def addon_dir(sv_path):
    """...\\_forever_\\WTF\\Account\\X\\SavedVariables\\AHScan.lua → ...\\_forever_\\Interface\\AddOns\\AHScan"""
    base = os.path.abspath(os.path.join(os.path.dirname(sv_path), "..", "..", "..", ".."))
    return os.path.join(base, "Interface", "AddOns", "AHScan")


def write_api_prices(api_csv, dest_dir, max_age_days=3):
    """Último precio de la API de cada ítem → AHScan_API.lua (lo lee el addon para el tooltip)."""
    import time
    if not (os.path.exists(api_csv) and os.path.isdir(dest_dir)):
        return 0
    lim = time.time() - max_age_days * 86400
    last = {}
    import cache_datos
    with cache_datos.Cache(api_csv, api=True) as c:
        for k, items in c.fotos(desde=int(lim)):
            t = int(k)
            for iid, (mn, md, q, _) in items.items():
                if mn and (iid not in last or last[iid][3] <= t):
                    last[iid] = (mn, md or mn, q, t)
    if not last:
        return 0
    lines = ["-- Lo genera la app del PC al exportar. No lo edites. Se carga al entrar al juego o con /reload.",
             f"AHScanAPI = {{ t = {max(v[3] for v in last.values())}, p = {{"]
    lines += [f"[{i}]={{{m},{d},{q},{t}}}," for i, (m, d, q, t) in sorted(last.items())]
    lines.append("} }")
    tmp = os.path.join(dest_dir, "AHScan_API.lua.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, os.path.join(dest_dir, "AHScan_API.lua"))
    return len(last)


# --- Limpieza del archivo del juego ------------------------------------------

def lua_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def lua_value(v, depth=0):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, dict):
        if not v:
            return "{\n" + "\t" * depth + "}"
        pad = "\t" * (depth + 1)
        lines = []
        for k, val in v.items():
            key = f"[{k}]" if isinstance(k, (int, float)) and not isinstance(k, bool) else f"[{lua_str(str(k))}]"
            lines.append(f"{pad}{key} = {lua_value(val, depth + 1)},")
        return "{\n" + "\n".join(lines) + "\n" + "\t" * depth + "}"
    raise TypeError(f"Tipo no soportado: {type(v)}")


def wow_running():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    except OSError:
        return False
    names = [line.split('","')[0].strip('"').lower() for line in out.splitlines() if line]
    return any(n.startswith("wow") and n.endswith(".exe") for n in names)


def clear_scans(sv_path, backup_dir):
    """Deja vacía la lista de escaneos; conserva la lista de ítems, la posición de la ventana, etc."""
    with open(sv_path, encoding="utf-8", errors="replace") as f:
        data = Parser(f.read()).chunk()
    db = data.get("AHScanDB")
    if not isinstance(db, dict):
        return 0
    n = len(as_list(db.get("scans")))
    if n == 0:
        return 0
    shutil.copy2(sv_path, os.path.join(backup_dir, "copia_AHScan.lua"))  # por si acaso
    db["scans"] = {}
    with open(sv_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\nAHScanDB = " + lua_value(db) + "\n")
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("savedvariables", nargs="*", help="Ruta(s) a AHScan.lua")
    ap.add_argument("--limpiar", action="store_true",
                    help="tras exportar, vacía los escaneos del archivo del juego (solo con el juego cerrado)")
    default_csv = os.path.join(os.path.dirname(os.path.abspath(__file__)), "historico.csv")
    ap.add_argument("--csv", default=default_csv, help="CSV de salida (por defecto historico.csv junto al script)")
    args = ap.parse_args()

    paths = args.savedvariables
    if not paths:
        for g in DEFAULT_GLOBS:
            paths.extend(glob.glob(g))
    if not paths:
        sys.exit("No encontré AHScan.lua. Pásame la ruta: python ahscan_export.py "
                 r"'...\_forever_\WTF\Account\TU_CUENTA\SavedVariables\AHScan.lua'")
    for p in paths:
        print(f"Leyendo {p}")
    try:
        export(paths, args.csv)
    except PermissionError:
        sys.exit(f"\nNo puedo escribir en {args.csv}. ¿Lo tienes abierto en Excel? Ciérralo y vuelve a intentarlo.")

    if args.limpiar:
        print()
        if wow_running():
            print("El juego está abierto, así que NO he vaciado su archivo: el juego lo volvería a")
            print("sobrescribir con lo que tiene en memoria al hacer /reload o salir.")
            print("Opciones: cierra el juego y vuelve a ejecutar esto, o en el juego escribe /ahscan limpiar.")
            print("(No pasa nada si no limpias: la próxima exportación no duplica escaneos.)")
        else:
            backup_dir = os.path.dirname(os.path.abspath(args.csv))
            for p in paths:
                n = clear_scans(p, backup_dir)
                print(f"Vaciado el archivo del juego: {n} escaneos borrados (ya están en el CSV).")
            print("Copia de seguridad del archivo anterior: copia_AHScan.lua")


if __name__ == "__main__":
    main()
