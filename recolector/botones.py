"""Botones de los avisos privados de Discord: apuntar una compra o venta, silenciar un objeto y ver su gráfico.

Aquí está lo que comparten avisos.py y perfiles.py (que mandan los avisos) y bot.py (que atiende los clics).

- Silencios: perfiles/<id>.silencio.json, {item: hasta cuándo}. Solo lo escribe el bot.
- La cartera del dueño la lleva la app del PC, así que lo que apunta desde Discord espera en pendientes_app.json;
  ahscan_vps.py lo pasa a trader/cartera.json al sincronizar y lo quita de aquí (--hechos). Mientras tanto,
  con_pendientes() lo suma a la copia de la cartera que hay en el VPS.

    python3 botones.py --pendientes        lo que espera, en JSON
    python3 botones.py --hechos ID,ID      quitar de la espera lo que la app ya ha apuntado
"""
import contextlib
import copy
import json
import os
import sys
import time

import cartera_datos as cd
import perfiles as P

HERE = os.path.dirname(os.path.abspath(__file__))
PENDIENTES = os.path.join(HERE, "pendientes_app.json")
DIAS_SILENCIO = 3
DE_VENTA = ("mayor", "venta_rel", "objetivo", "caida")     # avisos en los que lo normal es vender


@contextlib.contextmanager
def _bloqueo():
    """El bot y la sincronización del PC (otro proceso) no escriben la lista a la vez."""
    with open(PENDIENTES + ".lock", "w") as f:
        try:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        except ImportError:      # Windows: solo en las pruebas
            pass
        yield


# ---------------------------------------------------------------- botones

def _boton(texto, accion, iid, estilo=2):
    return {"type": 2, "style": estilo, "label": texto[:80], "custom_id": f"ah:{accion}:{iid}"}


def fila(iid, nombre, vender=False, con_nombre=False):
    """Los tres botones de un objeto."""
    t = ("✅ Ya lo vendí" if vender else "🛒 Ya lo compré") + (f": {nombre}" if con_nombre else "")
    return {"type": 1, "components": [_boton(t, "v" if vender else "c", iid, 3),
                                      _boton(f"🔕 Silenciar {DIAS_SILENCIO} días", "s", iid),
                                      _boton("📈 Ver gráfico", "g", iid)]}


def componentes(objs, tengo=()):
    """objs: [(item, nombre, tipo de aviso)]. Hasta 3 objetos, una fila de botones cada uno; si hay más, una lista
    para elegir de cuál se trata."""
    unicos = {}
    for iid, nombre, tipo in objs:
        iid = int(iid)
        vender = iid in tengo and tipo in DE_VENTA
        unicos[iid] = (nombre, vender or unicos.get(iid, ("", False))[1])
    if not unicos:
        return None
    if len(unicos) <= 3:
        return [fila(i, n, v, len(unicos) > 1) for i, (n, v) in unicos.items()]
    ops = [{"label": n[:100], "value": f"{i}:{'v' if v else 'c'}"} for i, (n, v) in list(unicos.items())[:25]]
    return [{"type": 1, "components": [{"type": 3, "custom_id": "ah:lista:0", "options": ops,
                                        "placeholder": "Elige un objeto: apuntar, silenciar o ver gráfico"}]}]


def ventana(iid, nombre, vender):
    """Formulario para apuntar la compra o la venta."""
    def campo(cid, texto, ejemplo):
        return {"type": 1, "components": [{"type": 4, "custom_id": cid, "label": texto, "style": 1,
                                           "placeholder": ejemplo, "required": True, "max_length": 20}]}
    return {"custom_id": f"ah:{'mv' if vender else 'mc'}:{iid}",
            "title": f"{'Venta' if vender else 'Compra'}: {nombre}"[:45],
            "components": [campo("cantidad", "¿Cuántas unidades?", "Por ejemplo 20"),
                           campo("precio", "Precio POR UNIDAD", "Por ejemplo 1g 08s o 27s 50c")]}


# ---------------------------------------------------------------- silencios

def silencios(uid):
    """{item: hasta (epoch)} de los que siguen en silencio. Ante la duda, no se calla nada."""
    try:
        d = P._leer_json(P.ruta(uid, ".silencio"), {})
        return {int(k): v for k, v in d.items() if v > time.time()}
    except (ValueError, OSError):
        return {}


def silenciar(uid, iid, dias=DIAS_SILENCIO):
    """dias=0: volver a avisar. Devuelve hasta cuándo."""
    with P.cerrojo(uid):
        d = {str(k): v for k, v in silencios(uid).items()}
        d.pop(str(iid), None)
        hasta = int(time.time() + dias * 86400)
        if dias:
            d[str(iid)] = hasta
        P._escribir(P.ruta(uid, ".silencio"), d)
    return hasta


# ---------------------------------------------------------------- movimientos del dueño que esperan a la app

def pendientes():
    return P._leer_json(PENDIENTES, [])


def aplicar(c, m):
    """Apunta el movimiento m en la cartera c. Error (CarteraError) si no puede ser."""
    if m["tipo"] == "venta":
        cd.vender(c, m["item"], m["cant"], m["precio"], origen="discord")
    else:
        # Si el oro apuntado no llega (está sin actualizar), la compra se apunta igual, sin descontarlo.
        falta = c.get("oro") is not None and c["oro"] + 1e-6 < m["cant"] * m["precio"]
        cd.comprar(c, m["item"], m["nombre"], m["cant"], m["precio"], descontar=not falta, origen="discord")
    c["historial"][-1]["fecha"] = m["fecha"]
    c["discord_ids"] = ((c.get("discord_ids") or []) + [m["id"]])[-200:]      # para no apuntarlo dos veces


def con_pendientes(cart):
    """Copia de la cartera con lo apuntado en Discord que la app aún no ha recogido."""
    c = copy.deepcopy(cart)
    for k, v in (("oro", None), ("posiciones", {}), ("historial", [])):
        c.setdefault(k, v)
    for m in pendientes():
        if m["id"] not in (c.get("discord_ids") or []):
            try:
                aplicar(c, m)
            except cd.CarteraError:
                pass
    return c


def anadir(cart, m):
    """Pone m en espera, comprobando antes que se puede. Devuelve cómo queda la cartera."""
    with _bloqueo():
        c = con_pendientes(cart)
        lista = pendientes()
        if any(x["id"] == m["id"] for x in lista):
            return c
        aplicar(c, m)
        _guardar(lista + [m])
        return c


def quitar(ids):
    """Quita de la espera. Devuelve cuántos había."""
    with _bloqueo():
        lista = pendientes()
        queda = [m for m in lista if m["id"] not in ids]
        if len(queda) != len(lista):
            _guardar(queda)
        return len(lista) - len(queda)


def _guardar(lista):
    tmp = PENDIENTES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lista, f, indent=1, ensure_ascii=False)
    os.replace(tmp, PENDIENTES)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--hechos":
        print(quitar(set(sys.argv[2].split(","))))
    else:
        print(json.dumps(pendientes()))
