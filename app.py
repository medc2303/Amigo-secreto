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
# MOTOR DE DETECCIÓN DE GRUPOS FAMILIARES Y SORTEO INTELIGENTE
# =====================================================================

# Tokens de cortesía o conectores que se ignoran al buscar el nombre principal
_HONORIFICS_AND_STOPWORDS = {
    "el", "la", "los", "las", "de", "del", "y",
    "tio", "tia", "primo", "prima", "abuelo", "abuela",
    "don", "dona", "sr", "sra", "jr", "hijo", "hija",
}

# Nombres distintos en español que están a 1 letra de distancia de alguno de la lista
# (evita falsos positivos cuando la app se usa con otros grupos de amigos)
_EXCLUDED_DISTINCT_NAMES = {
    "martina", "marvin", "marlin", "marin",
    "andres", "andreu",
    "ricarda",
    "ernesta",
    "josefo", "josefina",
    "ignacia",
    "catalino",
    "camila", "kamila", "dalila", "yamil", "yamilo",
    "sebastiana",
    "juana", "diana", "dayana", "ivana", "ivanna", "ariana", "arianna",
    "luana", "susana", "mariana", "viviana", "tatiana", "liliana",
    "juliana", "luciana", "oriana", "roxana", "rosana", "hosanna",
    "riego", "ciego", "diogo",
}

# Definición de miembros por grupo familiar (aliases exactos + nombres base para tolerancia a typos)
# Nota: "Martin" aparece en dos grupos distintos y se resuelve con lógica dedicada más abajo.
_FAMILY_MEMBERS = [
    # Familia Díaz Cárcamo: Constanza, Ricardo (+ Martin)
    {
        "family": "diaz_carcamo",
        "aliases": {"constanza", "constansa", "coni", "cony", "conny", "connie", "coti", "coty", "conita"},
        "canonical": ("constanza",),
    },
    {
        "family": "diaz_carcamo",
        "aliases": {"ricardo", "richi", "richy", "ricky", "ricki", "riki", "rica", "ricardito"},
        "canonical": ("ricardo",),
    },
    # Familia Tío Rubén: Rubén, Andrea, Ernesto, Josefa
    {
        "family": "tio_ruben",
        "aliases": {"ruben", "rubencito", "rucho", "rube"},
        "canonical": ("ruben",),
    },
    {
        "family": "tio_ruben",
        "aliases": {"andrea", "andre", "andy", "andi", "andreita"},
        "canonical": ("andrea",),
    },
    {
        "family": "tio_ruben",
        "aliases": {"ernesto", "erne", "ernes", "neto", "ernestito", "tito"},
        "canonical": ("ernesto",),
    },
    {
        "family": "tio_ruben",
        "aliases": {"josefa", "jose", "pepa", "pepita", "fefa", "fefita", "josi", "josefita"},
        "canonical": ("josefa",),
    },
    # Familia Tía Ana: Nacho, Cata, Ana (+ Martin)
    {
        "family": "tia_ana",
        "aliases": {"nacho", "ignacio", "nachito", "igna", "nachi"},
        "canonical": ("ignacio",),
    },
    {
        "family": "tia_ana",
        "aliases": {"cata", "catalina", "catita", "caty", "cati", "kata", "katalina", "katita"},
        "canonical": ("catalina",),
    },
    {
        "family": "tia_ana",
        "aliases": {"ana", "anita", "any", "annie"},
        "canonical": (),  # Nombre corto: solo coincidencia exacta de alias
    },
    # Familia Yami: Yamila, Sebastián
    {
        "family": "yami",
        "aliases": {"yamila", "yami", "yamy", "jamila", "jami", "yamilita"},
        "canonical": ("yamila",),
    },
    {
        "family": "yami",
        "aliases": {"sebastian", "seba", "sebas", "sebita", "sebitas", "cheba"},
        "canonical": ("sebastian",),
    },
    # Familia Diego: Yoanna, Diego
    {
        "family": "diego",
        "aliases": {
            "yoanna", "yoana", "yohanna", "yohana", "johanna", "johana",
            "joanna", "joana", "jhoanna", "jhoana", "yhoanna", "yhoana",
            "gioanna", "gioana", "yoa", "yoha", "joha", "joa",
        },
        "canonical": ("yoanna", "johanna", "yohanna"),
    },
    {
        "family": "diego",
        "aliases": {"diego", "dieguito", "diegito", "diegovich"},
        "canonical": ("diego",),
    },
]

_MARTIN_ALIASES = {"martin", "tincho", "martincito", "martucho"}
_CLUES_DIAZ_CARCAMO = {"diaz", "carcamo", "dc", "d", "constanza", "coni", "cony", "ricardo"}
_CLUES_TIA_ANA = {"ana", "anita", "nacho", "ignacio", "cata", "catalina", "a"}


def _normalizar_texto(texto: str) -> str:
    """Convierte a minúsculas y elimina tildes/diacríticos."""
    sin_tildes = "".join(
        ch for ch in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(ch) != "Mn"
    )
    return sin_tildes


def _extraer_tokens(nombre: str) -> list[str]:
    """Extrae palabras alfabéticas limpias ignorando números, signos o emojis."""
    return re.findall(r"[a-z]+", _normalizar_texto(nombre))


def _distancia_damerau(a: str, b: str) -> int:
    """Distancia de edición Damerau-Levenshtein (tolera letras cambiadas, omitidas o transpuestas)."""
    len_a, len_b = len(a), len(b)
    dp = [[0] * (len_b + 1) for _ in range(len_a + 1)]
    for i in range(len_a + 1):
        dp[i][0] = i
    for j in range(len_b + 1):
        dp[0][j] = j

    for i in range(1, len_a + 1):
        for j in range(1, len_b + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            dp[i][j] = min(
                dp[i - 1][j] + 1,      # eliminación
                dp[i][j - 1] + 1,      # inserción
                dp[i - 1][j - 1] + cost,  # sustitución
            )
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                dp[i][j] = min(dp[i][j], dp[i - 2][j - 2] + 1)  # transposición
    return dp[len_a][len_b]


def _es_token_martin(token: str) -> bool:
    if token in _EXCLUDED_DISTINCT_NAMES:
        return False
    if token in _MARTIN_ALIASES:
        return True
    if len(token) >= 5 and _distancia_damerau(token, "martin") <= 1:
        return True
    return False


def _detectar_familia_regular(tokens_filtrados: list[str]) -> str | None:
    """Identifica si una lista de tokens corresponde a algún integrante (no-Martín)."""
    # 1. Búsqueda exacta por alias
    for token in tokens_filtrados:
        if token in _EXCLUDED_DISTINCT_NAMES:
            continue
        for entry in _FAMILY_MEMBERS:
            if token in entry["aliases"]:
                return entry["family"]

    # 2. Búsqueda tolerante a errores de tipeo sobre nombres canónicos
    for token in tokens_filtrados:
        if token in _EXCLUDED_DISTINCT_NAMES or len(token) < 5:
            continue
        for entry in _FAMILY_MEMBERS:
            for canon in entry["canonical"]:
                max_dist = 2 if len(canon) >= 8 and len(token) >= 7 else 1
                if _distancia_damerau(token, canon) <= max_dist:
                    return entry["family"]

    return None


def clasificar_participantes(names: list[str]) -> tuple[dict[str, set[str]], set[str]]:
    """
    Asigna a cada participante el conjunto de familias con las que tiene restricción
    y devuelve además el conjunto de participantes identificados como 'Martín'.
    """
    familias_por_persona: dict[str, set[str]] = {n: set() for n in names}
    martines_pistas: dict[str, str | None] = {}

    for nombre in names:
        tokens = _extraer_tokens(nombre)
        if not tokens:
            continue

        tokens_nucleo = [t for t in tokens if t not in _HONORIFICS_AND_STOPWORDS]
        if not tokens_nucleo:
            tokens_nucleo = tokens

        # Primero verificamos si el nombre principal es Martín (ej. "Martín Díaz", "Martín Tía Ana")
        if any(_es_token_martin(t) for t in tokens_nucleo):
            resto = [t for t in tokens if not _es_token_martin(t) and t not in {"tia", "tio", "de", "del", "hijo"}]
            tiene_pista_dc = any(
                t in _CLUES_DIAZ_CARCAMO or (len(t) >= 5 and _distancia_damerau(t, "carcamo") <= 1)
                for t in resto
            )
            tiene_pista_ana = any(t in _CLUES_TIA_ANA for t in resto)

            if tiene_pista_dc and not tiene_pista_ana:
                martines_pistas[nombre] = "diaz_carcamo"
            elif tiene_pista_ana and not tiene_pista_dc:
                martines_pistas[nombre] = "tia_ana"
            else:
                martines_pistas[nombre] = None
            continue

        familia = _detectar_familia_regular(tokens_nucleo)
        if familia:
            familias_por_persona[nombre].add(familia)

    # Resolución cruzada para los Martín presentes en el sorteo
    dc_asignados = [m for m, f in martines_pistas.items() if f == "diaz_carcamo"]
    ana_asignados = [m for m, f in martines_pistas.items() if f == "tia_ana"]
    sin_pista = [m for m, f in martines_pistas.items() if f is None]

    # Si hubiera más de un Martín con la misma pista (ej. apellido materno compartido),
    # proteger a ambos contra las dos familias para evitar cruces erróneos.
    if len(dc_asignados) > 1 or len(ana_asignados) > 1:
        for m in martines_pistas:
            familias_por_persona[m].update({"diaz_carcamo", "tia_ana"})
    else:
        for m in dc_asignados:
            familias_por_persona[m].add("diaz_carcamo")
        for m in ana_asignados:
            familias_por_persona[m].add("tia_ana")

        if len(sin_pista) == 1 and len(dc_asignados) == 1 and len(ana_asignados) == 0:
            # Uno ya se identificó como Díaz Cárcamo -> el otro Martín es de Tía Ana
            familias_por_persona[sin_pista[0]].add("tia_ana")
        elif len(sin_pista) == 1 and len(ana_asignados) == 1 and len(dc_asignados) == 0:
            # Uno ya se identificó como Tía Ana -> el otro Martín es Díaz Cárcamo
            familias_por_persona[sin_pista[0]].add("diaz_carcamo")
        else:
            # Si no hay apellido/pista para distinguir cuál Martín es cuál, se protege contra ambas familias
            # para garantizar que jamás le toque alguien de su propia familia nuclear.
            for m in sin_pista:
                familias_por_persona[m].update({"diaz_carcamo", "tia_ana"})

    return familias_por_persona, set(martines_pistas.keys())


def _pareja_permitida(
    giver: str,
    receiver: str,
    familias: dict[str, set[str]],
    martines: set[str],
) -> bool:
    """Evalúa si giver puede regalarle a receiver respetando todas las reglas."""
    if giver == receiver:
        return False

    # Dos personas distintas llamadas Martín pertenecen a familias nucleares distintas entre sí
    if giver in martines and receiver in martines:
        f_g = familias.get(giver, set())
        f_r = familias.get(receiver, set())
        if len(f_g) == 1 and len(f_r) == 1 and f_g == f_r:
            return False
        return True

    if familias.get(giver, set()) & familias.get(receiver, set()):
        return False

    return True


def _resolver_backtracking_aleatorio(
    givers: list[str],
    receivers: list[str],
    opciones: dict[str, list[str]],
) -> dict[str, str] | None:
    """Búsqueda exacta aleatoria (MRV) como respaldo garantizado sin bucles infinitos."""
    usados: set[str] = set()
    resultado: dict[str, str] = {}

    def backtrack(restantes: list[str]) -> bool:
        if not restantes:
            return True
        # Elegir siempre el participante con menos receptores disponibles (heurística MRV)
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


def realizar_sorteo(names: list[str]) -> pd.DataFrame:
    """
    Realiza el sorteo respetando:
    1. Regla especial: Flores -> Lucho siempre (si ambos están en la lista).
    2. Nadie puede salir consigo mismo.
    3. Nadie puede salir con alguien de su mismo grupo familiar.
    """
    givers = names.copy()
    receivers = names.copy()
    assignment: dict[str, str] = {}

    familias, martines = clasificar_participantes(names)

    # --- CONDICIONAL ESPECIAL EXISTENTE: Flores -> Lucho ---
    flores_match = next((n for n in names if _normalizar_texto(n).strip() == "flores"), None)
    lucho_match = next((n for n in names if _normalizar_texto(n).strip() == "lucho"), None)

    if flores_match and lucho_match and flores_match != lucho_match:
        assignment[flores_match] = lucho_match
        givers.remove(flores_match)
        receivers.remove(lucho_match)

    # Precalcular receptores válidos para cada participante restante
    opciones: dict[str, list[str]] = {
        g: [r for r in receivers if _pareja_permitida(g, r, familias, martines)]
        for g in givers
    }

    if any(len(opts) == 0 for opts in opciones.values()):
        raise ValueError(
            "No existe una combinación válida con los participantes ingresados "
            "(hay demasiados integrantes de un mismo grupo en relación al total)."
        )

    # 1. Muestreo aleatorio uniforme rápido
    exito = False
    for _ in range(2500):
        random.shuffle(receivers)
        if all(_pareja_permitida(g, r, familias, martines) for g, r in zip(givers, receivers)):
            for g, r in zip(givers, receivers):
                assignment[g] = r
            exito = True
            break

    # 2. Respaldo exacto por backtracking si el azar simple no converge rápido
    if not exito:
        solucion = _resolver_backtracking_aleatorio(givers, receivers, opciones)
        if solucion is None:
            raise ValueError(
                "No es posible completar el sorteo respetando todas las restricciones "
                "con esta lista de personas. Intenta agregar más participantes."
            )
        assignment.update(solucion)

    # Mantener el orden original en que se ingresaron los participantes
    filas = [(nombre, assignment[nombre], False) for nombre in names]
    return pd.DataFrame(filas, columns=["Participante", "Amigo", "Visto"])


# =====================================================================
# ESTILOS VISUALES (DISEÑO FESTIVO MODERNO & GLASSMORPHISM)
# =====================================================================
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@500;600;700;800&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap');

    /* --- FONDO PRINCIPAL Y TIPOGRAFÍA --- */
    .stApp {
        background:
            radial-gradient(circle at 15% 10%, rgba(185, 28, 48, 0.34) 0%, transparent 45%),
            radial-gradient(circle at 85% 15%, rgba(16, 122, 87, 0.28) 0%, transparent 45%),
            radial-gradient(circle at 50% 95%, rgba(217, 155, 56, 0.14) 0%, transparent 50%),
            linear-gradient(160deg, #0b101b 0%, #151221 50%, #0d171a 100%);
        color: #f8fafc;
        font-family: 'Plus Jakarta Sans', sans-serif;
    }

    /* Destellos sutiles decorativos en el fondo */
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
        max-width: 760px !important;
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

    /* --- CONTENEDORES GLASSMORPHISM (st.container(border=True)) --- */
    div[data-testid="stVerticalBlockBorderWrapper"] {
        background: rgba(22, 28, 42, 0.76) !important;
        backdrop-filter: blur(18px);
        -webkit-backdrop-filter: blur(18px);
        border: 1px solid rgba(255, 255, 255, 0.12) !important;
        border-radius: 20px !important;
        padding: 1.35rem 1.45rem !important;
        box-shadow: 0 18px 42px rgba(0, 0, 0, 0.42) !important;
    }

    /* --- PASOS GUÍA --- */
    .steps-row {
        display: flex;
        gap: 10px;
        flex-wrap: wrap;
        margin-bottom: 1.2rem;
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
        font-size: 0.95rem !important;
    }

    .stTextInput input, .stTextArea textarea {
        background-color: rgba(15, 20, 32, 0.88) !important;
        color: #f8fafc !important;
        border: 1px solid rgba(255, 255, 255, 0.18) !important;
        border-radius: 12px !important;
        font-size: 0.96rem !important;
        transition: border-color 0.2s ease, box-shadow 0.2s ease;
    }
    .stTextInput input:focus, .stTextArea textarea:focus {
        border-color: #f6c967 !important;
        box-shadow: 0 0 0 2px rgba(246, 201, 103, 0.22) !important;
    }
    .stTextInput input::placeholder, .stTextArea textarea::placeholder {
        color: #64748b !important;
    }

    /* Selectbox cerrado y menú desplegable */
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

    /* --- BOTONES --- */
    .stButton > button {
        background: linear-gradient(135deg, #168aad 0%, #15803d 0%, #0f766e 100%) !important;
        background: linear-gradient(135deg, #15803d 0%, #0d9488 100%) !important;
        color: #ffffff !important;
        border: 1px solid rgba(255, 255, 255, 0.22) !important;
        border-radius: 12px !important;
        padding: 0.65rem 1.25rem !important;
        font-weight: 700 !important;
        font-size: 0.98rem !important;
        letter-spacing: 0.01em;
        box-shadow: 0 8px 20px rgba(16, 185, 129, 0.22) !important;
        transition: transform 0.15s ease, box-shadow 0.2s ease, filter 0.2s ease !important;
    }
    .stButton > button:hover {
        transform: translateY(-1px);
        filter: brightness(1.08);
        box-shadow: 0 12px 26px rgba(16, 185, 129, 0.34) !important;
        border-color: rgba(246, 201, 103, 0.6) !important;
    }
    .stButton > button:active {
        transform: translateY(0);
    }

    /* --- AVISOS PERSONALIZADOS --- */
    .hint-box {
        background: rgba(246, 201, 103, 0.09);
        border: 1px solid rgba(246, 201, 103, 0.28);
        border-radius: 12px;
        padding: 11px 14px;
        font-size: 0.86rem;
        color: #fde68a;
        margin: 0.6rem 0 1rem 0;
        line-height: 1.45;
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

    /* --- TARJETA DE REVELACIÓN DEL AMIGO SECRETO --- */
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

    /* --- BARRA DE PROGRESO DEL GRUPO --- */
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

    /* --- TARJETAS DE ESTADO DE PARTICIPANTES --- */
    .status-card {
        display: flex;
        align-items: center;
        gap: 11px;
        background: rgba(22, 28, 42, 0.72);
        border: 1px solid rgba(255, 255, 255, 0.1);
        padding: 12px 14px;
        border-radius: 14px;
        margin-bottom: 11px;
        transition: transform 0.15s ease, border-color 0.2s ease;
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
        font-size: 0.94rem;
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

    /* --- EXPANDER ADMINISTRACIÓN --- */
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
    partes = [p for p in nombre.strip().split() if p]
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
            return conn.read(spreadsheet=SHEET_URL, worksheet="Hoja1", ttl=0)
        except Exception:
            return conn.read(spreadsheet=SHEET_URL, worksheet="Hoja 1", ttl=0)
    except Exception:
        return pd.DataFrame(columns=["Participante", "Amigo", "Visto"])


def guardar_datos(df: pd.DataFrame) -> None:
    try:
        conn.update(spreadsheet=SHEET_URL, worksheet="Hoja1", data=df)
    except Exception:
        conn.update(spreadsheet=SHEET_URL, worksheet="Hoja 1", data=df)
    st.cache_data.clear()


# =====================================================================
# FLUJO PRINCIPAL DE LA APLICACIÓN
# =====================================================================
df = cargar_datos()
juego_iniciado = not df.empty and "Participante" in df.columns and len(df) > 0

if not juego_iniciado:
    with st.container(border=True):
        st.markdown("### 🛠️ Configurar Nuevo Sorteo")
        st.markdown(
            """
            <div class="steps-row">
                <div class="step-pill">
                    <strong>Paso 1</strong>
                    Escribe a los participantes
                </div>
                <div class="step-pill">
                    <strong>Paso 2</strong>
                    Genera el sorteo automático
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
            "Participantes (ingresa un nombre por línea):",
            height=190,
            placeholder="Ejemplo:\nMartín\nConstanza\nDiego\nCatalina",
        )

        st.markdown(
            """
            <div class="hint-box">
                💡 <strong>Consejo:</strong> Si hay dos personas con el mismo nombre, agrégales una inicial,
                apodo o apellido (por ejemplo, <em>Martín D.</em> y <em>Martín A.</em>) para que cada quien
                sepa cuál elegir al abrir su regalo.
            </div>
            """,
            unsafe_allow_html=True,
        )

        if st.button("🎲 Realizar Sorteo y Guardar", use_container_width=True):
            names_list = [
                n.strip()
                for n in input_names.replace(",", "\n").split("\n")
                if n.strip()
            ]

            # Detectar duplicados sin importar mayúsculas/minúsculas
            vistos_norm: set[str] = set()
            duplicados: list[str] = []
            for n in names_list:
                clave = _normalizar_texto(n).strip()
                if clave in vistos_norm and n not in duplicados:
                    duplicados.append(n)
                vistos_norm.add(clave)

            if len(names_list) < 3:
                st.error("⚠️ Debes ingresar al menos 3 participantes para iniciar el sorteo.")
            elif duplicados:
                nombres_rep = ", ".join(duplicados)
                st.error(
                    f"⚠️ Hay nombres repetidos ({nombres_rep}). "
                    "Agrégales una inicial o apellido para poder diferenciarlos."
                )
            else:
                try:
                    with st.spinner("Mezclando sobres y asignando amigos secretos..."):
                        nuevo_df = realizar_sorteo(names_list)
                        guardar_datos(nuevo_df)
                    st.session_state.pop("recien_revelado", None)
                    st.success("✅ ¡Sorteo creado con éxito!")
                    time.sleep(0.9)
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

        # Limpiar vista temporal si cambian de persona en el selector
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
                if st.button("🙈 Ya lo memoricé, ocultar resultado", use_container_width=True):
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
                if st.button("🎁 ¡Abrir mi Sobre Secreto!", use_container_width=True):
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
        if st.button("🗑️ Eliminar Sorteo Actual"):
            if pass_check.strip().upper() == "BORRAR":
                df_vacio = pd.DataFrame(columns=["Participante", "Amigo", "Visto"])
                guardar_datos(df_vacio)
                st.session_state.pop("recien_revelado", None)
                st.success("✅ Sorteo reiniciado correctamente.")
                time.sleep(0.8)
                st.rerun()
            else:
                st.warning("Debes escribir la palabra BORRAR para confirmar.")
