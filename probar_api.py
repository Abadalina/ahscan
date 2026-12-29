"""Prueba si la API de Blizzard da la casa de subastas de WoW Forever.

Uso (PowerShell, en esta carpeta):
    $env:BLIZZARD_CLIENT_ID = "tu_id"
    $env:BLIZZARD_CLIENT_SECRET = "tu_secreto"
    python probar_api.py
o pon esas dos líneas (BLIZZARD_CLIENT_ID=... / BLIZZARD_CLIENT_SECRET=...) en un archivo .env junto al script.

No imprime ni guarda el token ni el secreto. Escribe el resultado en probar_api_resultado.txt
y una muestra de lo que encuentre en la carpeta probar_api_muestras\\.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REGION = "eu"
API = f"https://{REGION}.api.blizzard.com"
TOKEN_URL = "https://oauth.battle.net/token"
LOCALE = "es_ES"

# Candidatos: el cliente de Forever se identifica internamente como "camelot".
NS_NAMES = ["forever", "camelot", "classic1x", "classic", ""]
NS = [f"dynamic-{n}-{REGION}" if n else f"dynamic-{REGION}" for n in NS_NAMES] + \
     [f"static-{n}-{REGION}" if n else f"static-{REGION}" for n in NS_NAMES]
INDEX_PATHS = ["/data/wow/ruleset/index", "/data/wow/ruleset/", "/data/wow/realm/index",
               "/data/wow/connected-realm/index"]

out_lines = []
SAMPLES = os.path.join(HERE, "probar_api_muestras")


def log(s=""):
    print(s)
    out_lines.append(s)


def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def get_token(cid, secret):
    req = urllib.request.Request(TOKEN_URL, data=b"grant_type=client_credentials", method="POST")
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode())
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["access_token"]


def call(token, path, ns):
    url = API + path + "?" + urllib.parse.urlencode({"namespace": ns, "locale": LOCALE})
    req = urllib.request.Request(url)
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            body = r.read()
            return r.status, r.headers.get("Last-Modified"), json.loads(body or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None, None
    except Exception as e:  # noqa: BLE001
        return f"error {e.__class__.__name__}", None, None


def ids_in(obj):
    """Busca listas de objetos con 'id' (rulesets, realms, casas...)."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, list) and v and isinstance(v[0], dict) and "id" in v[0]:
                found.append((k, v))
            elif isinstance(v, (dict, list)):
                found.extend(ids_in(v))
    return found


def name_of(x):
    n = x.get("name")
    if isinstance(n, dict):
        n = n.get(LOCALE) or n.get("en_GB") or next(iter(n.values()), "")
    return n or x.get("slug") or ""


def save(name, data):
    os.makedirs(SAMPLES, exist_ok=True)
    with open(os.path.join(SAMPLES, name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def main():
    load_env()
    cid, secret = os.environ.get("BLIZZARD_CLIENT_ID"), os.environ.get("BLIZZARD_CLIENT_SECRET")
    if not cid or not secret or cid.startswith("PON_AQUI") or secret.startswith("PON_AQUI"):
        log("Faltan BLIZZARD_CLIENT_ID y BLIZZARD_CLIENT_SECRET: abre el archivo .env de esta carpeta "
            "y pon tus datos después del =.")
        return 1
    try:
        token = get_token(cid, secret)
    except Exception as e:  # noqa: BLE001
        log(f"No pude obtener el token ({e}). ¿Credenciales correctas?")
        return 1
    log("Token OK.\n")

    log("== 1. Índices por namespace ==")
    rulesets = {}  # (ns, id) -> nombre
    for ns in NS:
        for path in INDEX_PATHS:
            st, lm, data = call(token, path, ns)
            if st != 200:
                log(f"  {st}  {ns:24s} {path}")
                continue
            lists = ids_in(data)
            desc = ", ".join(f"{k}: {len(v)}" for k, v in lists) or "sin listas"
            log(f"  200  {ns:24s} {path}   ({desc})")
            save(f"{ns}{path.replace('/', '_')}.json", data)
            if "ruleset" in path:
                for _, items in lists:
                    for x in items:
                        rulesets[(ns, x["id"])] = name_of(x)
            elif "realm/index" in path:
                for _, items in lists:
                    for x in items[:40]:
                        n = name_of(x)
                        if any(w in n.lower() for w in ("forever", "camwow", "realm 4", "pvp", "normal", "hardcore", "rp")):
                            log(f"         reino: id {x['id']}  {n}")

    log("\n== 2. Subastas por ruleset ==")
    if not rulesets:
        log("  No encontré ningún índice de rulesets. Probando ids 1-12 a ciegas en los namespaces dynamic…")
        for ns in [n for n in NS if n.startswith("dynamic")]:
            for rid in range(1, 13):
                rulesets[(ns, rid)] = "?"
    ok = False
    for (ns, rid), rname in rulesets.items():
        if not ns.startswith("dynamic"):
            ns = ns.replace("static", "dynamic", 1)
        for path in (f"/data/wow/ruleset/{rid}/auctions/", f"/data/wow/ruleset/{rid}/auctions/index"):
            st, lm, data = call(token, path, ns)
            if st != 200:
                if rname != "?":
                    log(f"  {st}  {ns} {path}")
                continue
            lists = ids_in(data)
            log(f"  200  {ns} {path}  ruleset «{rname}»  Last-Modified: {lm}")
            save(f"ruleset_{rid}_{ns}_index.json", data)
            houses = [h for k, v in lists for h in v]
            for h in houses:
                hp = f"/data/wow/ruleset/{rid}/auctions/{h['id']}"
                st2, lm2, d2 = call(token, hp, ns)
                if st2 == 200 and isinstance(d2, dict):
                    auc = d2.get("auctions") or []
                    log(f"     casa {h['id']} «{name_of(h)}»: {len(auc)} subastas  Last-Modified: {lm2}")
                    if auc:
                        ok = True
                        save(f"ruleset_{rid}_casa_{h['id']}_muestra.json", {"total": len(auc), "primeras": auc[:5]})
                else:
                    log(f"     casa {h['id']} «{name_of(h)}»: {st2}")
            if isinstance(data, dict) and data.get("auctions"):
                ok = True
                log(f"     (el propio índice trae {len(data['auctions'])} subastas)")
                save(f"ruleset_{rid}_muestra.json", {"total": len(data["auctions"]), "primeras": data["auctions"][:5]})
            break

    log("\n== Resultado ==")
    log("La API SÍ da subastas de Forever: el plan del VPS es viable." if ok else
        "No he conseguido subastas de Forever por la API: toca el plan B (addon + subir al VPS).")
    with open(os.path.join(HERE, "probar_api_resultado.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines) + "\n")
    print(f"\nGuardado en {os.path.join(HERE, 'probar_api_resultado.txt')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
