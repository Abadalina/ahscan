"""La cartera del jugador (trader/cartera.json): leer, guardar y apuntar movimientos.

La usan la app (página «Mi cartera») y ahtrader.py. Siempre se lee del disco antes de cambiar nada y se guarda
de golpe, así la app y la consola no se pisan. Cada cambio deja una copia en trader/copias_cartera/ y una línea
en "cambios" (fecha, quién y qué), para poder saber después qué se tocó.
"""
import json
import os
import re
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
RUTA = os.path.join(HERE, "trader", "cartera.json")
MAX_COPIAS, MAX_CAMBIOS = 60, 200
CORTE = 0.05


class CarteraError(Exception):
    """Algo que el usuario puede corregir (el texto se le enseña tal cual)."""


def leer():
    """Si el archivo existe pero no se puede leer, falla: nunca se machaca una cartera por no entenderla."""
    if not os.path.exists(RUTA):
        return {"oro": None, "posiciones": {}, "historial": []}
    try:
        with open(RUTA, encoding="utf-8") as f:
            c = json.load(f)
    except ValueError as ex:
        raise CarteraError(f"cartera.json está dañado y no lo he tocado: {ex}")
    c.setdefault("oro", None)
    c.setdefault("posiciones", {})
    c.setdefault("historial", [])
    return c


def _escribe(texto):
    os.makedirs(os.path.dirname(RUTA), exist_ok=True)
    tmp = RUTA + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, RUTA)


def _dir_copias():
    return os.path.join(os.path.dirname(RUTA), "copias_cartera")


def texto_actual():
    try:
        with open(RUTA, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def guardar(c):
    """Guarda y deja copia de lo que había. Devuelve el texto guardado."""
    antes = texto_actual()
    if antes is not None:
        os.makedirs(_dir_copias(), exist_ok=True)
        nombre = f"cartera_{datetime.now():%Y%m%d_%H%M%S_%f}.json"
        with open(os.path.join(_dir_copias(), nombre), "w", encoding="utf-8") as f:
            f.write(antes)
        for viejo in sorted(os.listdir(_dir_copias()))[:-MAX_COPIAS]:
            os.remove(os.path.join(_dir_copias(), viejo))
    texto = json.dumps(c, indent=2, ensure_ascii=False)
    _escribe(texto)
    return texto


def restaurar(texto):
    _escribe(texto)


def ahora():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def anotar(c, origen, texto):
    c["cambios"] = (c.get("cambios") or [])[-(MAX_CAMBIOS - 1):] + [{"fecha": ahora(), "origen": origen, "texto": texto}]


def txt(oro):
    """Oro en formato del juego: 1g 48s 20c."""
    if oro is None:
        return "-"
    c = int(round(abs(oro) * 1e4))
    g, s, k = c // 10000, c // 100 % 100, c % 100
    partes = [f"{g:,}g".replace(",", ".")] if g else []
    if s or (g and k):
        partes.append(f"{s}s")
    if k or not partes:
        partes.append(f"{k}c")
    return ("-" if oro < 0 else "") + " ".join(partes)


def leer_oro(t):
    """«1022», «1.022», «1022,5», «27s 88c», «1g 48s» → oro. Error si no se entiende."""
    s = (t or "").strip().lower()
    if not s:
        raise CarteraError("Falta una cantidad de oro.")
    mal = CarteraError(f"No entiendo «{t}». Ejemplos: 1g 48s 20c · 27s 88c · 1022")
    miles = r"[1-9]\d{0,2}(\.\d{3})+"          # 1.022 = mil veintidós (como lo escribe la app)
    if re.search(r"[gsc]", s):
        m = re.fullmatch(r"(?:([\d.]+)\s*g)?\s*(?:(\d+)\s*s)?\s*(?:(\d+)\s*c)?", s)
        if not m or not any(m.groups()):
            raise mal
        ge = m.group(1) or "0"
        ge = ge.replace(".", "") if re.fullmatch(miles, ge) else ge
        try:
            v = float(ge)
        except ValueError:
            raise mal
        return round(v + int(m.group(2) or 0) / 100 + int(m.group(3) or 0) / 10000, 6)
    if re.fullmatch(miles + r"(,\d+)?", s):
        s = s.replace(".", "")
    s = s.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        raise mal
    return round(float(s), 6)


def leer_cant(t):
    s = re.sub(r"[.\s]", "", t or "")
    if not s.isdigit() or int(s) <= 0:
        raise CarteraError("La cantidad tiene que ser un número entero mayor que cero.")
    return int(s)


def leer_fecha(t):
    """«6/12», «06/12/2026» o «2026-12-06» → «2026-12-06». Vacío → None."""
    s = (t or "").strip()
    if not s:
        return None
    hoy = datetime.now()
    try:
        if re.fullmatch(r"\d{1,2}/\d{1,2}", s):
            d, m = map(int, s.split("/"))
            f = datetime(hoy.year, m, d)
            if (hoy - f).days > 60:            # 5/1 dicho en diciembre es del año que viene
                f = datetime(hoy.year + 1, m, d)
            return f.strftime("%Y-%m-%d")
        return datetime.strptime(s, "%d/%m/%Y" if "/" in s else "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise CarteraError(f"No entiendo la fecha «{t}». Ejemplo: 6/12")


# ---------------------------------------------------------------- movimientos (cambian c, no guardan)

def poner_oro(c, oro, origen="app"):
    anotar(c, origen, f"Oro: {txt(c.get('oro'))} → {txt(oro)}")
    c["oro"] = oro


def comprar(c, iid, nombre, cant, precio, vender_desde=None, descontar=True, origen="app"):
    k, tot, t = str(iid), cant * precio, ahora()
    if descontar and c.get("oro") is not None and c["oro"] + 1e-6 < tot:
        raise CarteraError(f"Esa compra son {txt(tot)} y solo tienes apuntados {txt(c['oro'])}. "
                           "Cambia antes tu oro o no lo descuentes.")
    p = c["posiciones"].get(k) or {"nombre": nombre, "cant": 0, "precio": 0.0}
    p["precio"] = (p["cant"] * p["precio"] + tot) / (p["cant"] + cant)
    p["cant"] += cant
    p.setdefault("desde", t)
    if vender_desde:
        p["vender_desde"] = vender_desde
    c["posiciones"][k] = p
    if descontar and c.get("oro") is not None:
        c["oro"] = round(c["oro"] - tot, 6)
    c["historial"].append({"fecha": t, "tipo": "compra", "item": int(iid), "nombre": p["nombre"], "cant": cant,
                           "precio": precio, "origen": origen})
    anotar(c, origen, f"Compra: {cant} {p['nombre']} a {txt(precio)} (total {txt(tot)})")
    return p


def vender(c, iid, cant, precio, en_mano=False, por_cobrar=False, corte=CORTE, origen="app"):
    """Devuelve (cobro, ganancia). por_cobrar: el dinero aún no lo tienes; se apunta como pendiente."""
    k = str(iid)
    p = c["posiciones"].get(k)
    if not p or p["cant"] < cant:
        raise CarteraError(f"Solo tienes {p['cant'] if p else 0} de {p['nombre'] if p else k} apuntadas.")
    cobro = cant * precio * (1 if en_mano else 1 - corte)
    gan = cobro - cant * p["precio"]
    t = ahora()
    p["cant"] -= cant
    if not p["cant"]:
        del c["posiciones"][k]
    if por_cobrar:
        c.setdefault("por_cobrar", []).append({"quien": f"{cant} {p['nombre']}", "oro": round(cobro, 4), "desde": t[:10]})
    elif c.get("oro") is not None:
        c["oro"] = round(c["oro"] + cobro, 6)
    c["historial"].append({"fecha": t, "tipo": "venta", "item": int(iid), "nombre": p["nombre"], "cant": cant,
                           "precio": precio, "ganancia": round(gan, 4), "origen": origen})
    anotar(c, origen, f"Venta: {cant} {p['nombre']} a {txt(precio)} (cobras {txt(cobro)}, ganancia {txt(gan)})")
    return cobro, gan


def editar(c, iid, cant, precio, vender_desde, origen="app"):
    p = c["posiciones"].get(str(iid))
    if not p:
        raise CarteraError("Esa posición ya no está en la cartera.")
    anotar(c, origen, f"Corregida {p['nombre']}: {p['cant']} a {txt(p['precio'])} → {cant} a {txt(precio)}")
    p["cant"], p["precio"] = cant, precio
    if vender_desde:
        p["vender_desde"] = vender_desde
    else:
        p.pop("vender_desde", None)


def quitar(c, iid, origen="app"):
    p = c["posiciones"].pop(str(iid), None)
    if not p:
        raise CarteraError("Esa posición ya no está en la cartera.")
    anotar(c, origen, f"Quitada de la cartera: {p['cant']} {p['nombre']} a {txt(p['precio'])}")


def nuevo_cobro(c, quien, oro, origen="app"):
    if not quien.strip():
        raise CarteraError("Escribe quién te debe el oro o de qué es.")
    c.setdefault("por_cobrar", []).append({"quien": quien.strip(), "oro": oro, "desde": ahora()[:10]})
    anotar(c, origen, f"Por cobrar: {txt(oro)} de {quien.strip()}")


def cerrar_cobro(c, cobro, cobrado, origen="app"):
    """cobrado=True suma el oro; False solo lo quita de la lista."""
    lista = c.get("por_cobrar") or []
    if cobro not in lista:
        raise CarteraError("Ese cobro ya no está en la lista.")
    lista.remove(cobro)
    if cobrado and c.get("oro") is not None:
        c["oro"] = round(c["oro"] + cobro["oro"], 6)
    anotar(c, origen, f"{'Cobrado' if cobrado else 'Quitado de por cobrar'}: {txt(cobro['oro'])} de {cobro['quien']}")
