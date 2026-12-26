"""Persistencia y auditoría del seguimiento de requerimientos."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from psycopg2 import errors
from psycopg2.extras import Json

if TYPE_CHECKING:
    from database.db import _Conn


DDL_REQUERIMIENTOS = """
CREATE TABLE IF NOT EXISTS requerimientos_importacion (
    carga_inicial BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (carga_inicial),
    archivo TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    total INTEGER NOT NULL CHECK (total > 0),
    actor TEXT NOT NULL,
    fecha TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS requerimientos_informacion (
    id BIGSERIAL PRIMARY KEY,
    estudio TEXT NOT NULL CHECK (btrim(estudio) <> ''),
    numero_oficio TEXT,
    destinatario TEXT NOT NULL CHECK (btrim(destinatario) <> ''),
    oficina TEXT CHECK (oficina IN ('guayaquil', 'manabi', 'cuenca', 'loja')),
    estado TEXT NOT NULL CHECK (estado IN (
        'en_proceso', 'notificado', 'direccion_incorrecta', 'informacion_entregada'
    )),
    fecha_notificacion DATE,
    hora_notificacion TIME CHECK (hora_notificacion IS NULL OR fecha_notificacion IS NOT NULL),
    respuesta TEXT NOT NULL,
    observacion TEXT NOT NULL,
    insistencia TEXT NOT NULL,
    prorroga TEXT NOT NULL CHECK (prorroga IN ('no_solicitada', 'solicitada', 'concedida', 'negada')),
    dias_prorroga INTEGER CHECK (
        dias_prorroga IS NULL OR (dias_prorroga > 0 AND prorroga <> 'no_solicitada')
    ),
    vencimiento_original DATE,
    vencimiento_prorroga DATE CHECK (vencimiento_prorroga IS NULL OR prorroga = 'concedida'),
    dias_plazo INTEGER CHECK (dias_plazo IS NULL OR dias_plazo > 0),
    oficio_prorroga TEXT,
    oficio_respuesta_oe TEXT NOT NULL DEFAULT '',
    oficio_solicitud_prorroga_oe TEXT NOT NULL DEFAULT '',
    oficio_respondido TEXT,
    oficio_no_respondido TEXT,
    fecha_insistencia DATE,
    dias_insistencia INTEGER CHECK (dias_insistencia IS NULL OR dias_insistencia > 0),
    vencimiento_insistencia DATE,
    hoja_origen TEXT,
    fila_origen INTEGER,
    datos_origen JSONB,
    revision INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_requerimiento_oficio
    ON requerimientos_informacion (upper(btrim(numero_oficio))) WHERE numero_oficio IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_requerimiento_oficina ON requerimientos_informacion (oficina);

CREATE TABLE IF NOT EXISTS requerimientos_historial (
    id BIGSERIAL PRIMARY KEY,
    requerimiento_id BIGINT NOT NULL REFERENCES requerimientos_informacion(id),
    fecha TIMESTAMPTZ NOT NULL DEFAULT now(),
    accion TEXT NOT NULL CHECK (accion IN ('Importación inicial', 'Creación', 'Actualización')),
    actor_responsable_id INTEGER REFERENCES congreso_responsables(id) ON DELETE SET NULL,
    actor TEXT NOT NULL,
    oficina_actor TEXT NOT NULL,
    antes JSONB NOT NULL,
    despues JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_requerimiento_historial
    ON requerimientos_historial (requerimiento_id, fecha DESC, id DESC);

ALTER TABLE requerimientos_informacion ENABLE ROW LEVEL SECURITY;
ALTER TABLE requerimientos_importacion ENABLE ROW LEVEL SECURITY;
ALTER TABLE requerimientos_historial ENABLE ROW LEVEL SECURITY;
"""

_EDITABLES = (
    "estudio", "numero_oficio", "destinatario", "oficina", "estado",
    "fecha_notificacion", "hora_notificacion", "respuesta", "observacion", "insistencia",
    "prorroga", "dias_prorroga", "vencimiento_original", "vencimiento_prorroga",
    "dias_plazo", "oficio_prorroga", "oficio_respuesta_oe", "oficio_solicitud_prorroga_oe",
    "oficio_respondido", "oficio_no_respondido",
    "fecha_insistencia", "dias_insistencia", "vencimiento_insistencia",
)
_ORIGEN = ("hoja_origen", "fila_origen", "datos_origen")


def listar_requerimientos(con: _Conn, *, oficina: str, es_master: bool) -> list[dict]:
    consulta = "SELECT * FROM requerimientos_informacion"
    parametros = ()
    if not es_master:
        consulta += " WHERE oficina = %s"
        parametros = (oficina,)
    consulta += " ORDER BY estudio, numero_oficio NULLS LAST, id"
    return con.execute(consulta, parametros).fetchall()


def consultar_importacion(con: _Conn) -> dict | None:
    return con.execute("SELECT * FROM requerimientos_importacion").fetchone()


def listar_historial(
    con: _Conn, caso_id: int, *, oficina: str, es_master: bool
) -> list[dict]:
    consulta = """
        SELECT h.* FROM requerimientos_historial h
        JOIN requerimientos_informacion r ON r.id = h.requerimiento_id
        WHERE r.id = %s
    """
    parametros = (caso_id,)
    if not es_master:
        consulta += " AND r.oficina = %s"
        parametros += (oficina,)
    consulta += " ORDER BY h.fecha DESC, h.id DESC"
    return con.execute(consulta, parametros).fetchall()


def _json(datos: dict) -> Json:
    return Json(datos, dumps=lambda valor: json.dumps(valor, default=str, ensure_ascii=False))


def _registrar_historial(
    con: _Conn, caso_id: int, accion: str, actor_id: int | None, actor: str, oficina_actor: str,
    antes: dict, despues: dict,
) -> None:
    con.execute(
        """
        INSERT INTO requerimientos_historial
            (requerimiento_id, accion, actor_responsable_id, actor, oficina_actor, antes, despues)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (caso_id, accion, actor_id, actor, oficina_actor, _json(antes), _json(despues)),
    )


def _insertar(con: _Conn, datos: dict) -> int:
    columnas = _EDITABLES + _ORIGEN
    valores = [datos.get(campo) for campo in columnas]
    if datos.get("datos_origen"):
        valores[-1] = _json(datos["datos_origen"])
    marcadores = ", ".join(["%s"] * len(columnas))
    fila = con.execute(
        f"INSERT INTO requerimientos_informacion ({', '.join(columnas)}) VALUES ({marcadores}) RETURNING id",
        valores,
    ).fetchone()
    return fila["id"]


def importar_requerimientos(
    con: _Conn, casos: list[dict], archivo: str, sha256: str,
    *, oficina: str, es_master: bool, actor_id: int | None, actor: str,
) -> int:
    if not es_master or oficina != "guayaquil" or not actor:
        raise ValueError("La carga inicial requiere un responsable de Guayaquil.")
    if not casos:
        raise ValueError("El archivo no contiene requerimientos.")
    carga = con.execute(
        """
        INSERT INTO requerimientos_importacion (archivo, sha256, total, actor)
        VALUES (%s, %s, %s, %s) ON CONFLICT (carga_inicial) DO NOTHING
        RETURNING carga_inicial
        """,
        (archivo, sha256, len(casos), actor),
    ).fetchone()
    if carga is None:
        return 0
    try:
        for caso in casos:
            datos = {**caso, "oficina": None}
            caso_id = _insertar(con, datos)
            _registrar_historial(
                con, caso_id, "Importación inicial", actor_id, actor, oficina, {},
                {campo: datos[campo] for campo in _EDITABLES},
            )
    except errors.UniqueViolation as exc:
        raise ValueError("Un número de oficio ya existe. La carga inicial no se guardó.") from exc
    return len(casos)


def guardar_requerimiento(
    con: _Conn, datos: dict, *, caso_id: int | None, revision: int | None,
    oficina: str, es_master: bool, actor_id: int | None, actor: str,
) -> bool:
    if not actor:
        raise ValueError("Selecciona un responsable para guardar el cambio.")
    datos = {campo: datos.get(campo) for campo in _EDITABLES}
    if not es_master:
        datos["oficina"] = oficina
    try:
        if caso_id is None:
            nuevo_id = _insertar(con, datos)
            _registrar_historial(con, nuevo_id, "Creación", actor_id, actor, oficina, {}, datos)
            return True

        alcance = "id = %s AND revision = %s"
        parametros = (caso_id, revision)
        if not es_master:
            alcance += " AND oficina = %s"
            parametros += (oficina,)
        anterior = con.execute(
            f"SELECT * FROM requerimientos_informacion WHERE {alcance}", parametros
        ).fetchone()
        if anterior is None:
            raise ValueError("El requerimiento cambió o fue reasignado. Recarga el formulario.")
        cambios = {campo: valor for campo, valor in datos.items() if anterior[campo] != valor}
        if not cambios:
            return False
        asignaciones = ", ".join(f"{campo} = %s" for campo in cambios)
        resultado = con.execute(
            f"UPDATE requerimientos_informacion SET {asignaciones}, revision = revision + 1 "
            f"WHERE {alcance} RETURNING id",
            (*cambios.values(), *parametros),
        ).fetchone()
        if resultado is None:
            raise ValueError("El requerimiento cambió o fue reasignado. Recarga el formulario.")
        _registrar_historial(
            con, caso_id, "Actualización", actor_id, actor, oficina,
            {campo: anterior[campo] for campo in cambios}, cambios,
        )
        return True
    except errors.UniqueViolation as exc:
        raise ValueError("Ya existe un requerimiento con ese número de oficio.") from exc
