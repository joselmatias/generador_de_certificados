import unittest
from datetime import date, time
from io import BytesIO

from openpyxl import Workbook, load_workbook

from modules.requerimientos.excel import analizar_excel, exportar_excel
from modules.requerimientos.modelo import (
    CONCEDIDA, DIRECCION_INCORRECTA, EN_PROCESO, INFORMACION_ENTREGADA, NOTIFICADO,
    indicador_vencimiento, vencimiento_vigente,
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
        contenido = exportar_excel(casos[:1], date(2026, 12, 2), {})
        libro = load_workbook(BytesIO(contenido))
        try:
            hoja = libro["Estudio"]
            self.assertEqual(hoja.max_row, 2)
            self.assertEqual(hoja["B2"].value, "=AA1")
            self.assertEqual(hoja["B2"].data_type, "s")
        finally:
            libro.close()
