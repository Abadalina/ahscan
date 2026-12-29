"""AH Trader: la lógica de un day trader aplicada a la subasta de WoW Forever.

Usa los mismos datos que la app (historico.csv del addon + api_113.csv del VPS) y,
para el libro de órdenes en directo, la última foto en bruto del VPS.

    python ahtrader.py escanear [--top 25]          oportunidades (bajo su mediana / bajo coste de crafteo)
    python ahtrader.py libro "Major Healing Potion"  unidades en venta a cada precio (última foto API)
    python ahtrader.py plan "Major Healing Potion" --max 0.28    cuánto comprar según tu oro y las reglas
    python ahtrader.py comprar ITEM CANT PRECIO      apunta una compra (PRECIO en oro por unidad, p. ej. 0.2788)
    python ahtrader.py vender ITEM CANT PRECIO       apunta una venta
    python ahtrader.py oro 200                       fija tu oro actual
    python ahtrader.py cartera                       posiciones, valor, ganancia y qué hacer con cada una
    python ahtrader.py inventario                    lo que llevas en bolsas y banco (del addon) y cuánto vale
    python ahtrader.py equipo                        lo que llevas puesto (ranura, nivel, encantamiento, precio)
    python ahtrader.py backtest [--descuento 0.15] [--horas 12]   prueba la regla de compra con el histórico

Precios siempre en oro por unidad (0.2788 = 27s 88c). La subasta se queda el 5% al vender.
"""
import argparse
import csv
import importlib.machinery
import importlib.util
import json
import os
import statistics as st
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartera_datos as cd  # noqa: E402

DIR = os.path.join(HERE, "trader")
CARTERA = os.path.join(DIR, "cartera.json")
REGLAS = os.path.join(DIR, "reglas.json")
RECETAS = os.path.join(DIR, "recetas.csv")

REGLAS_DEF = {
    "corte_subasta": 0.05,          # lo que se queda la subasta al vender
    "max_pct_por_item": 0.20,       # como mucho este % de tu capital (oro + invertido) en un solo ítem
    "max_pct_total": 0.50,          # como mucho este % de tu capital invertido en total
    "max_pct_por_item_chollo": 0.30,  # por ítem, si se compra bajo el coste de sus materiales
    "chollo_bajo_coste": 0.15,      # «bajo coste» = al menos este % por debajo del coste de materiales
    "horas_recientes": 6,           # una caída solo cuenta si es reciente (no una tendencia que ya viene de lejos)
    "reserva_oro": 50,              # nunca bajar de este oro libre
    "descuento_min": 0.15,          # comprar si el mínimo está al menos un 15% bajo su mediana
    "margen_min": 0.15,             # beneficio neto mínimo esperado (después del 5%)
    "horas_ref": 48,                # ventana para la mediana de referencia
    "max_horas_para_vender": 24,    # no comprar más de lo que el mercado se traga en estas horas
    "min_vende_h": 5,               # liquidez mínima (uds que desaparecen por hora)
    "min_cantidad": 20,             # ignorar ítems con menos unidades en venta
    "min_precio": 1.0,              # solo ítems de 1g o más: lo barato hay que venderlo a cientos y cuesta salir
    "min_ganancia_oro": 2,          # ganancia esperada mínima de la jugada, en oro
}


# ---------------------------------------------------------------- datos

def cargar_datos():
    loader = importlib.machinery.SourceFileLoader("ahapp", os.path.join(HERE, "ahscan_app.pyw"))
    spec = importlib.util.spec_from_loader("ahapp", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m.Data(m.CSV_PATH, m.API_PATH)


def reglas():
    os.makedirs(DIR, exist_ok=True)
    r = dict(REGLAS_DEF)
    if os.path.exists(REGLAS):
        with open(REGLAS, encoding="utf-8") as f:
            r.update(json.load(f))
    else:
        with open(REGLAS, "w", encoding="utf-8") as f:
            json.dump(REGLAS_DEF, f, indent=2)
    return r


def cartera():
    return cd.leer()


def guardar_cartera(c):
    cd.guardar(c)


def recetas():
    out = {}
    if not os.path.exists(RECETAS):
        return out
    with open(RECETAS, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            try:
                pid = int(r["producto_id"])
            except (KeyError, ValueError):
                continue
            if (r.get("comprobada") or "si").strip().lower() == "no":
                continue      # receta sin comprobar tras los cambios del juego: no se usa hasta confirmarla
            mats = []
            for part in (r.get("materiales") or "").split(","):
                if "x" in part:
                    n, iid = part.strip().split("x", 1)
                    mats.append((int(iid), float(n)))
            out[pid] = {"nombre": r.get("producto", ""), "mats": mats,
                        "extra": float(r.get("extra_oro") or 0), "nota": r.get("nota", "")}
    return out


def ts(k):
    return datetime.strptime(f"{k[0]} {k[1]}", "%Y-%m-%d %H:%M:%S")


def g(oro):
    """0.2788 -> '27s 88c'; 12.5 -> '12g 50s'."""
    if oro is None:
        return "-"
    c = int(round(oro * 10000))
    sg = "-" if c < 0 else ""
    c = abs(c)
    o, s, co = c // 10000, (c // 100) % 100, c % 100
    if o:
        return f"{sg}{o}g {s:02d}s"
    if s:
        return f"{sg}{s}s {co:02d}c"
    return f"{sg}{co}c"


def referencias(d, T, i, iid, r):
    """Mínimo habitual ANTES de la foto i: largo (horas_ref) y reciente (horas_recientes)."""
    larga, reciente = [], []
    for j in range(i - 1, -1, -1):
        dt = (T[i] - T[j]).total_seconds() / 3600
        if dt > r["horas_ref"]:
            break
        v = d.scans[d.keys[j]].get(iid)
        if v and v[0]:
            larga.append(v[0])
            if dt <= r["horas_recientes"]:
                reciente.append(v[0])
    return (st.median(larga) / 1e4 if len(larga) >= 6 else None,
            st.median(reciente) / 1e4 if reciente else None)


def es_caida(mn, larga, reciente, r):
    """Caída de verdad: el mínimo bajo lo habitual, y de golpe, no una bajada que ya venía."""
    return (larga and mn <= larga * (1 - r["descuento_min"])
            and (reciente is None or mn <= reciente * (1 - r["descuento_min"] / 2)))


def buscar(d, q):
    q = str(q).strip()
    if q.isdigit():
        return int(q)
    ql = q.lower()
    exact = [i for i, n in d.names.items() if n and n.lower() == ql]
    if exact:
        return exact[0]
    parc = sorted((i for i, n in d.names.items() if n and ql in n.lower()), key=lambda i: len(d.names[i]))
    if not parc:
        sys.exit(f"No encuentro ningún ítem que se llame '{q}'.")
    return parc[0]


class Mercado:
    """Lo que el trader necesita de cada ítem: precio de ahora, referencia, liquidez."""

    def __init__(self, d, r):
        self.d, self.r = d, r
        self.last = d.keys[-1]
        self.t_last = ts(self.last)
        self.cut = self.t_last - timedelta(hours=r["horas_ref"])
        self.ref_keys = [k for k in d.keys if ts(k) >= self.cut]
        self._sph = {}

    def ahora(self, iid):
        v = self.d.scans[self.last].get(iid)
        if not v or v[0] is None:
            return (None, None, 0)
        return (v[0] / 1e4, (v[1] or v[0]) / 1e4, v[2] or 0)   # min, mediana, uds

    def referencia(self, iid):
        """Precio normal: el mínimo habitual (el de en medio de los mínimos de las últimas horas_ref)."""
        meds = [self.d.scans[k][iid][0] for k in self.ref_keys if iid in self.d.scans[k] and self.d.scans[k][iid][0]]
        return (st.median(meds) / 1e4, len(meds)) if meds else (None, 0)

    def vende_h(self, iid):
        if iid not in self._sph:
            self._sph[iid] = self.d.sold_per_hour(iid) or 0
        return self._sph[iid]

    def coste_receta(self, rec, horas=24):
        """Coste de materiales con el mínimo habitual de cada uno en las últimas 24 h (igual que el VPS),
        para que no salte por un anuncio suelto. Sin histórico, el mínimo de ahora."""
        k24 = [k for k in self.ref_keys if ts(k) >= self.t_last - timedelta(hours=horas)]
        tot = rec["extra"]
        for iid, n in rec["mats"]:
            meds = [self.d.scans[k][iid][0] for k in k24 if iid in self.d.scans[k] and self.d.scans[k][iid][0]]
            p = st.median(meds) / 1e4 if meds else self.ahora(iid)[0]
            if p is None:
                return None
            tot += p * n
        return tot


# ---------------------------------------------------------------- comandos

def cmd_escanear(a):
    d, r = cargar_datos(), reglas()
    M = Mercado(d, r)
    filas = oportunidades(d, M, r, recetas(), cartera())
    print(f"Datos hasta {M.last[0]} {M.last[1][:5]}  ·  {len(d.keys)} fotos  ·  referencia: últimas {r['horas_ref']}h"
          f" ({len(M.ref_keys)} fotos)\n")
    if not filas:
        print("Ninguna oportunidad pasa las reglas ahora mismo. Eso también es una respuesta: no compres.")
        return
    try:                       # cuántas hay de verdad a ese precio: una sola subasta barata no da para nada
        libro = libro_vps([f[1] for f in filas[:a.top]])["items"]
    except Exception:          # noqa: BLE001  (sin VPS se enseña igual, sin esa columna)
        libro = {}
    print(f"{'Ítem':30} {'Mínimo':>9} {'Normal':>9} {'Objetivo':>9} {'Neto':>5} {'Gana≈':>8} {'Vende/h':>7} {'A ese precio':>12}"
          f" {'En venta':>8}  Por qué")
    for gan, iid, mn, ref, obj, neto, sph, qty, why in filas[:a.top]:
        lv = libro.get(str(iid))
        hay = sum(q for p, q in lv if p <= mn * 1e4 * 1.05) if lv else None
        print(f"{(d.names.get(iid) or str(iid))[:30]:30} {g(mn):>9} {g(ref):>9} {g(obj):>9} {100 * neto:4.0f}% "
              f"{g(gan):>8} {sph:7.0f} {'?' if hay is None else hay:>12} {qty:8}  {why}")
    print("\nNeto = beneficio comprando al mínimo de ahora y vendiendo al objetivo, ya descontado el 5%."
          "\nA ese precio = unidades al mínimo o hasta un 5% más. Si hay pocas, la ganancia real es mucho menor."
          "\nGana≈ = oro aproximado de la jugada si mueves 1/4 de lo que se vende en "
          f"{r['max_horas_para_vender']}h" + (", sin pasar tu límite por ítem" if cartera().get("oro") else "") +
          ".\nAntes de comprar: python ahtrader.py plan ITEM --max PRECIO"
          "\nOjo: «bajo su mínimo habitual» puede ser una bajada que sigue. Mira «backtest» para ver si esa regla"
          "\nestá funcionando; «bajo el coste de sus materiales» es la señal más sólida.")


def oportunidades(d, M, r, rec, c):
    """Filas (ganancia, iid, mín, mínimo habitual, objetivo, neto, vende/h, en venta, motivo), de mayor a menor ganancia."""
    T = [ts(k) for k in d.keys]
    i_last = len(d.keys) - 1
    cap = (c["oro"] + sum(p["cant"] * p["precio"] for p in c["posiciones"].values())) if c.get("oro") else None
    filas = []
    for iid in d.scans[M.last]:
        mn, _, qty = M.ahora(iid)
        # Todo al mínimo: es a lo que se compra y a lo que se vende. Cuántas hay a ese precio lo dice el libro.
        if not mn or qty < r["min_cantidad"] or mn < r["min_precio"]:
            continue
        larga, reciente = referencias(d, T, i_last, iid, r)
        motivos, objetivo = [], None
        if es_caida(mn, larga, reciente, r):
            motivos.append(f"{100 * (1 - mn / larga):.0f}% bajo su mínimo habitual de {r['horas_ref']}h, de golpe")
            objetivo = larga
        if iid in rec:
            coste = M.coste_receta(rec[iid])
            if coste and mn < coste * (1 - r["descuento_min"] / 2):
                motivos.append(f"{100 * (1 - mn / coste):.0f}% bajo el coste de sus materiales ({g(coste)})")
                objetivo = max(objetivo or 0, coste)
        if not motivos:
            continue
        sph = M.vende_h(iid)
        if sph < r["min_vende_h"]:
            continue
        neto = objetivo * (1 - r["corte_subasta"]) / mn - 1
        if neto < r["margen_min"]:
            continue
        # Cuánto se puede mover de verdad: lo que hay en venta y lo que el mercado se traga (tú ~1/4 del flujo).
        uds = min(qty, sph * r["max_horas_para_vender"] / 4)
        if cap:
            uds = min(uds, cap * r["max_pct_por_item"] / mn)   # y lo que te dejan tus reglas de riesgo
        ganancia = uds * (objetivo * (1 - r["corte_subasta"]) - mn)
        if ganancia < r["min_ganancia_oro"]:
            continue
        filas.append((ganancia, iid, mn, larga or M.referencia(iid)[0], objetivo, neto, sph, qty, "; ".join(motivos)))
    filas.sort(reverse=True)
    return filas


def libro_vps(ids):
    import ahscan_vps as vps
    out = vps.ssh(f"python3 {vps.REMOTE}/recolector.py --libro {vps.CASA} --ids {','.join(map(str, ids))}")
    return json.loads(out)


def edad_foto(L):
    """'18:23 (hace 25 min)' de la foto de materiales; avisa si es vieja."""
    from datetime import timezone
    f = L["fotos"].get("commodities") or L["fotos"].get("items")
    if not f:
        return "sin foto"
    t = datetime.strptime(f, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone()
    mins = (datetime.now(t.tzinfo) - t).total_seconds() / 60
    txt = f"foto API de las {t:%H:%M} (hace {mins:.0f} min)"
    if mins > 30:
        txt += " · ojo: puede haber cambiado, compruébalo en el juego"
    return txt


def cmd_libro(a):
    d = cargar_datos()
    iid = buscar(d, a.item)
    L = libro_vps([iid])
    lv = L["items"].get(str(iid), [])
    print(f"{d.names.get(iid, iid)}  ·  {edad_foto(L)}\n")
    acc = cost = 0
    print(f"{'Precio':>10} {'Uds':>6} {'Acumulado':>10} {'Coste total':>12}")
    for p, q in lv[:a.filas]:
        acc += q
        cost += p * q
        print(f"{g(p / 1e4):>10} {q:6} {acc:10} {g(cost / 1e4):>12}")


def cmd_plan(a):
    d, r = cargar_datos(), reglas()
    M, c = Mercado(d, r), cartera()
    iid = buscar(d, a.item)
    name = d.names.get(iid, str(iid))
    oro = a.oro if a.oro is not None else c.get("oro")
    if oro is None:
        sys.exit("Dime tu oro primero: python ahtrader.py oro 200   (o usa --oro 200)")
    invertido = sum(p["cant"] * p["precio"] for p in c["posiciones"].values())
    ya = c["posiciones"].get(str(iid), {"cant": 0, "precio": 0})
    mn, _, qty = M.ahora(iid)
    ref, _ = M.referencia(iid)
    rec = recetas().get(iid)
    coste = M.coste_receta(rec) if rec else None
    sph = M.vende_h(iid)
    L = libro_vps([iid])
    lv = L["items"].get(str(iid), [])
    pmax = a.max if a.max is not None else (mn or 0)

    total_cap = oro + invertido
    # Chollo de verdad (comprar al menos un 15% por debajo del coste de sus materiales): se permite más por ítem.
    chollo = bool(coste and pmax <= coste * (1 - r.get("chollo_bajo_coste", 0.15)))
    pct_item = r.get("max_pct_por_item_chollo", r["max_pct_por_item"]) if chollo else r["max_pct_por_item"]
    lim_item = pct_item * total_cap - ya["cant"] * ya["precio"]
    lim_total = r["max_pct_total"] * total_cap - invertido
    lim_reserva = oro - r["reserva_oro"]
    presupuesto = max(0.0, min(lim_item, lim_total, lim_reserva))
    lim_uds_liq = int(sph * r["max_horas_para_vender"]) - ya["cant"]

    uds = gasto = 0
    for p, q in lv:
        p /= 1e4
        if p > pmax:
            break
        take = min(q, int((presupuesto - gasto) / p), max(0, lim_uds_liq - uds))
        if take <= 0:
            break
        uds += take
        gasto += take * p
    medio = gasto / uds if uds else None
    objetivo = max((x for x in (ref, coste) if x), default=mn)
    neto = objetivo * (1 - r["corte_subasta"]) / medio - 1 if medio and objetivo else None

    print(f"{name}  ·  mínimo ahora {g(mn)}  ·  normal {r['horas_ref']}h {g(ref)}"
          + (f"  ·  coste materiales {g(coste)}" if coste else "") + f"  ·  vende/h {sph:.0f}")
    print(f"Libro de órdenes: {edad_foto(L)}\n")
    print(f"Tu oro {g(oro)}  ·  invertido {g(invertido)}  ·  ya tienes {ya['cant']} uds de esto")
    print(f"Límites: {pct_item:.0%} por ítem{' (chollo bajo coste)' if chollo else ''} → {g(max(0, lim_item))} · "
          f"{r['max_pct_total']:.0%} total → "
          f"{g(max(0, lim_total))} · reserva {g(r['reserva_oro'])} → {g(max(0, lim_reserva))} · "
          f"liquidez {r['max_horas_para_vender']}h → {max(0, lim_uds_liq)} uds\n")
    fallos = []
    if not uds:
        fallos.append("no hay unidades a ese precio dentro de tus límites")
    if neto is not None and neto < r["margen_min"]:
        fallos.append(f"beneficio esperado {neto:.0%} < mínimo {r['margen_min']:.0%}")
    if sph < r["min_vende_h"]:
        fallos.append(f"poca liquidez ({sph:.0f}/h)")
    if mn and mn < r["min_precio"]:
        fallos.append(f"vale menos de {g(r['min_precio'])} por unidad")
    if fallos:
        print("NO PASA: " + "; ".join(fallos))
        if uds:
            print(f"(Lo máximo serían {uds} uds por {g(gasto)}, media {g(medio)}.)")
        return
    print(f"PASA → compra {uds} uds a {g(pmax)} como máximo. Total ≈ {g(gasto)} (media {g(medio)}).")
    print(f"Vender a {g(objetivo)} o más → beneficio neto ≈ {g(uds * (objetivo * (1 - r['corte_subasta']) - medio))} ({neto:.0%}).")
    print(f"Si el juego te pide más de {g(gasto * 1.03)} por las {uds}, alguien se te ha adelantado: compra menos.")
    print(f"Cuando lo compres: python ahtrader.py comprar {iid} {uds} {medio:.4f}")


def cmd_salero(a):
    c = cartera()
    c["salero"] = a.cuando or datetime.now().strftime("%Y-%m-%d %H:%M")
    guardar_cartera(c)
    listo = datetime.strptime(c["salero"], "%Y-%m-%d %H:%M") + timedelta(hours=71)
    print(f"Salt Shaker usado el {c['salero']}. Listo otra vez el {listo:%Y-%m-%d %H:%M} (te avisará Discord).")


def cmd_oro(a):
    c = cartera()
    cd.poner_oro(c, a.cantidad, "consola")
    guardar_cartera(c)
    print(f"Oro fijado en {g(a.cantidad)}.")


def cmd_comprar(a, signo=1):
    d, c, r = cargar_datos(), cartera(), reglas()
    iid = buscar(d, a.item)
    nombre = d.names.get(iid, str(iid))
    try:
        if signo > 0:
            p = cd.comprar(c, iid, nombre, a.cant, a.precio, a.vender_desde, origen="consola")
            msg = (f"Apuntado: +{a.cant} {p['nombre']} a {g(a.precio)} (total {g(a.cant * a.precio)}). "
                   f"Coste medio {g(p['precio'])}.")
        else:
            cobro, gan = cd.vender(c, iid, a.cant, a.precio, en_mano=getattr(a, "directa", False),
                                   corte=r["corte_subasta"], origen="consola")
            msg = f"Apuntado: -{a.cant} {nombre} a {g(a.precio)}. Cobras {g(cobro)} → ganancia {g(gan)}."
    except cd.CarteraError as ex:
        sys.exit(str(ex))
    guardar_cartera(c)
    print(msg)


def posiciones(M, c, r, rec, hoy):
    """Estado de cada posición de la cartera: precios, objetivo, valor y qué hacer."""
    out = []
    for k, p in c["posiciones"].items():
        iid = int(k)
        mn, _, qty = M.ahora(iid)
        ref, _ = M.referencia(iid)
        coste_mat = M.coste_receta(rec[iid]) if iid in rec else None
        objetivo = max(p["precio"] * (1 + r["margen_min"]) / (1 - r["corte_subasta"]), coste_mat or 0)
        # Si vendes ya: al mínimo de ahora (lo que te toca igualar), menos el corte. Aparte, a su precio normal
        # (el mínimo habitual), por si el mínimo de ahora está inflado.
        coste = p["cant"] * p["precio"]
        val_normal = p["cant"] * ref * (1 - r["corte_subasta"]) if ref else None
        val = p["cant"] * mn * (1 - r["corte_subasta"]) if mn else (coste if val_normal is None else val_normal)
        vd = p.get("vender_desde")
        if mn and mn >= objetivo:
            accion, estado = f"VENDER: el mínimo ({g(mn)}) ya supera tu objetivo", "vender"
        elif vd and hoy >= vd:
            accion, estado = f"VENTANA DE VENTA: vende a {g(objetivo)} o más, en tandas", "vender"
        elif ref and ref < p["precio"] * 0.75:
            accion, estado = "OJO: su precio habitual ha caído más de un 25% bajo tu precio. Revisa antes de vender con pérdidas", "ojo"
        else:
            accion, estado = f"ESPERAR{(' hasta el ' + vd) if vd else ''}", "esperar"
        out.append(dict(iid=iid, p=p, mn=mn, ref=ref, coste_mat=coste_mat, objetivo=objetivo,
                        val=val, val_normal=val_normal, coste=coste, accion=accion, estado=estado, vd=vd))
    return out


def cmd_cartera(a):
    d, c, r = cargar_datos(), cartera(), reglas()
    M = Mercado(d, r)
    rec = recetas()
    hoy = datetime.now().strftime("%Y-%m-%d")
    print(f"Oro libre: {g(c.get('oro'))}   ·   datos hasta {M.last[0]} {M.last[1][:5]}\n")
    if not c["posiciones"]:
        print("No tienes posiciones apuntadas.")
    tot_coste = tot_val = 0
    for x in posiciones(M, c, r, rec, hoy):
        p, mn, ref, coste_mat = x["p"], x["mn"], x["ref"], x["coste_mat"]
        objetivo, val, coste, accion = x["objetivo"], x["val"], x["coste"], x["accion"]
        tot_coste += coste
        tot_val += val
        print(f"{p['nombre']}: {p['cant']} uds a {g(p['precio'])} (coste {g(coste)})")
        print(f"   ahora {g(mn)} · normal {r['horas_ref']}h {g(ref)}"
              + (f" · materiales {g(coste_mat)}" if coste_mat else ""))
        vn = x["val_normal"]
        if mn:
            print(f"   si vendes ya a {g(mn)} (menos el 5%): {g(val)} ({'+' if val >= coste else ''}{g(val - coste)})")
        else:
            print(f"   nadie lo vende ahora; a su precio normal: {g(val)} ({'+' if val >= coste else ''}{g(val - coste)})")
        if mn and vn is not None and abs(vn - val) > 0.05 * coste:
            print(f"   si baja a su precio normal ({g(ref)}): {g(vn)} "
                  f"({'+' if vn >= coste else ''}{g(vn - coste)})")
        print(f"   objetivo {g(objetivo)}  →  {accion}")
        if mn and mn < p["precio"] * 0.8:
            print(f"   ⚠ hay unidades a {g(mn)}, muy por debajo de lo que pagaste: mira «libro» antes de vender o comprar más")
        print()
    if c["posiciones"]:
        print(f"Total invertido {g(tot_coste)} · si vendes ya {g(tot_val)} · resultado {g(tot_val - tot_coste)}")
    real = sum(h.get("ganancia", 0) for h in c["historial"] if h["tipo"] == "venta")
    if real:
        print(f"Ganancia ya realizada: {g(real)}")


def cmd_inventario(a):
    """Lo que llevas en bolsas y banco (exportado del addon) y cuánto vale en la subasta."""
    path = os.path.join(DIR, "inventario.json")
    if not os.path.exists(path):
        sys.exit("Aún no hay inventario: entra al juego, abre el banco una vez, pulsa Guardar (/reload) "
                 "y luego Exportar en la app.")
    with open(path, encoding="utf-8") as f:
        inv = json.load(f)
    d, r, c = cargar_datos(), reglas(), cartera()
    M = Mercado(d, r)
    for pj, x in inv.items():
        if a.pj and a.pj.lower() not in pj.lower():
            continue
        cuando = datetime.fromtimestamp(x["t"]).strftime("%d/%m %H:%M")
        banco = (datetime.fromtimestamp(x["banco_t"]).strftime("%d/%m %H:%M") if x.get("banco_t")
                 else "nunca (abre el banco una vez)")
        nivel = f" · nivel {x['nivel']}" if x.get("nivel") else ""
        print(f"== {pj}{nivel} · oro {g(x['oro'])} · bolsas leídas {cuando} · banco leído {banco}")
        filas, sin = [], 0
        for donde in ("bolsas", "banco"):
            for k, n in x.get(donde, {}).items():
                iid = int(k)
                mn, _, qty = M.ahora(iid)
                precio = mn or M.referencia(iid)[0]   # al mínimo de ahora; si no hay, al habitual
                nombre = d.names.get(iid) or x.get("nombres", {}).get(k) or k
                if not precio:
                    sin += 1
                    continue
                filas.append((n * precio * (1 - r["corte_subasta"]), nombre, n, precio, donde, iid))
        filas.sort(reverse=True)
        tot = sum(f[0] for f in filas)
        print(f"{'Ítem':34} {'Uds':>5} {'Precio':>9} {'Valor neto':>11}  Dónde")
        for val, nombre, n, precio, donde, iid in filas[:a.top]:
            marca = "  (cartera)" if str(iid) in c.get("posiciones", {}) else ""
            print(f"{nombre[:34]:34} {n:>5} {g(precio):>9} {g(val):>11}  {donde}{marca}")
        if len(filas) > a.top:
            print(f"... y {len(filas) - a.top} más")
        print(f"Total vendible ≈ {g(tot)} (al mínimo de ahora, menos el 5%) · {sin} ítems sin precio en la subasta "
              "(ligados o que nadie vende)\n")


RANURAS = {1: "Cabeza", 2: "Cuello", 3: "Hombros", 4: "Camisa", 5: "Pecho", 6: "Cintura", 7: "Piernas",
           8: "Pies", 9: "Muñecas", 10: "Manos", 11: "Anillo 1", 12: "Anillo 2", 13: "Abalorio 1",
           14: "Abalorio 2", 15: "Capa", 16: "Mano der.", 17: "Mano izq.", 18: "A distancia", 19: "Tabardo"}
CALIDAD = {0: "gris", 1: "blanco", 2: "verde", 3: "azul", 4: "épico", 5: "legendario"}


def cmd_equipo(a):
    """Lo que llevas puesto (exportado del addon), con nivel de objeto y precio en la subasta si se vende."""
    path = os.path.join(DIR, "inventario.json")
    inv = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            inv = json.load(f)
    d, r = cargar_datos(), reglas()
    M = Mercado(d, r)
    vistos = 0
    for pj, x in inv.items():
        if a.pj and a.pj.lower() not in pj.lower():
            continue
        eq = x.get("equipo") or {}
        if not eq:
            continue
        vistos += 1
        cuando = datetime.fromtimestamp(x["t"]).strftime("%d/%m %H:%M")
        ils = [v.get("il") for k, v in eq.items() if v.get("il") and int(k) not in (4, 19)]
        media = f" · nivel medio {sum(ils) / len(ils):.1f}" if ils else ""
        print(f"== {pj} · leído {cuando}{media}")
        print(f"{'Ranura':12} {'Objeto':38} {'Nivel':>5} {'Calidad':9} {'Encant.':>7} {'Subasta':>9}")
        for k in sorted(eq, key=int):
            v = eq[k]
            iid = v.get("id")
            mn = M.ahora(iid)[0] if iid else None
            precio = g(mn) if mn else "-"
            nombre = v.get("n") or d.names.get(iid) or str(iid)
            ench = "sí" if v.get("ench") else "no"
            print(f"{RANURAS.get(int(k), k):12} {nombre[:38]:38} {v.get('il') or '?':>5} "
                  f"{CALIDAD.get(v.get('q'), '?'):9} {ench:>7} {precio:>9}")
        vacias = [RANURAS[s] for s in RANURAS if str(s) not in eq and s not in (4, 19)]
        if vacias:
            print("Ranuras vacías: " + ", ".join(vacias))
        print()
    if not vistos:
        sys.exit("Aún no hay equipo guardado: entra al juego con el addon nuevo, haz /reload y luego Exportar en la app.")


def cmd_backtest(a):
    d, r = cargar_datos(), reglas()
    keys = d.keys
    T = [ts(k) for k in keys]
    H = timedelta(hours=a.horas)
    ref_w = timedelta(hours=r["horas_ref"])
    r["descuento_min"] = a.descuento
    señales = []
    for iid in d.names:
        last_sig = None
        for i, k in enumerate(keys):
            v = d.scans[k].get(iid)
            if not v or not v[0] or v[2] < r["min_cantidad"] or v[0] / 1e4 < r["min_precio"]:
                continue
            if last_sig and T[i] - last_sig < H:
                continue
            larga, reciente = referencias(d, T, i, iid, r)
            if not es_caida(v[0] / 1e4, larga, reciente, r):
                continue
            buy = v[0]   # compras lo más barato de ese momento y luego vendes rebajando al mínimo: mín → mín
            fut = [d.scans[keys[j]][iid][0] for j in range(i + 1, len(keys)) if T[j] - T[i] <= H
                   and iid in d.scans[keys[j]] and d.scans[keys[j]][iid][0]]
            if not fut or T[-1] - T[i] < H:
                continue
            last_sig = T[i]
            mejor = max(fut) * (1 - r["corte_subasta"]) / buy - 1
            final = fut[-1] * (1 - r["corte_subasta"]) / buy - 1
            señales.append((iid, mejor, final))
    span = (T[-1] - T[0]).total_seconds() / 3600
    # Comparación: comprar al azar (cualquier ítem, cualquier foto) con el mismo horizonte.
    base = []
    for iid in d.names:
        pts = [(T[i], d.scans[k][iid][0]) for i, k in enumerate(keys)
               if iid in d.scans[k] and d.scans[k][iid][0] and d.scans[k][iid][2] >= r["min_cantidad"]
               and d.scans[k][iid][0] / 1e4 >= r["min_precio"]]
        for n, (t0, p0) in enumerate(pts[::6]):
            fut = [p for t, p in pts if t0 < t <= t0 + H]
            if fut and T[-1] - t0 >= H:
                base.append(fut[-1] * (1 - r["corte_subasta"]) / p0 - 1)
    print(f"Regla (la misma que «escanear»): cuando el mínimo cae ≥{a.descuento:.0%} bajo lo habitual en"
          f" {r['horas_ref']}h de golpe, comprar al mínimo; vender a las {a.horas:g}h al mínimo de entonces, menos el 5%.")
    print(f"Histórico: {len(keys)} fotos en {span:.0f} h.\n")
    if not señales:
        print("Sin señales que evaluar todavía: hace falta más histórico.")
        return
    gan = [s for s in señales if s[1] >= r["margen_min"]]
    print(f"Señales: {len(señales)}  ·  llegaron a +{r['margen_min']:.0%} neto en algún momento: {len(gan)} "
          f"({len(gan) / len(señales):.0%})")
    print(f"Resultado vendiendo al final de las {a.horas:g}h: media {st.mean(s[2] for s in señales):+.0%}"
          f"  ·  mediana {st.median(s[2] for s in señales):+.0%}")
    if base:
        print(f"Comparación, comprando sin regla (al azar): media {st.mean(base):+.0%}  ·  mediana {st.median(base):+.0%}")
        ventaja = st.median(s[2] for s in señales) - st.median(base)
        print("→ La regla " + ("SÍ mejora a comprar al azar" if ventaja > 0.02 else "NO mejora a comprar al azar")
              + f" ({ventaja:+.0%} en la mediana).")
    if span < 7 * 24:
        print("\nOjo: con menos de una semana de datos esto es orientativo, no una prueba.")


def main():
    ap = argparse.ArgumentParser(description="AH Trader para WoW Forever")
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("escanear"); p.add_argument("--top", type=int, default=25); p.set_defaults(f=cmd_escanear)
    p = sp.add_parser("libro"); p.add_argument("item"); p.add_argument("--filas", type=int, default=20)
    p.set_defaults(f=cmd_libro)
    p = sp.add_parser("plan"); p.add_argument("item"); p.add_argument("--max", type=float)
    p.add_argument("--oro", type=float); p.set_defaults(f=cmd_plan)
    p = sp.add_parser("oro"); p.add_argument("cantidad", type=float); p.set_defaults(f=cmd_oro)
    for nombre, signo in (("comprar", 1), ("vender", -1)):
        p = sp.add_parser(nombre); p.add_argument("item"); p.add_argument("cant", type=int)
        p.add_argument("precio", type=float)
        if signo > 0:
            p.add_argument("--vender-desde", help="fecha AAAA-MM-DD a partir de la que toca vender")
        else:
            p.add_argument("--directa", action="store_true",
                           help="venta en mano (ventana de comercio): sin el 5%% de la subasta")
        p.set_defaults(f=lambda a, s=signo: cmd_comprar(a, s))
    p = sp.add_parser("cartera"); p.set_defaults(f=cmd_cartera)
    p = sp.add_parser("inventario"); p.add_argument("pj", nargs="?", help="parte del nombre del personaje")
    p.add_argument("--top", type=int, default=40); p.set_defaults(f=cmd_inventario)
    p = sp.add_parser("equipo"); p.add_argument("pj", nargs="?", help="parte del nombre del personaje")
    p.set_defaults(f=cmd_equipo)
    p = sp.add_parser("salero"); p.add_argument("cuando", nargs="?", help="'AAAA-MM-DD HH:MM' (por defecto, ahora)")
    p.set_defaults(f=cmd_salero)
    p = sp.add_parser("backtest"); p.add_argument("--descuento", type=float, default=0.15)
    p.add_argument("--horas", type=float, default=12); p.set_defaults(f=cmd_backtest)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
