"""Reglas de seguimiento y presentación de los vencimientos."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


EN_PROCESO = "en_proceso"
NOTIFICADO = "notificado"
DIRECCION_INCORRECTA = "direccion_incorrecta"
INFORMACION_ENTREGADA = "informacion_entregada"
ESTADOS = {
    EN_PROCESO: "En proceso de notificación",
    NOTIFICADO: "Notificado con dirección correcta",
    DIRECCION_INCORRECTA: "No notificado (por dirección incorrecta)",
    INFORMACION_ENTREGADA: "Información entregada",
}

SIN_PRORROGA = "no_solicitada"
SOLICITADA = "solicitada"
CONCEDIDA = "concedida"
NEGADA = "negada"
PRORROGAS = {
    SIN_PRORROGA: "No solicitada",
    SOLICITADA: "Solicitada",
    CONCEDIDA: "Concedida",
    NEGADA: "Negada",
}

ZONA_ECUADOR = ZoneInfo("America/Guayaquil")


def vencimiento_vigente(caso: dict) -> date | None:
    """Fecha que rige el caso; con prórroga e insistencia vale la más lejana."""
    insistencia = caso.get("vencimiento_insistencia")
    if caso["prorroga"] == CONCEDIDA:
        prorroga = caso.get("vencimiento_prorroga")
        return max(prorroga, insistencia) if prorroga and insistencia else prorroga
    return insistencia or caso.get("vencimiento_original")


def oficios_del_caso(*oficios: str | None) -> list[str]:
    """Oficios SCE de un mismo caso, normalizados, sin vacíos ni repetidos."""
    return list(dict.fromkeys(
        numero for oficio in oficios if (numero := (oficio or "").strip().upper())
    ))


def indicador_vencimiento(caso: dict, hoy: date) -> str:
    if caso["estado"] != NOTIFICADO:
        return ""
    fecha = vencimiento_vigente(caso)
    if fecha is None:
        if caso["prorroga"] == CONCEDIDA:
            return "Prórroga sin vencimiento verificado"
        return "Sin vencimiento registrado"
    if fecha < hoy:
        return "Vencido"
    if fecha == hoy:
        return "Vence hoy"
    return "En término"


def fecha_ecuador() -> date:
    return datetime.now(ZONA_ECUADOR).date()


def _pascua(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return date(year, mes, dia + 1)


def _trasladar(feriado: date) -> date:
    """Día de descanso de un feriado aislado, según el art. 65 del Código del Trabajo."""
    dias = {1: -1, 2: 2, 3: 1, 5: -1, 6: 1}  # martes, miércoles, jueves, sábado y domingo
    return feriado + timedelta(days=dias.get(feriado.weekday(), 0))


def _descanso_noviembre(year: int) -> tuple[date, date]:
    """Difuntos e Independencia de Cuenca: los feriados continuos tienen reglas propias."""
    dias = {
        1: (1, 2),  # martes y miércoles: el miércoles pasa al lunes
        2: (3, 4),  # miércoles y jueves: el miércoles pasa al viernes
        4: (1, 2),  # viernes y sábado: el sábado pasa al jueves
        5: (1, 4),  # sábado y domingo: pasan al viernes y al lunes
        6: (3, 4),  # domingo y lunes: el domingo pasa al martes
    }.get(date(year, 11, 2).weekday(), (2, 3))
    return date(year, 11, dias[0]), date(year, 11, dias[1])


def _festivos_ecuador(year: int) -> frozenset[date]:
    """Días de descanso nacionales, con traslados.

    Base: LOSEP, disposición general cuarta, y ley reformatoria del Registro
    Oficial Suplemento 906 (20-dic-2016). No incluye feriados locales ni
    suspensiones de jornada dispuestas por decreto.
    """
    pascua = _pascua(year)
    return frozenset({
        # Año Nuevo, Carnaval, Viernes Santo y Navidad no se trasladan.
        date(year, 1, 1),
        pascua - timedelta(days=48),
        pascua - timedelta(days=47),
        pascua - timedelta(days=2),
        date(year, 12, 25),
        _trasladar(date(year, 5, 1)),
        _trasladar(date(year, 5, 24)),
        _trasladar(date(year, 8, 10)),
        _trasladar(date(year, 10, 9)),
        *_descanso_noviembre(year),
    })


def sumar_dias_laborables(fecha: date, dias: int) -> date:
    """Suma `dias` días laborables contando desde el día siguiente a `fecha`."""
    if dias <= 0:
        return fecha
    festivos: set[date] = set(_festivos_ecuador(fecha.year))
    ultimo_year = fecha.year
    actual = fecha
    contados = 0
    while contados < dias:
        actual += timedelta(days=1)
        if actual.year != ultimo_year:
            festivos |= _festivos_ecuador(actual.year)
            ultimo_year = actual.year
        if actual.weekday() < 5 and actual not in festivos:
            contados += 1
    return actual


def resolver_vencimiento_insistencia(
    fecha: date | None, dias: int | None, ingresado: date | None, anterior: dict,
) -> date | None:
    """Calcula el vencimiento y respeta una fecha corregida a mano."""
    if not fecha or not dias:
        return ingresado
    plazo_cambio = (fecha, dias) != (anterior.get("fecha_insistencia"), anterior.get("dias_insistencia"))
    if ingresado is None or (plazo_cambio and ingresado == anterior.get("vencimiento_insistencia")):
        return sumar_dias_laborables(fecha, dias)
    return ingresado


def fase_actual(caso: dict) -> str:
    """Fase en el flujo derivada de estado + prorroga + campos de trazabilidad."""
    estado   = caso.get("estado", "")
    prorroga = caso.get("prorroga", SIN_PRORROGA)
    if estado == INFORMACION_ENTREGADA:
        return "✅ Completado"
    if prorroga == SOLICITADA:
        return "⚖️ Prórroga solicitada"
    if prorroga == CONCEDIDA:
        return "⏳ Prórroga concedida"
    if prorroga == NEGADA:
        return "❌ Prórroga negada"
    if caso.get("insistencia", "").strip():
        return "🔁 En insistencia"
    if caso.get("respuesta", "").strip() or caso.get("oficio_respuesta_oe", "").strip():
        return "🔍 Respuesta recibida"
    if estado == NOTIFICADO:
        return "📤 Notificado"
    if estado == DIRECCION_INCORRECTA:
        return "⚠️ Dir. incorrecta"
    return "📋 En proceso"
