import base64
import itertools
import json
import os
import random
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Padel Club Manager", page_icon="🎾", layout="wide")

ARCHIVO_DATOS = "padel_data.json"
DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]


# --- 1. PERSISTENCIA EN GITHUB (CON FALLBACK LOCAL) ---
def _obtener_config_github():
    """Lee la configuración de GitHub desde st.secrets si existe."""
    try:
        secrets = st.secrets
    except Exception:
        return None

    token = str(secrets.get("GITHUB_TOKEN", "")).strip()
    repo = str(secrets.get("GITHUB_REPO", "")).strip()
    branch = str(secrets.get("GITHUB_BRANCH", "main")).strip() or "main"
    data_path = str(secrets.get("GITHUB_DATA_PATH", ARCHIVO_DATOS)).strip() or ARCHIVO_DATOS

    if token and repo:
        return {
            "token": token,
            "repo": repo,
            "branch": branch,
            "data_path": data_path,
        }
    return None


def _api_github_request(method, url, token, payload=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Padel-Club-Manager-Streamlit",
    }
    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        cuerpo = resp.read().decode("utf-8")
        return json.loads(cuerpo) if cuerpo else {}


def cargar_json_github(cfg):
    """Retorna (datos_dict, sha_actual). Si el archivo aún no existe en GitHub, retorna (None, None)."""
    ruta_encoded = urllib.parse.quote(cfg["data_path"], safe="/")
    rama_encoded = urllib.parse.quote(cfg["branch"], safe="")
    url = f"https://api.github.com/repos/{cfg['repo']}/contents/{ruta_encoded}?ref={rama_encoded}"

    try:
        res = _api_github_request("GET", url, cfg["token"])
        contenido_raw = base64.b64decode(res.get("content", "")).decode("utf-8")
        return json.loads(contenido_raw), res.get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, None
        raise


def guardar_json_github(cfg, datos, mensaje_commit="Actualización automática de liga de pádel"):
    """Crea o actualiza el archivo JSON en GitHub usando su SHA actual."""
    ruta_encoded = urllib.parse.quote(cfg["data_path"], safe="/")
    url = f"https://api.github.com/repos/{cfg['repo']}/contents/{ruta_encoded}"

    _, sha_actual = cargar_json_github(cfg)
    contenido_b64 = base64.b64encode(
        json.dumps(datos, ensure_ascii=False, indent=4).encode("utf-8")
    ).decode("ascii")

    payload = {
        "message": mensaje_commit,
        "content": contenido_b64,
        "branch": cfg["branch"],
    }
    if sha_actual:
        payload["sha"] = sha_actual

    _api_github_request("PUT", url, cfg["token"], payload=payload)


def borrar_archivo_github(cfg, mensaje_commit="Reset de fábrica de datos de liga"):
    """Elimina el archivo JSON en GitHub si existe."""
    _, sha_actual = cargar_json_github(cfg)
    if not sha_actual:
        return
    ruta_encoded = urllib.parse.quote(cfg["data_path"], safe="/")
    url = f"https://api.github.com/repos/{cfg['repo']}/contents/{ruta_encoded}"
    payload = {
        "message": mensaje_commit,
        "sha": sha_actual,
        "branch": cfg["branch"],
    }
    _api_github_request("DELETE", url, cfg["token"], payload=payload)


def _filas_encuesta_por_defecto(datos):
    return [
        {
            "Jugador": j["nombre"],
            "Lado": j.get("lado", "Indiferente"),
            "Puntos": j.get("puntos", 0.0),
            "Lunes": False,
            "Martes": True,
            "Miércoles": False,
            "Jueves": True,
            "Viernes": False,
            "Máx Partidos": 1,
        }
        for j in datos.get("jugadores", [])
    ]


def asegurar_estructura(datos):
    datos.setdefault("temporada", 1)
    datos.setdefault("semana_actual", 1)
    datos.setdefault("castigo_inactividad_elo", 5.0)
    datos.setdefault("quimica", {})
    datos.setdefault("partidos_semana", [])
    datos.setdefault("cartelera_sugerida", [])
    datos.setdefault("historial_partidos", [])
    datos.setdefault("historial_temporadas", [])
    for idx, j in enumerate(datos.get("jugadores", [])):
        if "id" not in j:
            j["id"] = f"jug_{idx+1}_{j['nombre'].lower()}"
        j.setdefault("calibracion", 0)
        j.setdefault("semana_ingreso", 1)
        j.setdefault("puntos", 0.0)
        j.setdefault("semanas_jugadas", 0)
        j.setdefault("elo", 1000.0)
        j.setdefault("lado", "Indiferente")

    borrador = datos.setdefault("borrador_semana", {})
    if not isinstance(borrador, dict):
        borrador = {}
        datos["borrador_semana"] = borrador
    borrador.setdefault("encuesta", _filas_encuesta_por_defecto(datos))
    borrador.setdefault("marcador_en_curso", None)
    return datos


def guardar_datos(datos, sincronizar_nube=True, motivo="Actualización de datos de liga"):
    asegurar_estructura(datos)
    with open(ARCHIVO_DATOS, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=4)

    cfg_gh = _obtener_config_github()
    if sincronizar_nube and cfg_gh:
        try:
            guardar_json_github(cfg_gh, datos, mensaje_commit=motivo)
            st.session_state["estado_sync_gh"] = ("ok", "Guardado en GitHub")
        except Exception as e:
            st.session_state["estado_sync_gh"] = ("warn", f"Guardado local OK; sin sync GitHub: {e}")
    elif not cfg_gh:
        st.session_state["estado_sync_gh"] = ("info", "Modo local (.json)")


def cargar_datos():
    cfg_gh = _obtener_config_github()
    if cfg_gh:
        try:
            datos_gh, _ = cargar_json_github(cfg_gh)
            if datos_gh is not None:
                datos_limpios = asegurar_estructura(datos_gh)
                with open(ARCHIVO_DATOS, "w", encoding="utf-8") as f:
                    json.dump(datos_limpios, f, ensure_ascii=False, indent=4)
                st.session_state["estado_sync_gh"] = ("ok", "Sincronizado con GitHub")
                return datos_limpios
        except Exception as e:
            st.session_state["estado_sync_gh"] = ("warn", f"Usando copia local (error GitHub: {e})")

    if os.path.exists(ARCHIVO_DATOS):
        with open(ARCHIVO_DATOS, "r", encoding="utf-8") as f:
            datos = json.load(f)
            return asegurar_estructura(datos)

    jugadores_base = [
        {"id": "j1", "nombre": "Jorge", "lado": "Revés", "elo": 1050.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j2", "nombre": "Rodrigo", "lado": "Drive", "elo": 1020.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j3", "nombre": "Matías", "lado": "Indiferente", "elo": 1000.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j4", "nombre": "Sebastián", "lado": "Revés", "elo": 980.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j5", "nombre": "Felipe", "lado": "Drive", "elo": 1040.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j6", "nombre": "Andrés", "lado": "Indiferente", "elo": 960.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j7", "nombre": "Cristián", "lado": "Revés", "elo": 1010.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
        {"id": "j8", "nombre": "Gonzalo", "lado": "Drive", "elo": 990.0, "puntos": 0.0, "semanas_jugadas": 0, "semana_ingreso": 1, "calibracion": 0},
    ]
    datos = asegurar_estructura({"jugadores": jugadores_base})
    guardar_datos(datos, motivo="Inicialización de datos base")
    return datos


def construir_export_jugadores_campeonato(datos, resetear_puntos_campeonato=True):
    """Genera estructura exportable de jugadores y su Elo para iniciar un nuevo campeonato."""
    lista_export = []
    for idx, j in enumerate(datos.get("jugadores", [])):
        lista_export.append({
            "id": j.get("id", f"jug_{idx+1}_{j['nombre'].lower()}"),
            "nombre": j["nombre"],
            "lado": j.get("lado", "Indiferente"),
            "elo": float(j.get("elo", 1000.0)),
            "puntos": 0.0 if resetear_puntos_campeonato else float(j.get("puntos", 0.0)),
            "semanas_jugadas": 0 if resetear_puntos_campeonato else int(j.get("semanas_jugadas", 0)),
            "semana_ingreso": 1 if resetear_puntos_campeonato else int(j.get("semana_ingreso", 1)),
            "calibracion": int(j.get("calibracion", 0)),
        })
    return {
        "tipo": "nomina_campeonato_padel",
        "origen_temporada": datos.get("temporada", 1),
        "puntos_reseteados": resetear_puntos_campeonato,
        "jugadores": lista_export,
    }


def extraer_jugadores_desde_json(contenido_json):
    """Acepta tanto un archivo exportado de nómina como un respaldo completo de datos o una lista."""
    if isinstance(contenido_json, dict):
        if "jugadores" in contenido_json and isinstance(contenido_json["jugadores"], list):
            return contenido_json["jugadores"]
    elif isinstance(contenido_json, list):
        return contenido_json
    return []


def propagar_renombrado(datos, mapa_cambios):
    """Si un jugador cambia de nombre en la nómina, actualiza Química, Cartelera e Historial."""
    if not mapa_cambios:
        return
    nueva_quim = {}
    for k, val in datos.get("quimica", {}).items():
        partes = k.split("|")
        if len(partes) == 2:
            n1 = mapa_cambios.get(partes[0], partes[0])
            n2 = mapa_cambios.get(partes[1], partes[1])
            nueva_quim[clave_pareja(n1, n2)] = val
    datos["quimica"] = nueva_quim

    for lista_p in [datos.get("partidos_semana", []), datos.get("historial_partidos", [])]:
        for p in lista_p:
            p["pareja_1"] = [mapa_cambios.get(x, x) for x in p.get("pareja_1", [])]
            p["pareja_2"] = [mapa_cambios.get(x, x) for x in p.get("pareja_2", [])]

    datos["cartelera_sugerida"] = []
    datos["borrador_semana"]["encuesta"] = _filas_encuesta_por_defecto(datos)
    datos["borrador_semana"]["marcador_en_curso"] = None


# --- 2. FUNCIONES MATEMÁTICAS Y GENERADORES ---
def clave_pareja(j1, j2):
    return "|".join(sorted([j1, j2]))


def obtener_quimica(datos, j1, j2):
    return datos["quimica"].get(clave_pareja(j1, j2), 0.0)


def fuerza_efectiva_pareja(datos, j1, j2, mapa_elo_fijo=None):
    mapa_jug = {j["nombre"]: j for j in datos["jugadores"]}
    if j1 not in mapa_jug or j2 not in mapa_jug:
        return 1000.0
    elo_1 = mapa_elo_fijo[j1] if mapa_elo_fijo else mapa_jug[j1]["elo"]
    elo_2 = mapa_elo_fijo[j2] if mapa_elo_fijo else mapa_jug[j2]["elo"]
    elo_prom = (elo_1 + elo_2) / 2.0
    quim = obtener_quimica(datos, j1, j2)
    l1, l2 = mapa_jug[j1]["lado"], mapa_jug[j2]["lado"]
    bonus_lado = 15.0 if (l1 != l2 or "Indiferente" in [l1, l2]) else -20.0
    return elo_prom + quim + bonus_lado


def probabilidad_victoria(fuerza_a, fuerza_b):
    return 1.0 / (1.0 + 10.0 ** ((fuerza_b - fuerza_a) / 400.0))


def mejor_combinacion_4(datos, cuatros):
    j1, j2, j3, j4 = cuatros
    opciones = [
        ((j1, j2), (j3, j4)),
        ((j1, j3), (j2, j4)),
        ((j1, j4), (j2, j3)),
    ]
    evaluadas = []
    for p1, p2 in opciones:
        fa = fuerza_efectiva_pareja(datos, p1[0], p1[1])
        fb = fuerza_efectiva_pareja(datos, p2[0], p2[1])
        prob_a = probabilidad_victoria(fa, fb)
        desequilibrio = abs(prob_a - 0.5)
        evaluadas.append({
            "pareja_1": list(p1),
            "pareja_2": list(p2),
            "prob_1": round(prob_a * 100, 1),
            "prob_2": round((1 - prob_a) * 100, 1),
            "desequilibrio": desequilibrio,
        })
    evaluadas.sort(key=lambda x: x["desequilibrio"])
    return evaluadas


def generar_mensaje_cierre_temporada(num_temp, semanas_tot, oficiales, en_capilla, quimica_dict, total_partidos):
    lineas = [
        f"🏆🎉 *GRAN FINAL — TEMPORADA {num_temp} LIGA DE PÁDEL* 🎉🏆",
        f"📅 _{semanas_tot} semanas disputadas | {total_partidos} partidos jugados_\n",
    ]
    if oficiales:
        lineas.append("*👑 PODIO OFICIAL DE LA TEMPORADA:*")
        medallas = ["🥇 *CAMPEÓN:*", "🥈 *SUBCAMPEÓN:*", "🥉 *3° LUGAR:*"]
        for i, r in enumerate(oficiales[:3]):
            lineas.append(f"{medallas[i]} *{r['Jugador']}* — {r['Puntos Temporada']} pts ({r['% Asistencia']} asist.)")

        if len(oficiales) > 3:
            lineas.append("\n*📊 TABLA OFICIAL COMPLETA (Asistencia ≥ 50%):*")
            for i, r in enumerate(oficiales[3:], 4):
                lineas.append(f"{i}. {r['Jugador']} — {r['Puntos Temporada']} pts ({r['% Asistencia']} asist.)")
    else:
        lineas.append("_No hubo jugadores con asistencia mínima ≥ 50% en esta temporada._")

    if quimica_dict:
        mejor_par = max(quimica_dict.items(), key=lambda x: x[1])
        if mejor_par[1] > 0:
            dupla_txt = mejor_par[0].replace("|", " y ")
            lineas.append(f"\n🤝 *DUPLA DE ORO (Mejor Química):* {dupla_txt} (+{mejor_par[1]} sinergia)")

    if en_capilla:
        lineas.append("\n*👻 FUERA DEL RANKING FINAL (Asistencia < 50%):*")
        for r in en_capilla:
            lineas.append(f"🔸 {r['Jugador']} — {r['Puntos Temporada']} pts ({r['% Asistencia']} asist.)")

    lineas.append(f"\n🔄 *¡Los puntos vuelven a 0 para la Temporada {num_temp + 1}, pero el nivel oculto se mantiene!*")
    lineas.append("🍻 _Ya saben quiénes se ponen con las cervezas..._ 🎾🔥")
    return "\n".join(lineas)


def analizar_cupos_dia(dia, elegidos_4, todos_disp_dia, disp_por_jug, mapa_jug):
    suplentes = [j for j in todos_disp_dia if j not in elegidos_4]
    nota_empate = ""
    if suplentes and elegidos_4:
        crit = lambda x: (
            len(disp_por_jug.get(x, [])),
            int(mapa_jug.get(x, {}).get("semanas_jugadas", 0)),
        )
        ultimo_adentro = elegidos_4[-1]
        criterio_corte = crit(ultimo_adentro)
        empatados_afuera = [s for s in suplentes if crit(s) == criterio_corte]
        if empatados_afuera:
            empatados_adentro = [e for e in elegidos_4 if crit(e) == criterio_corte]
            involucrados = empatados_adentro + empatados_afuera
            nota_empate = (
                f"⚖️ **Empate de prioridad en el corte:** {', '.join(involucrados)} tienen la misma disponibilidad "
                f"y asistencia. Puedes rotar o ceder el puesto manualmente abajo."
            )
    return suplentes, nota_empate


def optimizar_semana_global(tabla_disp, datos, dias_semana):
    mapa_jug = {str(j["nombre"]).strip(): j for j in datos.get("jugadores", [])}
    disp_por_jug = {}
    max_por_jug = {}

    for _, fila in tabla_disp.iterrows():
        nom = str(fila.get("Jugador", "")).strip()
        if not nom:
            continue
        dias_ok = [d for d in dias_semana if bool(fila.get(d, False))]
        disp_por_jug[nom] = dias_ok
        try:
            max_p = int(fila.get("Máx Partidos", 1))
        except Exception:
            max_p = 1
        max_por_jug[nom] = max(0, max_p)

    dias_con_gente = [d for d in dias_semana if any(d in disp_por_jug[j] for j in disp_por_jug)]

    mejor_plan = []
    mejor_puntaje_plan = (-1, -1)
    permutaciones_dias = list(itertools.permutations(dias_con_gente)) if len(dias_con_gente) <= 5 else [dias_con_gente]

    for orden_dias in permutaciones_dias:
        partidos_asignados = {j: 0 for j in disp_por_jug}
        plan_actual = []

        for dia in orden_dias:
            cand_0 = [
                j for j in disp_por_jug
                if dia in disp_por_jug[j] and partidos_asignados[j] == 0 and max_por_jug[j] >= 1
            ]
            cand_0.sort(
                key=lambda x: (
                    len(disp_por_jug.get(x, [])),
                    int(mapa_jug.get(x, {}).get("semanas_jugadas", 0)),
                )
            )

            resto = len(cand_0) % 4
            cand_extra = []
            if resto != 0:
                faltan = 4 - resto
                posibles_salvavidas = [
                    j for j in disp_por_jug
                    if dia in disp_por_jug[j] and partidos_asignados[j] == 1 and max_por_jug[j] >= 2 and j not in cand_0
                ]
                posibles_salvavidas.sort(key=lambda x: int(mapa_jug.get(x, {}).get("semanas_jugadas", 0)))
                if len(posibles_salvavidas) >= faltan:
                    cand_extra = posibles_salvavidas[:faltan]

            pool_dia = cand_0 + cand_extra
            num_canchas = len(pool_dia) // 4
            if num_canchas > 0:
                elegidos_dia = pool_dia[:num_canchas * 4]
                for s in elegidos_dia:
                    partidos_asignados[s] += 1
                plan_actual.append((dia, elegidos_dia, pool_dia))

        total_canchas = sum(len(x[1]) // 4 for x in plan_actual)
        jug_unicos = sum(1 for j, c in partidos_asignados.items() if c > 0)
        if (total_canchas, jug_unicos) > mejor_puntaje_plan:
            mejor_puntaje_plan = (total_canchas, jug_unicos)
            mejor_plan = plan_actual

    orden_cron = {d: i for i, d in enumerate(dias_semana)}
    mejor_plan.sort(key=lambda x: orden_cron[x[0]])

    propuestas_por_dia = {}
    todos_disp_por_dia = {}
    for d in dias_semana:
        disp_d = [j for j in disp_por_jug if d in disp_por_jug[j] and max_por_jug[j] >= 1]
        disp_d.sort(
            key=lambda x: (
                len(disp_por_jug.get(x, [])),
                int(mapa_jug.get(x, {}).get("semanas_jugadas", 0)),
            )
        )
        todos_disp_por_dia[d] = disp_d
        if len(disp_d) >= 4:
            propuestas_por_dia[d] = disp_d[:4]

    cartelera = []
    total_partidos_semana = sum(len(x[1]) // 4 for x in mejor_plan)

    for dia, convocados_dia, pool_dia in mejor_plan:
        num_canchas = len(convocados_dia) // 4
        suplentes_dia, nota_empate_dia = analizar_cupos_dia(
            dia, convocados_dia, todos_disp_por_dia.get(dia, []), disp_por_jug, mapa_jug
        )

        if num_canchas > 1:
            convocados_dia.sort(
                key=lambda x: (
                    float(mapa_jug.get(x, {}).get("puntos", 0.0)),
                    float(mapa_jug.get(x, {}).get("elo", 1000.0)),
                ),
                reverse=True,
            )

        for c in range(num_canchas):
            seleccionados_4 = convocados_dia[c*4 : (c+1)*4]
            dias_mismos_4 = [d for d in dias_semana if all(d in disp_por_jug.get(jug, []) for jug in seleccionados_4)]

            mapa_variantes_dia = {d: seleccionados_4 for d in dias_mismos_4}
            if total_partidos_semana == 1:
                for d_alt, jugs_alt in propuestas_por_dia.items():
                    if d_alt not in mapa_variantes_dia:
                        mapa_variantes_dia[d_alt] = jugs_alt

            dias_compatibles = sorted(list(mapa_variantes_dia.keys()), key=lambda d: orden_cron[d])
            if dia not in dias_compatibles:
                dias_compatibles.insert(0, dia)
                mapa_variantes_dia[dia] = seleccionados_4

            nombre_cancha = "Cancha 1 ⭐ (Estelar - Top Ranking)" if (num_canchas > 1 and c == 0) else (
                f"Cancha {c+1} 🔥 (Retadores)" if num_canchas > 1 else "Cancha 1"
            )
            opciones_parejas = mejor_combinacion_4(datos, seleccionados_4)
            cartelera.append({
                "dia": dia,
                "dias_alternativos": dias_compatibles,
                "variantes_por_dia": mapa_variantes_dia,
                "todos_disp_por_dia": todos_disp_por_dia,
                "suplentes": suplentes_dia,
                "nota_empate": nota_empate_dia,
                "cancha": c + 1,
                "titulo_cancha": nombre_cancha,
                "jugadores": seleccionados_4,
                "opciones": opciones_parejas,
                "opcion_elegida": 0,
            })

    return cartelera


def evaluar_marcador_sets(sets_lista, super_tb_ultimo_set=False):
    sets_p1, sets_p2 = 0.0, 0.0
    games_p1, games_p2 = 0, 0
    texto_sets = []

    indices_jugados = [idx for idx, s in enumerate(sets_lista) if not (int(s["g1"]) == 0 and int(s["g2"]) == 0)]
    ultimo_idx_jugado = indices_jugados[-1] if indices_jugados else -1

    for idx, s in enumerate(sets_lista):
        g1, g2 = int(s["g1"]), int(s["g2"])
        if g1 == 0 and g2 == 0:
            continue

        es_stb = (idx == ultimo_idx_jugado and super_tb_ultimo_set)
        if es_stb:
            texto_sets.append(f"[{g1}-{g2} STB]")
            if g1 > g2:
                sets_p1 += 1.0
                games_p1 += 1
            elif g2 > g1:
                sets_p2 += 1.0
                games_p2 += 1
            else:
                sets_p1 += 0.5
                sets_p2 += 0.5
        else:
            games_p1 += g1
            games_p2 += g2
            texto_sets.append(f"{g1}-{g2}")
            if g1 > g2:
                sets_p1 += 1.0
            elif g2 > g1:
                sets_p2 += 1.0
            else:
                sets_p1 += 0.5
                sets_p2 += 0.5

    if sets_p1 > sets_p2:
        pts_victoria_1, pts_victoria_2 = 15.0, 0.0
        resultado_real_1 = 1.0
        estado_txt = "Victoria Pareja 1"
    elif sets_p2 > sets_p1:
        pts_victoria_1, pts_victoria_2 = 0.0, 15.0
        resultado_real_1 = 0.0
        estado_txt = "Victoria Pareja 2"
    else:
        pts_victoria_1, pts_victoria_2 = 7.5, 7.5
        resultado_real_1 = 0.5
        estado_txt = "Empate (Tiempo cumplido)"

    margen_1 = max(-3.0, min(5.0, (games_p1 - games_p2) * 0.5))
    margen_2 = max(-3.0, min(5.0, (games_p2 - games_p1) * 0.5))

    pts_totales_1 = round(10.0 + pts_victoria_1 + (sets_p1 * 5.0) + margen_1, 1)
    pts_totales_2 = round(10.0 + pts_victoria_2 + (sets_p2 * 5.0) + margen_2, 1)

    return {
        "sets_p1": sets_p1, "sets_p2": sets_p2,
        "games_p1": games_p1, "games_p2": games_p2,
        "pts_1": pts_totales_1, "pts_2": pts_totales_2,
        "resultado_real_1": resultado_real_1,
        "marcador_str": " / ".join(texto_sets),
        "estado_txt": estado_txt,
    }


def procesar_cierre_semana(datos):
    if not datos["partidos_semana"]:
        return False, "No hay partidos cargados en esta semana."

    mapa_jug = {j["nombre"]: j for j in datos["jugadores"]}
    elo_inicial_semana = {j["nombre"]: j["elo"] for j in datos["jugadores"]}
    deltas_elo = {j["nombre"]: 0.0 for j in datos["jugadores"]}
    partidos_jugados_count = {j["nombre"]: 0 for j in datos["jugadores"]}
    puntos_por_jugador = {}

    for part in datos["partidos_semana"]:
        p1, p2 = part["pareja_1"], part["pareja_2"]
        es_stb = part.get("super_tb", False)
        eval_res = evaluar_marcador_sets(part["sets"], super_tb_ultimo_set=es_stb)

        for j in p1:
            if j in mapa_jug:
                puntos_por_jugador.setdefault(j, []).append(eval_res["pts_1"])
                partidos_jugados_count[j] += 1
        for j in p2:
            if j in mapa_jug:
                puntos_por_jugador.setdefault(j, []).append(eval_res["pts_2"])
                partidos_jugados_count[j] += 1

        fa = fuerza_efectiva_pareja(datos, p1[0], p1[1], mapa_elo_fijo=elo_inicial_semana)
        fb = fuerza_efectiva_pareja(datos, p2[0], p2[1], mapa_elo_fijo=elo_inicial_semana)
        esperado_1 = probabilidad_victoria(fa, fb)
        real_1 = eval_res["resultado_real_1"]

        factor_margen = 1.0 + abs(eval_res["games_p1"] - eval_res["games_p2"]) * 0.05
        delta_base = 24.0 * factor_margen * (real_1 - esperado_1)

        for j in p1:
            if j in mapa_jug:
                mult_cal = 2.0 if mapa_jug[j]["calibracion"] > 0 else 1.0
                deltas_elo[j] += delta_base * mult_cal
        for j in p2:
            if j in mapa_jug:
                mult_cal = 2.0 if mapa_jug[j]["calibracion"] > 0 else 1.0
                deltas_elo[j] -= delta_base * mult_cal

        c1, c2 = clave_pareja(p1[0], p1[1]), clave_pareja(p2[0], p2[1])
        nueva_q1 = datos["quimica"].get(c1, 0.0) + (real_1 - esperado_1) * 8.0
        nueva_q2 = datos["quimica"].get(c2, 0.0) - (real_1 - esperado_1) * 8.0
        datos["quimica"][c1] = round(max(-25.0, min(25.0, nueva_q1)), 1)
        datos["quimica"][c2] = round(max(-25.0, min(25.0, nueva_q2)), 1)

        datos.setdefault("historial_partidos", []).append({
            "temporada": datos["temporada"],
            "semana": datos["semana_actual"],
            "pareja_1": p1,
            "pareja_2": p2,
            "marcador": eval_res["marcador_str"],
            "estado": eval_res["estado_txt"],
            "pts_1": eval_res["pts_1"],
            "pts_2": eval_res["pts_2"],
        })

    for nombre, delta in deltas_elo.items():
        if partidos_jugados_count[nombre] > 0:
            mapa_jug[nombre]["elo"] = round(max(700.0, mapa_jug[nombre]["elo"] + delta), 1)
            if mapa_jug[nombre]["calibracion"] > 0:
                mapa_jug[nombre]["calibracion"] = max(0, mapa_jug[nombre]["calibracion"] - partidos_jugados_count[nombre])

    for nombre, lista_pts in puntos_por_jugador.items():
        mejor_pt = max(lista_pts)
        bono_salvavidas = 5.0 if len(lista_pts) >= 2 else 0.0
        mapa_jug[nombre]["puntos"] = round(mapa_jug[nombre]["puntos"] + mejor_pt + bono_salvavidas, 1)
        mapa_jug[nombre]["semanas_jugadas"] += 1

    castigo_elo = float(datos.get("castigo_inactividad_elo", 5.0))
    ausentes = []
    if castigo_elo > 0:
        for j in datos["jugadores"]:
            if j["nombre"] not in puntos_por_jugador and j["semana_ingreso"] <= datos["semana_actual"]:
                j["elo"] = round(max(700.0, j["elo"] - castigo_elo), 1)
                ausentes.append(j["nombre"])

    datos["semana_actual"] += 1
    datos["partidos_semana"] = []
    datos["cartelera_sugerida"] = []
    datos["borrador_semana"]["encuesta"] = _filas_encuesta_por_defecto(datos)
    datos["borrador_semana"]["marcador_en_curso"] = None
    guardar_datos(datos, motivo=f"Cierre de semana {datos['semana_actual'] - 1} (Temp {datos['temporada']})")

    msg_ausentes = f" (Inactividad -{castigo_elo} Elo aplicada a: {', '.join(ausentes)})" if ausentes else ""
    return True, f"¡Semana cerrada! Ranking, Asistencia, Elo y Química actualizados.{msg_ausentes}"


# --- 3. INTERFAZ PRINCIPAL ---
datos = cargar_datos()

col_titulo, col_estado = st.columns([4, 1.3])
with col_titulo:
    st.title(f"🎾 Liga de Pádel — Temporada {datos['temporada']} | Semana {datos['semana_actual']}")
with col_estado:
    estado_gh = st.session_state.get("estado_sync_gh")
    if estado_gh:
        nivel, texto_gh = estado_gh
        if nivel == "ok":
            st.success(f"☁️ {texto_gh}")
        elif nivel == "warn":
            st.warning(f"⚠️ {texto_gh}")
        else:
            st.caption(f"💾 {texto_gh}")

tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "📅 1. Encuesta y Armado",
    "📝 2. Cargar Resultados",
    "🏆 3. Ranking y WhatsApp",
    "📚 4. Historial de Partidos",
    "⚙️ 5. Jugadores y Admin",
])

# ==============================================================================
# PESTAÑA 1: ENCUESTA, OPTIMIZADOR GLOBAL, EMPATES DE CUPO Y MENSAJE WHATSAPP
# ==============================================================================
with tab1:
    st.subheader("Encuesta Semanal de WhatsApp")
    st.caption("Marca qué días puede cada jugador y pon '2' en Máx Partidos a los que ofrecieron repetir si falta gente. Guarda encuesta si quieres conservarla entre días.")

    df_encuesta = pd.DataFrame(datos["borrador_semana"].get("encuesta") or _filas_encuesta_por_defecto(datos))

    tabla_disp = st.data_editor(
        df_encuesta,
        use_container_width=True,
        hide_index=True,
        disabled=["Jugador", "Lado", "Puntos"],
        key="editor_encuesta_sem",
    )

    col_enc1, col_enc2 = st.columns([1.8, 1.2])
    with col_enc1:
        if st.button("🚀 Optimizar Días y Sugerir Parejas", type="primary"):
            datos["borrador_semana"]["encuesta"] = tabla_disp.to_dict(orient="records")
            cartelera = optimizar_semana_global(tabla_disp, datos, DIAS_SEMANA)
            datos["cartelera_sugerida"] = cartelera
            guardar_datos(datos, motivo="Cartelera sugerida y encuesta guardada")
            st.rerun()
    with col_enc2:
        if st.button("💾 Guardar Encuesta"):
            datos["borrador_semana"]["encuesta"] = tabla_disp.to_dict(orient="records")
            guardar_datos(datos, motivo="Borrador de encuesta guardado")
            st.toast("Encuesta guardada.")

    if datos["cartelera_sugerida"]:
        st.divider()
        st.subheader(f"🎯 Cartelera Sugerida ({len(datos['cartelera_sugerida'])} partidos armados)")
        mapa_jug_global = {j["nombre"]: j for j in datos["jugadores"]}
        disp_por_jug_actual = {
            fila["Jugador"]: [d for d in DIAS_SEMANA if fila[d]]
            for _, fila in tabla_disp.iterrows()
        }

        for idx, item in enumerate(datos["cartelera_sugerida"]):
            titulo_c = item.get("titulo_cancha", f"Cancha {item['cancha']}")
            dias_alt = item.get("dias_alternativos", [item["dia"]])
            variantes_dia = item.get("variantes_por_dia", {})
            todos_disp_map = item.get("todos_disp_por_dia", {})
            pool_disponibles_hoy = todos_disp_map.get(item["dia"], [j["nombre"] for j in datos["jugadores"]])
            opciones_pool = list(dict.fromkeys(item["jugadores"] + pool_disponibles_hoy + [j["nombre"] for j in datos["jugadores"]]))
            firma_jugs = "_".join(item["jugadores"])

            with st.container(border=True):
                col_a, col_b, col_c = st.columns([1.6, 1.2, 2.2])
                with col_a:
                    st.markdown(f"### 📍 {item['dia']} — {titulo_c}")
                    st.write(f"**Titulares (4):** {', '.join(item['jugadores'])}")
                    if item.get("suplentes"):
                        st.caption(f"🔄 **En banca / disponibles este día:** {', '.join(item['suplentes'])}")
                with col_b:
                    if len(dias_alt) > 1:
                        nuevo_dia = st.selectbox(
                            "📅 Elegir día para esta cancha:",
                            dias_alt,
                            index=dias_alt.index(item["dia"]) if item["dia"] in dias_alt else 0,
                            key=f"dia_{idx}_{item['dia']}",
                        )
                        if nuevo_dia != item["dia"]:
                            item["dia"] = nuevo_dia
                            if nuevo_dia in variantes_dia:
                                nuevos_4 = variantes_dia[nuevo_dia]
                                item["jugadores"] = nuevos_4
                                item["opciones"] = mejor_combinacion_4(datos, nuevos_4)
                                item["opcion_elegida"] = 0
                                sup_n, nota_n = analizar_cupos_dia(
                                    nuevo_dia, nuevos_4, todos_disp_map.get(nuevo_dia, []), disp_por_jug_actual, mapa_jug_global
                                )
                                item["suplentes"] = sup_n
                                item["nota_empate"] = nota_n
                            guardar_datos(datos, motivo="Cambio de día en cartelera")
                            st.rerun()
                    else:
                        st.caption(f"📅 Día único compatible: **{item['dia']}**")
                with col_c:
                    etiquetas_op = [
                        f"Opción {i+1}: {' y '.join(op['pareja_1'])} vs {' y '.join(op['pareja_2'])} ({op['prob_1']}% - {op['prob_2']}%)"
                        for i, op in enumerate(item["opciones"])
                    ]
                    eleccion = st.selectbox(
                        "Elegir combinación de parejas:",
                        range(len(etiquetas_op)),
                        format_func=lambda i: etiquetas_op[i],
                        index=item["opcion_elegida"],
                        key=f"sel_cart_{idx}_{firma_jugs}",
                    )
                    if eleccion != item["opcion_elegida"]:
                        item["opcion_elegida"] = eleccion
                        guardar_datos(datos, motivo="Cambio de parejas en cartelera")
                        st.rerun()

                if item.get("nota_empate"):
                    st.warning(item["nota_empate"])

                with st.expander("🔄 Cambiar jugadores convocados manualmente (ej. si alguien cede su puesto)"):
                    nuevos_convocados = st.multiselect(
                        "Selecciona exactamente 4 jugadores para esta cancha:",
                        options=opciones_pool,
                        default=item["jugadores"],
                        max_selections=4,
                        key=f"multi_jug_{idx}_{item['dia']}",
                    )
                    if len(nuevos_convocados) == 4 and set(nuevos_convocados) != set(item["jugadores"]):
                        if st.button("✅ Aplicar cambio de jugadores y recalcular parejas", key=f"btn_aplicar_{idx}"):
                            item["jugadores"] = nuevos_convocados
                            item["opciones"] = mejor_combinacion_4(datos, nuevos_convocados)
                            item["opcion_elegida"] = 0
                            item["suplentes"] = [j for j in pool_disponibles_hoy if j not in nuevos_convocados]
                            item["nota_empate"] = ""
                            guardar_datos(datos, motivo="Convocados actualizados en cartelera")
                            st.rerun()

                op_activa = item["opciones"][item["opcion_elegida"]]
                st.info(
                    f"⚔️ **{' + '.join(op_activa['pareja_1'])}** vs **{' + '.join(op_activa['pareja_2'])}** "
                    f"— Pronóstico Algoritmo: **{op_activa['prob_1']}% vs {op_activa['prob_2']}%**"
                )

        st.divider()
        st.subheader("📲 Mensaje de Cartelera para WhatsApp (Previa de la Semana)")
        st.caption("Copia este mensaje con el ícono de la esquina superior derecha del cuadro para mandarlo al grupo:")

        conteo_conv = {}
        for item in datos["cartelera_sugerida"]:
            for j_nom in item["jugadores"]:
                conteo_conv[j_nom] = conteo_conv.get(j_nom, 0) + 1
        salvavidas_sem = [k for k, v in conteo_conv.items() if v >= 2]

        lineas_cart_ws = [f"🎾 *CARTELERA DE PARTIDOS — SEMANA {datos['semana_actual']} (TEMP {datos['temporada']})* 🎾\n"]
        for item in datos["cartelera_sugerida"]:
            op_act = item["opciones"][item["opcion_elegida"]]
            titulo_c = item.get("titulo_cancha", f"Cancha {item['cancha']}")
            lineas_cart_ws.append(f"📍 *{item['dia'].upper()} — {titulo_c}*")
            lineas_cart_ws.append(f"🟦 *{' y '.join(op_act['pareja_1'])}*  🆚  🟧 *{' y '.join(op_act['pareja_2'])}*")
            lineas_cart_ws.append(f"📊 _Pronóstico IA: {op_act['prob_1']}% vs {op_act['prob_2']}%_\n")

        if salvavidas_sem:
            lineas_cart_ws.append(f"🛟 *Jugador(es) Salvavidas de la semana (+5 pts bono):* {', '.join(salvavidas_sem)}")
        lineas_cart_ws.append("¡A confirmar cancha y dejarlo todo! 🔥💪")

        st.code("\n".join(lineas_cart_ws), language="markdown")


# ==============================================================================
# PESTAÑA 2: CARGAR RESULTADOS HASTA 5 SETS + SÚPER TIE-BREAK + BORRADOR
# ==============================================================================
with tab2:
    st.subheader("Registrar Partido Jugado (Hasta 5 Sets)")
    st.caption("Anota los sets jugados (hasta 5 sets). Deja en 0 - 0 los sets que no se jugaron. Usa 'Guardar Borrador Marcador' si quieres retomarlo después.")

    lista_nombres = [j["nombre"] for j in datos["jugadores"]]
    if len(lista_nombres) < 4:
        st.warning("Necesitas al menos 4 jugadores registrados en el grupo.")
    else:
        borrador_m = datos["borrador_semana"].get("marcador_en_curso") or {}

        def_j1 = borrador_m.get("p1_a") if borrador_m.get("p1_a") in lista_nombres else lista_nombres[0]
        def_j2 = borrador_m.get("p1_b") if borrador_m.get("p1_b") in lista_nombres else lista_nombres[1]
        def_j3 = borrador_m.get("p2_a") if borrador_m.get("p2_a") in lista_nombres else lista_nombres[2]
        def_j4 = borrador_m.get("p2_b") if borrador_m.get("p2_b") in lista_nombres else lista_nombres[3]

        sets_guardados = borrador_m.get("sets") or [
            {"g1": 6, "g2": 4},
            {"g1": 4, "g2": 6},
            {"g1": 0, "g2": 0},
            {"g1": 0, "g2": 0},
            {"g1": 0, "g2": 0},
        ]
        def_stb = bool(borrador_m.get("super_tb", False))

        firma_pre = "manual"
        if datos["cartelera_sugerida"]:
            textos_sug = [
                f"{c['dia']} ({c.get('titulo_cancha', 'Cancha')}): {'/'.join(c['opciones'][c['opcion_elegida']]['pareja_1'])} vs {'/'.join(c['opciones'][c['opcion_elegida']]['pareja_2'])}"
                for c in datos["cartelera_sugerida"]
            ] + ["Mantener selección actual / manual"]
            idx_pre = st.selectbox(
                "Pre-llenar desde partido programado:",
                range(len(textos_sug)),
                index=len(textos_sug) - 1 if borrador_m else 0,
                format_func=lambda i: textos_sug[i],
                key="sel_partido_programado",
            )
            if idx_pre < len(datos["cartelera_sugerida"]):
                op_sel = datos["cartelera_sugerida"][idx_pre]["opciones"][datos["cartelera_sugerida"][idx_pre]["opcion_elegida"]]
                if all(n in lista_nombres for n in op_sel["pareja_1"] + op_sel["pareja_2"]):
                    def_j1, def_j2 = op_sel["pareja_1"]
                    def_j3, def_j4 = op_sel["pareja_2"]
                    firma_pre = f"prog_{idx_pre}_{'_'.join(def_j1 + def_j2 + def_j3 + def_j4)}"
            elif borrador_m:
                firma_pre = "borrador_guardado"

        col_p1, col_p2 = st.columns(2)
        with col_p1:
            st.markdown("#### 🟦 Pareja 1 (En Cancha)")
            p1_a = st.selectbox("Jugador 1A", lista_nombres, index=lista_nombres.index(def_j1), key=f"sel_p1a_{firma_pre}")
            p1_b = st.selectbox("Jugador 1B", lista_nombres, index=lista_nombres.index(def_j2), key=f"sel_p1b_{firma_pre}")
        with col_p2:
            st.markdown("#### 🟧 Pareja 2 (En Cancha)")
            p2_a = st.selectbox("Jugador 2A", lista_nombres, index=lista_nombres.index(def_j3), key=f"sel_p2a_{firma_pre}")
            p2_b = st.selectbox("Jugador 2B", lista_nombres, index=lista_nombres.index(def_j4), key=f"sel_p2b_{firma_pre}")

        st.markdown("#### 🔢 Marcador por Set (Hasta 5 Sets)")
        cs1, cs2, cs3, cs4, cs5 = st.columns(5)
        with cs1:
            st.markdown("**Set 1**")
            s1_g1 = st.number_input("Games P1 (S1)", min_value=0, max_value=15, value=int(sets_guardados[0]["g1"]), key="s1g1")
            s1_g2 = st.number_input("Games P2 (S1)", min_value=0, max_value=15, value=int(sets_guardados[0]["g2"]), key="s1g2")
        with cs2:
            st.markdown("**Set 2**")
            s2_g1 = st.number_input("Games P1 (S2)", min_value=0, max_value=15, value=int(sets_guardados[1]["g1"]), key="s2g1")
            s2_g2 = st.number_input("Games P2 (S2)", min_value=0, max_value=15, value=int(sets_guardados[1]["g2"]), key="s2g2")
        with cs3:
            st.markdown("**Set 3 (0-0 si no hubo)**")
            s3_g1 = st.number_input("Games/Pts P1 (S3)", min_value=0, max_value=25, value=int(sets_guardados[2]["g1"]), key="s3g1")
            s3_g2 = st.number_input("Games/Pts P2 (S3)", min_value=0, max_value=25, value=int(sets_guardados[2]["g2"]), key="s3g2")
        with cs4:
            st.markdown("**Set 4 (0-0 si no hubo)**")
            s4_g1 = st.number_input("Games/Pts P1 (S4)", min_value=0, max_value=25, value=int(sets_guardados[3]["g1"]), key="s4g1")
            s4_g2 = st.number_input("Games/Pts P2 (S4)", min_value=0, max_value=25, value=int(sets_guardados[3]["g2"]), key="s4g2")
        with cs5:
            st.markdown("**Set 5 (0-0 si no hubo)**")
            s5_g1 = st.number_input("Games/Pts P1 (S5)", min_value=0, max_value=25, value=int(sets_guardados[4]["g1"]), key="s5g1")
            s5_g2 = st.number_input("Games/Pts P2 (S5)", min_value=0, max_value=25, value=int(sets_guardados[4]["g2"]), key="s5g2")

        es_super_tb = st.checkbox("¿El último set jugado fue Súper Tie-Break (a 10 pts)?", value=def_stb, key="chk_stb")

        sets_actuales = [
            {"g1": int(s1_g1), "g2": int(s1_g2)},
            {"g1": int(s2_g1), "g2": int(s2_g2)},
            {"g1": int(s3_g1), "g2": int(s3_g2)},
            {"g1": int(s4_g1), "g2": int(s4_g2)},
            {"g1": int(s5_g1), "g2": int(s5_g2)},
        ]
        vista_previa = evaluar_marcador_sets(sets_actuales, super_tb_ultimo_set=es_super_tb)
        st.caption(
            f"💡 **Vista previa de puntos:** {vista_previa['estado_txt']} ({vista_previa['marcador_str']}) → "
            f"**Pareja 1:** {vista_previa['pts_1']} pts | **Pareja 2:** {vista_previa['pts_2']} pts"
        )

        col_acc1, col_acc2, col_acc3 = st.columns([1.8, 1.4, 1.0])
        with col_acc1:
            if st.button("➕ Guardar Partido en la Semana Actual", type="primary"):
                cuatro = {p1_a, p1_b, p2_a, p2_b}
                if len(cuatro) < 4:
                    st.error("⚠️ Los 4 jugadores del partido deben ser personas distintas.")
                elif vista_previa["games_p1"] == 0 and vista_previa["games_p2"] == 0:
                    st.error("⚠️ Debes ingresar al menos un set jugado.")
                else:
                    datos["partidos_semana"].append({
                        "pareja_1": [p1_a, p1_b],
                        "pareja_2": [p2_a, p2_b],
                        "sets": sets_actuales,
                        "super_tb": es_super_tb,
                    })
                    datos["borrador_semana"]["marcador_en_curso"] = None
                    guardar_datos(datos, motivo="Partido agregado a la semana actual")
                    st.success(f"Partido guardado: {p1_a}/{p1_b} vs {p2_a}/{p2_b} ({vista_previa['marcador_str']})")
                    st.rerun()
        with col_acc2:
            if st.button("💾 Guardar Borrador Marcador"):
                datos["borrador_semana"]["marcador_en_curso"] = {
                    "p1_a": p1_a,
                    "p1_b": p1_b,
                    "p2_a": p2_a,
                    "p2_b": p2_b,
                    "sets": sets_actuales,
                    "super_tb": es_super_tb,
                }
                guardar_datos(datos, motivo="Borrador de marcador guardado")
                st.success("Borrador de marcador guardado. Seguirá aquí al volver.")
        with col_acc3:
            if borrador_m and st.button("🧹 Limpiar Borrador"):
                datos["borrador_semana"]["marcador_en_curso"] = None
                guardar_datos(datos, motivo="Borrador de marcador limpiado")
                st.rerun()

    if datos["partidos_semana"]:
        st.divider()
        st.markdown(f"### 📋 Partidos cargados en la Semana {datos['semana_actual']}")
        for idx, p in enumerate(datos["partidos_semana"]):
            ev = evaluar_marcador_sets(p["sets"], super_tb_ultimo_set=p.get("super_tb", False))
            st.write(
                f"**Partido {idx+1}:** {' y '.join(p['pareja_1'])} vs {' y '.join(p['pareja_2'])} "
                f"— Marcador: **{ev['marcador_str']}** ({ev['estado_txt']} | {ev['pts_1']} pts vs {ev['pts_2']} pts)"
            )

        col_btn1, col_btn2 = st.columns([2, 1])
        with col_btn1:
            if st.button("✅ Cerrar Semana y Actualizar Ranking Oficial", type="primary"):
                ok, msg = procesar_cierre_semana(datos)
                if ok:
                    st.success(msg)
                    st.rerun()
        with col_btn2:
            if st.button("↩️ Borrar Último Partido Cargado"):
                datos["partidos_semana"].pop()
                guardar_datos(datos, motivo="Último partido de la semana eliminado")
                st.rerun()


# ==============================================================================
# PESTAÑA 3: RANKING OFICIAL, REGLA DEL 50% Y REPORTES WHATSAPP (SEMANAL Y FINAL)
# ==============================================================================
with tab3:
    semanas_transcurridas = max(1, datos["semana_actual"] - 1)
    st.subheader(f"🏆 Tabla de Posiciones — Temporada {datos['temporada']} ({semanas_transcurridas} semanas cerradas)")

    oficiales = []
    en_capilla = []

    for j in datos["jugadores"]:
        semanas_exigibles = max(1, datos["semana_actual"] - j["semana_ingreso"])
        porc_asist = round((j["semanas_jugadas"] / semanas_exigibles) * 100, 1) if datos["semana_actual"] > 1 else 100.0

        fila = {
            "Jugador": j["nombre"],
            "Puntos Temporada": j["puntos"],
            "Semanas Jugadas": f"{j['semanas_jugadas']} / {semanas_exigibles}",
            "% Asistencia": f"{porc_asist}%",
            "Nivel Oculto (Elo)": j["elo"],
            "Estado": "✅ Oficial" if porc_asist >= 50.0 else "⚠️ Bajo 50% Asistencia",
        }
        if porc_asist >= 50.0:
            oficiales.append(fila)
        else:
            en_capilla.append(fila)

    oficiales.sort(key=lambda x: (x["Puntos Temporada"], x["Nivel Oculto (Elo)"]), reverse=True)
    en_capilla.sort(key=lambda x: x["Puntos Temporada"], reverse=True)

    st.markdown("#### 🥇 Zona Oficial (Asistencia ≥ 50% — Compiten por el Título)")
    if oficiales:
        df_of = pd.DataFrame(oficiales)
        df_of.index = range(1, len(df_of) + 1)
        st.dataframe(df_of, use_container_width=True)
    else:
        st.info("Aún no hay jugadores sobre el 50%.")

    if en_capilla:
        st.markdown("#### ⚠️ Zona en Capilla (Asistencia < 50% — Fuera del Ranking Final)")
        st.dataframe(pd.DataFrame(en_capilla), use_container_width=True, hide_index=True)

    if datos["quimica"]:
        mejor_par = max(datos["quimica"].items(), key=lambda x: x[1])
        if mejor_par[1] > 0:
            st.success(f"🔥 **Mejor Química de Pareja:** {mejor_par[0].replace('|', ' y ')} (+{mejor_par[1]} bono de sinergia)")

    st.divider()
    st.subheader("📲 Mensaje Semanal de Ranking para WhatsApp")
    lineas_ws = [f"🎾 *RANKING LIGA PÁDEL - TEMP {datos['temporada']} (SEMANA {semanas_transcurridas})* 🎾\n"]

    partidos_sem_cerrada = [
        p for p in datos.get("historial_partidos", [])
        if p.get("temporada") == datos["temporada"] and p.get("semana") == semanas_transcurridas
    ]
    if partidos_sem_cerrada:
        lineas_ws.append(f"*📋 RESULTADOS DE LA SEMANA {semanas_transcurridas}:*")
        for p in partidos_sem_cerrada:
            p1_txt = " y ".join(p["pareja_1"])
            p2_txt = " y ".join(p["pareja_2"])
            est = p.get("estado", "")
            if "Pareja 1" in est:
                res_linea = f"• *{p1_txt}* vencieron a *{p2_txt}* ({p['marcador']}) ➔ *+{p['pts_1']} pts vs +{p['pts_2']} pts*"
            elif "Pareja 2" in est:
                res_linea = f"• *{p2_txt}* vencieron a *{p1_txt}* ({p['marcador']}) ➔ *+{p['pts_2']} pts vs +{p['pts_1']} pts*"
            else:
                res_linea = f"• *{p1_txt}* empataron con *{p2_txt}* ({p['marcador']}) ➔ *+{p['pts_1']} pts vs +{p['pts_2']} pts*"
            lineas_ws.append(res_linea)
        lineas_ws.append("")

    lineas_ws.append("*🏆 RANKING OFICIAL (Asistencia ≥ 50%):*")
    for i, r in enumerate(oficiales, 1):
        medalla = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        lineas_ws.append(f"{medalla} *{r['Jugador']}* — {r['Puntos Temporada']} pts ({r['% Asistencia']} asist.)")

    if en_capilla:
        lineas_ws.append("\n*⚠️ EN CAPILLA (<50% Asistencia - ¡A ponerse al día!):*")
        for r in en_capilla:
            lineas_ws.append(f"🔸 {r['Jugador']} — {r['Puntos Temporada']} pts ({r['% Asistencia']} asist.)")

    st.code("\n".join(lineas_ws), language="markdown")

    partidos_t_actual = [p for p in datos.get("historial_partidos", []) if p.get("temporada") == datos["temporada"]]
    with st.expander("🏆 Ver / Copiar Mensaje de CIERRE DE TEMPORADA para WhatsApp"):
        st.caption("Este mensaje corona al Campeón, Podio, Dupla de Oro y muestra quiénes quedaron fuera por <50% de asistencia:")
        msg_final_vivo = generar_mensaje_cierre_temporada(
            datos["temporada"],
            semanas_transcurridas,
            oficiales,
            en_capilla,
            datos.get("quimica", {}),
            len(partidos_t_actual),
        )
        st.code(msg_final_vivo, language="markdown")


# ==============================================================================
# PESTAÑA 4: HISTORIAL DE PARTIDOS (TEMPORADA ACTUAL Y TEMPORADAS PASADAS)
# ==============================================================================
with tab4:
    st.subheader(f"📋 Registro de Partidos — Temporada Actual ({datos['temporada']})")
    partidos_temp_actual = [
        p for p in datos.get("historial_partidos", [])
        if p.get("temporada") == datos["temporada"]
    ]

    if partidos_temp_actual:
        filas_hist = []
        for p in reversed(partidos_temp_actual):
            filas_hist.append({
                "Semana": f"Semana {p['semana']}",
                "Pareja 1": " y ".join(p["pareja_1"]),
                "Marcador": p["marcador"],
                "Pareja 2": " y ".join(p["pareja_2"]),
                "Resultado": p.get("estado", ""),
                "Puntos (P1 vs P2)": f"{p['pts_1']} pts vs {p['pts_2']} pts",
            })
        st.dataframe(pd.DataFrame(filas_hist), use_container_width=True, hide_index=True)
    else:
        st.info("Aún no se han cerrado partidos en esta temporada.")

    st.divider()
    st.subheader("🏛️ Salón de la Fama y Resumen de Temporadas Pasadas")

    if datos.get("historial_temporadas"):
        for temp_arch in reversed(datos["historial_temporadas"]):
            num_t = temp_arch["temporada"]
            podio = temp_arch.get("podio", [])
            texto_podio = " | ".join([f"{i+1}° {jug['nombre']} ({jug['puntos']} pts)" for i, jug in enumerate(podio[:3])])

            with st.expander(f"🏆 Temporada {num_t} — Podio Oficial: {texto_podio if texto_podio else 'Sin clasificados'}", expanded=False):
                if temp_arch.get("mensaje_whatsapp"):
                    st.markdown("#### 📲 Mensaje de Cierre de Temporada (WhatsApp)")
                    st.code(temp_arch["mensaje_whatsapp"], language="markdown")

                st.markdown("#### 📊 Tabla Final de la Temporada")
                st.dataframe(pd.DataFrame(temp_arch["tabla_final"]), use_container_width=True, hide_index=True)

                partidos_t = [p for p in datos.get("historial_partidos", []) if p.get("temporada") == num_t]
                if partidos_t:
                    st.markdown(f"#### 🎾 Todos los Partidos de la Temporada {num_t} ({len(partidos_t)} encuentros)")
                    filas_pt = [{
                        "Semana": f"Semana {p['semana']}",
                        "Pareja 1": " y ".join(p["pareja_1"]),
                        "Marcador": p["marcador"],
                        "Pareja 2": " y ".join(p["pareja_2"]),
                        "Puntos": f"{p['pts_1']} vs {p['pts_2']}",
                    } for p in partidos_t]
                    st.dataframe(pd.DataFrame(filas_pt), use_container_width=True, hide_index=True)
    else:
        st.caption("Cuando cierres una temporada en la Pestaña 5, aquí quedará guardado su mensaje de WhatsApp, su podio, tabla final y todos sus partidos.")


# ==============================================================================
# PESTAÑA 5: ADMIN (NÓMINA, EXPORTAR/IMPORTAR CAMPEONATO, BACKUP Y SIMULADOR)
# ==============================================================================
with tab5:
    st.subheader("✏️ Editar Nómina Actual de Jugadores")
    st.caption("Si cambias el nombre de un jugador aquí y guardas, su historial de partidos y su química se actualizarán automáticamente.")

    df_nomina = pd.DataFrame(datos["jugadores"])
    df_nomina_edit = st.data_editor(
        df_nomina,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        disabled=["id"],
        column_config={
            "id": st.column_config.TextColumn("ID Interno"),
            "lado": st.column_config.SelectboxColumn("Lado", options=["Revés", "Drive", "Indiferente"], required=True),
        },
    )

    col_g1, col_g2 = st.columns([1, 1])
    with col_g1:
        if st.button("💾 Guardar Cambios en la Nómina"):
            mapa_id_antiguo = {j["id"]: j["nombre"] for j in datos["jugadores"] if "id" in j}
            nuevos_registros = df_nomina_edit.to_dict(orient="records")
            mapa_renombrados = {}
            for idx, reg in enumerate(nuevos_registros):
                if not reg.get("id") or pd.isna(reg.get("id")):
                    reg["id"] = f"jug_nuevo_{idx}_{random.randint(100,999)}"
                elif reg["id"] in mapa_id_antiguo and mapa_id_antiguo[reg["id"]] != reg["nombre"]:
                    mapa_renombrados[mapa_id_antiguo[reg["id"]]] = reg["nombre"]

            propagar_renombrado(datos, mapa_renombrados)
            datos["jugadores"] = nuevos_registros
            guardar_datos(datos, motivo="Nómina actualizada")
            st.success("¡Nómina actualizada (incluyendo historial y química)!")
            st.rerun()
    with col_g2:
        castigo_actual = st.number_input(
            "📉 Castigo de Elo semanal por no asistir a jugar (Inactividad):",
            min_value=0.0, max_value=25.0, value=float(datos.get("castigo_inactividad_elo", 5.0)), step=1.0,
        )
        if castigo_actual != datos.get("castigo_inactividad_elo", 5.0):
            datos["castigo_inactividad_elo"] = castigo_actual
            guardar_datos(datos, motivo="Castigo por inactividad actualizado")
            st.toast(f"Castigo por inactividad ajustado a -{castigo_actual} Elo por semana ausente.")

    st.divider()
    col_adm1, col_adm2 = st.columns(2)

    with col_adm1:
        st.subheader("👤 Incorporar Nuevo Jugador (Piso Mínimo de la Tabla)")
        nuevo_nombre = st.text_input("Nombre del nuevo amigo:")
        nuevo_lado = st.selectbox("Lado de juego:", ["Indiferente", "Revés", "Drive"])
        semilla_elo = st.selectbox("Nivel estimado en el grupo:", [
            ("Nivel Medio del grupo (1000 Elo)", 1000),
            ("Nivel Alto / Fuerte (1100 Elo)", 1100),
            ("Nivel En Desarrollo (900 Elo)", 900),
        ], format_func=lambda x: x[0])

        if st.button("➕ Agregar con Piso Mínimo"):
            nombres_actuales = [j["nombre"].lower() for j in datos["jugadores"]]
            if not nuevo_nombre.strip():
                st.error("Escribe un nombre válido.")
            elif nuevo_nombre.strip().lower() in nombres_actuales:
                st.error("Ese jugador ya existe en el grupo.")
            else:
                pts_iniciales = 0.0
                if datos["semana_actual"] > 1 and datos["jugadores"]:
                    puntajes_actuales = [j["puntos"] for j in datos["jugadores"]]
                    min_actual = min(puntajes_actuales) if puntajes_actuales else 0.0
                    pts_iniciales = round(min_actual * 0.85, 1)

                datos["jugadores"].append({
                    "id": f"jug_{len(datos['jugadores'])+1}_{random.randint(100,999)}",
                    "nombre": nuevo_nombre.strip(),
                    "lado": nuevo_lado,
                    "elo": float(semilla_elo[1]),
                    "puntos": pts_iniciales,
                    "semanas_jugadas": 0,
                    "semana_ingreso": datos["semana_actual"],
                    "calibracion": 3,
                })
                datos["borrador_semana"]["encuesta"] = _filas_encuesta_por_defecto(datos)
                guardar_datos(datos, motivo=f"Jugador {nuevo_nombre.strip()} agregado")
                st.success(f"¡{nuevo_nombre} incorporado con {pts_iniciales} pts iniciales!")
                st.rerun()

        st.divider()
        st.subheader("📤 Exportar / Importar Jugadores y Elo (Nuevo Campeonato)")
        st.caption("Exporta la nómina con su Elo calibrado (y puntos en 0) para partir un nuevo campeonato, o importa jugadores desde un archivo .json.")

        reset_pts_export = st.checkbox(
            "Reiniciar puntos y asistencia a 0 en el archivo exportado (recomendado para nuevo campeonato)",
            value=True,
        )
        export_payload = construir_export_jugadores_campeonato(datos, resetear_puntos_campeonato=reset_pts_export)
        st.download_button(
            label="⬇️ Exportar Jugadores y Elo (.json)",
            data=json.dumps(export_payload, ensure_ascii=False, indent=4),
            file_name=f"jugadores_elo_nuevo_campeonato_temp{datos['temporada']}.json",
            mime="application/json",
        )

        archivo_jugadores_subido = st.file_uploader("⬆️ Importar jugadores desde archivo .json:", type=["json"], key="upload_jugadores_camp")
        if archivo_jugadores_subido is not None:
            modo_import = st.radio(
                "¿Cómo quieres importar estos jugadores?",
                ["Agregar nuevos / actualizar Elo de existentes", "Reemplazar nómina actual por esta lista"],
                horizontal=False,
            )
            if st.button("📥 Confirmar Importación de Jugadores"):
                try:
                    raw_json = json.load(archivo_jugadores_subido)
                    jugs_imp = extraer_jugadores_desde_json(raw_json)
                    if not jugs_imp:
                        st.error("El archivo no contiene una lista válida de jugadores.")
                    else:
                        normalizados = []
                        for idx, item_j in enumerate(jugs_imp):
                            if not isinstance(item_j, dict) or not str(item_j.get("nombre", "")).strip():
                                continue
                            normalizados.append({
                                "id": item_j.get("id") or f"jug_imp_{idx+1}_{random.randint(100,999)}",
                                "nombre": str(item_j["nombre"]).strip(),
                                "lado": item_j.get("lado", "Indiferente") if item_j.get("lado", "Indiferente") in ["Revés", "Drive", "Indiferente"] else "Indiferente",
                                "elo": float(item_j.get("elo", 1000.0)),
                                "puntos": float(item_j.get("puntos", 0.0)),
                                "semanas_jugadas": int(item_j.get("semanas_jugadas", 0)),
                                "semana_ingreso": int(item_j.get("semana_ingreso", datos["semana_actual"])),
                                "calibracion": int(item_j.get("calibracion", 0)),
                            })

                        if not normalizados:
                            st.error("No se encontraron registros válidos con 'nombre' en el archivo.")
                        elif modo_import.startswith("Reemplazar"):
                            datos["jugadores"] = normalizados
                            datos["borrador_semana"]["encuesta"] = _filas_encuesta_por_defecto(datos)
                            guardar_datos(datos, motivo="Nómina reemplazada por importación")
                            st.success(f"¡Nómina reemplazada con {len(normalizados)} jugadores!")
                            st.rerun()
                        else:
                            existentes_por_nombre = {j["nombre"].lower(): j for j in datos["jugadores"]}
                            agregados = 0
                            actualizados = 0
                            for nj in normalizados:
                                clave_n = nj["nombre"].lower()
                                if clave_n in existentes_por_nombre:
                                    existentes_por_nombre[clave_n]["elo"] = nj["elo"]
                                    existentes_por_nombre[clave_n]["lado"] = nj["lado"]
                                    actualizados += 1
                                else:
                                    datos["jugadores"].append(nj)
                                    agregados += 1
                            datos["borrador_semana"]["encuesta"] = _filas_encuesta_por_defecto(datos)
                            guardar_datos(datos, motivo="Jugadores importados y actualizados")
                            st.success(f"¡Importación lista! {agregados} nuevos y {actualizados} actualizados en Elo/lado.")
                            st.rerun()
                except Exception as e:
                    st.error(f"No se pudo leer el archivo .json: {e}")

        st.divider()
        st.subheader("💾 Respaldo Completo de Seguridad (Backup)")
        json_str = json.dumps(datos, ensure_ascii=False, indent=4)
        st.download_button(
            label="⬇️ Descargar Respaldo Completo (.json)",
            data=json_str,
            file_name=f"respaldo_padel_temp{datos['temporada']}_sem{datos['semana_actual']}.json",
            mime="application/json",
        )
        archivo_subido = st.file_uploader("⬆️ Restaurar respaldo completo (.json):", type=["json"], key="upload_backup_completo")
        if archivo_subido is not None:
            if st.button("🔄 Confirmar Restauración de Backup"):
                datos_rest = json.load(archivo_subido)
                guardar_datos(asegurar_estructura(datos_rest), motivo="Restauración de respaldo completo")
                st.success("¡Respaldo restaurado con éxito!")
                st.rerun()

    with col_adm2:
        st.subheader("🧪 Simulador y Control de Temporada")
        if st.button("🎲 Simular 1 Semana Completa (Incluye ausentes con castigo Elo)"):
            disponibles = random.sample([j["nombre"] for j in datos["jugadores"]], k=min(7, len(datos["jugadores"])))
            salvavidas = disponibles[0]
            ocho = disponibles[:7] + [salvavidas]
            cancha_1 = ocho[:4]
            cancha_2 = ocho[4:8]

            datos["partidos_semana"] = []
            for cuatros in [cancha_1, cancha_2]:
                mejor_op = mejor_combinacion_4(datos, cuatros)[0]
                escenario = random.choice(["dos_sets", "cinco_sets", "super_tb", "inconcluso_empate"])
                if escenario == "dos_sets":
                    sets_sim = [
                        {"g1": 6, "g2": random.randint(2, 4)},
                        {"g1": 6, "g2": random.randint(2, 4)},
                        {"g1": 0, "g2": 0}, {"g1": 0, "g2": 0}, {"g1": 0, "g2": 0},
                    ]
                    stb_flag = False
                elif escenario == "cinco_sets":
                    sets_sim = [
                        {"g1": 6, "g2": 4},
                        {"g1": 3, "g2": 6},
                        {"g1": 6, "g2": 3},
                        {"g1": 4, "g2": 6},
                        {"g1": 6, "g2": 4},
                    ]
                    stb_flag = False
                elif escenario == "super_tb":
                    sets_sim = [
                        {"g1": 6, "g2": 4},
                        {"g1": 4, "g2": 6},
                        {"g1": 10, "g2": 7},
                        {"g1": 0, "g2": 0}, {"g1": 0, "g2": 0},
                    ]
                    stb_flag = True
                else:
                    sets_sim = [
                        {"g1": 6, "g2": 4},
                        {"g1": 4, "g2": 6},
                        {"g1": 3, "g2": 3},
                        {"g1": 0, "g2": 0}, {"g1": 0, "g2": 0},
                    ]
                    stb_flag = False

                datos["partidos_semana"].append({
                    "pareja_1": mejor_op["pareja_1"],
                    "pareja_2": mejor_op["pareja_2"],
                    "sets": sets_sim,
                    "super_tb": stb_flag,
                })
            ok, msg = procesar_cierre_semana(datos)
            st.success(msg)
            st.rerun()

        st.divider()
        if st.button("🏆 Cerrar Temporada Actual y Archivar en Historial"):
            semanas_tot = max(1, datos["semana_actual"] - 1)
            tabla_cierre = []
            podio_oficial = []
            oficiales_cierre = []
            capilla_cierre = []

            jugs_ord = sorted(datos["jugadores"], key=lambda x: (x["puntos"], x["elo"]), reverse=True)
            for j in jugs_ord:
                sem_ex = max(1, datos["semana_actual"] - j["semana_ingreso"])
                porc_a = round((j["semanas_jugadas"] / sem_ex) * 100, 1) if datos["semana_actual"] > 1 else 100.0
                es_of = porc_a >= 50.0
                fila_c = {
                    "Jugador": j["nombre"],
                    "Puntos Finales": j["puntos"],
                    "Puntos Temporada": j["puntos"],
                    "Asistencia": f"{j['semanas_jugadas']}/{sem_ex} ({porc_a}%)",
                    "% Asistencia": f"{porc_a}%",
                    "Elo al Cierre": j["elo"],
                    "Clasificación": "✅ Oficial" if es_of else "⚠️ Sin Asistencia Mínima",
                }
                tabla_cierre.append(fila_c)
                if es_of:
                    podio_oficial.append({"nombre": j["nombre"], "puntos": j["puntos"]})
                    oficiales_cierre.append(fila_c)
                else:
                    capilla_cierre.append(fila_c)

            partidos_temp_cerrada = [p for p in datos.get("historial_partidos", []) if p.get("temporada") == datos["temporada"]]
            msg_ws_cierre = generar_mensaje_cierre_temporada(
                datos["temporada"],
                semanas_tot,
                oficiales_cierre,
                capilla_cierre,
                datos.get("quimica", {}),
                len(partidos_temp_cerrada),
            )

            datos.setdefault("historial_temporadas", []).append({
                "temporada": datos["temporada"],
                "semanas_jugadas": semanas_tot,
                "podio": podio_oficial[:3],
                "tabla_final": tabla_cierre,
                "mensaje_whatsapp": msg_ws_cierre,
            })

            for j in datos["jugadores"]:
                j["puntos"] = 0.0
                j["semanas_jugadas"] = 0
                j["semana_ingreso"] = 1
            datos["temporada"] += 1
            datos["semana_actual"] = 1
            datos["partidos_semana"] = []
            datos["cartelera_sugerida"] = []
            datos["borrador_semana"]["encuesta"] = _filas_encuesta_por_defecto(datos)
            datos["borrador_semana"]["marcador_en_curso"] = None
            guardar_datos(datos, motivo=f"Cierre de temporada {datos['temporada'] - 1}")
            st.success("¡Temporada archivada con su mensaje final en la Pestaña 4 y nueva temporada iniciada en 0 puntos!")
            st.rerun()

        if st.button("🗑️ Resetear Todo de Fábrica"):
            cfg_gh = _obtener_config_github()
            if cfg_gh:
                try:
                    borrar_archivo_github(cfg_gh)
                except Exception:
                    pass
            if os.path.exists(ARCHIVO_DATOS):
                os.remove(ARCHIVO_DATOS)
            st.rerun()