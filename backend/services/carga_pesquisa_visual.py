from datetime import datetime
import re
import pandas as pd
from backend.db.db_connection import get_connection
from backend.db.utils import obtener_persona_id_existente

# Whitelist: nunca construir nombres de tabla/columna interpolando
# "actividad" directamente, ya que ese valor puede venir manipulado del cliente.
TABLA_ASOCIACION_POR_ACTIVIDAD = {
    "jornada": ("psi_pacientes_x_jornada", "jornada_id"),
    "centro": ("psi_pacientes_x_centros", "centro_id"),
}


def _parsear_fecha(fecha_valor):
    """Convierte fecha_valor (str DD/MM/AAAA, datetime o Timestamp) a date, o None si es inválida."""
    if pd.isna(fecha_valor) or fecha_valor is None:
        return None
    if isinstance(fecha_valor, str):
        texto = fecha_valor.strip()
        if not texto:
            return None
        for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(texto, fmt).date()
            except ValueError:
                continue
        return None
    if isinstance(fecha_valor, datetime):
        return fecha_valor.date()
    if hasattr(fecha_valor, "to_pydatetime"):
        try:
            return fecha_valor.to_pydatetime().date()
        except Exception:
            return None
    return None


def _normalizar_usa_lentes(valor):
    """Convierte SI/NO a 'S' o 'N'. Retorna None si está vacío o no es válido."""
    if pd.isna(valor) or valor is None:
        return None
    texto = str(valor).strip().upper()
    if texto in ("SI", "SÍ", "S"):
        return "S"
    if texto in ("NO", "N"):
        return "N"
    return None


def _extraer_distancia_pies(valor):
    """Extrae el valor numérico en pies de textos como '3 mts / 10 pies' -> '10'."""
    if pd.isna(valor) or valor is None:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    match_pies = re.search(r"(\d+)\s*pies", texto, re.IGNORECASE)
    if match_pies:
        return match_pies.group(1)
    match_num = re.search(r"(\d+)", texto)
    if match_num:
        return match_num.group(1)
    return texto


def _extraer_valor_agudeza(valor):
    """Extrae el denominador de agudeza visual, ej. '8 - 20/20' -> '20', '7 - 20/25' -> '25'."""
    if pd.isna(valor) or valor is None:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    match_snellen = re.search(r"20\s*/\s*(\d+)", texto)
    if match_snellen:
        return match_snellen.group(1)
    if texto.isdigit():
        return texto
    return texto


def procesar_excel_pesquisa_visual(df: pd.DataFrame, pais: str, actividad: str, destino_id: int):
    if actividad not in TABLA_ASOCIACION_POR_ACTIVIDAD:
        return {"pesquisas": [], "errores": [f"Actividad no válida: {actividad}"]}

    conn = get_connection(pais)
    cursor = conn.cursor()

    resultados = {
        "pesquisas": [],
        "errores": []
    }

    try:
        tabla_asociacion, campo_id = TABLA_ASOCIACION_POR_ACTIVIDAD[actividad]

        for _, row in df.iterrows():
            id_raw = row.get("ID DIGISALUD")
            if pd.isna(id_raw) or id_raw is None:
                continue
            id_digisalud = str(id_raw).strip()
            if not id_digisalud:
                continue

            persona_id = obtener_persona_id_existente(cursor, id_digisalud)
            if not persona_id:
                resultados["errores"].append(f"No existe beneficiario con ID {id_digisalud}")
                continue

            cursor.execute(
                f"SELECT 1 FROM {tabla_asociacion} WHERE persona_id = %s AND {campo_id} = %s",
                (persona_id, destino_id)
            )
            if not cursor.fetchone():
                resultados["errores"].append(
                    f"Beneficiario {id_digisalud} no está cargado en {actividad} {destino_id}"
                )
                continue

            fecha = _parsear_fecha(row.get("FECHA_EVAL"))
            if not fecha:
                resultados["errores"].append(
                    f"Fecha de evaluación faltante o inválida para {id_digisalud}"
                )
                continue

            # 183: USA_LENTES (S / N)
            usa_lentes_raw = row.get("USA LENTES")
            if not pd.isna(usa_lentes_raw) and str(usa_lentes_raw).strip() != "":
                usa_lentes = _normalizar_usa_lentes(usa_lentes_raw)
                if usa_lentes is None:
                    resultados["errores"].append(
                        f"Valor inválido en USA LENTES para {id_digisalud}: {usa_lentes_raw}"
                    )
                    continue
                resultados["pesquisas"].append({
                    "persona_id": persona_id,
                    campo_id: destino_id,
                    "tipo_pesquisa_id": 183,
                    "pesquisa_valor": usa_lentes,
                    "fecha": fecha,
                })

            # 182: DISTANCIA_EXAMEN
            distancia = _extraer_distancia_pies(row.get("DISTANCIA DE LA EVALUACIÓN"))
            if distancia is not None:
                resultados["pesquisas"].append({
                    "persona_id": persona_id,
                    campo_id: destino_id,
                    "tipo_pesquisa_id": 182,
                    "pesquisa_valor": distancia,
                    "fecha": fecha,
                })

            # 184: LINEA_OJO_IZQUIERDO
            ojo_izq = _extraer_valor_agudeza(row.get('OJO IZQUIERDO "LÍNEA RECONOCIDA"'))
            if ojo_izq is not None:
                resultados["pesquisas"].append({
                    "persona_id": persona_id,
                    campo_id: destino_id,
                    "tipo_pesquisa_id": 184,
                    "pesquisa_valor": ojo_izq,
                    "fecha": fecha,
                })

            # 185: LINEA_OJO_DERECHO
            ojo_der = _extraer_valor_agudeza(row.get('OJO DERECHO "LÍNEA RECONOCIDA"'))
            if ojo_der is not None:
                resultados["pesquisas"].append({
                    "persona_id": persona_id,
                    campo_id: destino_id,
                    "tipo_pesquisa_id": 185,
                    "pesquisa_valor": ojo_der,
                    "fecha": fecha,
                })

            # 135: AGUDEZA_VISUAL_OBSERVACION
            obs_raw = row.get("OBSERVACIONES")
            if not pd.isna(obs_raw) and obs_raw is not None:
                obs = str(obs_raw).strip()
                if obs:
                    resultados["pesquisas"].append({
                        "persona_id": persona_id,
                        campo_id: destino_id,
                        "tipo_pesquisa_id": 135,
                        "pesquisa_valor": obs,
                        "fecha": fecha,
                    })
    finally:
        cursor.close()
        conn.close()

    return resultados
