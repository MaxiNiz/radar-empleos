"""Radar de empleos: busca ofertas en Get on Board y Remotive y avisa por Telegram.

Variables de entorno (secretos de GitHub Actions):
  TELEGRAM_TOKEN    token del bot (de @BotFather)
  TELEGRAM_CHAT_ID  tu chat id
Opcional:
  DRY_RUN=1         imprime en consola en vez de mandar a Telegram
"""
import html
import json
import os
import re
import time
from pathlib import Path

import requests

SEEN_FILE = Path(__file__).parent / "seen.json"
MAX_POR_CORRIDA = 25          # tope de avisos por ejecución
DIAS_MAXIMOS = 10             # ignorar ofertas más viejas que esto
HEADERS = {"User-Agent": "radar-empleos/1.0 (uso personal)"}

# Perfiles de búsqueda: consultas + palabras que tienen que aparecer en el título
PERFILES = {
    "🐍 Backend": {
        "consultas": ["python", "fastapi", "backend", "django"],
        "titulo_incluye": ["python", "backend", "back-end", "back end", "fastapi", "django", "developer", "desarrollador", "programador"],
    },
    "🛡️ SOC / Ciberseguridad": {
        "consultas": ["soc", "ciberseguridad", "cybersecurity", "security analyst", "seguridad informatica"],
        "titulo_incluye": ["soc", "security", "seguridad", "ciberseguridad", "cyber", "siem", "blue team", "incident"],
    },
}

# Si el título tiene alguna de estas, se descarta
TITULO_EXCLUYE = ["senior", " sr", "sr.", "ssr", "semi senior", "semisenior", "lead", "líder", "lider", "principal",
                  "staff", "manager", "head", "director", "architect", "arquitecto", "gerente", "jefe"]

# Remotive: ubicaciones aceptables (si la oferta exige otra región, se descarta)
UBICACIONES_OK = ["worldwide", "anywhere", "latam", "latin america", "south america", "americas", "argentina"]


def norm(t: str) -> str:
    return f" {(t or '').lower()} "


def titulo_ok(titulo: str, incluye: list[str]) -> bool:
    t = norm(titulo)
    if any(x in t for x in TITULO_EXCLUYE):
        return False
    return any(x in t for x in incluye)


def cargar_vistos() -> dict:
    if SEEN_FILE.exists():
        return json.loads(SEEN_FILE.read_text())
    return {}


def guardar_vistos(vistos: dict) -> None:
    # borrar registros de más de 60 días para que el archivo no crezca sin fin
    limite = time.time() - 60 * 86400
    vistos = {k: v for k, v in vistos.items() if v > limite}
    SEEN_FILE.write_text(json.dumps(vistos, indent=0, sort_keys=True))


# ---------------- Fuentes ----------------

def get_on_board(consulta: str) -> list[dict]:
    url = "https://www.getonbrd.com/api/v0/search/jobs"
    r = requests.get(url, params={"query": consulta, "per_page": 50, "expand": '["company"]'},
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    ofertas = []
    for job in r.json().get("data", []):
        a = job.get("attributes", {})
        # empresa: viene expandida o, si no, la sacamos del slug
        empresa = ""
        comp = a.get("company", {}).get("data", {})
        if isinstance(comp, dict):
            empresa = (comp.get("attributes") or {}).get("name", "")
        # seniority: 1 sin experiencia, 2 junior, 3 semi senior, 4 senior, 5 experto
        sen = a.get("seniority")
        sen_id = sen.get("data", {}).get("id") if isinstance(sen, dict) else sen
        try:
            if sen_id is not None and int(sen_id) >= 4:
                continue
        except (TypeError, ValueError):
            pass
        # solo remoto, o presencial/híbrido en Argentina
        paises = [p.lower() for p in (a.get("countries") or [])]
        if not a.get("remote") and "argentina" not in paises:
            continue
        ofertas.append({
            "id": f"gob:{job['id']}",
            "titulo": a.get("title", ""),
            "empresa": empresa,
            "url": job.get("links", {}).get("public_url", ""),
            "fecha": a.get("published_at") or 0,
            "detalle": ("Remoto" if a.get("remote") else "Argentina") + (
                f" · USD {a['min_salary']}–{a['max_salary']}" if a.get("min_salary") and a.get("max_salary") else ""),
            "fuente": "Get on Board",
        })
    return ofertas


def remotive(consulta: str) -> list[dict]:
    r = requests.get("https://remotive.com/api/remote-jobs", params={"search": consulta, "limit": 100},
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    ofertas = []
    for job in r.json().get("jobs", []):
        ubic = (job.get("candidate_required_location") or "").lower()
        if ubic and not any(u in ubic for u in UBICACIONES_OK):
            continue
        fecha = 0
        try:
            fecha = time.mktime(time.strptime(job["publication_date"][:19], "%Y-%m-%dT%H:%M:%S"))
        except (KeyError, ValueError):
            pass
        ofertas.append({
            "id": f"rem:{job['id']}",
            "titulo": job.get("title", ""),
            "empresa": job.get("company_name", ""),
            "url": job.get("url", ""),
            "fecha": fecha,
            "detalle": f"Remoto · {job.get('candidate_required_location') or 'sin restricción'}"
                       + (f" · {job['salary']}" if job.get("salary") else ""),
            "fuente": "Remotive",
        })
    return ofertas


FUENTES = [get_on_board, remotive]


# ---------------- Telegram ----------------

def enviar_telegram(texto: str) -> None:
    if os.getenv("DRY_RUN"):
        print(texto, "\n" + "-" * 40)
        return
    token = os.environ["TELEGRAM_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", json={
        "chat_id": chat_id, "text": texto, "parse_mode": "HTML", "disable_web_page_preview": True,
    }, timeout=30)
    r.raise_for_status()
    time.sleep(1.1)  # respetar el límite de Telegram


def formatear(perfil: str, o: dict) -> str:
    e = html.escape
    empresa = f" — {e(o['empresa'])}" if o["empresa"] else ""
    return (f"{perfil}\n<b>{e(o['titulo'])}</b>{empresa}\n"
            f"{e(o['detalle'])} · {e(o['fuente'])}\n<a href=\"{e(o['url'])}\">Ver oferta</a>")


# ---------------- Principal ----------------

def main() -> None:
    vistos = cargar_vistos()
    primera_vez = not vistos
    ahora = time.time()
    nuevas: list[tuple[str, dict]] = []
    errores = []

    for perfil, cfg in PERFILES.items():
        for consulta in cfg["consultas"]:
            for fuente in FUENTES:
                try:
                    resultados = fuente(consulta)
                except Exception as ex:  # una fuente caída no frena al resto
                    errores.append(f"{fuente.__name__}('{consulta}'): {ex}")
                    continue
                for o in resultados:
                    if o["id"] in vistos or not o["url"]:
                        continue
                    if o["fecha"] and ahora - o["fecha"] > DIAS_MAXIMOS * 86400:
                        continue
                    if not titulo_ok(o["titulo"], cfg["titulo_incluye"]):
                        continue
                    vistos[o["id"]] = ahora
                    nuevas.append((perfil, o))
                time.sleep(1)

    nuevas.sort(key=lambda x: x[1]["fecha"], reverse=True)
    if primera_vez:
        enviar_telegram("📡 <b>Radar de empleos activado.</b> Te aviso cada vez que aparezcan ofertas nuevas.")

    for perfil, o in nuevas[:MAX_POR_CORRIDA]:
        enviar_telegram(formatear(perfil, o))
    if len(nuevas) > MAX_POR_CORRIDA:
        enviar_telegram(f"…y {len(nuevas) - MAX_POR_CORRIDA} ofertas más. Ajustá los filtros si son demasiadas.")

    if errores and len(errores) >= len(FUENTES) * sum(len(c["consultas"]) for c in PERFILES.values()):
        enviar_telegram("⚠️ Radar: no pude consultar ninguna fuente.\n" + html.escape("\n".join(errores[:3])))

    print(f"Nuevas: {len(nuevas)} · Errores: {len(errores)}")
    for err in errores:
        print("ERROR", err)
    guardar_vistos(vistos)


if __name__ == "__main__":
    main()
