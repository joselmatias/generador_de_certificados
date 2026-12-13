"""Interfaz de Streamlit para el seguimiento de requerimientos de información."""

from collections import Counter
from datetime import date
from hashlib import sha256
from zipfile import BadZipFile

import pandas as pd
import psycopg2
import streamlit as st
from openpyxl.utils.exceptions import InvalidFileException

from database.db import get_connection
from database.requerimientos import (
    consultar_importacion, guardar_requerimiento, importar_requerimientos,
    listar_historial, listar_requerimientos,
)
from modules.congresos.seguimiento import OFICINAS, seleccionar_responsable_seguimiento
from modules.requerimientos.excel import analizar_excel, exportar_excel
from modules.requerimientos.modelo import (
    CONCEDIDA, EN_PROCESO, ESTADOS, INFORMACION_ENTREGADA, NOTIFICADO, PRORROGAS, SIN_PRORROGA,
    SOLICITADA, ZONA_ECUADOR, fecha_ecuador, indicador_vencimiento, sumar_dias_laborables,
    vencimiento_vigente,
)


_ETIQUETAS = {
    "estudio": "Estudio", "numero_oficio": "Oficio", "destinatario": "Destinatario",
    "oficina": "Oficina", "estado": "Estado", "fecha_notificacion": "Fecha de notificación",
    "hora_notificacion": "Hora de notificación", "respuesta": "Respuesta", "observacion": "Observación",
    "insistencia": "Insistencia", "prorroga": "Prórroga", "dias_prorroga": "Días de prórroga",
    "vencimiento_original": "Vencimiento original", "vencimiento_prorroga": "Nuevo vencimiento verificado",
    "dias_plazo": "Días de plazo", "oficio_prorroga": "Oficio relacionado (prórroga)",
}


def _nombre_oficina(oficina: str | None) -> str:
    return OFICINAS.get(oficina, "Sin asignar")


def _nombre_caso(caso: dict) -> str:
    return f"{caso['estudio']} · {caso['numero_oficio'] or 'Sin número'} · {caso['destinatario']}"


def _mostrar_tabla(casos: list[dict], hoy: date) -> None:
    filas = [
        {
            "Estudio": caso["estudio"], "Oficio": caso["numero_oficio"] or "Sin número",
            "Destinatario": caso["destinatario"], "Oficina": _nombre_oficina(caso.get("oficina")),
            "Estado": ESTADOS[caso["estado"]], "Prórroga": PRORROGAS[caso["prorroga"]],
            "Días de prórroga": caso["dias_prorroga"],
            "Vencimiento vigente": vencimiento_vigente(caso),
            "Indicador": indicador_vencimiento(caso, hoy),
            "Respuesta": caso["respuesta"], "Observación": caso["observacion"],
        }
        for caso in casos
    ]
    tabla = pd.DataFrame(filas)
    tabla["Días de prórroga"] = tabla["Días de prórroga"].astype("Int64")
    st.dataframe(
        tabla,
        column_config={"Vencimiento vigente": st.column_config.DateColumn(format="DD/MM/YYYY")},
        hide_index=True, use_container_width=True,
    )


def _mostrar_seguimiento(casos: list[dict], hoy: date, acceso: dict) -> None:
    if not casos:
        st.info("Tu oficina todavía no tiene requerimientos para consultar.")
        return

    indicadores = Counter(indicador_vencimiento(caso, hoy) for caso in casos)
    for columna, (etiqueta, cantidad) in zip(st.columns(4), (
        ("Requerimientos", len(casos)), ("Vencidos", indicadores["Vencido"]),
        ("Vencen hoy", indicadores["Vence hoy"]),
        ("Información entregada", sum(caso["estado"] == INFORMACION_ENTREGADA for caso in casos)),
    )):
        columna.metric(etiqueta, cantidad)

    primera_fila = st.columns(3)
    estudio = primera_fila[0].selectbox(
        "Estudio", sorted({caso["estudio"] for caso in casos}), index=None, placeholder="Todos los estudios",
    )
    estado = primera_fila[1].selectbox(
        "Estado", list(ESTADOS), index=None, format_func=ESTADOS.__getitem__, placeholder="Todos los estados",
    )
    prorroga = primera_fila[2].selectbox(
        "Prórroga", list(PRORROGAS), index=None, format_func=PRORROGAS.__getitem__, placeholder="Todas",
    )
    segunda_fila = st.columns(3 if acceso["es_master"] else 2)
    vencimiento = segunda_fila[0].selectbox(
        "Vencimiento", (
            "Vencido", "Vence hoy", "En término", "Sin vencimiento registrado",
            "Prórroga sin vencimiento verificado",
        ), index=None, placeholder="Todos",
    )
    oficina = "todas"
    if acceso["es_master"]:
        oficina = segunda_fila[1].selectbox(
            "Oficina", ["todas", None, *OFICINAS],
            format_func=lambda item: "Todas las oficinas" if item == "todas" else _nombre_oficina(item),
        )
    busqueda = segunda_fila[-1].text_input("Buscar por oficio o destinatario").strip().casefold()
    filtrados = [
        caso for caso in casos
        if (estudio is None or caso["estudio"] == estudio)
        and (estado is None or caso["estado"] == estado)
        and (prorroga is None or caso["prorroga"] == prorroga)
        and (oficina == "todas" or caso["oficina"] == oficina)
        and (vencimiento is None or indicador_vencimiento(caso, hoy) == vencimiento)
        and (busqueda in (caso["numero_oficio"] or "").casefold() or busqueda in caso["destinatario"].casefold())
    ]
    if not filtrados:
        st.info("No hay requerimientos que coincidan con los filtros.")
        return
    _mostrar_tabla(filtrados, hoy)
    st.caption(f"{len(filtrados)} de {len(casos)} requerimientos")
    st.download_button(
        "Descargar resultados en Excel", exportar_excel(filtrados, hoy, OFICINAS),
        file_name=f"seguimiento_requerimientos_{hoy:%Y-%m-%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    por_id = {caso["id"]: caso for caso in filtrados}
    caso_id = st.selectbox(
        "Requerimiento para actualizar", list(por_id), index=None,
        format_func=lambda item: _nombre_caso(por_id[item]),
    )
    if caso_id is not None:
        _mostrar_editor(por_id[caso_id], acceso)


def _mostrar_editor(caso: dict, acceso: dict) -> None:
    llave = f"requerimientos_edicion_{acceso['oficina']}"
    editor = st.session_state.get(llave)
    if editor is None or editor["caso"]["id"] != caso["id"]:
        editor = {"caso": caso, "version_formulario": 0}
    if st.button("Recargar datos del requerimiento", key=f"{llave}_recargar"):
        editor = {"caso": caso, "version_formulario": editor["version_formulario"] + 1}
    st.session_state[llave] = editor
    if editor["caso"]["revision"] != caso["revision"]:
        st.warning("Hay una versión más reciente de este requerimiento. Recarga los datos para editarla.")
    if caso["datos_origen"]:
        with st.expander("Datos originales del Excel"):
            st.caption(f"Hoja {caso['hoja_origen']} · Fila {caso['fila_origen']}")
            st.dataframe(
                [
                    {"Campo": etiqueta, "Valor original": caso["datos_origen"].get(campo, "")}
                    for campo, etiqueta in (
                        ("oficio", "Oficio"), ("destinatario", "Destinatario"),
                        ("fecha de notificacion", "Fecha de notificación"), ("respuesta", "Respuesta"),
                        ("observacion", "Observación"),
                    )
                ], hide_index=True, use_container_width=True,
            )
    _formulario(
        editor["caso"], acceso, f"{llave}_{caso['id']}_{editor['version_formulario']}",
        llave_editor=llave,
    )


def _formulario_nuevo(caso: dict, acceso: dict, clave: str, estudios: list[str], oficios: list[str] | None) -> None:
    """Formulario de creación sin st.form para permitir cálculo dinámico de vencimiento."""
    izquierda, derecha = st.columns(2)
    estudio_actual = caso.get("estudio")
    indice = estudios.index(estudio_actual) if estudio_actual in estudios else None
    estudio = izquierda.selectbox(
        "Estudio", estudios, index=indice, placeholder="Selecciona un estudio", key=f"{clave}_est",
    )
    oficio = derecha.text_input("Número de oficio", caso.get("numero_oficio") or "", key=f"{clave}_ofc")
    destinatario = izquierda.text_input("Destinatario", caso.get("destinatario", ""), key=f"{clave}_dest")
    oficina = acceso["oficina"]
    if acceso["es_master"]:
        oficinas = [None, *OFICINAS]
        oficina = derecha.selectbox(
            "Oficina asignada", oficinas, index=0, format_func=_nombre_oficina, key=f"{clave}_ofi",
        )
    estados = list(ESTADOS)
    estado = izquierda.selectbox(
        "Estado", estados, index=0, format_func=ESTADOS.__getitem__, key=f"{clave}_edo",
    )
    fecha_notificacion = derecha.date_input(
        "Fecha de notificación", None, format="DD/MM/YYYY", key=f"{clave}_fn",
    )
    hora_notificacion = derecha.time_input(
        "Hora de notificación", None, step=60, key=f"{clave}_hn",
    )
    dias_plazo = izquierda.number_input(
        "Días de plazo (laborables)", min_value=1, step=1, value=None, key=f"{clave}_dp",
    )
    if fecha_notificacion and dias_plazo:
        venc_calculado = sumar_dias_laborables(fecha_notificacion, int(dias_plazo))
        derecha.success(f"Vencimiento original: **{venc_calculado.strftime('%d/%m/%Y')}**")
    else:
        derecha.caption("El vencimiento se calculará con la fecha de notificación + días de plazo hábiles.")
    insistencia = izquierda.text_input(
        "Oficio o referencia de insistencia", caso.get("insistencia", ""), key=f"{clave}_ins",
    )
    prorroga_si = st.checkbox("¿Se solicitó prórroga?", key=f"{clave}_psi")
    oficio_prorroga = None
    if prorroga_si:
        if oficios:
            oficio_prorroga = st.selectbox(
                "Oficio al que responde la prórroga",
                oficios, index=None, placeholder="Selecciona el oficio relacionado",
                key=f"{clave}_op",
            )
        else:
            st.info("No hay oficios registrados aún. Puedes actualizar este campo después.")
    respuesta = st.text_area("Respuesta", caso.get("respuesta", ""), key=f"{clave}_resp")
    observacion = st.text_area("Observación", caso.get("observacion", ""), key=f"{clave}_obs")
    if not st.button("Crear requerimiento", type="primary", disabled=not acceso["actor"], key=f"{clave}_btn"):
        return
    if not (estudio or "").strip():
        st.error("Selecciona el estudio.")
        return
    if not (destinatario or "").strip():
        st.error("Ingresa el destinatario.")
        return
    if (hora_notificacion or estado == NOTIFICADO) and fecha_notificacion is None:
        st.error("Ingresa la fecha de notificación.")
        return
    if prorroga_si and not oficio_prorroga and oficios:
        st.warning("Selecciona el oficio relacionado con la prórroga o desmarca la opción.")
        return
    vencimiento_original = None
    if fecha_notificacion and dias_plazo:
        vencimiento_original = sumar_dias_laborables(fecha_notificacion, int(dias_plazo))
    datos = {
        "estudio": estudio.strip(), "numero_oficio": oficio.strip().upper() or None,
        "destinatario": destinatario.strip(), "oficina": oficina, "estado": estado,
        "fecha_notificacion": fecha_notificacion, "hora_notificacion": hora_notificacion,
        "respuesta": (respuesta or "").strip(), "observacion": (observacion or "").strip(),
        "insistencia": (insistencia or "").strip(),
        "prorroga": SOLICITADA if prorroga_si else SIN_PRORROGA,
        "dias_prorroga": None, "vencimiento_prorroga": None,
        "dias_plazo": int(dias_plazo) if dias_plazo else None,
        "vencimiento_original": vencimiento_original,
        "oficio_prorroga": oficio_prorroga,
    }
    try:
        with get_connection() as con:
            guardar_requerimiento(con, datos, caso_id=None, revision=None, **acceso)
    except ValueError as error:
        st.error(str(error))
        return
    st.session_state["requerimientos_formulario_nuevo"] += 1
    msg = "Requerimiento creado."
    if vencimiento_original:
        msg += f" Vencimiento: {vencimiento_original.strftime('%d/%m/%Y')}."
    st.session_state["requerimientos_mensaje"] = msg
    st.rerun()


def _formulario(caso: dict, acceso: dict, clave: str, llave_editor: str | None = None, estudios: list[str] | None = None, oficios: list[str] | None = None) -> None:
    caso_id = caso.get("id")
    if caso_id is None and estudios is not None:
        _formulario_nuevo(caso, acceso, clave, estudios, oficios)
        return
    with st.form(clave):
        izquierda, derecha = st.columns(2)
        estudio = izquierda.text_input("Estudio", caso.get("estudio", ""))
        oficio = derecha.text_input("Número de oficio", caso.get("numero_oficio") or "")
        destinatario = izquierda.text_input("Destinatario", caso.get("destinatario", ""))
        oficina = acceso["oficina"]
        if acceso["es_master"]:
            oficinas = [None, *OFICINAS]
            oficina = derecha.selectbox(
                "Oficina asignada", oficinas, index=oficinas.index(caso.get("oficina")),
                format_func=_nombre_oficina,
            )
        estados = list(ESTADOS)
        estado = izquierda.selectbox(
            "Estado", estados, index=estados.index(caso.get("estado", EN_PROCESO)), format_func=ESTADOS.__getitem__,
        )
        fecha_notificacion = derecha.date_input(
            "Fecha de notificación", caso.get("fecha_notificacion"), format="DD/MM/YYYY",
        )
        hora_notificacion = derecha.time_input("Hora de notificación", caso.get("hora_notificacion"), step=60)
        insistencia = izquierda.text_input("Oficio o referencia de insistencia", caso.get("insistencia", ""))
        vencimiento_original = izquierda.date_input(
            "Vencimiento original", caso.get("vencimiento_original"), format="DD/MM/YYYY",
        )
        prorrogas = list(PRORROGAS)
        prorroga = derecha.selectbox(
            "Prórroga", prorrogas, index=prorrogas.index(caso.get("prorroga", SIN_PRORROGA)),
            format_func=PRORROGAS.__getitem__,
        )
        dias_prorroga = derecha.number_input(
            "Días de prórroga", min_value=1, step=1, value=caso.get("dias_prorroga"),
        )
        vencimiento_prorroga = derecha.date_input(
            "Nuevo vencimiento verificado", caso.get("vencimiento_prorroga"), format="DD/MM/YYYY",
        )
        dias_plazo = izquierda.number_input(
            "Días de plazo (laborables)", min_value=1, step=1, value=caso.get("dias_plazo"),
        )
        oficio_prorroga = derecha.text_input(
            "Oficio relacionado (prórroga)", caso.get("oficio_prorroga") or "",
        )
        respuesta = st.text_area("Respuesta", caso.get("respuesta", ""))
        observacion = st.text_area("Observación", caso.get("observacion", ""))
        guardar = st.form_submit_button(
            "Guardar cambios" if caso_id is not None else "Crear requerimiento",
            type="primary", disabled=not acceso["actor"],
        )
    if not guardar:
        return
    if not (estudio or "").strip() or not destinatario.strip():
        st.error("Ingresa el estudio y el destinatario.")
        return
    if (hora_notificacion or estado == NOTIFICADO) and fecha_notificacion is None:
        st.error("Ingresa la fecha de notificación.")
        return
    if prorroga == SIN_PRORROGA and dias_prorroga is not None:
        st.error("Selecciona el estado de la prórroga o borra los días ingresados.")
        return
    if prorroga != CONCEDIDA and vencimiento_prorroga is not None:
        st.error("El nuevo vencimiento corresponde a una prórroga concedida. Ajusta la prórroga o borra la fecha.")
        return
    datos = {
        "estudio": (estudio or "").strip(), "numero_oficio": oficio.strip().upper() or None,
        "destinatario": destinatario.strip(), "oficina": oficina, "estado": estado,
        "fecha_notificacion": fecha_notificacion, "hora_notificacion": hora_notificacion,
        "respuesta": respuesta.strip(), "observacion": observacion.strip(), "insistencia": insistencia.strip(),
        "prorroga": prorroga, "dias_prorroga": dias_prorroga,
        "vencimiento_original": vencimiento_original, "vencimiento_prorroga": vencimiento_prorroga,
        "dias_plazo": int(dias_plazo) if dias_plazo else None,
        "oficio_prorroga": oficio_prorroga.strip().upper() or None,
    }
    try:
        with get_connection() as con:
            modificado = guardar_requerimiento(con, datos, caso_id=caso_id, revision=caso.get("revision"), **acceso)
    except ValueError as error:
        st.error(str(error))
        return
    if not modificado:
        st.info("No hay cambios que guardar.")
        return
    if llave_editor:
        st.session_state.pop(llave_editor, None)
    else:
        st.session_state["requerimientos_formulario_nuevo"] += 1
    st.session_state["requerimientos_mensaje"] = "Requerimiento guardado."
    st.rerun()


def _mostrar_carga(acceso: dict, hoy: date) -> None:
    with get_connection() as con:
        carga = consultar_importacion(con)
    if carga:
        st.success(f"Carga inicial completada · {carga['total']} requerimientos")
        st.write(carga["archivo"])
        return
    archivo = st.file_uploader("Excel de seguimiento de requerimientos", type=["xlsx"])
    if archivo is None:
        return
    contenido = archivo.getvalue()
    try:
        casos = analizar_excel(contenido)
    except (ValueError, BadZipFile, InvalidFileException, KeyError, OSError) as error:
        st.error("El archivo no se pudo importar.")
        st.text(str(error))
        return
    st.subheader(f"Vista previa de {len(casos)} requerimientos")
    resumen = Counter(caso["estudio"] for caso in casos)
    st.caption(" · ".join(f"{estudio} {total}" for estudio, total in resumen.items()))
    st.caption("Los requerimientos quedarán sin asignar.")
    _mostrar_tabla(casos, hoy)
    if st.button("Confirmar carga inicial", type="primary", disabled=not acceso["actor"]):
        try:
            with get_connection() as con:
                cantidad = importar_requerimientos(con, casos, archivo.name, sha256(contenido).hexdigest(), **acceso)
        except ValueError as error:
            st.error(str(error))
            return
        st.session_state["requerimientos_mensaje"] = (
            f"Se importaron {cantidad} requerimientos." if cantidad else "La carga inicial ya se había confirmado."
        )
        st.rerun()


def _valor_historial(campo: str, valor) -> str:
    if campo == "oficina":
        return _nombre_oficina(valor)
    if campo == "estado":
        return ESTADOS[valor]
    if campo == "prorroga":
        return PRORROGAS[valor]
    if valor is not None and campo in ("fecha_notificacion", "vencimiento_original", "vencimiento_prorroga"):
        return date.fromisoformat(valor).strftime("%d/%m/%Y")
    return str(valor) if valor is not None else ""


def _mostrar_historial(casos: list[dict], acceso: dict) -> None:
    por_id = {caso["id"]: caso for caso in casos}
    caso_id = st.selectbox(
        "Requerimiento para consultar", list(por_id), index=None,
        format_func=lambda item: _nombre_caso(por_id[item]),
    )
    if caso_id is None:
        return
    with get_connection() as con:
        historial = listar_historial(con, caso_id, oficina=acceso["oficina"], es_master=acceso["es_master"])
    for item in historial:
        fecha = item["fecha"].astimezone(ZONA_ECUADOR).strftime("%d/%m/%Y %H:%M")
        with st.expander(f"{fecha} · {item['accion']} · {item['actor']}"):
            st.caption(f"Oficina del responsable · {_nombre_oficina(item['oficina_actor'])}")
            st.dataframe([
                {
                    "Campo": _ETIQUETAS[campo],
                    "Anterior": _valor_historial(campo, item["antes"][campo]) if campo in item["antes"] else "",
                    "Registrado": _valor_historial(campo, item["despues"][campo]),
                }
                for campo in _ETIQUETAS if campo in item["despues"]
            ], hide_index=True, use_container_width=True)


def mostrar_seguimiento_requerimientos() -> None:
    oficina = st.session_state.get("oficina_id")
    if oficina not in OFICINAS:
        st.error("Selecciona una oficina para continuar.")
        return
    es_master = oficina == "guayaquil" and st.session_state.get("oficina_rol") == "master"
    st.header("Seguimiento de requerimientos de información")
    st.caption(f"Estudios de mercado · {_nombre_oficina(oficina)}")
    hoy = fecha_ecuador()
    mensaje = st.session_state.pop("requerimientos_mensaje", None)
    if mensaje:
        st.success(mensaje)
    try:
        actor_id, actor = seleccionar_responsable_seguimiento(oficina, modulo="requerimientos")
        acceso = {"oficina": oficina, "es_master": es_master, "actor_id": actor_id, "actor": actor}
        opciones = ["Seguimiento", "Nuevo requerimiento", "Historial"]
        if es_master:
            opciones.append("Carga inicial")
        vista = st.radio(
            "Vista de requerimientos", opciones, horizontal=True, label_visibility="collapsed",
            key=f"requerimientos_vista_{oficina}",
        )
        if vista == "Carga inicial":
            _mostrar_carga(acceso, hoy)
        elif vista == "Nuevo requerimiento":
            contador = st.session_state.setdefault("requerimientos_formulario_nuevo", 0)
            with get_connection() as con:
                casos_existentes = listar_requerimientos(con, oficina=oficina, es_master=es_master)
            estudios_existentes = sorted({c["estudio"] for c in casos_existentes})
            oficios_existentes = sorted(c["numero_oficio"] for c in casos_existentes if c["numero_oficio"])
            _formulario(
                {}, acceso, f"requerimientos_nuevo_{oficina}_{contador}",
                estudios=estudios_existentes or None,
                oficios=oficios_existentes if oficios_existentes else None,
            )
        else:
            with get_connection() as con:
                casos = listar_requerimientos(con, oficina=oficina, es_master=es_master)
            if vista == "Seguimiento":
                _mostrar_seguimiento(casos, hoy, acceso)
            else:
                _mostrar_historial(casos, acceso)
    except psycopg2.Error:
        st.error("No se pudo completar la operación en la base de datos. Vuelve a intentarlo.")
