"""Sincronización entre el PC y el recolector del VPS.

- subir_addon(): sube al VPS los escaneos del addon (historico.csv) que aún no se han subido.
- bajar_api():   baja los snapshots nuevos de la API de tu casa y los añade a api_<casa>.csv (caché local).

Configuración en el .env de esta carpeta:
    AHSCAN_VPS=TU_USUARIO@TU_VPS
    AHSCAN_VPS_KEY=C:\\Users\\TU_USUARIO\\.ssh\\ahscan_vps
    AHSCAN_CASA=113
    AHSCAN_CACHE_DIAS=14
"""
import csv
import gzip
import json
import os
import subprocess
import tempfile
import threading
import time

import cache_datos

HERE = os.path.dirname(os.path.abspath(__file__))


def _env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_env()
VPS = os.environ.get("AHSCAN_VPS", "")
KEY = os.environ.get("AHSCAN_VPS_KEY", os.path.join(os.path.expanduser("~"), ".ssh", "ahscan_vps"))
CASA = int(os.environ.get("AHSCAN_CASA", "113"))
CACHE_DIAS = int(os.environ.get("AHSCAN_CACHE_DIAS", "14"))
REMOTE = "ahscan-recolector"
CSV_PATH = os.path.join(HERE, "historico.csv")
API_CACHE = os.path.join(HERE, f"api_{CASA}.csv")
API_LAST = os.path.join(HERE, f"api_{CASA}.ultimo")
VENTAS = os.path.join(HERE, f"ventas_{CASA}.json")
SUBIDOS = os.path.join(HERE, "vps_subidos.txt")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # que pythonw no abra ventanas negras
SSH_OPTS = ["-i", KEY, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10"]


class VpsError(Exception):
    pass


def configurado():
    return bool(VPS) and os.path.exists(KEY)


def _run(args, timeout=180):
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=NO_WINDOW)
    except FileNotFoundError:
        raise VpsError("No encuentro ssh/scp en este PC.")
    except subprocess.TimeoutExpired:
        raise VpsError("El VPS no responde (tiempo agotado).")
    if p.returncode != 0:
        msg = (p.stderr or p.stdout).strip().splitlines()
        raise VpsError(msg[-1] if msg else f"error {p.returncode}")
    return p.stdout


def ssh(cmd, timeout=180):
    return _run(["ssh"] + SSH_OPTS + [VPS, cmd], timeout)


def scp_up(local, remote):
    _run(["scp", "-C", "-q"] + SSH_OPTS + [local, f"{VPS}:{remote}"])


def scp_down(remote, local):
    _run(["scp", "-C", "-q"] + SSH_OPTS + [f"{VPS}:{remote}", local])


# --------------------------------------------------------------------------

def subir_addon():
    """Devuelve el nº de escaneos subidos."""
    if not os.path.exists(CSV_PATH):
        return 0
    done = set()
    if os.path.exists(SUBIDOS):
        with open(SUBIDOS, encoding="utf-8") as f:
            done = {line.strip() for line in f if line.strip()}
    try:      # sin escaneos nuevos (lo normal) no hace falta leer el CSV entero
        with cache_datos.Cache(CSV_PATH) as c:
            if done.issuperset(c.claves()):
                return 0
    except Exception:  # noqa: BLE001
        pass
    with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        cols = r.fieldnames
        rows = [row for row in r if "|".join((row["fecha"], row["hora"], row["reino"], row["faccion"])) not in done]
    if not rows:
        return 0
    keys = sorted({"|".join((x["fecha"], x["hora"], x["reino"], x["faccion"])) for x in rows})
    fd, tmp = tempfile.mkstemp(suffix=".csv", prefix="ahscan_subida_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        remote = f"{REMOTE}/addon_subida_{int(time.time())}.csv"
        scp_up(tmp, remote)
        ssh(f"python3 {REMOTE}/recolector.py --importar-addon {remote} --borrar")
    finally:
        os.remove(tmp)
    with open(SUBIDOS, "a", encoding="utf-8") as f:
        f.write("\n".join(keys) + "\n")
    return len(keys)


def bajar_api():
    """Devuelve el nº de snapshots nuevos bajados."""
    last = 0
    if os.path.exists(API_LAST):
        with open(API_LAST, encoding="utf-8") as f:
            last = int(f.read().strip() or 0)
    remote = f"{REMOTE}/datos/salida/app_{CASA}.csv.gz"
    ssh(f"python3 {REMOTE}/recolector.py --exportar-app {CASA} --desde {last} --salida {remote}")
    fd, tmp = tempfile.mkstemp(suffix=".csv.gz", prefix="ahscan_api_")
    os.close(fd)
    try:
        scp_down(remote, tmp)
        with gzip.open(tmp, "rt", encoding="utf-8", newline="") as f:
            r = csv.reader(f)
            header = next(r, None)
            rows = list(r)
    finally:
        os.remove(tmp)
    if not rows:
        return 0
    new_ts = {int(x[0]) for x in rows}
    exists = os.path.exists(API_CACHE)
    with open(API_CACHE, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if not exists:
            w.writerow(header)
        w.writerows(rows)
    with open(API_LAST, "w", encoding="utf-8") as f:
        f.write(str(max(new_ts)))
    _podar_cache()
    return len(new_ts)


def bajar_ventas():
    """Ventas estimadas de las últimas 24 h, sin subastas canceladas (página «Más vendido»)."""
    d = json.loads(ssh(f"python3 {REMOTE}/recolector.py --ventas {CASA}"))
    if d.get("items"):
        with open(VENTAS + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(VENTAS + ".tmp", VENTAS)


def _podar_cache():
    """Quita de la caché local los snapshots de hace más de CACHE_DIAS días (en el VPS siguen todos)."""
    if not os.path.exists(API_CACHE) or os.path.getsize(API_CACHE) < 50e6:
        return
    with open(API_CACHE, "rb") as f:
        f.readline()
        primero = int(f.readline().split(b",")[0] or 0)
    cutoff = int(time.time() - CACHE_DIAS * 86400)
    if primero < cutoff - 86400:      # una vez al día como mucho: reescribirlo cuesta
        try:
            cache_datos.podar_api(API_CACHE, cutoff)
        except PermissionError:       # otro programa lo está leyendo: ya se podará
            pass


TRADER = os.path.join(HERE, "trader")
CONFIG_SUBIDA = os.path.join(HERE, "vps_config.hash")
_CERROJO = threading.RLock()   # que la cartera y la exportación no suban a la vez


def _hash(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _nombres_en():
    """trader/nombres_en.csv con los nombres en inglés del addon (el VPS los tiene en español)."""
    if not os.path.exists(CSV_PATH):
        return
    with cache_datos.Cache(CSV_PATH) as c:
        nombres = {i: n for i, n in c.nombres.items() if n}
    os.makedirs(TRADER, exist_ok=True)
    out = os.path.join(TRADER, "nombres_en.csv")
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item_id", "nombre"])
        w.writerows(sorted(nombres.items()))
    os.replace(tmp, out)


def _subir_fichero(p, nombre):
    """Sube p con otro nombre y lo pone de golpe: el bot nunca lee un archivo a medias. Devuelve su huella."""
    h = _hash(p)
    scp_up(p, f"{REMOTE}/{nombre}.subiendo")
    ssh(f"mv -f {REMOTE}/{nombre}.subiendo {REMOTE}/{nombre}")
    return h


def subir_cartera():
    """Sube solo la cartera, si ha cambiado. True si la ha subido."""
    with _CERROJO:
        hechos = {}
        if os.path.exists(CONFIG_SUBIDA):
            with open(CONFIG_SUBIDA, encoding="utf-8") as f:
                hechos = json.load(f)
        p = os.path.join(TRADER, "cartera.json")
        if not os.path.exists(p) or hechos.get("cartera.json") == _hash(p):
            return False
        hechos["cartera.json"] = _subir_fichero(p, "cartera.json")
        with open(CONFIG_SUBIDA, "w", encoding="utf-8") as f:
            json.dump(hechos, f)
        return True


def traer_discord():
    """Pasa a trader/cartera.json las compras y ventas apuntadas con los botones de Discord. Devuelve cuántas."""
    import re
    import cartera_datos as cd
    with _CERROJO:
        movs = json.loads(ssh(f"python3 {REMOTE}/botones.py --pendientes") or "[]")
        if not movs:
            return 0
        c, n = cd.leer(), 0
        for m in movs:
            if m["id"] in (c.get("discord_ids") or []):      # ya apuntado: solo faltaba quitarlo del VPS
                continue
            try:
                if m["tipo"] == "venta":
                    cd.vender(c, m["item"], m["cant"], m["precio"], origen="discord")
                else:      # si el oro apuntado no llega, la compra se apunta sin descontarlo
                    falta = c.get("oro") is not None and c["oro"] + 1e-6 < m["cant"] * m["precio"]
                    cd.comprar(c, m["item"], m["nombre"], m["cant"], m["precio"], descontar=not falta, origen="discord")
                c["historial"][-1]["fecha"] = m["fecha"]
                n += 1
            except cd.CarteraError as ex:                    # p. ej. ya la habías apuntado en la app
                cd.anotar(c, "discord", f"No apuntada la {m['tipo']} de {m['cant']} {m['nombre']}: {ex}")
            c["discord_ids"] = ((c.get("discord_ids") or []) + [m["id"]])[-200:]
        cd.guardar(c)
        subir_cartera()        # primero la cartera con ellas y luego fuera de la espera: nunca faltan en el VPS
        ids = ",".join(str(m["id"]) for m in movs if re.fullmatch(r"\d+", str(m["id"])))
        if ids:
            ssh(f"python3 {REMOTE}/botones.py --hechos {ids}")
        return n


def subir_config():
    with _CERROJO:
        return _subir_config()


def _subir_config():
    """Sube al VPS los ficheros de avisos (cartera, avisos, recetas) y el webhook de Discord si han cambiado.
    El webhook se pasa en un fichero temporal: nunca va en la línea de comandos ni se muestra."""
    hechos = {}
    if os.path.exists(CONFIG_SUBIDA):
        with open(CONFIG_SUBIDA, encoding="utf-8") as f:
            hechos = json.load(f)
    cambios = []
    _nombres_en()
    for nombre in ("cartera.json", "avisos.json", "recetas.csv", "nombres_en.csv"):
        p = os.path.join(TRADER, nombre)
        if os.path.exists(p) and hechos.get(nombre) != _hash(p):
            hechos[nombre] = _subir_fichero(p, nombre)
            cambios.append(nombre)
    import hashlib
    for clave, etiqueta in (("DISCORD_WEBHOOK", "webhook"), ("DISCORD_BOT_TOKEN", "token del bot")):
        valor = os.environ.get(clave, "").strip()
        if not valor:
            continue
        h = hashlib.sha256(valor.encode()).hexdigest()
        if hechos.get(clave) == h:
            continue
        fd, tmp = tempfile.mkstemp(suffix=".txt", prefix="ahscan_s_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(f"{clave}={valor}\n")
            remote = f"{REMOTE}/secreto_{int(time.time())}.tmp"
            scp_up(tmp, remote)
            ssh(f"python3 {REMOTE}/avisos.py --poner-webhook {remote}")
        finally:
            os.remove(tmp)
        hechos[clave] = h
        cambios.append(etiqueta)
    if cambios:
        with open(CONFIG_SUBIDA, "w", encoding="utf-8") as f:
            json.dump(hechos, f)
    return cambios


def sincronizar():
    """Sube el addon y baja la API. Devuelve un texto corto para la barra de estado."""
    if not configurado():
        return "VPS no configurado (falta AHSCAN_VPS o la clave SSH)"
    partes = []
    try:
        n = traer_discord()
        if n:
            partes.append(f"{n} movimiento{'s' if n > 1 else ''} de Discord en tu cartera")
    except Exception as e:  # noqa: BLE001 - siguen esperando en el VPS
        partes.append(f"no pude traer lo apuntado en Discord: {e}")
    try:
        c = subir_config()
        secretos = [x for x in c if x in ("webhook", "token del bot")]
        if secretos:
            partes.append(" y ".join(secretos) + " guardado en el VPS")
    except VpsError as e:
        partes.append(f"no pude subir los avisos: {e}")
    try:
        n = subir_addon()
        if n:
            partes.append(f"{n} escaneos del addon subidos")
    except VpsError as e:
        partes.append(f"no pude subir el addon: {e}")
    try:
        n = bajar_api()
        partes.append(f"{n} snapshots nuevos de la API" if n else "API al día")
    except VpsError as e:
        partes.append(f"no pude bajar la API: {e}")
    try:
        bajar_ventas()
    except (VpsError, ValueError) as e:
        partes.append(f"no pude bajar las ventas: {e}")
    return "VPS: " + ", ".join(partes)


if __name__ == "__main__":
    print(sincronizar())
