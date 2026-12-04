import html
import random
import re
import time
import unicodedata
import pandas as pd
import streamlit as st
from streamlit_gsheets import GSheetsConnection

# --- CONFIGURACIÓN DE PÁGINA ---
st.set_page_config(
    page_title="Amigo Secreto 🎁",
    page_icon="🎁",
    layout="centered",
    initial_sidebar_state="collapsed",
)

# --- ENLACE A TU GOOGLE SHEET ---
SHEET_URL = "https://docs.google.com/spreadsheets/d/12tQaIKfalMhcKjv_Z6Ymw4rqdPY94GB6T6V2cyl4xC0/edit?usp=sharing"


# =====================================================================
# UTILIDADES DE NOMBRES Y MOTOR DE SORTEO (LIBRE Y POR FAMILIAS)
# =====================================================================

def _normalizar_texto(texto: str) -> str:
    """Convierte a minúsculas y elimina tildes/diacríticos."""
    sin_tildes = "".join(
        ch for ch in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(ch) != "Mn"
    )
    return " ".join(sin_tildes.split())


def parsear_lista_nombres(texto: str) -> list[str]:
    """
    Separa nombres escritos uno por línea, por comas, punto y coma
    o unidos con ' y ' / ' e ' (ej: 'Martín, Constanza y Ricardo').
    """
    if not texto or not texto.strip():
        return []
    partes = re.split(r"[\n,;]+|\s+[yYeE]\s+", texto)
    limpios: list[str] = []
    for p in partes:
        # Limpiar comillas o guiones iniciales de viñetas
        nombre = p.strip().strip('"').strip("'").lstrip("-•*").strip()
        if nombre:
            limpios.append(nombre)
    return limpios


def preparar_participantes_por_familias(
    bloques_familias: list[tuple[str, list[str]]],
    individuales: list[str] | None = None,
) -> tuple[list[str], dict[str, str | None]]:
    """
    Recibe una lista de (nombre_familia, integrantes) más opcionales individuales.
    - Si dos personas de DISTINTAS familias tienen el mismo nombre (ej. dos 'Martín'),
      les agrega automáticamente la etiqueta de su familia ('Martín (Díaz Cárcamo)')
      para que no fallen por duplicado y cada uno sepa cuál elegir en la lista.
    - Devuelve (lista_participantes, mapa_participante_a_id_familia).
    """
    registros: list[dict[str, str | None]] = []

    for idx_fam, (etiqueta_raw, miembros) in enumerate(bloques_familias, start=1):
        etiqueta = etiqueta_raw.strip() if etiqueta_raw and etiqueta_raw.strip() else f"Familia {idx_fam}"
        fam_id = f"fam_{idx_fam}"

        # Evitar duplicados exactos accidentales dentro de la misma caja de familia
        vistos_internos: set[str] = set()
        for m in miembros:
            clave = _normalizar_texto(m)
            if not clave or clave in vistos_internos:
                continue
            vistos_internos.add(clave)
            registros.append({
                "nombre_base": m.strip(),
                "clave": clave,
                "fam_id": fam_id,
                "etiqueta": etiqueta,
            })

    if individuales:
        vistos_ind: set[str] = set()
        for m in individuales:
            clave = _normalizar_texto(m)
            if not clave or clave in vistos_ind:
                continue
            vistos_ind.add(clave)
            registros.append({
                "nombre_base": m.strip(),
                "clave": clave,
                "fam_id": None,
                "etiqueta": "Individual",
            })

    # Contar cuántas veces aparece cada nombre normalizado en total
    conteo_claves: dict[str, int] = {}
    for reg in registros:
        c = str(reg["clave"])
        conteo_claves[c] = conteo_claves.get(c, 0) + 1

    participantes_finales: list[str] = []
    grupo_por_participante: dict[str, str | None] = {}
    nombres_usados: set[str] = set()

    for reg in registros:
        base = str(reg["nombre_base"])
        clave = str(reg["clave"])
        etiqueta = str(reg["etiqueta"])
        fam_id = reg["fam_id"]

        if conteo_claves[clave] > 1:
            candidato = f"{base} ({etiqueta})"
        else:
            candidato = base

        # Garantizar unicidad absoluta por si dos grupos tuvieran exactamente la misma etiqueta
        sufijo = 2
        nombre_unico = candidato
        while _normalizar_texto(nombre_unico) in nombres_usados:
            nombre_unico = f"{candidato} {sufijo}"
            sufijo += 1

        nombres_usados.add(_normalizar_texto(nombre_unico))
        participantes_finales.append(nombre_unico)
        grupo_por_participante[nombre_unico] = fam_id

    return participantes_finales, grupo_por_participante


def _pareja_permitida(
    giver: str,
    receiver: str,
    grupo_por_persona: dict[str, str | None],
) -> bool:
    if giver == receiver:
        return False
    g_fam = grupo_por_persona.get(giver)
    r_fam = grupo_por_persona.get(receiver)
    if g_fam is not None and r_fam is not None and g_fam == r_fam:
        return False
    return True


def _resolver_backtracking_aleatorio(
    givers: list[str],
    receivers: list[str],
    opciones: dict[str, list[str]],
) -> dict[str, str] | None:
    """Búsqueda exacta aleatoria (MRV) sin riesgo de bucles infinitos."""
    usados: set[str] = set()
    resultado: dict[str, str] = {}

    def backtrack(restantes: list[str]) -> bool:
        if not restantes:
            return True
        actual = min(restantes, key=lambda g: sum(1 for r in opciones[g] if r not in usados))
        candidatos = [r for r in opciones[actual] if r not in usados]
        random.shuffle(candidatos)

        nuevos_restantes = [g for g in restantes if g != actual]
        for r in candidatos:
            resultado[actual] = r
            usados.add(r)
            if backtrack(nuevos_restantes):
                return True
            usados.remove(r)
            del resultado[actual]
        return False

    if len(set(receivers)) != len(givers):
        return None
    return resultado if backtrack(givers) else None


def realizar_sorteo(
    names: list[str],
    grupo_por_persona: dict[str, str | None] | None = None,
) -> pd.DataFrame:
    """
    Realiza el sorteo respetando:
    1. Condicional clásico: Flores -> Lucho siempre (si ambos están y no son del mismo grupo bloqueado).
    2. Nadie puede salir consigo mismo.
    3. Si se definió grupo_por_persona, nadie puede salir con alguien de su misma familia/grupo.
    """
    grupos = grupo_por_persona or {n: None for n in names}
    givers = names.copy()
    receivers = names.copy()
    assignment: dict[str, str] = {}

    # --- CONDICIONAL ESPECIAL: Flores -> Lucho ---
    flores_match = next((n for n in names if _normalizar_texto(n) == "flores"), None)
    lucho_match = next((n for n in names if _normalizar_texto(n) == "lucho"), None)

    if (
        flores_match
        and lucho_match
        and flores_match != lucho_match
        and _pareja_permitida(flores_match, lucho_match, grupos)
    ):
        assignment[flores_match] = lucho_match
        givers.remove(flores_match)
        receivers.remove(lucho_match)

    opciones: dict[str, list[str]] = {
        g: [r for r in receivers if _pareja_permitida(g, r, grupos)]
        for g in givers
    }

    if any(len(opts) == 0 for opts in opciones.values()):
        raise ValueError(
            "No hay suficientes personas de otras familias para completar el sorteo. "
            "Asegúrate de agregar al menos 2 familias y que ninguna familia supere la mitad del total de participantes."
        )

    # 1. Muestreo aleatorio uniforme rápido
    exito = False
    for _ in range(2500):
        random.shuffle(receivers)
        if all(_pareja_permitida(g, r, grupos) for g, r in zip(givers, receivers)):
            for g, r in zip(givers, receivers):
                assignment[g] = r
            exito = True
            break

    # 2. Respaldo exacto por backtracking si hace falta
    if not exito:
        solucion = _resolver_backtracking_aleatorio(givers, receivers, opciones)
        if solucion is None:
            raise ValueError(
                "No es posible cruzar a los participantes sin repetir familia porque un grupo "
                "tiene demasiados integrantes respecto al total. Agrega las demás familias o más participantes."
            )
        assignment.update(solucion)

    filas = [(nombre, assignment[nombre], False) for nombre in names]
    return pd.DataFrame(filas, columns=["Participante", "Amigo", "Visto"])


# =====================================================================
# ESTILOS VISUALES (DISEÑO FESTIVO MODERNO & GLASSMORPHISM)
# =====================================================================
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@500;600;700;800&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap');

    .stApp {
        background:
            radial-gradient(circle at 15% 10%, rgba(185, 28, 48, 0.34) 0%, transparent 45%),
            radial-gradient(circle at 85% 15%, rgba(16, 122, 87, 0.28) 0%, transparent 45%),
            radial-gradient(circle at 50% 95%, rgba(217, 155, 56, 0.14) 0%, transparent 50%),
            linear-gradient(160deg, #0b101b 0%, #151221 50%, #0d171a 100%);
        color: #f8fafc;
        font-family: 'Plus Jakarta Sans', sans-serif;
    }

    .stApp::before {
        content: "";
        position: fixed;
        inset: 0;
        pointer-events: none;
        background-image:
            radial-gradient(2px 2px at 40px 60px, rgba(255, 255, 255, 0.35), transparent),
            radial-gradient(1.5px 1.5px at 140px 150px, rgba(246, 201, 103, 0.4), transparent),
            radial-gradient(2px 2px at 260px 90px, rgba(255, 255, 255, 0.25), transparent),
            radial-gradient(1.5px 1.5px at 340px 230px, rgba(255, 255, 255, 0.3), transparent);
        background-size: 380px 320px;
        opacity: 0.65;
        z-index: 0;
    }

    .block-container {
        padding-top: 2.2rem !important;
        padding-bottom: 3.5rem !important;
        max-width: 780px !important;
    }

    h1, h2, h3, h4 {
        font-family: 'Outfit', sans-serif !important;
        color: #ffffff !important;
        letter-spacing: -0.02em;
    }

    p, label, .stMarkdown {
        color: #e2e8f0;
    }

    /* --- HERO CABECERA --- */
    .hero-wrapper {
        text-align: center;
        padding: 0.8rem 1rem 1.8rem 1rem;
        margin-bottom: 0.6rem;
    }
    .hero-badge {
        display: inline-block;
        padding: 6px 16px;
        border-radius: 999px;
        background: rgba(246, 201, 103, 0.14);
        border: 1px solid rgba(246, 201, 103, 0.4);
        color: #f6c967 !important;
        font-size: 0.78rem;
        font-weight: 700;
        letter-spacing: 0.1em;
        text-transform: uppercase;
        margin-bottom: 0.85rem;
    }
    .hero-title {
        font-family: 'Outfit', sans-serif;
        font-size: clamp(2.2rem, 5vw, 3.2rem);
        font-weight: 800;
        line-height: 1.12;
        margin: 0 0 0.55rem 0;
        background: linear-gradient(135deg, #ffffff 15%, #fde68a 60%, #f59e0b 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        filter: drop-shadow(0 6px 18px rgba(0, 0, 0, 0.45));
    }
    .hero-subtitle {
        color: #cbd5e1 !important;
        font-size: 1rem;
        max-width: 520px;
        margin: 0 auto;
        line-height: 1.5;
    }

    /* --- CONTENEDORES GLASSMORPHISM --- */
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: rgba(22, 28, 42, 0.76) !important;
        backdrop-filter: blur(18px);
        -webkit-backdrop-filter: blur(18px);
        border: 1px solid rgba(255, 255, 255, 0.12) !important;
        border-radius: 20px !important;
        padding: 1.35rem 1.45rem !important;
        box-shadow: 0 18px 42px rgba(0, 0, 0, 0.42) !important;
    }

    /* Sub-tarjetas anidadas (tarjetas de cada familia) */
    div[data-testid="stVerticalBlockBorderWrapper"] div[data-testid="stVerticalBlockBorderWrapper"] {
        background: rgba(13, 18, 30, 0.65) !important;
        border: 1px solid rgba(246, 201, 103, 0.22) !important;
        border-radius: 15px !important;
        padding: 1rem 1.15rem !important;
        box-shadow: 0 6px 18px rgba(0, 0, 0, 0.25) !important;
        margin-bottom: 0.4rem !important;
    }

    /* --- PASOS GUÍA --- */
    .steps-row {
        display: flex;
        gap: 10px;
        flex-wrap: wrap;
        margin-bottom: 1.1rem;
    }
    .step-pill {
        flex: 1 1 160px;
        background: rgba(255, 255, 255, 0.05);
        border: 1px solid rgba(255, 255, 255, 0.09);
        border-radius: 12px;
        padding: 10px 13px;
        font-size: 0.84rem;
        color: #e2e8f0;
    }
    .step-pill strong {
        display: block;
        color: #f6c967;
        font-size: 0.76rem;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        margin-bottom: 2px;
    }

    /* --- INPUTS, TEXTAREAS Y SELECTBOX --- */
    .stTextInput label, .stTextArea label, .stSelectbox label {
        color: #f1f5f9 !important;
        font-weight: 600 !important;
        font-size: 0.92rem !important;
    }

    .stTextInput input, .stTextArea textarea {
        background-color: rgba(15, 20, 32, 0.9) !important;
        color: #f8fafc !important;
        border: 1px solid rgba(255, 255, 255, 0.18) !important;
        border-radius: 12px !important;
        font-size: 0.95rem !important;
        transition: border-color 0.2s ease, box-shadow 0.2s ease;
    }
    .stTextInput input:focus, .stTextArea textarea:focus {
        border-color: #f6c967 !important;
        box-shadow: 0 0 0 2px rgba(246, 201, 103, 0.22) !important;
    }
    .stTextInput input::placeholder, .stTextArea textarea::placeholder {
        color: #64748b !important;
    }

    div[data-baseweb="select"] > div {
        background-color: rgba(15, 20, 32, 0.9) !important;
        color: #f8fafc !important;
        border: 1px solid rgba(255, 255, 255, 0.2) !important;
        border-radius: 12px !important;
        min-height: 46px !important;
    }
    div[data-baseweb="select"] span {
        color: #f8fafc !important;
    }
    div[data-baseweb="select"] svg {
        fill: #f6c967 !important;
    }
    div[data-baseweb="popover"], div[data-baseweb="menu"], ul[role="listbox"] {
        background-color: #161d2f !important;
        border: 1px solid rgba(255, 255, 255, 0.14) !important;
        border-radius: 12px !important;
    }
    li[role="option"] {
        color: #f1f5f9 !important;
    }
    li[role="option"]:hover, li[aria-selected="true"] {
        background-color: rgba(246, 201, 103, 0.16) !important;
        color: #fde68a !important;
    }

    /* --- BOTONES PRIMARIOS Y SECUNDARIOS --- */
    .stButton > button[kind="primary"], .stButton > button {
        background: linear-gradient(135deg, #15803d 0%, #0d9488 100%) !important;
        color: #ffffff !important;
        border: 1px solid rgba(255, 255, 255, 0.22) !important;
        border-radius: 12px !important;
        padding: 0.62rem 1.2rem !important;
        font-weight: 700 !important;
        font-size: 0.96rem !important;
        box-shadow: 0 8px 20px rgba(16, 185, 129, 0.22) !important;
        transition: transform 0.15s ease, box-shadow 0.2s ease, filter 0.2s ease !important;
    }
    .stButton > button[kind="secondary"] {
        background: rgba(30, 41, 59, 0.85) !important;
        color: #fde68a !important;
        border: 1px solid rgba(246, 201, 103, 0.45) !important;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25) !important;
    }
    .stButton > button:hover {
        transform: translateY(-1px);
        filter: brightness(1.08);
        border-color: rgba(246, 201, 103, 0.75) !important;
    }

    /* --- ETIQUETAS Y RESÚMENES --- */
    .mode-banner {
        background: rgba(246, 201, 103, 0.1);
        border: 1px solid rgba(246, 201, 103, 0.32);
        border-radius: 12px;
        padding: 11px 15px;
        font-size: 0.88rem;
        color: #fde68a;
        margin: 0.5rem 0 1rem 0;
        line-height: 1.45;
    }

    .summary-pill-bar {
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
        background: rgba(16, 185, 129, 0.1);
        border: 1px solid rgba(16, 185, 129, 0.3);
        border-radius: 12px;
        padding: 10px 14px;
        margin: 0.7rem 0 1rem 0;
        font-size: 0.88rem;
        color: #d1fae5;
    }

    .privacy-callout {
        background: rgba(56, 189, 248, 0.1);
        border: 1px solid rgba(56, 189, 248, 0.3);
        border-radius: 12px;
        padding: 12px 15px;
        font-size: 0.9rem;
        color: #e0f2fe;
        margin: 0.75rem 0 1rem 0;
        text-align: center;
    }

    .locked-callout {
        background: rgba(245, 158, 11, 0.12);
        border: 1px solid rgba(245, 158, 11, 0.38);
        border-radius: 14px;
        padding: 16px 18px;
        color: #fef3c7;
        text-align: center;
        margin-top: 0.75rem;
        font-size: 0.94rem;
    }

    /* --- TARJETA DE REVELACIÓN --- */
    @keyframes popReveal {
        0% { opacity: 0; transform: scale(0.94) translateY(8px); }
        100% { opacity: 1; transform: scale(1) translateY(0); }
    }
    .secret-result {
        animation: popReveal 0.38s cubic-bezier(0.16, 1, 0.3, 1);
        background: linear-gradient(145deg, rgba(30, 41, 59, 0.95), rgba(17, 24, 39, 0.98));
        border: 2px solid rgba(246, 201, 103, 0.65);
        box-shadow: 0 0 35px rgba(246, 201, 103, 0.2), inset 0 0 24px rgba(246, 201, 103, 0.06);
        padding: 28px 22px;
        border-radius: 18px;
        text-align: center;
        margin: 1rem 0 0.75rem 0;
    }
    .secret-label {
        font-size: 0.85rem;
        text-transform: uppercase;
        letter-spacing: 0.12em;
        color: #cbd5e1;
        margin-bottom: 10px;
    }
    .secret-name {
        font-family: 'Outfit', sans-serif;
        font-size: clamp(2rem, 6vw, 2.75rem);
        font-weight: 800;
        color: #fde68a;
        text-shadow: 0 0 22px rgba(251, 191, 36, 0.45);
        margin: 6px 0 12px 0;
        word-break: break-word;
    }
    .secret-footer {
        font-size: 0.83rem;
        color: #94a3b8;
    }

    /* --- PROGRESO Y TARJETAS DE ESTADO --- */
    .progress-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 8px;
        font-size: 0.9rem;
        color: #cbd5e1;
    }
    .progress-track {
        width: 100%;
        height: 10px;
        background: rgba(255, 255, 255, 0.09);
        border-radius: 999px;
        overflow: hidden;
        margin-bottom: 4px;
    }
    .progress-fill {
        height: 100%;
        background: linear-gradient(90deg, #10b981, #f6c967);
        border-radius: 999px;
        transition: width 0.4s ease;
    }

    .status-card {
        display: flex;
        align-items: center;
        gap: 11px;
        background: rgba(22, 28, 42, 0.72);
        border: 1px solid rgba(255, 255, 255, 0.1);
        padding: 12px 14px;
        border-radius: 14px;
        margin-bottom: 11px;
    }
    .status-card.done {
        border-left: 4px solid #10b981;
    }
    .status-card.pending {
        border-left: 4px solid #f59e0b;
    }
    .avatar-circle {
        width: 36px;
        height: 36px;
        min-width: 36px;
        border-radius: 50%;
        display: flex;
        align-items: center;
        justify-content: center;
        font-family: 'Outfit', sans-serif;
        font-weight: 700;
        font-size: 0.9rem;
        color: #ffffff;
    }
    .avatar-done {
        background: linear-gradient(135deg, #059669, #10b981);
    }
    .avatar-pending {
        background: linear-gradient(135deg, #475569, #334155);
    }
    .participant-info {
        overflow: hidden;
        line-height: 1.28;
    }
    .participant-name {
        font-weight: 600;
        font-size: 0.92rem;
        color: #f8fafc;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    .participant-badge {
        font-size: 0.77rem;
        font-weight: 600;
    }
    .badge-done {
        color: #34d399;
    }
    .badge-pending {
        color: #fbbf24;
    }

    div[data-testid="stExpander"] {
        background: rgba(22, 28, 42, 0.62) !important;
        border: 1px solid rgba(255, 255, 255, 0.1) !important;
        border-radius: 14px !important;
        margin-top: 1.5rem;
    }
    div[data-testid="stExpander"] summary p {
        color: #cbd5e1 !important;
        font-weight: 600 !important;
    }
    div[data-testid="stExpander"] svg {
        fill: #cbd5e1 !important;
    }
    </style>

    <div class="hero-wrapper">
        <div class="hero-badge">✨ Sorteo Interactivo ✨</div>
        <div class="hero-title">🎁 Amigo Secreto</div>
        <div class="hero-subtitle">
            Descubre a quién te toca regalar de forma rápida, secreta y sin repeticiones.
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)


def _iniciales(nombre: str) -> str:
    limpio = re.sub(r"\([^)]*\)", "", nombre).strip()
    if not limpio:
        limpio = nombre.strip()
    partes = [p for p in limpio.split() if p]
    if not partes:
        return "?"
    if len(partes) == 1:
        return partes[0][:2].upper()
    return (partes[0][0] + partes[-1][0]).upper()


# --- CONEXIÓN A GOOGLE SHEETS ---
conn = st.connection("gsheets", type=GSheetsConnection)


def cargar_datos() -> pd.DataFrame:
    try:
        try:
            df_leido = conn.read(spreadsheet=SHEET_URL, worksheet="Hoja1", ttl=0)
        except Exception:
            df_leido = conn.read(spreadsheet=SHEET_URL, worksheet="Hoja 1", ttl=0)

        if df_leido is None or df_leido.empty or "Participante" not in df_leido.columns:
            return pd.DataFrame(columns=["Participante", "Amigo", "Visto"])

        df_leido = df_leido.dropna(subset=["Participante"])
        df_leido = df_leido[df_leido["Participante"].astype(str).str.strip() != ""]
        return df_leido.reset_index(drop=True)
    except Exception:
        return pd.DataFrame(columns=["Participante", "Amigo", "Visto"])


def guardar_datos(df: pd.DataFrame) -> None:
    # Rellenar con filas vacías debajo para sobrescribir cualquier fila residual en Google Sheets
    total_objetivo = max(len(df) + 5, 60)
    filas_extra = total_objetivo - len(df)
    if filas_extra > 0:
        relleno = pd.DataFrame(
            [{"Participante": "", "Amigo": "", "Visto": ""} for _ in range(filas_extra)],
            columns=["Participante", "Amigo", "Visto"],
        )
        df_escritura = pd.concat([df, relleno], ignore_index=True)
    else:
        df_escritura = df

    try:
        conn.update(spreadsheet=SHEET_URL, worksheet="Hoja1", data=df_escritura)
    except Exception:
        conn.update(spreadsheet=SHEET_URL, worksheet="Hoja 1", data=df_escritura)
    st.cache_data.clear()


# =====================================================================
# FLUJO PRINCIPAL DE LA APLICACIÓN
# =====================================================================
df = cargar_datos()
juego_iniciado = not df.empty and "Participante" in df.columns and len(df) > 0

if not juego_iniciado:
    # Estado de interfaz para el modo por familias
    if "modo_por_familias" not in st.session_state:
        st.session_state["modo_por_familias"] = False
    if "family_ids" not in st.session_state:
        st.session_state["family_ids"] = [1, 2]
    if "next_family_id" not in st.session_state:
        st.session_state["next_family_id"] = 3

    with st.container(border=True):
        col_titulo, col_modo = st.columns([1.25, 1])
        with col_titulo:
            st.markdown("### 🛠️ Configurar Nuevo Sorteo")
        with col_modo:
            if not st.session_state["modo_por_familias"]:
                if st.button(
                    "👨‍👩‍👧‍👦 Restringir por Familias",
                    type="secondary",
                    use_container_width=True,
                ):
                    st.session_state["modo_por_familias"] = True
                    st.rerun()
            else:
                if st.button(
                    "↩️ Cambiar a Sorteo Libre",
                    type="secondary",
                    use_container_width=True,
                ):
                    st.session_state["modo_por_familias"] = False
                    st.rerun()

        # -------------------------------------------------------------
        # MODO A: SORTEO LIBRE (SIN RESTRICCIÓN DE FAMILIAS)
        # -------------------------------------------------------------
        if not st.session_state["modo_por_familias"]:
            st.markdown(
                """
                <div class="steps-row">
                    <div class="step-pill">
                        <strong>Paso 1</strong>
                        Escribe a los participantes
                    </div>
                    <div class="step-pill">
                        <strong>Paso 2</strong>
                        Genera el sorteo al azar
                    </div>
                    <div class="step-pill">
                        <strong>Paso 3</strong>
                        Comparte el link con el grupo
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            input_names = st.text_area(
                "Participantes (uno por línea o separados por coma):",
                height=180,
                placeholder="Ejemplo:\nMartín\nDiego\nCatalina\nSebastián",
            )

            if st.button("🎲 Realizar Sorteo y Guardar", type="primary", use_container_width=True):
                names_list = parsear_lista_nombres(input_names)

                vistos_norm: set[str] = set()
                duplicados: list[str] = []
                for n in names_list:
                    clave = _normalizar_texto(n)
                    if clave in vistos_norm and n not in duplicados:
                        duplicados.append(n)
                    vistos_norm.add(clave)

                if len(names_list) < 3:
                    st.error("⚠️ Debes ingresar al menos 3 participantes para iniciar el sorteo.")
                elif duplicados:
                    st.error(
                        f"⚠️ Hay nombres repetidos ({', '.join(duplicados)}). "
                        "Agrégales una inicial o apellido para diferenciarlos, o usa el botón '👨‍👩‍👧‍👦 Restringir por Familias'."
                    )
                else:
                    try:
                        with st.spinner("Mezclando sobres y guardando sorteo..."):
                            nuevo_df = realizar_sorteo(names_list)
                            guardar_datos(nuevo_df)
                        st.session_state.pop("recien_revelado", None)
                        st.success("✅ ¡Sorteo creado con éxito!")
                        time.sleep(0.8)
                        st.rerun()
                    except ValueError as err:
                        st.error(f"⚠️ {err}")

        # -------------------------------------------------------------
        # MODO B: INGRESO POR FAMILIAS / GRUPOS (EVITA CRUCES INTERNOS)
        # -------------------------------------------------------------
        else:
            st.markdown(
                """
                <div class="mode-banner">
                    👨‍👩‍👧‍👦 <strong>Modo por Familias activo:</strong> Los integrantes de una misma familia
                    <strong>no podrán tocarse entre sí</strong>. Si dos personas de distintas familias se llaman
                    igual (ej. <em>Martín</em>), el sistema les agregará automáticamente el nombre de su familia.
                </div>
                """,
                unsafe_allow_html=True,
            )

            bloques_actuales: list[tuple[str, list[str]]] = []
            id_a_eliminar: int | None = None

            for idx, fid in enumerate(st.session_state["family_ids"], start=1):
                with st.container(border=True):
                    c_head, c_del = st.columns([5, 1])
                    with c_head:
                        nombre_fam = st.text_input(
                            f"Nombre de la Familia o Grupo #{idx}",
                            placeholder=f"Ej: Familia {idx}",
                            key=f"fam_nombre_{fid}",
                        )
                    with c_del:
                        st.markdown("<div style='height: 1.72rem;'></div>", unsafe_allow_html=True)
                        if len(st.session_state["family_ids"]) > 2:
                            if st.button("🗑️", key=f"del_fam_{fid}", help="Quitar esta familia", type="secondary"):
                                id_a_eliminar = fid

                    miembros_txt = st.text_area(
                        "Integrantes (separados por coma, 'y' o uno por línea):",
                        height=88,
                        placeholder="Ej: Martín, Constanza y Ricardo",
                        key=f"fam_miembros_{fid}",
                    )
                    miembros_parsed = parsear_lista_nombres(miembros_txt)
                    if miembros_parsed:
                        bloques_actuales.append((nombre_fam, miembros_parsed))

            if id_a_eliminar is not None:
                st.session_state["family_ids"].remove(id_a_eliminar)
                st.session_state.pop(f"fam_nombre_{id_a_eliminar}", None)
                st.session_state.pop(f"fam_miembros_{id_a_eliminar}", None)
                st.rerun()

            if st.button("➕ Agregar otra familia", type="secondary", use_container_width=True):
                nuevo_id = st.session_state["next_family_id"]
                st.session_state["family_ids"].append(nuevo_id)
                st.session_state["next_family_id"] = nuevo_id + 1
                st.rerun()

            with st.expander("👤 ¿Hay participantes individuales sin familia? (Opcional)"):
                indiv_txt = st.text_area(
                    "Participantes sin restricción de grupo (uno por línea o separados por coma):",
                    height=80,
                    placeholder="Ej: Amigos o familiares que asisten solos",
                    key="participantes_individuales",
                )
            indiv_parsed = parsear_lista_nombres(indiv_txt)

            participantes_previos, mapa_grupos = preparar_participantes_por_familias(
                bloques_actuales, indiv_parsed
            )

            st.markdown(
                f"""
                <div class="summary-pill-bar">
                    <span>🏠 <strong>{len(bloques_actuales)}</strong> familia(s) con integrantes</span>
                    <span>👥 <strong>{len(participantes_previos)}</strong> participante(s) en total</span>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if st.button("🎲 Realizar Sorteo por Familias y Guardar", type="primary", use_container_width=True):
                if len(participantes_previos) < 3:
                    st.error("⚠️ Ingresa al menos 3 participantes en total antes de realizar el sorteo.")
                elif len(bloques_actuales) == 1 and not indiv_parsed:
                    st.error(
                        "⚠️ Solo ingresaste 1 familia. Usa el botón '➕ Agregar otra familia' para añadir "
                        "al resto de las familias antes de sortear."
                    )
                else:
                    try:
                        with st.spinner("Sorteando sin cruzar integrantes de la misma familia..."):
                            nuevo_df = realizar_sorteo(participantes_previos, mapa_grupos)
                            guardar_datos(nuevo_df)
                        st.session_state.pop("recien_revelado", None)
                        st.success("✅ ¡Sorteo familiar creado con éxito!")
                        time.sleep(0.8)
                        st.rerun()
                    except ValueError as err:
                        st.error(f"⚠️ {err}")

else:
    participantes = [str(p) for p in df["Participante"].tolist()]
    if df["Visto"].dtype == object:
        df["Visto"] = df["Visto"].map(
            {"TRUE": True, "FALSE": False, "True": True, "False": False, True: True, False: False}
        )
    df["Visto"] = df["Visto"].fillna(False).astype(bool)
    estado_visto: dict[str, bool] = dict(zip(participantes, df["Visto"]))

    # --- TARJETA PRINCIPAL: DESCUBRIR AMIGO SECRETO ---
    with st.container(border=True):
        st.markdown(
            "<h3 style='text-align: center; margin-bottom: 0.4rem;'>🔍 Descubre tu Amigo Secreto</h3>",
            unsafe_allow_html=True,
        )
        st.markdown(
            "<p style='text-align: center; color: #94a3b8; font-size: 0.92rem; margin-bottom: 1.1rem;'>"
            "Busca tu nombre en la lista para abrir tu sobre secreto."
            "</p>",
            unsafe_allow_html=True,
        )

        opcion_default = "Selecciona tu nombre..."
        usuario = st.selectbox(
            "👤 ¿Quién eres?",
            [opcion_default] + participantes,
            key="selector_participante",
        )

        revelado_actual = st.session_state.get("recien_revelado")
        if revelado_actual and revelado_actual[0] != usuario:
            st.session_state.pop("recien_revelado", None)
            revelado_actual = None

        if usuario != opcion_default:
            fila_usuario = df[df["Participante"].astype(str) == usuario].iloc[0]
            ya_lo_vio = bool(fila_usuario["Visto"])

            if revelado_actual and revelado_actual[0] == usuario:
                if st.session_state.pop("mostrar_globos", False):
                    st.balloons()
                amigo_seguro = html.escape(str(revelado_actual[1]))
                st.markdown(
                    f"""
                    <div class="secret-result">
                        <div class="secret-label">🤫 Tu Amigo Secreto es</div>
                        <div class="secret-name">✨ {amigo_seguro} ✨</div>
                        <div class="secret-footer">
                            Guarda bien el secreto. Cuando termines, oculta esta pantalla.
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                if st.button("🙈 Ya lo memoricé, ocultar resultado", type="secondary", use_container_width=True):
                    st.session_state.pop("recien_revelado", None)
                    st.rerun()

            elif ya_lo_vio:
                usuario_seguro = html.escape(usuario)
                st.markdown(
                    f"""
                    <div class="locked-callout">
                        🔒 <strong>{usuario_seguro}</strong>, tu sobre secreto ya fue abierto anteriormente.<br>
                        <span style="font-size: 0.85rem; opacity: 0.88;">
                            Por privacidad del juego, cada participante solo puede ver su resultado una vez.
                        </span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    """
                    <div class="privacy-callout">
                        👀 Asegúrate de que nadie esté mirando tu pantalla.
                        <strong>Solo podrás abrir tu sobre una vez.</strong>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                if st.button("🎁 ¡Abrir mi Sobre Secreto!", type="primary", use_container_width=True):
                    amigo_secreto = str(fila_usuario["Amigo"])
                    idx = df.index[df["Participante"].astype(str) == usuario].tolist()[0]
                    df.at[idx, "Visto"] = True
                    guardar_datos(df)

                    estado_visto[usuario] = True
                    st.session_state["recien_revelado"] = (usuario, amigo_secreto)
                    st.session_state["mostrar_globos"] = True
                    st.rerun()

    # --- SECCIÓN PROGRESO Y ESTADO DEL GRUPO ---
    st.markdown("<div style='height: 1.2rem;'></div>", unsafe_allow_html=True)

    total_p = len(estado_visto)
    vistos_p = sum(1 for v in estado_visto.values() if v)
    pendientes_p = total_p - vistos_p
    porcentaje = int(round((vistos_p / total_p) * 100)) if total_p > 0 else 0

    with st.container(border=True):
        st.markdown("### 📊 Estado del Grupo")
        st.markdown(
            f"""
            <div class="progress-header">
                <span><strong>{vistos_p} de {total_p}</strong> han abierto su sobre ({porcentaje}%)</span>
                <span>⏳ {pendientes_p} pendiente{"s" if pendientes_p != 1 else ""}</span>
            </div>
            <div class="progress-track">
                <div class="progress-fill" style="width: {porcentaje}%;"></div>
            </div>
            <div style="height: 0.9rem;"></div>
            """,
            unsafe_allow_html=True,
        )

        cols = st.columns(3)
        for i, (nombre, visto) in enumerate(estado_visto.items()):
            col = cols[i % 3]
            nombre_html = html.escape(nombre)
            ini_html = html.escape(_iniciales(nombre))
            card_cls = "done" if visto else "pending"
            av_cls = "avatar-done" if visto else "avatar-pending"
            badge_cls = "badge-done" if visto else "badge-pending"
            badge_txt = "✅ Listo" if visto else "⏳ Pendiente"

            col.markdown(
                f"""
                <div class="status-card {card_cls}">
                    <div class="avatar-circle {av_cls}">{ini_html}</div>
                    <div class="participant-info">
                        <div class="participant-name" title="{nombre_html}">{nombre_html}</div>
                        <div class="participant-badge {badge_cls}">{badge_txt}</div>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    # --- SECCIÓN ADMINISTRACIÓN ---
    with st.expander("⚙️ Administrar / Reiniciar Sorteo"):
        st.markdown(
            "<p style='color: #fca5a5; font-size: 0.9rem;'>"
            "⚠️ <strong>Zona de peligro:</strong> Esto eliminará el sorteo actual para todos los participantes "
            "y permitirá crear uno nuevo desde cero."
            "</p>",
            unsafe_allow_html=True,
        )
        pass_check = st.text_input(
            "Escribe BORRAR para confirmar el reinicio:",
            placeholder="BORRAR",
            key="reset_pass",
        )
        if st.button("🗑️ Eliminar Sorteo Actual", type="secondary"):
            if pass_check.strip().upper() == "BORRAR":
                df_vacio = pd.DataFrame(columns=["Participante", "Amigo", "Visto"])
                guardar_datos(df_vacio)
                st.session_state.pop("recien_revelado", None)
                st.success("✅ Sorteo reiniciado correctamente.")
                time.sleep(0.8)
                st.rerun()
            else:
                st.warning("Debes escribir la palabra BORRAR para confirmar.")
