#!/usr/bin/env python3
"""Recolector de la casa de subastas de WoW Forever (API de Blizzard).

Descarga cada casa de subastas (objetos + materiales) solo cuando Blizzard publica
datos nuevos (~1 vez por hora) y guarda:
  - datos/ah.sqlite  -> snapshots, item_stats (para siempre), items (nombres), houses
  - datos/raw/...    -> cada snapshot en bruto (csv.gz), se borran a los AH_RAW_DAYS días

Uso:
  python3 recolector.py            una pasada (para cron / systemd timer cada 10 min)
  python3 recolector.py --loop     se queda corriendo y repite cada AH_INTERVAL segundos
  python3 recolector.py --estado   resumen de lo guardado

Solo usa la librería estándar de Python (3.8+). Configuración en .env (ver .env.example).
"""
import argparse
import base64
import csv
import gzip
import io
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

HERE = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------
# Configuración
# --------------------------------------------------------------------------

def load_env():
    for p in (os.path.join(HERE, ".env"), os.path.join(os.path.dirname(HERE), ".env")):
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
REGION = os.environ.get("AH_REGION", "eu")
NS_DYN = f"dynamic-forever-{REGION}"
NS_STATIC_CANDIDATES = [f"static-forever-{REGION}", f"static-classic1x-{REGION}", f"static-{REGION}"]
LOCALE = os.environ.get("AH_LOCALE", "es_ES")
DATA_DIR = os.path.abspath(os.environ.get("AH_DATA_DIR") or os.path.join(HERE, "datos"))
RAW_DAYS = int(os.environ.get("AH_RAW_DAYS", "30"))
INTERVAL = int(os.environ.get("AH_INTERVAL", "600"))
ITEMS_PER_RUN = int(os.environ.get("AH_ITEMS_PER_RUN", "300"))
ONLY_HOUSES = {int(x) for x in os.environ.get("AH_HOUSES", "").replace(" ", "").split(",") if x}
API = f"https://{REGION}.api.blizzard.com"
TOKEN_URL = "https://oauth.battle.net/token"
DB_PATH = os.path.join(DATA_DIR, "ah.sqlite")
RAW_DIR = os.path.join(DATA_DIR, "raw")

# Lo que se sabe de cada casa. 113 = Horda JcJ confirmado comparando con el addon.
# El resto se puede corregir luego con: UPDATE houses SET ruleset='...' WHERE id=...
KNOWN_RULESET = {113: "JcJ"}

# Si a una subasta le quedaba poco (SHORT) y desaparece, lo más probable es que caducara.
EXPIRY_LIKELY = {"SHORT"}
VENTAS_CASAS = {113}   # casas en las que se estiman las ventas de materiales y consumibles


def log(msg):
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------

class Api:
    def __init__(self):
        self.cid = os.environ.get("BLIZZARD_CLIENT_ID", "")
        self.secret = os.environ.get("BLIZZARD_CLIENT_SECRET", "")
        if not self.cid or not self.secret or self.cid.startswith("PON_AQUI"):
            raise SystemExit("Faltan BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET en .env")
        self.token, self.token_exp = None, 0

    def _token(self):
        if self.token and time.time() < self.token_exp - 300:
            return self.token
        req = urllib.request.Request(TOKEN_URL, data=b"grant_type=client_credentials", method="POST")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{self.cid}:{self.secret}".encode()).decode())
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.load(r)
        self.token, self.token_exp = d["access_token"], time.time() + int(d.get("expires_in", 3600))
        return self.token

    def get(self, path, ns, if_modified_since=None):
        """Devuelve (status, headers, body_bytes). 304 si no ha cambiado."""
        url = API + path + "?" + urllib.parse.urlencode({"namespace": ns, "locale": LOCALE})
        for attempt in range(4):
            req = urllib.request.Request(url)
            req.add_header("Authorization", f"Bearer {self._token()}")
            req.add_header("Accept-Encoding", "gzip")
            if if_modified_since:
                req.add_header("If-Modified-Since", if_modified_since)
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    body = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                    return r.status, r.headers, body
            except urllib.error.HTTPError as e:
                if e.code == 304:
                    return 304, e.headers, b""
                if e.code == 401 and attempt == 0:
                    self.token = None
                    continue
                if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                    wait = int(e.headers.get("Retry-After") or 0) or 5 * (attempt + 1)
                    time.sleep(wait)
                    continue
                return e.code, e.headers, b""
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                log(f"  error de red en {path}: {e}")
                return 0, {}, b""
        return 0, {}, b""


# --------------------------------------------------------------------------
# Base de datos
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS houses(
    id INTEGER PRIMARY KEY, name TEXT, faction TEXT, ruleset TEXT, first_seen INTEGER);
CREATE TABLE IF NOT EXISTS snapshots(
    id INTEGER PRIMARY KEY, house_id INTEGER NOT NULL, kind TEXT NOT NULL, ts INTEGER NOT NULL,
    last_modified TEXT, fetched_at INTEGER, auctions INTEGER, items INTEGER, raw_file TEXT,
    prev_snapshot_id INTEGER, UNIQUE(house_id, kind, ts));
CREATE TABLE IF NOT EXISTS item_stats(
    snapshot_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
    min_price INTEGER, p10 INTEGER, median INTEGER,
    quantity INTEGER, listings INTEGER,
    gone_qty INTEGER, gone_listings INTEGER, expired_qty INTEGER, new_qty INTEGER,
    PRIMARY KEY(snapshot_id, item_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS item_stats_by_item ON item_stats(item_id, snapshot_id);
CREATE TABLE IF NOT EXISTS items(
    item_id INTEGER PRIMARY KEY, name TEXT, quality TEXT, class TEXT, subclass TEXT, fetched_at INTEGER);
CREATE TABLE IF NOT EXISTS ventas(
    snapshot_id INTEGER NOT NULL, item_id INTEGER NOT NULL, sold_qty INTEGER NOT NULL,
    PRIMARY KEY(snapshot_id, item_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""
# Precios en cobre por unidad. gone_* = desaparecidas desde el snapshot anterior de la misma casa
# (vendidas o canceladas; incluye compras parciales de materiales). expired_qty = desaparecidas
# a las que les quedaba SHORT (probablemente caducadas). new_qty = unidades puestas a la venta nuevas.
# ventas.sold_qty = de las desaparecidas, las que pudieron venderse (ver ventas_de). Solo materiales y
# consumibles de las casas VENTAS_CASAS; una foto calculada lleva siempre la fila item_id=0.


def open_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=60)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


def meta_get(db, key):
    r = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else None


def meta_set(db, key, value):
    db.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, value))


def faction_of(name):
    n = (name or "").lower()
    if "alianza" in n or "alliance" in n:
        return "Alianza"
    if "horda" in n or "horde" in n:
        return "Horda"
    return "Neutral"


# --------------------------------------------------------------------------
# Procesado de un snapshot
# --------------------------------------------------------------------------

def normalize(auctions, kind):
    """-> lista de (auction_id, item_id, quantity, buyout_total, unit_price, time_left)."""
    out = []
    for a in auctions:
        qty = int(a.get("quantity") or 1)
        if kind == "commodities":
            unit = a.get("unit_price")
            buyout = unit * qty if unit else None
        else:
            buyout = a.get("buyout")
            unit = (buyout // qty) if buyout else None
        out.append((a["id"], a["item"]["id"], qty, buyout, unit, a.get("time_left") or ""))
    return out


def weighted_pct(prices, p):
    """prices: lista ordenada de (precio, cantidad). Percentil p (0-1) ponderado por unidades."""
    total = sum(q for _, q in prices)
    if not total:
        return None
    target = total * p
    acc = 0
    for price, q in prices:
        acc += q
        if acc >= target:
            return price
    return prices[-1][0]


def compute_stats(rows, prev):
    """rows: normalizados del snapshot actual. prev: {auction_id: (item_id, qty, time_left, precio_unidad)} o None."""
    by_item = {}
    for aid, item, qty, _, unit, _ in rows:
        s = by_item.setdefault(item, {"prices": [], "qty": 0, "listings": 0,
                                      "gone": 0, "gone_l": 0, "exp": 0, "new": 0})
        s["qty"] += qty
        s["listings"] += 1
        if unit:
            s["prices"].append((unit, qty))
    if prev is not None:
        cur = {aid: (item, qty) for aid, item, qty, *_ in rows}
        for aid, (item, pqty, tl, _) in prev.items():
            s = by_item.setdefault(item, {"prices": [], "qty": 0, "listings": 0,
                                          "gone": 0, "gone_l": 0, "exp": 0, "new": 0})
            now = cur.get(aid)
            if now is None:
                if tl in EXPIRY_LIKELY:
                    s["exp"] += pqty
                else:
                    s["gone"] += pqty
                    s["gone_l"] += 1
            elif now[1] < pqty:  # compra parcial (materiales)
                s["gone"] += pqty - now[1]
        for aid, (item, qty) in cur.items():
            if aid not in prev:
                by_item[item]["new"] += qty
    out = []
    for item, s in by_item.items():
        pr = sorted(s["prices"])
        out.append((item, pr[0][0] if pr else None, weighted_pct(pr, 0.10), weighted_pct(pr, 0.50),
                    s["qty"], s["listings"],
                    s["gone"] if prev is not None else None, s["gone_l"] if prev is not None else None,
                    s["exp"] if prev is not None else None, s["new"] if prev is not None else None))
    return out


def ventas_de(rows, prev):
    """{item_id: unidades que pudieron venderse} entre dos fotos de materiales.
    En los materiales el juego vende siempre primero lo más barato: si una subasta desaparece y seguía a la
    venta otra más barata, no la compró nadie (cancelada). Sigue contando como venta quien cancela la más
    barata para ponerla otra vez, así que es un máximo, no una cifra exacta."""
    cur = {r[0]: r[2] for r in rows}
    queda = {}     # precio más barato de las que siguen a la venta
    for aid, (item, _, _, unit) in prev.items():
        if unit and aid in cur and unit < queda.get(item, unit + 1):
            queda[item] = unit
    out = {}
    for aid, (item, pqty, tl, unit) in prev.items():
        now = cur.get(aid)
        if now is None:
            n = pqty if unit and tl not in EXPIRY_LIKELY and unit <= queda.get(item, unit) else 0
        else:
            n = pqty - now        # compra parcial: venta segura
        if n > 0:
            out[item] = out.get(item, 0) + n
    return out


def guardar_ventas(db, sid, ventas):
    db.execute("INSERT OR REPLACE INTO ventas VALUES(?,0,0)", (sid,))
    db.executemany("INSERT OR REPLACE INTO ventas VALUES(?,?,?)", [(sid, i, n) for i, n in ventas.items()])


def _ventas_foto(x):
    sid, path, prev_path = x
    prev = read_raw(prev_path)
    rows = [(aid, item, qty) for aid, (item, qty, _, _) in read_raw(path).items()]
    return sid, ventas_de(rows, prev)


def recalcular_ventas(dias):
    """Calcula las ventas de las fotos ya guardadas que no las tienen (a partir de los datos en bruto)."""
    from multiprocessing import Pool
    db = open_db()
    casas = ",".join(str(int(x)) for x in VENTAS_CASAS)
    tareas = [r for r in db.execute(
        "SELECT s.id, s.raw_file, p.raw_file FROM snapshots s JOIN snapshots p ON p.id=s.prev_snapshot_id "
        f"WHERE s.kind='commodities' AND s.house_id IN ({casas}) AND s.ts>? AND s.raw_file IS NOT NULL "
        "AND p.raw_file IS NOT NULL AND NOT EXISTS(SELECT 1 FROM ventas v WHERE v.snapshot_id=s.id AND v.item_id=0)",
        (int(time.time() - dias * 86400),)) if os.path.exists(r[1]) and os.path.exists(r[2])]
    with Pool(3) as pool:
        for sid, v in pool.imap_unordered(_ventas_foto, tareas):
            with db:
                guardar_ventas(db, sid, v)
    db.close()
    print(f"ventas calculadas: {len(tareas)} fotos")


def raw_path(house, kind, ts):
    d = datetime.fromtimestamp(ts, timezone.utc)
    return os.path.join(RAW_DIR, str(house), kind, f"{d:%Y-%m-%d}", f"{d:%Y%m%dT%H%M%SZ}.csv.gz")


def write_raw(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["auction_id", "item_id", "quantity", "buyout", "unit_price", "time_left"])
        w.writerows(rows)
    os.replace(tmp, path)


def read_raw(path):
    out = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        next(r, None)
        for aid, item, qty, _, unit, tl in r:
            out[int(aid)] = (int(item), int(qty), tl, int(unit) if unit else 0)
    return out


def process(db, api, house, kind, path):
    last = db.execute("SELECT last_modified, ts FROM snapshots WHERE house_id=? AND kind=? ORDER BY ts DESC LIMIT 1",
                      (house, kind)).fetchone()
    st, hdr, body = api.get(path, NS_DYN, if_modified_since=last[0] if last else None)
    if st == 304:
        return "sin cambios"
    if st != 200:
        return f"error HTTP {st}"
    lm = hdr.get("Last-Modified")
    ts = int(parsedate_to_datetime(lm).timestamp()) if lm else int(time.time())
    if last and ts <= last[1]:
        return "sin cambios"
    data = json.loads(body or b"{}")
    del body
    rows = normalize(data.get("auctions") or [], kind)
    del data

    prev_snap = db.execute("SELECT id, raw_file FROM snapshots WHERE house_id=? AND kind=? AND ts<? "
                           "ORDER BY ts DESC LIMIT 1", (house, kind, ts)).fetchone()
    prev = None
    if prev_snap and prev_snap[1] and os.path.exists(prev_snap[1]):
        prev = read_raw(prev_snap[1])

    stats = compute_stats(rows, prev)
    rp = raw_path(house, kind, ts) if rows else None
    if rp:
        write_raw(rp, rows)
    with db:
        cur = db.execute("INSERT OR IGNORE INTO snapshots(house_id, kind, ts, last_modified, fetched_at, auctions, "
                         "items, raw_file, prev_snapshot_id) VALUES(?,?,?,?,?,?,?,?,?)",
                         (house, kind, ts, lm, int(time.time()), len(rows), len(stats), rp,
                          prev_snap[0] if (prev_snap and prev is not None) else None))
        if not cur.rowcount:
            return "ya estaba"
        sid = cur.lastrowid
        db.executemany("INSERT INTO item_stats VALUES(?,?,?,?,?,?,?,?,?,?,?)", [(sid,) + s for s in stats])
        if prev is not None and kind == "commodities" and house in VENTAS_CASAS:
            guardar_ventas(db, sid, ventas_de(rows, prev))
    extra = "" if prev is not None else " (primer snapshot: sin ventas estimadas)"
    return f"{len(rows)} subastas, {len(stats)} ítems{extra}"


# --------------------------------------------------------------------------
# Items (nombres) y limpieza
# --------------------------------------------------------------------------

def fetch_item_names(db, api, limit):
    missing = [r[0] for r in db.execute(
        "SELECT DISTINCT s.item_id FROM item_stats s LEFT JOIN items i ON i.item_id=s.item_id "
        "WHERE i.item_id IS NULL LIMIT ?", (limit,))]
    if not missing:
        return 0
    ns = meta_get(db, "static_ns")
    candidates = [ns] if ns else NS_STATIC_CANDIDATES
    done = 0
    for iid in missing:
        got = None
        for c in candidates:
            st, _, body = api.get(f"/data/wow/item/{iid}", c)
            if st == 200:
                got = json.loads(body)
                if not ns:
                    ns = c
                    meta_set(db, "static_ns", c)
                    candidates = [c]
                break
        if got is None:
            if not ns:  # ningún namespace funciona: no seguir martilleando
                log("  nombres de ítems: la API de ítems no responde en ningún namespace estático")
                return done
            db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?,?,?,?)", (iid, None, None, None, None, int(time.time())))
            continue

        def nm(x):
            if isinstance(x, dict):
                n = x.get("name")
                return n.get(LOCALE) if isinstance(n, dict) else n
            return x
        db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?,?,?,?)",
                   (iid, nm(got), nm(got.get("quality")), nm(got.get("item_class")), nm(got.get("item_subclass")),
                    int(time.time())))
        done += 1
    db.commit()
    return done


def prune_raw(db):
    cutoff = time.time() - RAW_DAYS * 86400
    n = 0
    for sid, path in db.execute("SELECT id, raw_file FROM snapshots WHERE raw_file IS NOT NULL AND ts<?",
                                (int(cutoff),)).fetchall():
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        db.execute("UPDATE snapshots SET raw_file=NULL WHERE id=?", (sid,))
        n += 1
    db.commit()
    # carpetas de días vacías
    for root, dirs, files in os.walk(RAW_DIR, topdown=False):
        if root != RAW_DIR and not dirs and not files:
            try:
                os.rmdir(root)
            except OSError:
                pass
    return n


# --------------------------------------------------------------------------
# Ciclo
# --------------------------------------------------------------------------

class Lock:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        if os.path.exists(self.path) and time.time() - os.path.getmtime(self.path) > 3600:
            os.remove(self.path)  # bloqueo viejo de una pasada que murió
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise SystemExit("Ya hay otra pasada en marcha.")
        os.write(self.fd, str(os.getpid()).encode())
        return self

    def __exit__(self, *a):
        os.close(self.fd)
        os.remove(self.path)


def run_once(api):
    db = open_db()
    st, _, body = api.get("/data/wow/ruleset/index", NS_DYN)
    if st != 200:
        log(f"No pude leer los rulesets (HTTP {st}).")
        return
    rulesets = [r["id"] for r in json.loads(body).get("rulesets", [])]
    rid = 1 if 1 in rulesets else rulesets[0]
    st, _, body = api.get(f"/data/wow/ruleset/{rid}/auctions/", NS_DYN)
    if st != 200:
        log(f"No pude leer las casas de subastas (HTTP {st}).")
        return
    houses = [(h["id"], h.get("name")) for h in json.loads(body).get("auctions", [])]
    with db:
        for hid, name in houses:
            db.execute("INSERT INTO houses(id, name, faction, ruleset, first_seen) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET name=excluded.name",
                       (hid, name, faction_of(name), KNOWN_RULESET.get(hid), int(time.time())))
    for hid, name in houses:
        if ONLY_HOUSES and hid not in ONLY_HOUSES:
            continue
        for kind, path in (("items", f"/data/wow/ruleset/{rid}/auctions/{hid}"),
                           ("commodities", f"/data/wow/ruleset/{rid}/auctions/{hid}/commodities")):
            try:
                res = process(db, api, hid, kind, path)
            except Exception as e:  # noqa: BLE001 - una casa rota no debe parar las demás
                res = f"ERROR {e.__class__.__name__}: {e}"
            if res != "sin cambios":
                log(f"casa {hid} ({faction_of(name)}) {kind}: {res}")
    n = fetch_item_names(db, api, ITEMS_PER_RUN)
    if n:
        log(f"nombres de ítems nuevos: {n}")
    p = prune_raw(db)
    if p:
        log(f"snapshots en bruto borrados (más de {RAW_DAYS} días): {p}")
    db.close()


def estado():
    db = open_db()
    print(f"Base de datos: {DB_PATH}  ({os.path.getsize(DB_PATH) / 1e6:.1f} MB)")
    raw = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(RAW_DIR) for f in fs) if os.path.exists(RAW_DIR) else 0
    print(f"Snapshots en bruto: {RAW_DIR}  ({raw / 1e6:.1f} MB)")
    print(f"Nombres de ítems guardados: {db.execute('SELECT COUNT(*) FROM items WHERE name IS NOT NULL').fetchone()[0]}"
          f"  (namespace: {meta_get(db, 'static_ns') or '-'})\n")
    print(f"{'casa':>5} {'facción':8} {'ruleset':8} {'tipo':12} {'snaps':>6} {'último (UTC)':20} {'subastas':>9}")
    for hid, fac, rs, kind, n, ts, auc in db.execute(
            "SELECT h.id, h.faction, IFNULL(h.ruleset,'?'), s.kind, COUNT(*), MAX(s.ts), "
            "(SELECT auctions FROM snapshots x WHERE x.house_id=h.id AND x.kind=s.kind ORDER BY ts DESC LIMIT 1) "
            "FROM houses h JOIN snapshots s ON s.house_id=h.id GROUP BY h.id, s.kind ORDER BY h.id, s.kind"):
        print(f"{hid:>5} {fac:8} {rs:8} {kind:12} {n:>6} {datetime.fromtimestamp(ts, timezone.utc):%Y-%m-%d %H:%M}"
              f"     {auc:>9}")
    db.close()


# --------------------------------------------------------------------------
# Integración con el addon AHScan y la app del PC
# --------------------------------------------------------------------------

def house_for(reino, faccion):
    """Casa de la API que corresponde a un escaneo del addon (por ahora solo la confirmada)."""
    if faccion == "Horde" and "pvp" in (reino or "").lower():
        return 113
    return None


def importar_addon(path):
    """Importa un CSV de escaneos del addon (mismas columnas que historico.csv) como snapshots kind='addon'.
    La fecha/hora del addon es hora local del PC (España); el VPS está en la misma zona horaria."""
    db = open_db()
    groups = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            groups.setdefault((r["fecha"], r["hora"], r["reino"], r["faccion"]), []).append(r)
    nuevos = ya = sin_casa = 0
    for (fecha, hora, reino, faccion), rows in sorted(groups.items()):
        house = house_for(reino, faccion)
        if house is None:
            sin_casa += 1
            continue
        ts = int(time.mktime(time.strptime(f"{fecha} {hora}", "%Y-%m-%d %H:%M:%S")))
        with db:
            cur = db.execute("INSERT OR IGNORE INTO snapshots(house_id, kind, ts, last_modified, fetched_at, auctions, "
                             "items, raw_file, prev_snapshot_id) VALUES(?, 'addon', ?, NULL, ?, ?, ?, NULL, NULL)",
                             (house, ts, int(time.time()), sum(int(r["subastas"] or 0) for r in rows), len(rows)))
            if not cur.rowcount:
                ya += 1
                continue
            sid = cur.lastrowid
            db.executemany(
                "INSERT OR IGNORE INTO item_stats(snapshot_id, item_id, min_price, p10, median, quantity, listings) "
                "VALUES(?,?,?,NULL,?,?,?)",
                [(sid, int(r["item_id"]), int(r["precio_min"]) if r["precio_min"] else None,
                  int(r["precio_mediana"]) if r["precio_mediana"] else None,
                  int(r["cantidad"] or 0), int(r["subastas"] or 0)) for r in rows])
            nuevos += 1
    db.close()
    print(f"addon importado: {nuevos} escaneos nuevos, {ya} ya estaban, {sin_casa} sin casa conocida")


def exportar_app(house, desde, salida):
    """Snapshots de la API de una casa (objetos + materiales juntos) con ts > desde, en csv.gz para la app."""
    db = open_db()
    snaps = db.execute("SELECT id, kind, ts FROM snapshots WHERE house_id=? AND kind IN ('items','commodities') "
                       "AND ts>? ORDER BY ts", (house, desde - 600)).fetchall()
    items = [(sid, ts) for sid, k, ts in snaps if k == "items" and ts > desde]
    comm = [(sid, ts) for sid, k, ts in snaps if k == "commodities"]
    pairs = []
    for sid, ts in items:  # objetos y materiales se publican con segundos de diferencia: se emparejan
        near = [c for c in comm if abs(c[1] - ts) <= 300]
        if near:
            pairs.append((ts, sid, min(near, key=lambda c: abs(c[1] - ts))[0]))
    os.makedirs(os.path.dirname(os.path.abspath(salida)), exist_ok=True)
    n = 0
    with gzip.open(salida, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts", "item_id", "nombre", "min", "median", "qty", "listings", "gone", "expired", "new"])
        for ts, s1, s2 in pairs:
            for r in db.execute(
                    "SELECT st.item_id, i.name, st.min_price, st.median, st.quantity, st.listings, st.gone_qty, "
                    "st.expired_qty, st.new_qty FROM item_stats st LEFT JOIN items i ON i.item_id=st.item_id "
                    "WHERE st.snapshot_id IN (?,?)", (s1, s2)):
                w.writerow((ts,) + tuple("" if v is None else v for v in r))
                n += 1
    db.close()
    print(f"exportado para la app: {len(pairs)} snapshots, {n} filas, último ts {pairs[-1][0] if pairs else desde}")


def ventas_json(house, horas=24):
    """Ventas estimadas (sin canceladas) de materiales y consumibles en las últimas `horas`. JSON por stdout."""
    db = open_db()
    fin = db.execute("SELECT MAX(s.ts) FROM snapshots s JOIN ventas v ON v.snapshot_id=s.id AND v.item_id=0 "
                     "WHERE s.house_id=? AND s.kind='commodities'", (house,)).fetchone()[0] or 0
    items = {i: n for i, n in db.execute(
        "SELECT v.item_id, SUM(v.sold_qty) FROM ventas v JOIN snapshots s ON s.id=v.snapshot_id WHERE s.house_id=? "
        "AND s.kind='commodities' AND s.ts>? AND v.item_id>0 GROUP BY v.item_id", (house, fin - horas * 3600 + 600))}
    db.close()
    print(json.dumps({"hasta": fin, "horas": horas, "items": items}))


def libro(house, item_ids):
    """Libro de órdenes (precio por unidad → unidades) de unos ítems en la última foto en bruto. JSON por stdout."""
    import glob
    want = {int(i) for i in item_ids}
    out = {"house": house, "fotos": {}, "items": {str(i): {} for i in want}}
    for kind in ("commodities", "items"):
        files = sorted(glob.glob(os.path.join(RAW_DIR, str(house), kind, "*", "*.csv.gz")))
        if not files:
            continue
        out["fotos"][kind] = os.path.basename(files[-1]).split(".")[0]
        with gzip.open(files[-1], "rt", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                iid = int(r["item_id"])
                if iid not in want:
                    continue
                q = int(r["quantity"] or 0)
                if r.get("unit_price"):
                    p = int(r["unit_price"])
                elif r.get("buyout") and q:
                    p = int(r["buyout"]) // q
                else:
                    continue
                lv = out["items"][str(iid)]
                lv[p] = lv.get(p, 0) + q
    for k, lv in out["items"].items():
        out["items"][k] = sorted(lv.items())
    print(json.dumps(out))


def main():
    ap = argparse.ArgumentParser(description="Recolector de subastas de WoW Forever")
    ap.add_argument("--libro", metavar="CASA", type=int, help="libro de órdenes de --ids en la última foto (JSON)")
    ap.add_argument("--ids", default="", help="con --libro: ids de ítem separados por comas")
    ap.add_argument("--loop", action="store_true", help=f"repetir cada AH_INTERVAL s (ahora {INTERVAL})")
    ap.add_argument("--estado", action="store_true", help="resumen de lo guardado")
    ap.add_argument("--importar-addon", metavar="CSV", help="importar escaneos del addon AHScan")
    ap.add_argument("--borrar", action="store_true", help="con --importar-addon: borrar el CSV al terminar")
    ap.add_argument("--exportar-app", metavar="CASA", type=int, help="exportar snapshots de la API para la app")
    ap.add_argument("--ventas", metavar="CASA", type=int, help="ventas estimadas de las últimas 24 h (JSON)")
    ap.add_argument("--recalcular-ventas", metavar="DIAS", type=int, help="estimar ventas de las fotos guardadas")
    ap.add_argument("--desde", type=int, default=0, help="con --exportar-app: solo snapshots con ts mayor")
    ap.add_argument("--salida", default=os.path.join(DATA_DIR, "salida", "app.csv.gz"))
    a = ap.parse_args()
    if a.estado:
        return estado()
    if a.ventas:
        return ventas_json(a.ventas)
    if a.recalcular_ventas:
        return recalcular_ventas(a.recalcular_ventas)
    if a.libro:
        return libro(a.libro, [x for x in a.ids.split(",") if x.strip()])
    if a.importar_addon:
        importar_addon(a.importar_addon)
        if a.borrar:
            os.remove(a.importar_addon)
        return
    if a.exportar_app:
        return exportar_app(a.exportar_app, a.desde, a.salida)
    api = Api()
    while True:
        try:
            with Lock(os.path.join(DATA_DIR, ".lock")):
                run_once(api)
        except SystemExit as e:
            log(str(e))
            if not a.loop:
                raise
        except Exception as e:  # noqa: BLE001
            log(f"ERROR en la pasada: {e.__class__.__name__}: {e}")
            if not a.loop:
                raise
        if not a.loop:
            break
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
