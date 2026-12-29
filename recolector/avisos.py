"""Avisos de la subasta a Discord (webhook). Solo biblioteca estándar.

Se ejecuta tras cada pasada del recolector (systemd ExecStartPost). Lee:
  .env            DISCORD_WEBHOOK=https://discord.com/api/webhooks/...
  avisos.json     avisos de precio, fechas, opciones          (lo sube el PC)
  cartera.json    posiciones del jugador (ahtrader.py)        (lo sube el PC)
  recetas.csv     recetas para detectar «más barato que sus materiales» (lo sube el PC)
  avisos_estado.json   qué se ha avisado ya (para no repetir)

    python3 avisos.py            revisar y avisar
    python3 avisos.py --seco     revisar y mostrar por pantalla sin mandar nada
    python3 avisos.py --prueba   mandar un mensaje de prueba
    python3 avisos.py --poner-webhook FICHERO   guardar el webhook de FICHERO en .env y borrar FICHERO
"""
import argparse
import csv
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(HERE, ".env")
DB = os.path.join(os.environ.get("AH_DATA_DIR") or os.path.join(HERE, "datos"), "ah.sqlite")
CONF = os.path.join(HERE, "avisos.json")
CARTERA = os.path.join(HERE, "cartera.json")
RECETAS = os.path.join(HERE, "recetas.csv")
ESTADO = os.path.join(HERE, "avisos_estado.json")
CASA = 113
CORTE = 0.05


def leer_env():
    out = {}
    if os.path.exists(ENV):
        with open(ENV, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def cargar(path, defecto):
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    return defecto


def g(oro):
    if oro is None:
        return "-"
    c = int(round(oro * 10000))
    o, s, co = c // 10000, (c // 100) % 100, c % 100
    if o:
        return f"{o}g {s:02d}s"
    if s:
        return f"{s}s {co:02d}c"
    return f"{co}c"


# ---------------------------------------------------------------- Discord

def mandar(webhook, texto, seco=False, mencion=""):
    """mencion: "@everyone", "@here" o "" (va solo en el primer mensaje)."""
    if mencion:
        texto = mencion + "\n" + texto
    trozos, cur = [], ""
    for line in texto.splitlines():
        if len(cur) + len(line) + 1 > 1900:
            trozos.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        trozos.append(cur)
    for t in trozos:
        if seco or not webhook:
            print(("[SECO] " if seco else "[SIN WEBHOOK] ") + t)
            continue
        permitir = ["everyone"] if mencion and mencion in t else []   # @everyone y @here
        body = json.dumps({"content": t, "username": "AHScan",
                           "allowed_mentions": {"parse": permitir}}).encode()
        req = urllib.request.Request(webhook, data=body, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "AHScan-avisos/1.0"})
        for intento in range(3):
            try:
                urllib.request.urlopen(req, timeout=20).read()
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 and intento < 2:
                    time.sleep(float(e.headers.get("Retry-After", "2")))
                    continue
                raise SystemExit(f"Discord ha respondido {e.code}: revisa el webhook.")
        time.sleep(0.5)


# ---------------------------------------------------------------- mercado

def media_desde():
    """Epoch desde el que cuentan los precios «normales» («media_desde» de avisos.json; 0 = sin límite). Se pone
    cuando un cambio del juego deja sin valor los precios de antes; pasados 7 días ya no recorta nada."""
    f = cargar(CONF, {}).get("media_desde")
    return int(datetime.strptime(f, "%Y-%m-%d").timestamp()) if f else 0


class Mercado:
    """Foto más reciente de la casa: la de la API (objetos + materiales) o, si es más nueva, tu último
    escaneo del addon (subido desde el PC al abrir la app)."""

    def __init__(self, con_addon=True):
        self.db = sqlite3.connect(DB, timeout=60)
        self.desde = media_desde()
        rows = self.db.execute(
            "SELECT kind, MAX(ts) FROM snapshots WHERE house_id=? AND kind IN ('items','commodities') GROUP BY kind",
            (CASA,)).fetchall()
        self.ts = self.ts_api = max((r[1] for r in rows), default=0)
        self.fuente = "foto de la API"
        self.stats = {}
        for kind, t in rows:
            sid = self.db.execute("SELECT id FROM snapshots WHERE house_id=? AND kind=? AND ts=?",
                                  (CASA, kind, t)).fetchone()[0]
            self.stats.update(self._leer(sid))
        if con_addon:
            r = self.db.execute("SELECT id, ts FROM snapshots WHERE house_id=? AND kind='addon' "
                                "ORDER BY ts DESC LIMIT 1", (CASA,)).fetchone()
            if r and r[1] > self.ts_api:
                add = self._leer(r[0])
                if len(add) >= 1000:      # escaneo completo: lo que no sale es que no hay ninguno en venta
                    self.stats = add
                else:                     # escaneo de tu lista: solo actualiza esos ítems
                    self.stats.update(add)
                self.ts = r[1]
                self.fuente = "tu escaneo del addon" if len(add) >= 1000 else "tu escaneo de lista del addon"

    def _leer(self, sid):
        return {iid: (mn / 1e4 if mn else None, med / 1e4 if med else None, q or 0)
                for iid, mn, med, q in self.db.execute(
                    "SELECT item_id, min_price, median, quantity FROM item_stats WHERE snapshot_id=?", (sid,))}

    def etiqueta(self):
        return f"{self.fuente} de las {datetime.fromtimestamp(self.ts):%H:%M}"

    def nombre(self, iid, defecto=None):
        if defecto:
            return defecto
        r = self.db.execute("SELECT name FROM items WHERE item_id=?", (iid,)).fetchone()
        return r[0] if r and r[0] else str(iid)

    def mediana_hist(self, iid, horas=48):
        """Mínimo habitual de las últimas `horas`: el de en medio de los mínimos de cada foto."""
        r = self.db.execute(
            "SELECT st.min_price FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
            "WHERE s.house_id=? AND s.kind IN ('items','commodities','addon') AND st.item_id=? AND s.ts>=? "
            "AND st.min_price>0",
            (CASA, iid, self.ts - horas * 3600)).fetchall()
        v = sorted(x[0] for x in r)
        return v[len(v) // 2] / 1e4 if v else None

    def mediana_rango(self, iid, desde_h, hasta_h):
        """Mediana entre hace `desde_h` y hace `hasta_h` horas (desde_h > hasta_h). Usa el mínimo de cada
        foto (lo que de verdad pagarías), no la mediana de las subastas."""
        r = self.db.execute(
            "SELECT st.min_price FROM item_stats st JOIN snapshots s ON s.id=st.snapshot_id "
            "WHERE s.house_id=? AND s.kind IN ('items','commodities','addon') AND st.item_id=? "
            "AND s.ts>=? AND s.ts<? AND st.min_price>0",
            (CASA, iid, max(self.desde, self.ts - desde_h * 3600), self.ts - hasta_h * 3600 + 1)).fetchall()
        v = sorted(x[0] for x in r)
        return (v[len(v) // 2] / 1e4, len(v)) if v else (None, 0)


def recetas():
    out = {}
    if not os.path.exists(RECETAS):
        return out
    with open(RECETAS, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if (r.get("comprobada") or "si").strip().lower() == "no":
                continue      # receta sin comprobar tras los cambios del juego: no se usa hasta confirmarla
            try:
                pid = int(r["producto_id"])
            except (KeyError, ValueError):
                continue
            mats = []
            for part in (r.get("materiales") or "").split(","):
                if "x" in part:
                    n, iid = part.strip().split("x", 1)
                    mats.append((int(iid), float(n)))
            out[pid] = (r.get("producto") or str(pid), mats, float(r.get("extra_oro") or 0))
    return out


def coste(M, mats, extra, horas=24):
    """Coste de materiales con el mínimo habitual de cada uno en las últimas `horas` (objetivos, chollos,
    avisos bajo_coste, bot): no salta porque alguien ponga una sola hierba barata (o cara) una hora.
    Si un material no tiene histórico, se usa su mínimo de ahora."""
    tot = extra
    for iid, n in mats:
        p = M.mediana_hist(iid, horas) or M.stats.get(iid, (None,))[0]
        if p is None:
            return None
        tot += p * n
    return tot


coste_estable = coste


# ---------------------------------------------------------------- avisos

def cartera_dueno():
    """La cartera de la app, más lo que se ha apuntado en Discord y la app aún no ha recogido."""
    import botones
    return botones.con_pendientes(cargar(CARTERA, {"posiciones": {}}))


def privado_dueno(env, est, texto, seco=False, objs=(), tengo=()):
    """Manda texto por privado al dueño de la aplicación de Discord. True si ha llegado."""
    token = env.get("DISCORD_BOT_TOKEN")
    if seco:
        print("[SECO, por privado al dueño]\n" + texto)
        import botones
        for f in botones.componentes(objs, tengo) or []:
            print("  " + " ".join(f"[{b.get('label') or b.get('placeholder')}]" for b in f["components"]))
        return True
    if not token:
        return False
    import perfiles
    pv = est.setdefault("privado", {})
    try:
        if not pv.get("dueno"):
            app = perfiles._http("GET", "/oauth2/applications/@me", token) or {}
            pv["dueno"] = (app.get("team") or {}).get("owner_user_id") or (app.get("owner") or {}).get("id")
    except Exception as ex:
        print(f"privado: no sé quién es el dueño ({ex.__class__.__name__})")
        return False
    return bool(pv.get("dueno")) and perfiles.mandar_privado(
        token, pv["dueno"], pv, texto, _botones(objs, tengo))


def _botones(objs, tengo):
    try:
        import botones
        return botones.componentes(objs, tengo)
    except Exception as ex:      # sin botones, pero el aviso llega
        print(f"botones: error {ex.__class__.__name__}: {ex}")
        return None


def revisar(seco=False):
    env, conf = leer_env(), cargar(CONF, {})
    cart, est = cartera_dueno(), cargar(ESTADO, {"activos": {}, "dias": {}})
    webhook = env.get("DISCORD_WEBHOOK")
    if not webhook and not seco:
        # Sin webhook no se marca nada como avisado: así, al ponerlo, llegan los avisos pendientes.
        return print("Sin DISCORD_WEBHOOK en .env: no aviso nada (prueba con --seco).")
    ahora = datetime.now()
    hoy = ahora.strftime("%Y-%m-%d")
    M = Mercado()
    nueva_foto = M.ts > est.get("ultima_foto", 0)
    msgs, objs = [], []      # objs: (item, nombre, tipo) de cada aviso, para los botones
    import botones
    import semanal
    callados = botones.silencios(est["privado"]["dueno"]) if (est.get("privado") or {}).get("dueno") else {}
    en = semanal.nombres_en()

    def disparar(clave, cond, texto, rearmar=None):
        """Avisa una vez cuando cond pasa a ser cierta; se rearma cuando deja de serlo (o, si se da
        `rearmar`, solo cuando rearmar es cierta: así un umbral que se mueve no avisa cada hora)."""
        if cond and not est["activos"].get(clave):
            tipo, iid = clave.split(":")[:2]
            if int(iid) in callados:
                return
            msgs.append(texto)
            objs.append((int(iid), en.get(int(iid)) or M.nombre(int(iid)), tipo))
            est["activos"][clave] = hoy
        elif not cond and est["activos"].get(clave) and (rearmar is None or rearmar):
            est["activos"].pop(clave, None)

    if nueva_foto:
        rec = recetas()
        # 1. Avisos de precio configurados
        tengo = {int(k) for k, p in cart.get("posiciones", {}).items() if p.get("cant")}
        for a in conf.get("precio", []):
            iid = int(a["item"])
            # «solo_si_tengo»: los avisos de vender callan mientras no lo tengas en la cartera
            vende = iid in tengo or not a.get("solo_si_tengo")
            mn, med, q = M.stats.get(iid, (None, None, 0))
            if mn is None:
                continue
            nom = M.nombre(iid, a.get("nombre"))
            nota = f" — {a['nota']}" if a.get("nota") else ""
            nota_c = f" — {a['nota_compra']}" if a.get("nota_compra") else nota
            nota_v = f" — {a['nota_venta']}" if a.get("nota_venta") else nota
            if "menor" in a:
                disparar(f"menor:{iid}:{a['menor']}", mn <= a["menor"],
                         f"🟢 **{nom}** a **{g(mn)}** (aviso ≤ {g(a['menor'])}) · {q} en venta{nota}")
            if "mayor" in a:
                disparar(f"mayor:{iid}:{a['mayor']}", vende and mn >= a["mayor"],
                         f"🔴 **{nom}** a **{g(mn)}** (aviso ≥ {g(a['mayor'])}) · {q} en venta{nota}")
            # Umbrales que se mueven con el propio mercado: X% de la mediana de los mínimos de N días.
            dias = a.get("dias", 7)
            base, n = M.mediana_rango(iid, dias * 24, 0)
            periodo = f"{dias} días" if M.ts - dias * 86400 >= M.desde else \
                f"desde el {datetime.fromtimestamp(M.desde):%d/%m}"
            if base and n >= 24:
                if "compra_rel" in a:
                    lim = base * a["compra_rel"]
                    disparar(f"compra_rel:{iid}", mn <= lim and base >= a.get("min_precio", 0),
                             f"🟢 **{nom}** a **{g(mn)}**: {1 - mn / base:.0%} por debajo de lo normal "
                             f"({g(base)}, {periodo}; umbral {g(lim)}) · {q} en venta{nota_c}",
                             rearmar=mn > lim * 1.05)
                if "venta_rel" in a:
                    lim = base * a["venta_rel"]
                    disparar(f"venta_rel:{iid}", vende and mn >= lim,
                             f"🔴 **{nom}** a **{g(mn)}**: {mn / base - 1:.0%} por encima de lo normal "
                             f"({g(base)}, {periodo}; umbral {g(lim)}) · {q} en venta{nota_v}",
                             rearmar=not vende or mn < lim * 0.95)
            if "bajo_coste" in a and iid in rec:
                # Umbral que se mueve con los materiales: mínimo ≤ X% de lo que cuesta fabricarlo ahora.
                c_mat = coste_estable(M, rec[iid][1], rec[iid][2])
                if c_mat:
                    lim = c_mat * a["bajo_coste"]
                    disparar(f"bajo_coste:{iid}:{a['bajo_coste']}", mn <= lim,
                             f"🟢 **{nom}** a **{g(mn)}**: ≤ {a['bajo_coste']:.0%} de lo que cuestan sus materiales "
                             f"({g(c_mat)} → umbral {g(lim)}) · {q} en venta{nota}",
                             rearmar=mn > lim * 1.05)
        # 2. Tus posiciones: objetivo alcanzado o caída fuerte
        for k, p in cart.get("posiciones", {}).items():
            iid = int(k)
            mn, med, q = M.stats.get(iid, (None, None, 0))
            if mn is None:
                continue
            c_mat = coste(M, rec[iid][1], rec[iid][2]) if iid in rec else None
            objetivo = max(p["precio"] * 1.15 / (1 - CORTE), c_mat or 0)
            vd = p.get("vender_desde")
            cuando = "" if not vd or hoy >= vd else f" (tu plan era vender desde el {vd}; si sigue así, puedes adelantarlo)"
            gan = p["cant"] * (mn * (1 - CORTE) - p["precio"])
            disparar(f"objetivo:{iid}", mn >= objetivo,
                     f"💰 **{p['nombre']}** ya está a **{g(mn)}**, por encima de tu objetivo {g(objetivo)}. "
                     f"Vendiendo tus {p['cant']} ganarías ≈ **{g(gan)}**{cuando}.")
            ref = M.mediana_hist(iid)
            disparar(f"caida:{iid}", bool(ref) and ref < p["precio"] * 0.75,
                     f"⚠️ **{p['nombre']}**: su precio normal de 48 h ({g(ref)}) está más de un 25% por debajo de lo que "
                     f"pagaste ({g(p['precio'])}). Revisa antes de decidir.")
        # 3. Chollos de verdad: más barato que sus materiales
        if conf.get("chollos_receta", True):
            for pid, (nom, mats, extra) in rec.items():
                mn, _, q = M.stats.get(pid, (None, None, 0))
                c_mat = coste(M, mats, extra)
                cond = bool(mn and c_mat and q >= 20 and mn < c_mat * 0.85
                            and mn >= conf.get("chollos_min_precio", 0))
                disparar(f"receta:{pid}", cond,
                         f"🧪 **{nom}** se vende a **{g(mn)}**, más barato que sus materiales "
                         f"({g(c_mat)}). {q} en venta. Mira «plan» antes de comprar.")
        # 4. Cambios de tendencia: últimas 24 h frente a los 6 días anteriores, en lo que tienes,
        #    lo que vigilas y la lista «tendencia» de avisos.json (p. ej. lo que farmeas).
        vigilar = {int(k): p.get("nombre") for k, p in cart.get("posiciones", {}).items()}
        for a in [] if conf.get("tendencia_solo_posiciones") else conf.get("precio", []):
            vigilar.setdefault(int(a["item"]), a.get("nombre"))
        for t in conf.get("tendencia", []):
            vigilar.setdefault(int(t["item"]), t.get("nombre"))
        sube = baja = conf.get("tendencia_umbral", 0.15)
        tend = est.setdefault("tendencia", {})
        for iid, nom0 in vigilar.items():
            ahora_m, n1 = M.mediana_rango(iid, 24, 0)
            antes_m, n2 = M.mediana_rango(iid, 7 * 24, 24)
            if not ahora_m or not antes_m or n1 < 6 or n2 < 24:
                continue
            r = ahora_m / antes_m - 1
            prev = tend.get(str(iid), "estable")
            nuevo = prev
            if r >= sube:
                nuevo = "sube"
            elif r <= -baja:
                nuevo = "baja"
            elif abs(r) <= sube / 2:
                nuevo = "estable"
            if nuevo != prev and iid not in callados:
                nom = M.nombre(iid, nom0)
                objs.append((iid, en.get(iid) or nom, "tendencia"))
                if nuevo == "sube":
                    msgs.append(f"📈 **{nom}** está subiendo: {g(ahora_m)} de media hoy, frente a {g(antes_m)} "
                                f"la semana anterior ({r:+.0%}). Los umbrales relativos suben con él.")
                elif nuevo == "baja":
                    msgs.append(f"📉 **{nom}** está bajando: {g(ahora_m)} de media hoy, frente a {g(antes_m)} "
                                f"la semana anterior ({r:+.0%}). Los umbrales relativos bajan con él.")
                else:
                    msgs.append(f"➖ **{nom}** se ha estabilizado en {g(ahora_m)} ({r:+.0%} frente a la semana anterior).")
                tend[str(iid)] = nuevo
        est["ultima_foto"] = M.ts
        if msgs:
            msgs.insert(0, f"**Subasta Horda JcJ · {M.etiqueta()}**")

    # 4. Fechas
    for f in conf.get("fechas", []):
        clave = f"fecha:{f['fecha']}"
        if hoy >= f["fecha"] and not est["dias"].get(clave):
            msgs.append(f"📅 {f['texto']}")
            est["dias"][clave] = hoy

    # 5. Salt Shaker
    horas = conf.get("salero_horas", 71)
    usado = cart.get("salero")
    if usado:
        listo = datetime.strptime(usado, "%Y-%m-%d %H:%M").timestamp() + horas * 3600
        clave = f"salero:{usado}"
        if time.time() >= listo and not est["dias"].get(clave):
            msgs.append("🧂 **Salt Shaker listo**: haz tu Refined Deeprock Salt → Cured Rugged Hide "
                        f"(ahora a {g(M.stats.get(15407, (None,))[0])}).")
            est["dias"][clave] = hoy

    hay_avisos = bool(msgs)   # el resumen diario solo no menciona a nadie

    # 6. Resumen diario
    rh = conf.get("resumen_hora")
    # Sin la cartera (el usuario no quiere publicarla en el canal): solo los umbrales de los avisos.
    if rh is not None and ahora.hour >= rh and est["dias"].get("resumen") != hoy \
            and conf.get("precio") and conf.get("resumen_diario", True):
        lineas = [f"☀️ **Umbrales de hoy** ({hoy}, se recalculan cada hora con el mercado):"]
        rec_r = recetas()
        for a in conf.get("precio", []):
            iid = int(a["item"])
            nom = M.nombre(iid, a.get("nombre"))
            partes = []
            base, n = M.mediana_rango(iid, a.get("dias", 7) * 24, 0)
            if base and n >= 24:
                if "compra_rel" in a:
                    partes.append(f"comprar ≤ {g(base * a['compra_rel'])}")
                if "venta_rel" in a and (not a.get("solo_si_tengo") or str(iid) in cart.get("posiciones", {})):
                    partes.append(f"vender ≥ {g(base * a['venta_rel'])}")
            if "bajo_coste" in a and iid in rec_r:
                c_mat = coste_estable(M, rec_r[iid][1], rec_r[iid][2])
                if c_mat:
                    partes.append(f"chollo ≤ {g(c_mat * a['bajo_coste'])}")
            if "menor" in a:
                partes.append(f"fijo ≤ {g(a['menor'])}")
            if "mayor" in a:
                partes.append(f"fijo ≥ {g(a['mayor'])}")
            if partes:
                lineas.append(f"• {nom}: " + " · ".join(partes) + f" (ahora {g(M.stats.get(iid, (None,))[0])})")
        msgs.append("\n".join(lineas))
        est["dias"]["resumen"] = hoy

    # 7. Avisos privados de los perfiles del Discord (/track, sus posiciones…)
    try:
        import perfiles
        perfiles.revisar(M, sys.modules[__name__], seco)
    except Exception as ex:   # que un fallo aquí no corte los avisos del canal
        print(f"perfiles: error {ex.__class__.__name__}: {ex}")

    # 8. Informe semanal del mercado en el canal (lo único automático que va al canal)
    if conf.get("semanal", True) and rh is not None:
        sem = f"{ahora.isocalendar()[0]}-{ahora.isocalendar()[1]}"
        if (ahora.weekday() == conf.get("semanal_dia", 0) and ahora.hour >= rh
                and est["dias"].get("semanal") != sem):
            try:
                import semanal
                semanal.publicar(webhook, M, seco)
                est["dias"]["semanal"] = sem
            except Exception as ex:
                print(f"semanal: error {ex.__class__.__name__}: {ex}")

    if msgs:
        texto = "\n".join(msgs)
        # Tus avisos van por privado (el canal queda para los comandos y el informe semanal).
        # Si no se puede (sin token, privados cerrados…), al canal como antes.
        if not (conf.get("avisos_por_privado", True) and privado_dueno(
                env, est, texto, seco, objs, {int(k) for k in cart.get("posiciones", {})})):
            mencion = conf.get("mencion", "@everyone") if hay_avisos else ""
            mandar(webhook, texto, seco, mencion)
    if not seco:
        with open(ESTADO, "w", encoding="utf-8") as f:
            json.dump(est, f, indent=1)
    elif not msgs:
        print("Nada que avisar.")


SECRETOS = ("DISCORD_WEBHOOK", "DISCORD_BOT_TOKEN")


def poner_webhook(path):
    """Copia al .env las líneas DISCORD_WEBHOOK= / DISCORD_BOT_TOKEN= de FICHERO y borra FICHERO."""
    with open(path, encoding="utf-8-sig") as f:
        nuevos = {l.split("=", 1)[0].strip(): l.strip() for l in f
                  if "=" in l and l.split("=", 1)[0].strip() in SECRETOS}
    os.remove(path)
    if not nuevos:
        raise SystemExit("El fichero no tiene ningún secreto de Discord.")
    lineas = []
    if os.path.exists(ENV):
        with open(ENV, encoding="utf-8") as f:
            lineas = [l.rstrip("\n") for l in f if l.split("=", 1)[0].strip() not in nuevos]
    lineas.extend(nuevos.values())
    with open(ENV, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lineas) + "\n")
    os.chmod(ENV, 0o600)
    print("Guardado: " + ", ".join(sorted(nuevos)))


def main():
    ap = argparse.ArgumentParser(description="Avisos de la subasta a Discord")
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--prueba", action="store_true")
    ap.add_argument("--poner-webhook", metavar="FICHERO")
    a = ap.parse_args()
    if a.poner_webhook:
        return poner_webhook(a.poner_webhook)
    if a.prueba:
        w = leer_env().get("DISCORD_WEBHOOK")
        if not w:
            raise SystemExit("No hay DISCORD_WEBHOOK en el .env del VPS.")
        mandar(w, "✅ **AHScan** conectado. Aquí te llegarán los avisos de la subasta (Horda JcJ).")
        return print("Mensaje de prueba enviado.")
    revisar(a.seco)


if __name__ == "__main__":
    main()
