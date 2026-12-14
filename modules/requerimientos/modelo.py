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
    if caso["prorroga"] == CONCEDIDA:
        return caso.get("vencimiento_prorroga")
    return caso.get("vencimiento_original")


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


def _festivos_ecuador(year: int) -> frozenset[date]:
    pascua = _pascua(year)
    return frozenset({
        date(year, 1, 1),
        pascua - timedelta(days=48),
        pascua - timedelta(days=47),
        pascua - timedelta(days=2),
        date(year, 5, 1),
        date(year, 5, 24),
        date(year, 8, 10),
        date(year, 10, 9),
        date(year, 11, 2),
        date(year, 11, 3),
        date(year, 12, 25),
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
