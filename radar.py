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
DIAS_MAXIMOS = 21             # ignorar ofertas más viejas que esto
HEADERS = {"User-Agent": "radar-empleos/1.0 (uso personal)"}

# Perfiles de búsqueda: consultas + palabras que tienen que aparecer en el título
PERFILES = {
    "🐍 Backend": {
        "consultas": ["python", "fastapi", "backend", "django"],
        "titulo_incluye": ["python", "backend", "back-end", "back end", "fastapi", "django", "developer", "desarrollador", "programador",
                           "engineer", "ingeniero", "data", "automation", "automatización", "integraciones"],
    },
    "🛡️ SOC / Ciberseguridad": {
        "consultas": ["soc", "ciberseguridad", "cybersecurity", "security analyst", "seguridad informatica"],
        "titulo_incluye": ["soc", "security", "seguridad", "ciberseguridad", "cyber", "siem", "blue team", "incident"],
    },
}

# Si el título tiene alguna de estas, se descarta
TITULO_EXCLUYE = [" senior", " sr ", " sr.", "lead", "líder", "lider", "principal",
                  "staff", "manager", "head", "director", "architect", "arquitecto", "gerente", "jefe"]

# Remotive: ubicaciones aceptables (si la oferta exige otra región, se descarta)
UBICACIONES_OK = ["worldwide", "anywhere", "latam", "latin america", "south america", "americas", "argentina"]


def norm(t: str) -> str:
    return f" {(t or '').lower()} "


def titulo_ok(titulo: str, incluye: list[str]) -> bool:
    t = norm(titulo)
    for semi in ("semi senior", "semi-senior", "semisenior", "semi sr"):
        t = t.replace(semi, "ssr")   # semi senior sí se acepta
    if any(x in t for x in TITULO_EXCLUYE):
        return False
    return any(x in t for x in incluye)


# ---------------- Puntaje de compatibilidad ----------------
# Habilidades que tenés: (nombre a mostrar, patrones regex, peso)
TUS_HABILIDADES = {
    "🐍 Backend": [
        ("Python", [r"\bpython\b"], 15),
        ("FastAPI", [r"fastapi"], 15),
        ("PostgreSQL", [r"postgres"], 10),
        ("SQL", [r"\bsql\b"], 6),
        ("Supabase", [r"supabase"], 8),
        ("APIs REST", [r"\brest\b", r"api rest", r"restful"], 6),
        ("Git", [r"\bgit\b", r"github", r"gitlab"], 4),
        ("Docker", [r"docker"], 6),
        ("Linux", [r"linux"], 4),
        ("HTMX", [r"htmx"], 6),
        ("CI/CD", [r"github actions", r"ci/cd", r"\bci\b"], 4),
        ("Seguridad", [r"owasp", r"security", r"seguridad"], 4),
        ("Flask/Django", [r"flask", r"django"], 4),
        ("Cloudflare", [r"cloudflare"], 3),
    ],
    "🛡️ SOC / Ciberseguridad": [
        ("SOC", [r"\bsoc\b"], 12),
        ("SIEM", [r"\bsiem\b"], 12),
        ("Splunk", [r"splunk"], 10),
        ("Wazuh", [r"wazuh"], 10),
        ("Triage/Incidentes", [r"triage", r"incident", r"incidente"], 8),
        ("Monitoreo/alertas", [r"monitore", r"monitoring", r"alert"], 6),
        ("Redes TCP/IP", [r"tcp/ip", r"networking", r"\bredes\b", r"firewall"], 6),
        ("Linux", [r"linux"], 5),
        ("Wireshark", [r"wireshark"], 5),
        ("Python/scripting", [r"python", r"scripting", r"bash"], 5),
        ("ISC2 CC", [r"\bisc2\b", r"certified in cybersecurity"], 8),
        ("OWASP/Vulns", [r"owasp", r"vulnerab"], 4),
        ("Phishing", [r"phishing"], 4),
    ],
}

# Cosas que piden y no tenés (restan puntos): (nombre, patrones, penalidad)
ALERTAS = [
    ("Java", [r"\bjava\b(?!script)", r"spring boot"], 20),
    (".NET/C#", [r"\.net\b", r"\bc#"], 20),
    ("PHP", [r"\bphp\b", r"laravel"], 12),
    ("Node.js", [r"node\.?js", r"nestjs"], 10),
    ("Go", [r"\bgolang\b", r"\bgo developer\b"], 10),
    ("React/Angular", [r"\breact\b", r"angular"], 6),
    ("AWS/Azure/GCP", [r"\baws\b", r"azure", r"\bgcp\b"], 5),
    ("Kubernetes", [r"kubernetes", r"\bk8s\b"], 6),
    ("Inglés avanzado", [r"fluent english", r"english.{0,20}(fluent|advanced|c1|c2)", r"(fluent|advanced|excellent).{0,15}english",
                         r"ingl[eé]s.{0,20}(avanzado|fluido|c1|c2)"], 15),
    ("Cert. avanzada", [r"\boscp\b", r"\bcissp\b", r"\bcism\b", r"\bgcih\b"], 8),
    ("Título obligatorio", [r"(t[ií]tulo|degree).{0,30}(excluyente|required|obligatorio)"], 8),
]

ANIOS_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:a[ñn]os|years|yrs)", re.I)


def limpiar_html(t: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t or ""))).lower()


def puntuar(perfil: str, texto: str) -> tuple[int, list[str], list[str]]:
    """Devuelve (puntaje 0-100, habilidades que coinciden, alertas)."""
    tiene, faltan = [], []
    puntos = 35
    for nombre, patrones, peso in TUS_HABILIDADES[perfil]:
        if any(re.search(p, texto) for p in patrones):
            tiene.append(nombre)
            puntos += peso
    for nombre, patrones, penal in ALERTAS:
        if any(re.search(p, texto) for p in patrones):
            faltan.append(nombre)
            puntos -= penal
    anios = [int(n) for n in ANIOS_RE.findall(texto) if 0 < int(n) < 20]
    if anios and max(anios) >= 3:
        faltan.append(f"{max(anios)}+ años de experiencia")
        puntos -= 15 if max(anios) >= 5 else 8
    return max(0, min(100, puntos)), tiene, faltan


PUNTAJE_MINIMO = 35   # por debajo de esto no te aviso (ponelo en 0 para ver todo)


def cargar_vistos() -> dict:
    if SEEN_FILE.exists():
        return json.loads(SEEN_FILE.read_text())
    return {}


def guardar_vistos(vistos: dict) -> None:
    # borrar registros de más de 60 días para que el archivo no crezca sin fin
    limite = time.time() - 60 * 86400
    vistos = {k: v for k, v in vistos.items() if k.startswith('_') or v > limite}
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
            # todo el texto de la oferta (descripción, funciones, requisitos…) para el puntaje
            "texto": limpiar_html(" ".join(str(v) for v in a.values() if isinstance(v, str))),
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
            "texto": limpiar_html(f"{job.get('title', '')} {job.get('description', '')} {' '.join(job.get('tags') or [])}"),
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
    p = o["puntaje"]
    semaforo = "🟢" if p >= 65 else "🟡" if p >= 45 else "🔴"
    empresa = f" — {e(o['empresa'])}" if o["empresa"] else ""
    lineas = [f"{semaforo} <b>{p}%</b> · {perfil}", f"<b>{e(o['titulo'])}</b>{empresa}",
              f"{e(o['detalle'])} · {e(o['fuente'])}"]
    if o["tiene"]:
        lineas.append("✅ " + e(", ".join(o["tiene"])))
    if o["faltan"]:
        lineas.append("⚠️ " + e(", ".join(o["faltan"])))
    lineas.append(f"<a href=\"{e(o['url'])}\">Ver oferta</a>")
    return "\n".join(lineas)


# ---------------- Principal ----------------

def main() -> None:
    vistos = cargar_vistos()
    primera_vez = "_activado" not in vistos
    vistos["_activado"] = time.time() if primera_vez else vistos["_activado"]
    revisadas = 0
    ahora = time.time()
    nuevas: list[tuple[str, dict]] = []
    errores = []
    descartadas = 0

    for perfil, cfg in PERFILES.items():
        for consulta in cfg["consultas"]:
            for fuente in FUENTES:
                try:
                    resultados = fuente(consulta)
                except Exception as ex:  # una fuente caída no frena al resto
                    errores.append(f"{fuente.__name__}('{consulta}'): {ex}")
                    continue
                revisadas += len(resultados)
                for o in resultados:
                    if o["id"] in vistos or not o["url"]:
                        continue
                    if o["fecha"] and ahora - o["fecha"] > DIAS_MAXIMOS * 86400:
                        continue
                    if not titulo_ok(o["titulo"], cfg["titulo_incluye"]):
                        continue
                    vistos[o["id"]] = ahora
                    texto = o.get("texto") or o["titulo"].lower()
                    o["puntaje"], o["tiene"], o["faltan"] = puntuar(perfil, f"{o['titulo'].lower()} {texto}")
                    if o["puntaje"] < PUNTAJE_MINIMO:
                        descartadas += 1
                        continue
                    nuevas.append((perfil, o))
                time.sleep(1)

    nuevas.sort(key=lambda x: (x[1]["puntaje"], x[1]["fecha"]), reverse=True)  # las que mejor encajan, primero
    if primera_vez:
        enviar_telegram("📡 <b>Radar de empleos activado.</b> Te aviso cada vez que aparezcan ofertas nuevas.")

    for perfil, o in nuevas[:MAX_POR_CORRIDA]:
        enviar_telegram(formatear(perfil, o))
    if len(nuevas) > MAX_POR_CORRIDA:
        enviar_telegram(f"…y {len(nuevas) - MAX_POR_CORRIDA} ofertas más. Ajustá los filtros si son demasiadas.")

    if not nuevas and not primera_vez:
        enviar_telegram(f"📭 Sin ofertas nuevas que encajen. Revisé {revisadas} publicaciones"
                        + (f" y oculté {descartadas} con compatibilidad baja." if descartadas else "."))
    if descartadas and nuevas:
        enviar_telegram(f"🔕 Oculté {descartadas} ofertas con compatibilidad menor a {PUNTAJE_MINIMO}%.")

    if errores and len(errores) >= len(FUENTES) * sum(len(c["consultas"]) for c in PERFILES.values()):
        enviar_telegram("⚠️ Radar: no pude consultar ninguna fuente.\n" + html.escape("\n".join(errores[:3])))

    print(f"Nuevas: {len(nuevas)} · Descartadas por puntaje: {descartadas} · Errores: {len(errores)}")
    for err in errores:
        print("ERROR", err)
    guardar_vistos(vistos)


if __name__ == "__main__":
    main()
