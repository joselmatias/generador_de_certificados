"""Lectura del corte de estudios y exportación de la vista filtrada."""

from datetime import date, datetime, time
from io import BytesIO
import re
import unicodedata

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from modules.requerimientos.modelo import (
    CONCEDIDA, DIRECCION_INCORRECTA, EN_PROCESO, ESTADOS, INFORMACION_ENTREGADA,
    NOTIFICADO, PRORROGAS, SIN_PRORROGA, SOLICITADA, indicador_vencimiento,
    vencimiento_vigente,
)


_ENCABEZADOS = ("oficio", "destinatario", "fecha de notificacion", "respuesta", "observacion")
_FECHA = r"\d{1,2}/\d{1,2}/\d{4}"
_PATRON_VENCIMIENTO = re.compile(
    rf"\b(?:vence hoy|vence el|vencía el|vencido el|nuevo vencimiento|"
    rf"después del vencimiento\s*\(|el último día del término\s*\()\s*({_FECHA})",
    re.IGNORECASE,
)
_DIRECCION_INCORRECTA = re.compile(
    r"dirección incorrecta|cambio de dirección|nomenclatura incorrecta|"
    r"sin número telefónico ni dirección|operador no está en la dirección",
    re.IGNORECASE,
)


def _texto(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    return str(valor)


def _normalizar(texto: str) -> str:
    return "".join(
        letra for letra in unicodedata.normalize("NFD", texto.strip().casefold())
        if not unicodedata.combining(letra)
    )


def _fecha(texto: str) -> date:
    return datetime.strptime(texto, "%d/%m/%Y").date()


def _notificacion(valor) -> tuple[date | None, time | None]:
    if isinstance(valor, datetime):
        # Excel representa tanto una fecha sola como la medianoche con hora cero.
        return valor.date(), valor.time() if valor.time() != time() else None
    if isinstance(valor, date):
        return valor, None
    texto = _texto(valor).strip()
    coincidencia = re.fullmatch(rf"({_FECHA})(?:\s+(\d{{1,2}}:\d{{2}}(?::\d{{2}})?))?", texto)
    if not coincidencia:
        return None, None
    dia, hora = coincidencia.groups()
    formato = "%H:%M:%S" if hora and hora.count(":") == 2 else "%H:%M"
    return _fecha(dia), datetime.strptime(hora, formato).time() if hora else None


def _datos_caso(hoja: str, fila: int, valores: tuple) -> dict:
    oficio, destinatario, notificacion, respuesta, observacion = map(_texto, valores)
    fecha_notificacion, hora_notificacion = _notificacion(valores[2])
    observacion_limpia = observacion.strip()
    respuesta_limpia = respuesta.strip()
    numero_oficio = oficio.strip().upper()
    if numero_oficio.startswith("SIN NÚMERO"):
        numero_oficio = ""
    if not numero_oficio and not _normalizar(oficio).startswith("sin numero"):
        raise ValueError("Indica el número de oficio o escribe «Sin número».")
    if re.match(r"contestado\b", observacion_limpia, re.IGNORECASE):
        estado = INFORMACION_ENTREGADA
    elif not fecha_notificacion and _DIRECCION_INCORRECTA.search(observacion_limpia):
        estado = DIRECCION_INCORRECTA
    elif fecha_notificacion:
        estado = NOTIFICADO
    else:
        estado = EN_PROCESO

    prorroga = SIN_PRORROGA
    dias_prorroga = None
    concedida = re.search(r"prórroga de (\d+) días? concedida", observacion_limpia, re.IGNORECASE)
    if concedida:
        prorroga = CONCEDIDA
        dias_prorroga = int(concedida[1])
    elif re.search(r"solicit[oó] prórroga", respuesta_limpia, re.IGNORECASE):
        prorroga = SOLICITADA

    vencimiento_original = None
    vencimiento_prorroga = None
    for coincidencia in _PATRON_VENCIMIENTO.finditer(observacion_limpia):
        fecha = _fecha(coincidencia[1])
        if coincidencia[0].casefold().startswith("nuevo vencimiento") and prorroga == CONCEDIDA:
            vencimiento_prorroga = fecha
        else:
            vencimiento_original = fecha

    insistencia = re.search(r"\binsistencia\s+([\w-]*\d[\w-]*)", observacion_limpia, re.IGNORECASE)
    return {
        "estudio": hoja.strip(), "numero_oficio": numero_oficio or None, "destinatario": destinatario.strip(),
        "fecha_notificacion": fecha_notificacion, "hora_notificacion": hora_notificacion,
        "estado": estado, "respuesta": "" if respuesta_limpia in ("—", "–", "-") else respuesta_limpia,
        "observacion": observacion_limpia, "insistencia": insistencia[1] if insistencia else "",
        "prorroga": prorroga, "dias_prorroga": dias_prorroga,
        "vencimiento_original": vencimiento_original, "vencimiento_prorroga": vencimiento_prorroga,
        "hoja_origen": hoja, "fila_origen": fila,
        "datos_origen": dict(zip(_ENCABEZADOS, (oficio, destinatario, notificacion, respuesta, observacion))),
    }


def analizar_excel(contenido: bytes) -> list[dict]:
    libro = load_workbook(BytesIO(contenido), read_only=True, data_only=True)
    casos = []
    errores = []
    oficios = set()
    try:
        for hoja in libro:
            filas = hoja.iter_rows(max_col=len(_ENCABEZADOS), values_only=True)
            encabezados = next(filas, ())
            if tuple(_normalizar(_texto(valor)) for valor in encabezados) != _ENCABEZADOS:
                errores.append(f"{hoja.title}: los encabezados deben coincidir con el reporte de seguimiento.")
                continue
            for fila, valores in enumerate(filas, 2):
                if not any(valor is not None for valor in valores):
                    continue
                if not any(valores[1:]) and _normalizar(_texto(valores[0])).startswith("verde:"):
                    continue
                try:
                    if not _texto(valores[1]).strip():
                        raise ValueError("Falta el destinatario.")
                    caso = _datos_caso(hoja.title, fila, valores)
                    numero = caso["numero_oficio"]
                    if numero and numero in oficios:
                        raise ValueError(f"El oficio {numero} está repetido.")
                    if numero:
                        oficios.add(numero)
                    casos.append(caso)
                except ValueError as error:
                    errores.append(f"{hoja.title}, fila {fila}: {error}")
    finally:
        libro.close()
    if errores:
        raise ValueError("\n".join(errores))
    if not casos:
        raise ValueError("El archivo no contiene requerimientos.")
    return casos


def exportar_excel(casos: list[dict], hoy: date, oficinas: dict[str, str]) -> bytes:
    libro = Workbook()
    libro.remove(libro.active)
    encabezados = (
        "Oficio", "Destinatario", "Fecha de notificación", "Hora de notificación",
        "Respuesta", "Observación", "Estado", "Oficina", "Prórroga", "Días de prórroga",
        "Vencimiento original", "Nuevo vencimiento verificado", "Vencimiento vigente",
        "Indicador", "Insistencia", "Estudio", "Oficio SCE que el OE responde",
        "Oficio SCE no respondido o incompleto", "Notificación de la insistencia",
        "Días de plazo de la insistencia", "Vencimiento de la insistencia",
    )
    anchos = (25, 42, 20, 20, 49, 62, 42, 19, 18, 20, 20, 30, 22, 37, 23, 25, 30, 38, 30, 32, 30)
    hojas = {}
    for caso in casos:
        estudio = caso["estudio"]
        if estudio not in hojas:
            titulo = re.sub(r"[\[\]:*?/\\]", " ", estudio).strip() or "Estudio"
            nombre = titulo[:31]
            sufijo = 1
            while nombre.casefold() in {hoja.title.casefold() for hoja in hojas.values()}:
                sufijo += 1
                marca = f" {sufijo}"
                nombre = titulo[:31 - len(marca)] + marca
            hojas[estudio] = libro.create_sheet(nombre)
            hojas[estudio].append(encabezados)
        hoja = hojas[estudio]
        hoja.append((
            caso["numero_oficio"] or "Sin número", caso["destinatario"],
            caso["fecha_notificacion"], caso["hora_notificacion"], caso["respuesta"],
            caso["observacion"], ESTADOS[caso["estado"]], oficinas.get(caso.get("oficina"), "Sin asignar"),
            PRORROGAS[caso["prorroga"]], caso["dias_prorroga"], caso["vencimiento_original"],
            caso["vencimiento_prorroga"], vencimiento_vigente(caso), indicador_vencimiento(caso, hoy),
            caso["insistencia"], estudio, caso.get("oficio_respondido"),
            caso.get("oficio_no_respondido"), caso.get("fecha_insistencia"),
            caso.get("dias_insistencia"), caso.get("vencimiento_insistencia"),
        ))
        for celda in hoja[hoja.max_row]:
            if isinstance(celda.value, str):
                celda.data_type = "s"
            elif isinstance(celda.value, date):
                celda.number_format = "dd/mm/yyyy"
            elif isinstance(celda.value, time):
                celda.number_format = "hh:mm"
            celda.alignment = Alignment(vertical="top", wrap_text=True)
    for hoja in hojas.values():
        hoja.freeze_panes = "C2"
        hoja.auto_filter.ref = hoja.dimensions
        for celda, ancho in zip(hoja[1], anchos):
            celda.fill = PatternFill("solid", fgColor="1A3A5C")
            celda.font = Font(color="FFFFFF", bold=True)
            hoja.column_dimensions[get_column_letter(celda.column)].width = ancho
    salida = BytesIO()
    libro.save(salida)
    return salida.getvalue()
