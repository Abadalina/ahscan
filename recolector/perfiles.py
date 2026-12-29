"""Perfiles de los usuarios del Discord: cada uno con su oro, sus posiciones y lo que vigila.

Un archivo por persona en perfiles/<id de Discord>.json (lo escribe el bot con /oro, /compra, /venta, /track…).
Lo que ya se ha avisado va aparte, en perfiles/<id>.estado.json (lo escribe avisos.py), para que el bot y
los avisos nunca escriban el mismo archivo. /deshacer usa las copias de perfiles/<id>.copias.json.

El dueño del bot sigue usando trader/cartera.json desde la app del PC (cartera.json en el VPS): su perfil
solo guarda la lista de /track. Los movimientos (comprar, vender…) son los de cartera_datos.py, los mismos
que usa la app.

    python3 perfiles.py --seco      ver qué avisos privados se mandarían ahora, sin mandar nada
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import cartera_datos as cd

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "perfiles")
MAX_COPIAS = 15
MAX_TRACK = 25
API = "https://discord.com/api/v10"

_cerrojos, _cerrojo = {}, threading.Lock()


def _id(uid):
    uid = str(uid)
    if not re.fullmatch(r"\d{5,25}", uid):
        raise ValueError(f"id de Discord raro: {uid!r}")
    return uid


def ruta(uid, extra=""):
    return os.path.join(DIR, f"{_id(uid)}{extra}.json")


def cerrojo(uid):
    """Un cerrojo por persona: dos comandos suyos a la vez no se pisan."""
    with _cerrojo:
        return _cerrojos.setdefault(str(uid), threading.Lock())


def _leer_json(p, defecto):
    if not os.path.exists(p):
        return defecto
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _escribir(p, obj):
    os.makedirs(DIR, exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def nuevo(uid, nombre, dueno=False):
    return {"id": _id(uid), "nombre": nombre, "creado": cd.ahora(), "dueno": dueno,
            "oro": None, "posiciones": {}, "historial": [], "cambios": [], "track": []}


def existe(uid):
    return os.path.exists(ruta(uid))


def leer(uid, nombre="", dueno=False):
    """El perfil de uid; si no existe, uno vacío (no se guarda hasta que cambie algo)."""
    try:
        c = _leer_json(ruta(uid), None)
    except ValueError as ex:
        raise cd.CarteraError(f"Tu perfil está dañado y no lo he tocado ({ex}). Avisa al dueño del bot.")
    if c is None:
        return nuevo(uid, nombre, dueno)
    for k, v in (("posiciones", {}), ("historial", []), ("cambios", []), ("track", []), ("oro", None)):
        c.setdefault(k, v)
    if nombre:
        c["nombre"] = nombre
    if dueno:
        c["dueno"] = True
    return c


def guardar(uid, c):
    """Guarda el perfil y deja la versión anterior para /deshacer."""
    p = ruta(uid)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            antes = f.read()
        copias = _leer_json(ruta(uid, ".copias"), [])
        copias = (copias + [antes])[-MAX_COPIAS:]
        _escribir(ruta(uid, ".copias"), copias)
    _escribir(p, c)


def deshacer(uid):
    """Vuelve a la versión anterior. Devuelve el último cambio deshecho (texto) o None si no hay nada."""
    copias = _leer_json(ruta(uid, ".copias"), [])
    if not copias:
        return None
    actual = leer(uid)
    ult = (actual.get("cambios") or [{}])[-1].get("texto", "el último cambio")
    _escribir(ruta(uid), json.loads(copias.pop()))
    _escribir(ruta(uid, ".copias"), copias)
    return ult


def todos():
    if not os.path.isdir(DIR):
        return []
    return sorted(f[:-5] for f in os.listdir(DIR) if re.fullmatch(r"\d+\.json", f))


# ---------------------------------------------------------------- lista de seguimiento (/track)

def track_poner(c, iid, nombre, menor=None, mayor=None):
    """Añade o cambia un objeto de la lista. Devuelve True si era nuevo."""
    for t in c["track"]:
        if t["item"] == iid:
            t["nombre"] = nombre
            if menor is not None:
                t["menor"] = menor
            if mayor is not None:
                t["mayor"] = mayor
            cd.anotar(c, "discord", f"Vigilar {nombre}: avisos cambiados")
            return False
    if len(c["track"]) >= MAX_TRACK:
        raise cd.CarteraError(f"Ya vigilas {MAX_TRACK} objetos. Quita alguno con /track quitar.")
    t = {"item": iid, "nombre": nombre}
    if menor is not None:
        t["menor"] = menor
    if mayor is not None:
        t["mayor"] = mayor
    c["track"].append(t)
    cd.anotar(c, "discord", f"Vigilar {nombre}")
    return True


def consumible_poner(c, iid, nombre, base):
    """Añade un objeto a su lista de consumibles. base: la lista de partida si aún no tenía una propia
    (la del dueño para el dueño; vacía para los demás). Devuelve False si ya estaba."""
    lista = c.get("consumibles")
    if lista is None:
        lista = c["consumibles"] = [{"item": i, "nombre": n} for i, n in base]
    if any(x["item"] == iid for x in lista):
        return False
    if len(lista) >= MAX_TRACK:
        raise cd.CarteraError(f"Ya tienes {MAX_TRACK} consumibles. Quita alguno con /consumibles quitar.")
    lista.append({"item": iid, "nombre": nombre})
    cd.anotar(c, "discord", f"Consumible añadido: {nombre}")
    return True


def consumible_quitar(c, iid, base):
    lista = c.get("consumibles")
    if lista is None:
        lista = c["consumibles"] = [{"item": i, "nombre": n} for i, n in base]
    for x in lista:
        if x["item"] == iid:
            lista.remove(x)
            cd.anotar(c, "discord", f"Consumible quitado: {x['nombre']}")
            return x
    raise cd.CarteraError("Ese objeto no está en tu lista de consumibles.")


def track_quitar(c, iid):
    for t in c["track"]:
        if t["item"] == iid:
            c["track"].remove(t)
            cd.anotar(c, "discord", f"Dejar de vigilar {t['nombre']}")
            return t
    raise cd.CarteraError("Ese objeto no está en tu lista. Mírala con /track ver.")


# ---------------------------------------------------------------- avisos por mensaje privado

def _http(metodo, path, token, body=None):
    req = urllib.request.Request(API + path, method=metodo, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bot {token}", "Content-Type": "application/json",
                                          "User-Agent": "DiscordBot (https://github.com/Abadalina/ahscan, 1.0)"})
    for intento in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code == 429 and intento < 2:
                time.sleep(float(e.headers.get("Retry-After", "2")))
                continue
            raise


def mandar_privado(token, uid, est, texto, componentes=None):
    """Manda texto por privado a uid (en trozos de <2000; los botones, en el último). False si no se puede (privados cerrados…)."""
    try:
        if not est.get("canal"):
            est["canal"] = _http("POST", "/users/@me/channels", token, {"recipient_id": str(uid)})["id"]
        trozos, cur = [], ""
        for linea in texto.splitlines():
            if len(cur) + len(linea) + 1 > 1900:
                trozos.append(cur)
                cur = ""
            cur += linea + "\n"
        if cur.strip():
            trozos.append(cur)
        for i, t in enumerate(trozos):
            cuerpo = {"content": t, "allowed_mentions": {"parse": []}}
            botones = componentes if i == len(trozos) - 1 else None
            try:
                _http("POST", f"/channels/{est['canal']}/messages", token,
                      dict(cuerpo, components=botones) if botones else cuerpo)
            except urllib.error.HTTPError as e:
                if not botones or e.code != 400:
                    raise
                print(f"perfil {uid}: Discord no acepta los botones; va sin ellos")
                _http("POST", f"/channels/{est['canal']}/messages", token, cuerpo)
            time.sleep(0.5)
        return True
    except urllib.error.HTTPError as e:
        print(f"perfil {uid}: no puedo mandarle privados ({e.code})")
        if e.code in (403, 404):
            est.pop("canal", None)
        return False


def avisos_de(c, est, M, A, rec, hoy, nueva_foto, callados=(), objs=None):
    """Mensajes nuevos para el perfil c. Cambia est (qué se ha avisado ya). callados: objetos en silencio.
    En objs se apuntan (item, nombre, tipo) de cada aviso, para los botones."""
    g = A.g
    msgs = []
    act = est.setdefault("activos", {})
    nombres = {int(k): p["nombre"] for k, p in c.get("posiciones", {}).items()}
    nombres.update({int(t["item"]): t["nombre"] for t in c.get("track", [])})

    def disparar(clave, cond, texto):
        if cond and not act.get(clave):
            tipo, iid = clave.split(":")[:2]
            if int(iid) in callados:
                return
            msgs.append(texto)
            act[clave] = hoy
            if objs is not None:
                objs.append((int(iid), nombres.get(int(iid)) or iid, tipo))
        elif not cond and act.get(clave):
            act.pop(clave, None)

    if nueva_foto:
        for t in c.get("track", []):
            iid = int(t["item"])
            mn, _, q = M.stats.get(iid, (None, None, 0))
            if mn is None:
                continue
            if t.get("menor") is not None:
                disparar(f"menor:{iid}:{t['menor']}", mn <= t["menor"],
                         f"🟢 **{t['nombre']}** ha bajado a **{g(mn)}** (tu aviso: {g(t['menor'])} o menos) · {q} a la venta")
            if t.get("mayor") is not None:
                disparar(f"mayor:{iid}:{t['mayor']}", mn >= t["mayor"],
                         f"🔴 **{t['nombre']}** ha subido a **{g(mn)}** (tu aviso: {g(t['mayor'])} o más) · {q} a la venta")
        if not c.get("dueno"):      # las posiciones del dueño ya avisan en el canal
            for k, p in c.get("posiciones", {}).items():
                iid = int(k)
                mn, _, _ = M.stats.get(iid, (None, None, 0))
                if mn is None:
                    continue
                c_mat = A.coste(M, rec[iid][1], rec[iid][2]) if iid in rec else None
                objetivo = max(p["precio"] * 1.15 / (1 - A.CORTE), c_mat or 0)
                gan = p["cant"] * (mn * (1 - A.CORTE) - p["precio"])
                disparar(f"objetivo:{iid}", mn >= objetivo,
                         f"💰 **{p['nombre']}** está a **{g(mn)}**, por encima de tu objetivo {g(objetivo)}. "
                         f"Vendiendo tus {p['cant']} ganarías ≈ **{g(gan)}**.")
                ref = M.mediana_hist(iid)
                disparar(f"caida:{iid}", bool(ref) and ref < p["precio"] * 0.75,
                         f"⚠️ **{p['nombre']}**: su precio normal de las últimas 48 h ({g(ref)}) está más de un 25 % "
                         f"por debajo de lo que pagaste ({g(p['precio'])}). Revísalo.")
    if not c.get("dueno"):
        for k, p in c.get("posiciones", {}).items():
            vd = p.get("vender_desde")
            clave = f"vender:{k}:{vd}"
            if vd and hoy >= vd and not est.setdefault("dias", {}).get(clave):
                est["dias"][clave] = hoy
                msgs.append(f"📅 Hoy empieza tu plan de venta de **{p['cant']} {p['nombre']}**. "
                            "Véndelas en tandas, 1 cobre por debajo del más barato.")
    return msgs


def revisar(M, A, seco=False):
    """Avisos privados de todos los perfiles. Lo llama avisos.py después de cada foto."""
    import botones
    token = A.leer_env().get("DISCORD_BOT_TOKEN")
    rec, hoy = A.recetas(), datetime.now().strftime("%Y-%m-%d")
    for uid in todos():
        try:
            c = leer(uid)
            est = _leer_json(ruta(uid, ".estado"), {})
            nueva = M.ts > est.get("ultima_foto", 0)
            objs = []
            msgs = avisos_de(c, est, M, A, rec, hoy, nueva, botones.silencios(uid), objs)
            est["ultima_foto"] = M.ts
            if msgs:
                texto = f"**Tus avisos de la subasta** · {M.etiqueta()}\n" + "\n".join(msgs)
                if seco or not token:
                    print(f"[{'SECO' if seco else 'SIN TOKEN'}] para {c.get('nombre') or uid}:\n{texto}")
                    continue                  # sin mandar no se marca como avisado
                tengo = c.get("posiciones", {})
                if c.get("dueno"):
                    tengo = A.cartera_dueno().get("posiciones", {})
                if not mandar_privado(token, uid, est, texto, botones.componentes(objs, {int(k) for k in tengo})):
                    continue
            if not seco:
                _escribir(ruta(uid, ".estado"), est)
        except Exception as ex:   # un perfil roto no para los demás
            print(f"perfil {uid}: error {ex.__class__.__name__}: {ex}")


if __name__ == "__main__":
    import sys
    import avisos
    revisar(avisos.Mercado(), avisos, seco="--seco" in sys.argv)
