"""Genera AHScan_Data.lua: lo que muestra la ventana del addon dentro del juego (/aht).

Cartera, chollos, histórico de 7 días de cada ítem e índice del mercado, calculados con los mismos
datos y reglas que ahtrader. El juego lo lee al entrar o con /reload.

    python addon_datos.py            lo escribe en la carpeta del addon (la encuentra sola)
    python addon_datos.py CARPETA    lo escribe en CARPETA
"""
import functools
import glob
import math
import os
import re
import statistics as st
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ahtrader as A          # noqa: E402
import ahscan_export as exp   # noqa: E402

DIAS = 7
TRAMO_H = 4                    # un punto del gráfico cada 4 h → 42 puntos en 7 días
MIN_PRESENCIA = 0.3            # ítems que salen en al menos el 30% de las fotos de la API
MIN_PRECIO = 100               # y valen al menos 1 plata

CATS = [
    ("Pociones y elixires", r"Potion|Elixir|Flask|Draught|Juju|Scroll of"),
    ("Comida", r"Steak|Chili|Omelet|Soup|Feast|Bread|Stew|Smoked|Grilled|Roast|Dumplings"),
    ("Hierbas", r"Lotus|Bloom|Sungrass|Gromsblood|Dreamfoil|Silversage|Plaguebloom|Icecap|Firebloom|"
                r"Ghost Mushroom|Arthas|Sorrowmoss|Demonsage|Stranglevine|Golden Sansam|Khadgar|Wildvine"),
    ("Metales", r"\bOre\b|\bBar\b|Thorium|Arcanite|Mithril|Truesilver"),
    ("Cuero y pieles", r"Leather|\bHide\b|Scale\b|Dragonscale"),
    ("Encantamiento", r"Essence|Shard|Dust\b"),
    ("Telas", r"Cloth|Silk\b|Runecloth|Mageweave|Felcloth"),
]


def categoria(nombre):
    for c, rx in CATS:
        if re.search(rx, nombre or ""):
            return c
    return None


def epoch(k):
    return int(time.mktime(A.ts(k).timetuple()))


def ls(s):
    return exp.lua_str(str(s))


def cobre(oro):
    return "nil" if oro is None else str(int(round(oro * 1e4)))


def destino_por_defecto():
    pat = os.path.join(r"C:\Program Files (x86)\World of Warcraft\_forever_", "WTF", "Account", "*",
                       "SavedVariables", "AHScan.lua")
    for p in glob.glob(pat):
        dd = exp.addon_dir(p)
        if os.path.isdir(dd):
            return dd
    return None


def historico_completo(d, ids):
    """Todos los puntos de cada ítem: el CSV entero de la API (no solo los 7 días que carga la app)
    más los escaneos del addon. → {iid: [(epoch, mín, mediana, uds), ...]} ordenado por tiempo."""
    pts = defaultdict(dict)
    api_csv = getattr(d, "api_path", None)
    if api_csv and os.path.exists(api_csv):
        import cache_datos
        with cache_datos.Cache(api_csv, api=True) as c:
            for k, items in c.fotos():
                t = int(k)
                for iid in ids & items.keys():
                    mn, md, q, _ = items[iid]
                    if mn:
                        pts[iid][t] = (t, mn, md, q)
    for k, items in d.scans.items():
        if d.source.get(k) == "api":
            continue                         # ya están en el CSV de la API
        t = epoch(k)
        for iid in ids & items.keys():
            v = items[iid]
            if v[0]:
                pts[iid][t] = (t, v[0], v[1], v[2] or 0)
    return {iid: sorted(p.values()) for iid, p in pts.items()}


def media(v):
    """Media de números enteros (mismo resultado que statistics.mean, mucho más rápido)."""
    return sum(v) / len(v)


@functools.lru_cache(maxsize=None)
def dia_hora(t):
    """(día, hora) de un epoch: las mismas fotos se repiten en miles de ítems."""
    d = datetime.fromtimestamp(t)
    return d.date(), d.hour


def resumen(p):
    """'media,mín,cuándo,máx,cuándo,nº fotos' de una lista de puntos, siempre con el precio más barato de cada foto."""
    if not p:
        return "0,0,0,0,0,0"
    lo = min(p, key=lambda x: x[1])
    hi = max(p, key=lambda x: x[1])
    return f"{int(media([x[1] for x in p]))},{lo[1]},{lo[0]},{hi[1]},{hi[0]},{len(p)}"


def serie(p, desde, paso, n):
    """Mínimo habitual de cada tramo de `paso` segundos desde `desde` (n tramos; 0 = sin dato)."""
    tr = defaultdict(list)
    for x in p:
        i = int((x[0] - desde) // paso)
        if 0 <= i < n:
            tr[i].append(x[1])
        elif i >= n:
            tr[n - 1].append(x[1])
    return ",".join(str(int(st.median(tr[i]))) if tr.get(i) else "0" for i in range(n))


def generar(dest_dir, d=None):
    """Escribe dest_dir/AHScan_Data.lua. Devuelve el nº de ítems con histórico (0 si no se pudo)."""
    if not dest_dir or not os.path.isdir(dest_dir):
        return 0
    d = d or A.cargar_datos()
    if not d.keys:
        return 0
    r, c, rec = A.reglas(), A.cartera(), A.recetas()
    M = A.Mercado(d, r)
    api = [k for k in d.keys if d.source.get(k) == "api"] or list(d.keys)
    t_last = A.ts(d.keys[-1])
    desde = t_last - timedelta(days=DIAS)
    api7 = [k for k in api if A.ts(k) >= desde]
    out = ["-- Lo genera la app del PC al exportar (addon_datos.py). No lo edites. Se carga al entrar o con /reload.",
           "AHScanData = {"]
    out.append(f" t = {epoch(d.keys[-1])}, fotos = {len(api7)}, dias = {len({k[0] for k in api7})},")
    juego = [k for k in d.keys if d.source.get(k) != "api"]   # escaneos hechos con el addon
    out.append(f" escaneos = {len(juego)}, escaneosHasta = {max(map(epoch, juego), default=0)},")

    # ---- cartera
    hoy = datetime.now().strftime("%Y-%m-%d")
    pos = A.posiciones(M, c, r, rec, hoy)
    tot_c = sum(x["coste"] for x in pos)
    tot_v = sum(x["val"] for x in pos)
    out.append(f" oro = {cobre(c.get('oro'))}, invertido = {cobre(tot_c)}, valor = {cobre(tot_v)},")
    hist = c.get("historial") or []
    real = sum(h.get("ganancia", 0) for h in hist if h.get("tipo") == "venta")
    out.append(f" realizada = {cobre(real)},")
    out.append(" movimientos = {")   # últimas compras y ventas apuntadas
    for h in hist[-8:][::-1]:
        out.append(f"  {{f={ls(h.get('fecha', ''))}, tipo={ls(h.get('tipo', ''))}, "
                   f"n={ls(d.name(int(h['item'])) or h['item'])}, q={h.get('cant', 0)}, pc={cobre(h.get('precio'))}, "
                   f"gan={cobre(h.get('ganancia')) if 'ganancia' in h else 'nil'}}},")
    out.append(" },")
    out.append(" cartera = {")
    for x in pos:
        p = x["p"]
        out.append(f"  {{id={x['iid']}, n={ls(p['nombre'])}, q={p['cant']}, pc={cobre(p['precio'])}, "
                   f"mn={cobre(x['mn'])}, ref={cobre(x['ref'])}, mat={cobre(x['coste_mat'])}, "
                   f"obj={cobre(x['objetivo'])}, val={cobre(x['val'])}, cost={cobre(x['coste'])}, "
                   f"est={ls(x['estado'])}, acc={ls(x['accion'])}}},")
    out.append(" },")

    # ---- chollos
    out.append(" chollos = {")
    for gan, iid, mn, nor, obj, neto, sph, qty, why in A.oportunidades(d, M, r, rec, c)[:40]:
        tipo = "coste" if "coste de sus materiales" in why else "caida"
        out.append(f"  {{id={iid}, n={ls(d.name(iid))}, mn={cobre(mn)}, nor={cobre(nor)}, obj={cobre(obj)}, "
                   f"neto={int(round(neto * 100))}, gan={cobre(gan)}, vh={int(round(sph))}, q={qty}, "
                   f"tipo={ls(tipo)}, why={ls(why)}}},")
    out.append(" },")

    # ---- ítems: histórico de 7 días
    pres = defaultdict(int)
    for k in api7:
        for iid, v in d.scans[k].items():
            if v[0]:
                pres[iid] += 1
    quiero = {iid for iid, n in pres.items() if n >= MIN_PRESENCIA * len(api7)}
    siempre = {int(k) for k in c["posiciones"]} | set(rec) | {m for x in rec.values() for m, _ in x["mats"]}
    quiero |= siempre
    todo = historico_completo(d, quiero)
    t_fin = epoch(d.keys[-1])
    medias_item = {}
    out.append(" items = {")
    n_items = 0
    for iid in sorted(quiero):
        pts = todo.get(iid)                        # [(epoch, mín, mediana, uds)] de todo el histórico
        if not pts:
            continue
        p7 = [x for x in pts if x[0] >= t_fin - 7 * 86400]
        if not p7:
            continue
        meds7 = [x[1] for x in p7]
        if media(meds7) < MIN_PRECIO and iid not in siempre:
            continue
        medias_item[iid] = st.median(meds7)   # base del índice: la mediana de 7 días (no la media)
        por_hora = defaultdict(list)
        for x in p7:
            por_hora[dia_hora(x[0])[1]].append(x[1])
        vh = vc = -1
        if len(por_hora) >= 6 and len({dia_hora(x[0])[0] for x in p7}) >= 2:
            hm = {h: media(v) for h, v in por_hora.items()}
            vh, vc = max(hm, key=hm.get), min(hm, key=hm.get)
        ult = pts[-1]
        nombre = (d.name(iid) or str(iid)).replace(";", ",")
        p24 = [x for x in pts if x[0] >= t_fin - 86400]
        # Series del gráfico: 24 h por horas, 7 días cada 4 h, todo el histórico por días.
        dias_tot = min(90, max(1, math.ceil((t_fin - pts[0][0]) / 86400)))
        normal = d.normal(iid, 1) if hasattr(d, "normal") else None
        campos = [nombre, int(normal or medias_item[iid]), ult[1], ult[3], vh, vc,
                  resumen(p24), resumen(p7), resumen(pts),
                  serie(p24, t_fin - 86400, 3600, 24),
                  serie(p7, t_fin - 7 * 86400, 4 * 3600, 42),
                  serie(pts, t_fin - dias_tot * 86400, 86400, dias_tot),
                  pts[0][0]]
        out.append(f"  [{iid}]={ls(';'.join(str(x) for x in campos))},")
        n_items += 1
    out.append(" },")

    # ---- mercado: índice (100 = media de cada ítem en el periodo)
    comunes = [i for i in medias_item if pres.get(i, 0) >= 0.85 * len(api7)]

    def indice(sel):
        s = []
        for k in api7:
            rr = [math.log(d.scans[k][i][0] / medias_item[i]) for i in sel if i in d.scans[k] and d.scans[k][i][0]]
            if len(rr) >= 5:
                s.append((A.ts(k), math.exp(st.median(rr)) * 100))
        return s

    def pendiente(s):
        if len(s) < 6:
            return None
        x = [(T - s[0][0]).total_seconds() / 86400 for T, _ in s]
        y = [v for _, v in s]
        mx, my = st.mean(x), st.mean(y)
        den = sum((a - mx) ** 2 for a in x)
        return sum((a - mx) * (b - my) for a, b in zip(x, y)) / den if den else None

    tot = indice(comunes)
    por_dia = defaultdict(list)
    por_h = defaultdict(list)
    for T, v in tot:
        por_dia[T.date()].append(v)
        por_h[T.hour].append(v)
    out.append(" mercado = {")
    out.append(f"  n = {len(comunes)}, tend = {int(round((pendiente(tot) or 0) * 10))},")
    out.append("  dias = {" + ", ".join(f"{{{ls(D.strftime('%d/%m'))}, {int(round(st.mean(v) * 10))}}}"
                                       for D, v in sorted(por_dia.items())) + "},")
    media_h = st.mean(st.mean(v) for v in por_h.values()) if por_h else 100
    out.append("  horas = {" + ", ".join(f"{{{h}, {int(round((st.mean(v) / media_h - 1) * 1000))}}}"
                                        for h, v in sorted(por_h.items())) + "},")
    grupos = defaultdict(list)
    for i in comunes:
        cat = categoria(d.name(i))
        if cat:
            grupos[cat].append(i)
    cats = []
    for cat, sel in grupos.items():
        if len(sel) >= 8:
            pend = pendiente(indice(sel))
            if pend is not None:
                cats.append((pend, cat, len(sel)))
    cats.sort()
    out.append("  cats = {" + ", ".join(f"{{{ls(cat)}, {int(round(p * 10))}, {n}}}" for p, cat, n in cats) + "},")
    out.append(" },")
    out.append("}")

    tmp = os.path.join(dest_dir, "AHScan_Data.lua.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, os.path.join(dest_dir, "AHScan_Data.lua"))
    return n_items


if __name__ == "__main__":
    dest = sys.argv[1] if len(sys.argv) > 1 else destino_por_defecto()
    if not dest:
        sys.exit("No encuentro la carpeta del addon. Pásala como argumento.")
    t0 = time.time()
    n = generar(dest)
    f = os.path.join(dest, "AHScan_Data.lua")
    print(f"{n} ítems → {f} ({os.path.getsize(f) / 1024:.0f} KB, {time.time() - t0:.1f}s)" if n
          else "No se ha generado nada (sin datos o sin carpeta).")
