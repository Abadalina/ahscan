"""Analiza historico.csv de AHScan.

Uso:  python analizar.py [historico.csv]

Secciones:
  1. Resumen del mercado (último escaneo)
  2. Ítems con más volumen y más valor a la venta
  3. Oportunidades: precio mínimo muy por debajo de la mediana (comprar barato y revender)
  4. Movimiento entre los dos últimos escaneos (qué desaparece = se vende o se cancela)
  5. Mejores horas para comprar/vender (cuando haya escaneos en varias horas distintas)
  6. Tendencias (cuando haya escaneos en varios días)
"""
import csv
import os
import statistics
import sys
from collections import defaultdict

AH_CUT = 0.05  # comisión de la casa de subastas al vender


def gold(copper):
    if copper is None:
        return "-"
    copper = int(round(copper))
    g, rest = divmod(copper, 10000)
    s, c = divmod(rest, 100)
    if g:
        return f"{g:,}g {s:02d}s".replace(",", ".")
    if s:
        return f"{s}s {c:02d}c"
    return f"{c}c"


def num(x):
    return int(x) if x not in ("", None) else None


def load(path):
    scans = defaultdict(dict)  # (fecha, hora) -> item_id -> fila
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            key = (r["fecha"], r["hora"])
            scans[key][int(r["item_id"])] = {
                "nombre": r["nombre"],
                "min": num(r["precio_min"]),
                "med": num(r["precio_mediana"]),
                "qty": int(r["cantidad"] or 0),
                "subs": int(r["subastas"] or 0),
            }
    return dict(sorted(scans.items()))


def table(rows, headers):
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(h)
              for i, h in enumerate(headers)]
    line = "  ".join(str(h).ljust(w) for h, w in zip(headers, widths))
    print(line)
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))
    print()


def section(title):
    print("=" * 78)
    print(title)
    print("=" * 78)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "historico.csv")
    scans = load(path)
    if not scans:
        sys.exit("El CSV está vacío.")
    keys = list(scans)
    last_key = keys[-1]
    last = scans[last_key]

    # 1. Resumen ------------------------------------------------------------
    section(f"1. RESUMEN  ({len(keys)} escaneos, del {keys[0][0]} {keys[0][1]} al {last_key[0]} {last_key[1]})")
    total_subs = sum(i["subs"] for i in last.values())
    total_qty = sum(i["qty"] for i in last.values())
    total_val = sum(i["med"] * i["qty"] for i in last.values() if i["med"])
    print(f"Último escaneo: {len(last):,} ítems distintos, {total_subs:,} subastas, {total_qty:,} unidades".replace(",", "."))
    print(f"Valor total a la venta (mediana x unidades): {gold(total_val)}")
    print()

    # 2. Volumen y valor ----------------------------------------------------
    section("2. LO QUE MÁS SE MUEVE (último escaneo)")
    print("Más unidades a la venta:")
    top = sorted(last.items(), key=lambda kv: kv[1]["qty"], reverse=True)[:15]
    table([(i["nombre"][:34], f'{i["qty"]:,}'.replace(",", "."), i["subs"], gold(i["min"]), gold(i["med"]))
           for _, i in top], ["Ítem", "Unidades", "Subastas", "Mínimo", "Mediana"])

    print("Más valor a la venta (mediana x unidades):")
    top = sorted((kv for kv in last.items() if kv[1]["med"]),
                 key=lambda kv: kv[1]["med"] * kv[1]["qty"], reverse=True)[:15]
    table([(i["nombre"][:34], gold(i["med"] * i["qty"]), f'{i["qty"]:,}'.replace(",", "."), gold(i["min"]), gold(i["med"]))
           for _, i in top], ["Ítem", "Valor total", "Unidades", "Mínimo", "Mediana"])

    # 3. Oportunidades ------------------------------------------------------
    section("3. OPORTUNIDADES: mínimo muy por debajo de la mediana")
    print("Comprar al precio mínimo y revender cerca de la mediana (ya descontado el 5% de comisión).")
    print("Solo ítems con 10+ subastas para que la mediana sea fiable.\n")
    opps = []
    for iid, i in last.items():
        if i["min"] and i["med"] and i["subs"] >= 10 and i["min"] < i["med"]:
            margin = i["med"] * (1 - AH_CUT) - i["min"]
            if margin > 0 and i["min"] / i["med"] <= 0.6:
                opps.append((margin, iid, i))
    opps.sort(key=lambda t: t[0], reverse=True)
    table([(i["nombre"][:34], gold(i["min"]), gold(i["med"]), gold(m), f'{100 * m / i["min"]:.0f}%', i["subs"])
           for m, _, i in opps[:20]],
          ["Ítem", "Mínimo", "Mediana", "Ganancia/ud", "Retorno", "Subastas"])

    # 4. Movimiento entre escaneos -----------------------------------------
    if len(keys) >= 2:
        prev_key = keys[-2]
        prev = scans[prev_key]
        section(f"4. MOVIMIENTO entre {prev_key[1]} y {last_key[1]} del {last_key[0]}")
        print("Unidades que han desaparecido (vendidas, canceladas o caducadas) valoradas a la mediana.")
        print("Es una aproximación de la demanda: lo que más 'desaparece' es lo que más se vende.\n")
        gone = []
        for iid, p in prev.items():
            n = last.get(iid)
            q_now = n["qty"] if n else 0
            drop = p["qty"] - q_now
            if drop > 0 and p["med"]:
                gone.append((drop * p["med"], drop, iid, p, n))
        gone.sort(key=lambda t: t[0], reverse=True)
        table([(p["nombre"][:34], drop, f'{p["qty"]}->{n["qty"] if n else 0}', gold(val), gold(p["min"]),
                gold(n["min"]) if n else "agotado")
               for val, drop, _, p, n in gone[:20]],
              ["Ítem", "Uds menos", "Unidades", "Valor", "Mín antes", "Mín ahora"])

        print("Cambios fuertes de precio mínimo (ítems con 5+ subastas):")
        moves = []
        for iid, n in last.items():
            p = prev.get(iid)
            if p and p["min"] and n["min"] and n["subs"] >= 5 and p["subs"] >= 5:
                ch = (n["min"] - p["min"]) / p["min"]
                if abs(ch) >= 0.2:
                    moves.append((ch, n, p))
        moves.sort(key=lambda t: abs(t[0]), reverse=True)
        table([(n["nombre"][:34], gold(p["min"]), gold(n["min"]), f"{ch * 100:+.0f}%")
               for ch, n, p in moves[:15]], ["Ítem", "Mín antes", "Mín ahora", "Cambio"])

    # 5. Mejores horas ------------------------------------------------------
    hours = sorted({int(h[:2]) for _, h in keys})
    section("5. MEJORES HORAS")
    if len(hours) < 4:
        print(f"Aún no hay datos suficientes: escaneos en {len(hours)} hora(s) distinta(s) ({', '.join(f'{h}h' for h in hours)}).")
        print("Con escaneos cada 2 h durante 2-3 días podremos ver a qué hora está todo más barato o más caro.\n")
    else:
        # Índice de precio por hora: mediana de (precio a esa hora / precio medio del ítem)
        common = [iid for iid, i in last.items() if i["subs"] >= 10 and i["med"]]
        by_item = defaultdict(lambda: defaultdict(list))
        for (f, h), items in scans.items():
            for iid in common:
                it = items.get(iid)
                if it and it["med"]:
                    by_item[iid][int(h[:2])].append(it["med"])
        ratios = defaultdict(list)
        for iid, hh in by_item.items():
            allp = [x for v in hh.values() for x in v]
            avg = statistics.mean(allp)
            for h, v in hh.items():
                ratios[h].append(statistics.mean(v) / avg)
        rows = sorted(((h, statistics.median(r)) for h, r in ratios.items()), key=lambda t: t[0])
        table([(f"{h:02d}:00", f"{(r - 1) * 100:+.1f}%") for h, r in rows], ["Hora", "Precios vs media"])
        cheap = min(rows, key=lambda t: t[1])
        dear = max(rows, key=lambda t: t[1])
        print(f"Más barato: {cheap[0]:02d}:00 (comprar)   ·   Más caro: {dear[0]:02d}:00 (vender)\n")

    # 6. Tendencias ---------------------------------------------------------
    days = sorted({f for f, _ in keys})
    section("6. TENDENCIAS")
    if len(days) < 2:
        print("Aún no hay datos de varios días. Vuelve a ejecutar esto en unos días.\n")
    else:
        first_day = {iid: i for (f, _), items in scans.items() if f == days[0] for iid, i in items.items()}
        rows = []
        for iid, n in last.items():
            p = first_day.get(iid)
            if p and p["med"] and n["med"] and n["subs"] >= 10:
                rows.append(((n["med"] - p["med"]) / p["med"], n, p))
        rows.sort(key=lambda t: t[0])
        print(f"Del {days[0]} al {days[-1]}. Mayores bajadas:")
        table([(n["nombre"][:34], gold(p["med"]), gold(n["med"]), f"{c * 100:+.0f}%") for c, n, p in rows[:10]],
              ["Ítem", "Mediana antes", "Ahora", "Cambio"])
        print("Mayores subidas:")
        table([(n["nombre"][:34], gold(p["med"]), gold(n["med"]), f"{c * 100:+.0f}%") for c, n, p in rows[-10:][::-1]],
              ["Ítem", "Mediana antes", "Ahora", "Cambio"])


if __name__ == "__main__":
    main()
