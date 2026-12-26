import unittest
from datetime import date, time
from io import BytesIO

from openpyxl import Workbook, load_workbook

from modules.requerimientos.excel import analizar_excel, exportar_excel
from modules.requerimientos.modelo import (
    _festivos_ecuador, CONCEDIDA, DIRECCION_INCORRECTA, EN_PROCESO, INFORMACION_ENTREGADA, NOTIFICADO,
    indicador_vencimiento, oficios_del_caso, resolver_vencimiento_insistencia,
    sumar_dias_laborables, vencimiento_vigente,
)


class RequerimientosTests(unittest.TestCase):
    def _libro(self, *filas):
        libro = Workbook()
        hoja = libro.active
        hoja.title = "Estudio"
        hoja.append(("Oficio", "Destinatario", "Fecha de notificación", "Respuesta", "Observación"))
        for fila in filas:
            hoja.append(fila)
        hoja.append((None,))
        hoja.append(("Verde: oficio notificado.",))
        salida = BytesIO()
        libro.save(salida)
        return salida.getvalue()

    def test_conserva_caso_sin_oficio_y_no_confunde_intentos_con_notificaciones(self):
        casos = analizar_excel(self._libro(
            ("Sin número (ver razón)", "Operador", "—", "—", "No notificado: dirección incorrecta"),
            ("SCE-1", "Operador", "—", "—", "Notificación dispuesta el 26/11/2026; sin medio de verificación"),
            ("SCE-2", "Operador", "Término contado desde el 20/10/2026", "Escrito", "Contestado"),
        ))
        self.assertEqual([caso["estado"] for caso in casos], [
            DIRECCION_INCORRECTA, EN_PROCESO, INFORMACION_ENTREGADA,
        ])
        self.assertIsNone(casos[0]["numero_oficio"])
        self.assertEqual(casos[0]["datos_origen"]["oficio"], "Sin número (ver razón)")
        self.assertEqual(casos[0]["fila_origen"], 2)
        self.assertIsNone(casos[2]["fecha_notificacion"])

    def test_importa_prorroga_y_cambia_el_indicador_por_fecha_y_estado(self):
        primera, segunda = analizar_excel(self._libro(
            ("SCE-1", "Operador", "11/11/2026 11:08", "—", "VENCE HOY 02/12/2026 (14 días)"),
            ("SCE-2", "Operador", "09/11/2026", "Solicitó prórroga el 26/11/2026",
             "Prórroga de 20 días concedida con oficio 295; nuevo vencimiento 29/12/2026"),
        ))
        self.assertEqual(primera["hora_notificacion"], time(11, 8))
        self.assertEqual(primera["estado"], NOTIFICADO)
        self.assertEqual(indicador_vencimiento(primera, date(2026, 12, 2)), "Vence hoy")
        self.assertEqual(indicador_vencimiento(primera, date(2026, 12, 3)), "Vencido")
        self.assertEqual(indicador_vencimiento(dict(primera, estado=INFORMACION_ENTREGADA), date(2026, 12, 3)), "")
        self.assertEqual(segunda["prorroga"], CONCEDIDA)
        self.assertEqual(segunda["dias_prorroga"], 20)
        self.assertEqual(vencimiento_vigente(segunda), date(2026, 12, 29))
        segunda["vencimiento_original"] = date(2026, 12, 1)
        segunda["vencimiento_prorroga"] = None
        self.assertEqual(indicador_vencimiento(segunda, date(2026, 12, 2)), "Prórroga sin vencimiento verificado")

    def test_la_insistencia_reinicia_el_plazo(self):
        caso = {
            "estado": NOTIFICADO, "prorroga": "no_solicitada",
            "vencimiento_original": date(2026, 12, 1), "vencimiento_insistencia": None,
        }
        hoy = date(2026, 12, 10)
        self.assertEqual(indicador_vencimiento(caso, hoy), "Vencido")
        caso["vencimiento_insistencia"] = date(2026, 12, 18)
        self.assertEqual(indicador_vencimiento(caso, hoy), "En término")
        caso.update(prorroga=CONCEDIDA, vencimiento_prorroga=date(2026, 12, 29))
        self.assertEqual(vencimiento_vigente(caso), date(2026, 12, 29))
        caso["vencimiento_prorroga"] = None
        self.assertEqual(indicador_vencimiento(caso, hoy), "Prórroga sin vencimiento verificado")

    def test_calcula_el_vencimiento_de_insistencia_y_respeta_la_correccion(self):
        fecha = date(2026, 12, 21)
        calculado = date(2026, 12, 29)
        self.assertEqual(resolver_vencimiento_insistencia(fecha, 5, None, {}), calculado)
        manual = date(2026, 12, 30)
        guardado = {"fecha_insistencia": fecha, "dias_insistencia": 5, "vencimiento_insistencia": manual}
        self.assertEqual(resolver_vencimiento_insistencia(fecha, 5, manual, guardado), manual)
        self.assertEqual(resolver_vencimiento_insistencia(fecha, 4, manual, guardado), date(2026, 12, 28))
        self.assertIsNone(resolver_vencimiento_insistencia(None, 5, None, {}))

    def test_feriados_coinciden_con_el_calendario_oficial(self):
        # Calendario de feriados nacionales 2025-2030 (produccion.gob.ec). En 2030 el
        # 24 de mayo es viernes y, según la ley, no se traslada.
        oficial = {
            2025: "01-01 03-03 03-04 04-18 05-02 05-23 08-11 10-10 11-03 11-04 12-25",
            2026: "01-01 02-16 02-17 04-03 05-01 05-25 08-10 10-09 11-02 11-03 12-25",
            2027: "01-01 02-08 02-09 03-26 04-30 05-24 08-09 10-08 11-01 11-02 12-25",
            2028: "01-01 02-28 02-29 04-14 05-01 05-26 08-11 10-09 11-02 11-03 12-25",
            2029: "01-01 02-12 02-13 03-30 04-30 05-25 08-10 10-08 11-01 11-02 12-25",
            2030: "01-01 03-04 03-05 04-19 05-03 05-24 08-09 10-11 11-01 11-04 12-25",
        }
        for year, dias in oficial.items():
            with self.subTest(year=year):
                self.assertEqual(
                    sorted(_festivos_ecuador(year)),
                    [date.fromisoformat(f"{year}-{dia}") for dia in dias.split()],
                )
        # Miércoles 2 y jueves 3 de noviembre: descanso jueves y viernes.
        self.assertTrue({date(2033, 11, 3), date(2033, 11, 4)} <= _festivos_ecuador(2033))

    def test_el_plazo_salta_el_feriado_trasladado(self):
        self.assertEqual(sumar_dias_laborables(date(2027, 8, 6), 1), date(2027, 8, 10))

    def test_los_selectores_solo_ofrecen_oficios_del_caso(self):
        self.assertEqual(oficios_del_caso("SCE-1", " sce-2 ", None, "", "SCE-1"), ["SCE-1", "SCE-2"])

    def test_rechaza_oficios_repetidos_en_el_archivo(self):
        with self.assertRaisesRegex(ValueError, "fila 3.*repetido"):
            analizar_excel(self._libro(
                ("SCE-1", "Operador", None, None, None),
                (" sce-1 ", "Otro operador", None, None, None),
            ))

    def test_exporta_el_filtrado_por_estudio_y_preserva_texto_literal(self):
        casos = analizar_excel(self._libro(
            ("SCE-1", "Operador A", None, None, None),
            ("SCE-2", "Operador B", None, None, None),
        ))
        casos[0]["destinatario"] = "=AA1"
        casos[0]["oficio_respondido"] = "SCE-1"
        casos[0]["vencimiento_insistencia"] = date(2026, 12, 18)
        contenido = exportar_excel(casos[:1], date(2026, 12, 2), {})
        libro = load_workbook(BytesIO(contenido))
        try:
            hoja = libro["Estudio"]
            self.assertEqual(hoja.max_row, 2)
            self.assertEqual(hoja["B2"].value, "=AA1")
            self.assertEqual(hoja["B2"].data_type, "s")
            fila = {titulo.value: celda.value for titulo, celda in zip(hoja[1], hoja[2])}
            self.assertEqual(fila["Oficio SCE que el OE responde"], "SCE-1")
            self.assertEqual(fila["Vencimiento de la insistencia"].date(), date(2026, 12, 18))
        finally:
            libro.close()
