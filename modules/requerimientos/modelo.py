"""Reglas de seguimiento y presentación de los vencimientos."""

from datetime import date, datetime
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
